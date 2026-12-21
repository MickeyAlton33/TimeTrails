"""Sample a local movie and build straight-alpha exposure textures on disk."""

import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from .resources import HOME, ROOT, ensure_room, exclusive

MODES = ("auto", "subject", "person", "motion", "light", "dark")
ROLES = ("sequence", "portrait", "crossing")
cv2.setNumThreads(2)


def probe(path):
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                path,
            ]
        )
    )
    if not info["streams"]:
        raise ValueError("Choose a movie with a video track.")
    video = info["streams"][0]
    w, h = video["width"], video["height"]
    rotation = next(
        (v["rotation"] for v in video.get("side_data_list", []) if "rotation" in v), 0
    )
    if round(rotation / 90) % 2:
        w, h = h, w
    duration = float(video.get("duration") or info["format"].get("duration", 0))
    num, den = map(int, video["avg_frame_rate"].split("/"))
    return w, h, duration, num / max(den, 1), video


def decode(path, start, seconds, count, size, temp, *, studio=False):
    w, h, duration, fps, video = probe(path)
    if seconds is None:
        seconds = min(12, duration - start)
    seconds = min(duration - start, seconds)
    if not (
        math.isfinite(start)
        and math.isfinite(seconds)
        and start >= 0
        and seconds >= 0.24
    ):
        raise ValueError("Choose at least a quarter second inside the movie.")
    if studio and (count > 300 or size > 1920):
        raise ValueError("Choose a shorter video segment.")
    if not studio and (not 4 <= count <= 180 or not 256 <= size <= 1600):
        raise ValueError("Use 4–180 frames and a long edge from 256 to 1600.")
    if fps > 0:
        count = min(count, max(4, math.floor(fps * seconds + 0.00001)))
    scale = min(1, size / max(w, h))
    if not studio:
        scale = min(scale, math.sqrt(151_000_000 / (w * h * count)))
    W, H = [max(2, 2 * round(d * scale / 2)) for d in (w, h)]
    filters = [f"fps={count/seconds:.9f}:round=near"]
    transfer = video.get("color_transfer", "")
    if transfer in ("arib-std-b67", "smpte2084"):
        from .hdr import make_lut

        filters.append(
            make_lut(
                transfer == "smpte2084",
                video.get("color_range") == "pc",
                temp / "display.cube",
            )
        )
    filters.append(f"scale={W}:{H}:flags=lanczos,setsar=1")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-filter_threads",
            "2",
            "-threads",
            "3",
            "-ss",
            str(start),
            "-i",
            path,
            "-map",
            "0:v:0",
            "-t",
            str(seconds),
            "-an",
            "-sn",
            "-vf",
            ",".join(filters),
            "-frames:v",
            str(count),
            "-q:v",
            "1",
            "-pix_fmt",
            "yuvj444p",
            "-threads",
            "2",
            "%04d.jpg",
        ],
        cwd=temp,
        check=True,
    )
    frames = sorted(temp.glob("*.jpg"))
    if len(frames) < 4:
        raise ValueError("The selection yielded fewer than four frames.")
    return W, H, frames, seconds


def vision(samples, method):
    if sys.platform != "darwin" or not shutil.which("swiftc"):
        raise RuntimeError(
            "Apple Vision needs macOS 14+ and the Xcode Command Line Tools."
        )
    source = ROOT / "art" / "subject.swift"
    target = HOME / "subject"
    if not target.is_file() or target.stat().st_mtime < source.stat().st_mtime:
        subprocess.run(["swiftc", "-O", source, "-o", target], check=True)
    for first in range(0, len(samples), 24):
        ensure_room()
        # One process per batch keeps Vision's model cache bounded.
        with TemporaryDirectory(dir=samples[0].parent) as work:
            group = samples[first : first + 24]
            for src in group:
                (Path(work) / src.name).hardlink_to(src)
            run = subprocess.run([target, method, work], capture_output=True)
            if run.returncode and run.returncode != 1:
                raise RuntimeError("Vision could not analyze this video.")
            for png in Path(work).glob("*.png"):
                png.rename(samples[0].parent / png.name)
        print(
            f"Vision {method} {min(first+24,len(samples))}/{len(samples)}", flush=True
        )


def vision_mask(p, w, h):
    f = p.with_suffix(".png")
    if not f.is_file():
        return np.zeros((h, w), np.uint8)
    matte = cv2.imread(str(f), 0)
    return cv2.resize(matte, (w, h), interpolation=cv2.INTER_LINEAR)


def useful(mask):
    fraction = np.mean(mask > 60)
    return 0.00065 < fraction < 0.965


def baseplate(samples, w, h):
    scale = min(1, 720 / max(w, h))
    shape = (round(w * scale), round(h * scale))
    ids = np.linspace(0, len(samples) - 1, min(21, len(samples)), dtype=int)
    group = [
        cv2.resize(cv2.imread(str(samples[i])), shape, interpolation=cv2.INTER_AREA)
        for i in ids
    ]
    return cv2.resize(np.median(group, axis=0).astype(np.uint8), (w, h))


def matte_for(bgr, method, plate, threshold):
    if method == "motion":
        blur = cv2.GaussianBlur(bgr, (5, 5), 1)
        diff = np.max(cv2.absdiff(blur, plate), axis=-1)
        matte = cv2.threshold(diff, threshold, 255, cv2.THRESH_BINARY)[1]
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        matte = cv2.morphologyEx(matte, cv2.MORPH_OPEN, kernel)
        matte = cv2.morphologyEx(matte, cv2.MORPH_CLOSE, kernel, iterations=3)
        contours, _ = cv2.findContours(
            matte, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        matte.fill(0)
        for curve in contours:
            if cv2.contourArea(curve) > matte.size * 0.0001:
                cv2.drawContours(matte, [curve], -1, 255, -1)
        return cv2.GaussianBlur(matte, (5, 5), 0.95)
    lum = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if method == "dark":
        lum = 255 - lum
    return np.clip((lum.astype(np.float32) - threshold) * 12.75, 0, 255).astype(
        np.uint8
    )


def package(output, frames, w, h, mode, threshold, start, seconds):
    if mode in ("auto", "person", "subject"):
        try:
            vision(frames, "subject" if mode == "auto" else mode)
        except (RuntimeError, subprocess.CalledProcessError):
            if mode != "auto":
                raise
            print("Vision unavailable. Trying a fixed-camera background.", flush=True)
        if mode == "auto":
            valid = sum(useful(vision_mask(p, w, h)) for p in frames)
            mode = "subject" if valid >= 0.63 * len(frames) else "motion"
    plate = baseplate(frames, w, h) if mode == "motion" else None
    records = []
    detectable = 0
    for i, p in enumerate(frames):
        if i % 30 == 0:
            ensure_room()
        bgr = cv2.imread(str(p))
        mask = (
            vision_mask(p, w, h)
            if mode in ("person", "subject")
            else matte_for(bgr, mode, plate, threshold)
        )
        x, y, a, b = cv2.boundingRect((mask > 31).astype(np.uint8))
        if useful(mask):
            detectable += 1
        rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        # A 1/255 floor preserves the backdrop through encoders that erase invisible color.
        rgba[:, :, 3] = np.maximum(mask, 1)
        ok = cv2.imwrite(
            str(output / f"frame-{i}.webp"), rgba, [cv2.IMWRITE_WEBP_QUALITY, 94]
        )
        if not ok:
            raise OSError("Could not write exposure.")
        records.append(
            dict(
                index=i,
                x=(x + a / 2) / w if a else 0.5,
                y=(y + b / 2) / h if b else 0.5,
                w=a / w,
                h=b / h,
            )
        )
    if detectable < max(2, len(frames) * 0.18):
        raise ValueError(
            "No reliable cutout. Try another range, mask mode or threshold."
        )
    meta = dict(
        width=w,
        height=h,
        count=len(records),
        mode=mode,
        start=start,
        seconds=seconds,
        frames=records,
    )
    (output / "sequence.json").write_text(json.dumps(meta, separators=(",", ":")))
    print(
        f"{detectable} visible exposures from {len(records)} samples at {w} × {h}, {mode} masks.",
        flush=True,
    )
    return meta


def prepare(
    path,
    start=0,
    seconds=None,
    count=96,
    size=960,
    mode="auto",
    threshold=26,
    role="sequence",
):
    if role not in ROLES or mode not in MODES or not 0 <= threshold <= 254:
        raise ValueError("Invalid mask or reel settings.")
    path = Path(path).expanduser().resolve(strict=True)
    with exclusive(), TemporaryDirectory(dir=HOME) as folder:
        temp = Path(folder)
        w, h, frames, duration = decode(path, start, seconds, count, size, temp)
        output = temp / "packed"
        output.mkdir()
        meta = package(output, frames, w, h, mode, threshold, start, duration)
        dest = HOME / role
        if dest.exists():
            dest.rename(temp / "last")
        try:
            output.rename(dest)
        except OSError:
            if (temp / "last").exists():
                (temp / "last").rename(dest)
            raise
        return meta
