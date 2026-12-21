"""Snapshot separate takes, sample each local clock and composite cutout layers."""

import json
import math
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import RLock
from uuid import uuid4
import cv2
import numpy as np

from . import composite as c


def _float(values, name, default, low, high):
    v = float(values.get(name, default))
    if not math.isfinite(v) or not low <= v <= high:
        raise ValueError(f"Check the {name} setting.")
    return v


def _frame_bounds(folder, n):
    samples = []
    for i in np.linspace(0, n - 1, min(23, n), dtype=int):
        mask = c._read(folder / "masks" / f"{i}.png", cv2.IMREAD_GRAYSCALE)
        x, y, w, h = cv2.boundingRect((mask > 80).astype(np.uint8))
        if w * h:
            samples.append((x + w * 0.5, y + h * 0.5, w, h, i))
    if not samples:
        raise ValueError("Select a visible object in this clip first.")
    typical = np.median(np.array(samples), axis=0)
    thumb = min(samples, key=lambda v: abs(v[4] - typical[4]))
    return typical[:4].tolist(), int(thumb[4])


def snapshot(job, dest, role):
    if role not in ("base", "object"):
        raise ValueError("Choose a background or an object.")
    tracked = (job / "masks").is_dir()
    if role == "object" and not tracked:
        raise ValueError("Track an object before adding it.")
    # Active frames and masks are immutable. All further edits replace whole directories.
    # Hard links keep existing layers stable without copying the original recordings.
    with TemporaryDirectory(dir=dest.parent) as scratch:
        folder = Path(scratch) / "take"
        folder.mkdir()
        for name in ("camera.npz", "clip.json", "source.mov"):
            if (job / name).exists():
                (folder / name).hardlink_to(job / name)
        for sub in ("frames", "masks"):
            if (job / sub).is_dir():
                shutil.copytree(job / sub, folder / sub, copy_function=os.link)
        meta = json.loads((folder / "clip.json").read_text())
        meta.update(id=dest.name, role=role, tracked=tracked)
        n = meta["count"]
        idx = n // 2
        if role == "object":
            meta["bounds"], idx = _frame_bounds(folder, n)
        frame = c._read(folder / "frames" / f"{idx}.jpg", cv2.IMREAD_COLOR)
        if role == "object":
            mask = c._read(folder / "masks" / f"{idx}.png", cv2.IMREAD_GRAYSCALE)
            x, y, w, h = cv2.boundingRect(mask)
            fg = np.full_like(frame, (26, 22, 16))
            cv2.copyTo(frame, mask, fg)
            frame = fg[y : y + h, x : x + w]
        ratio = min(1, 216 / max(frame.shape[:2]))
        thumb = cv2.resize(
            frame,
            (
                max(1, round(frame.shape[1] * ratio)),
                max(1, round(frame.shape[0] * ratio)),
            ),
            interpolation=cv2.INTER_AREA,
        )
        if not cv2.imwrite(str(folder / "thumb.jpg"), thumb):
            raise RuntimeError("Could not save the thumbnail.")
        folder.rename(dest)
    return meta


class Cutout:
    def __init__(self, job, meta, params, base, settings):
        self.track = c._Timeline(job, settings)
        self.track.cache_limit = 30 * 1024**2
        self.trails = bool(params.get("trails", True))
        self.alpha = _float(params, "alpha", 1, 0, 1)
        self.speed = _float(params, "speed", 1, 0.25, 4)
        self.start = _float(params, "start", 0, -12, 12)
        self.repeat = params.get("repeat", "loop")
        if self.repeat not in ("loop", "once", "hold"):
            raise ValueError("Choose a playback mode.")
        x = _float(params, "x", 0.5, -1, 2) * base.w
        y = _float(params, "y", 0.5, -1, 2) * base.h
        cx, cy, width, height = meta["bounds"]
        scale = min(
            0.51 * base.h / max(height, 1), 0.87 * base.w / max(width, 1)
        ) * _float(params, "scale", 1, 0.05, 5)
        theta = math.radians(_float(params, "rotation", 0, -180, 180))
        a, b = scale * math.cos(theta), scale * math.sin(theta)
        flip = -1 if params.get("flip", False) else 1
        self.pose = np.array(
            [[a * flip, -b, x], [b * flip, a, y], [0, 0, 1.0]]
        ) @ np.array([[1, 0, -cx], [0, 1, -cy], [0, 0, 1.0]])

    def index(self, seconds):
        index = math.floor((seconds - self.start) * self.speed * self.track.fps + 1e-6)
        if index < 0:
            return None
        if index >= self.track.n:
            if self.repeat == "once":
                return None
            if self.repeat == "loop":
                return index % self.track.n
            return self.track.n - 1
        return index

    def draw(self, dst, t, save, *, part="both", coverage=None):
        idx = self.index(t)
        if idx is None or self.alpha == 0:
            return
        timeline = self.track
        # Every shutter samples its own source clip. Place the subject AFTER
        # registering its previous camera positions in the source coordinate space.
        if part != "live" and self.trails and timeline.count:
            for i, stabilization, amount, lut in reversed(timeline.echoes(idx)):
                transform = (
                    self.pose if stabilization is None else self.pose @ stabilization
                )
                c._echo(
                    dst,
                    timeline.remember(i),
                    transform,
                    amount * self.alpha,
                    lut,
                    timeline.blend,
                    timeline.mix,
                    coverage=coverage,
                )
        if part == "trails":
            return
        # Never apply a trail treatment to the live object.
        if timeline.shape == "solid" and timeline.blur == 0:
            live = timeline.remember(idx)
        else:
            m = timeline.read(idx, False)
            x, y, w, h = cv2.boundingRect(m)
            if w * h == 0:
                return
            im = timeline.read(idx, True)
            rect = np.s_[y : y + h, x : x + w]
            live = (x, y, im[rect], m[rect])
            if save and self.trails:
                timeline.remember(idx, im, m)
        c._echo(dst, live, self.pose, self.alpha, None, coverage=coverage)


class Mix:
    def __init__(self, store, layers, style):
        if not isinstance(layers, list) or not 1 <= len(layers) <= 13:
            raise ValueError("Use one background and up to twelve objects.")
        self.objects = []
        for i, params in enumerate(layers):
            if not isinstance(params, dict):
                raise ValueError("Invalid layer.")
            meta = store.takes.get(params.get("id"))
            if not meta or meta["role"] != ("base" if i == 0 else "object"):
                raise ValueError("Choose a background first.")
            folder = store.root / meta["id"]
            settings = style(params.get("settings", {}))
            if i == 0:
                self.base = c._Timeline(folder, settings)
                self.base.cache_limit = 70 * 1024**2
                self.job, self.clip = folder, self.base.clip
                self.w, self.h, self.fps, self.n = (
                    self.base.w,
                    self.base.h,
                    self.base.fps,
                    self.base.n,
                )
                self.trails = (
                    bool(params.get("trails", True))
                    and meta["tracked"]
                    and self.base.count > 0
                )
            elif params.get("visible", True):
                self.objects.append(Cutout(folder, meta, params, self.base, settings))

    def compose(self, i, save_current=False):
        if not 0 <= i < self.n:
            raise ValueError("Frame outside the background movie.")
        image = (
            self.base.compose(i, save_current)
            if self.trails
            else self.base.read(i, True)
        )
        for item in self.objects:
            item.draw(image, i / self.fps, save_current)
        return image


class Store:
    def __init__(self, session):
        self.root = Path(session) / "layers"
        self.root.mkdir(exist_ok=True)
        self.takes = {}
        self.lock = RLock()
        self.cached = None
        self.signature = None

    def add(self, job, role):
        with self.lock:
            key = uuid4().hex
            info = snapshot(job, self.root / key, role)
            self.takes[key] = info
            return info

    def background(self, key):
        with self.lock:
            source = self.takes.get(key)
            if not source:
                raise ValueError("Choose a source already in this scene.")
            if source["role"] == "base":
                return source
            return self.add(self.root / key, "base")

    def remove(self, key):
        with self.lock:
            if key not in self.takes:
                raise ValueError("Unknown layer.")
            self.cached = None
            del self.takes[key]
            shutil.rmtree(self.root / key)
            return {"ok": True}

    def thumb(self, key):
        if key not in self.takes:
            raise ValueError("Unknown layer.")
        return (self.root / key / "thumb.jpg").read_bytes()

    def preview(self, layers, i, style):
        with self.lock:
            sig = json.dumps(layers, sort_keys=True)
            if self.cached is None or self.signature != sig:
                self.cached = Mix(self, layers, style)
                self.signature = sig
            frame = self.cached.compose(i)
            ratio = min(1.0, 960 / max(frame.shape[:2]))
            return cv2.resize(
                frame, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA
            )

    def render(self, data, style, report):
        with self.lock:
            self.cached = None
            movie = Mix(self, data["layers"], style)
            return c.encode(movie, {"audio": int(bool(data.get("audio", 1)))}, report)
