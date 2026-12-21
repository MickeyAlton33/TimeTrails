"""Loopback-only editing desk. All media in this session belongs to a temporary directory."""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
from pathlib import Path
import re
from uuid import uuid4
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock, BoundedSemaphore
from urllib.parse import urlsplit, parse_qsl
import cv2
import numpy as np

from . import composite, layers, space
from .extract import decode, probe
from .track import masks
from .resources import ROOT, exclusive

BASE = ROOT / "art"
MAX_BYTES = 4 * 1024**3
FILES = {"/": "studio.html", "/studio.css": "studio.css", "/studio.js": "studio.js"}
FILES["/space.js"] = "space.js"
THREE = ROOT / "node_modules/three/build"
ENGINE = {
    "/three.js": THREE / "three.module.js",
    "/three.core.js": THREE / "three.core.js",
}
cv2.setNumThreads(2)


def number(v, low, high):
    v = float(v)
    if not math.isfinite(v) or not low <= v <= high:
        raise ValueError(f"Choose a number between {low} and {high}.")
    return v


def style(data):
    palette = data.get("color", "natural")
    if palette not in ("natural", "warm", "spectrum", "cool", "mono", "gradient"):
        raise ValueError("Unknown color treatment.")
    return dict(
        count=int(number(data.get("count", 7), 0, 48)),
        spacing=int(number(data.get("spacing", 3), 1, 48)),
        opacity=number(data.get("opacity", 0.6), 0.05, 1),
        color=palette,
        fade=number(data.get("fade", 0.8), 0, 3),
        mix=number(data.get("mix", 0.75), 0, 1),
        blur=number(data.get("blur", 0), 0, 12),
        nearColor=str(data.get("nearColor", "#ff963e")),
        farColor=str(data.get("farColor", "#42bcff")),
        blend=data.get("blend", "normal"),
        shape=data.get("shape", "solid"),
        stabilize=int(number(data.get("stabilize", 0), 0, 1)),
        audio=int(number(data.get("audio", 1), 0, 1)),
    )


def jpeg(im, quality=91):
    ok, data = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("Preview image failed.")
    return data.tobytes()


def marked(im, m):
    sel = m > 90
    im[sel] = (im[sel] * 0.58 + np.array([204, 235, 70]) * 0.42).astype("uint8")
    contours, _ = cv2.findContours(
        sel.astype("uint8"), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    cv2.drawContours(
        im,
        contours,
        -1,
        (239, 255, 228),
        max(1, round(max(im.shape) / 800)),
        cv2.LINE_AA,
    )
    return im


class Desk:
    def __init__(self, folder):
        self.folder = folder
        self.revision = uuid4().hex
        self.store = layers.Store(folder)
        self.downloads = {}
        self.lock = Lock()
        self.readers = BoundedSemaphore(3)
        self.clip = None
        self.file = None
        self.job = None
        self.report("Ready", 0)

    def report(self, message, progress):
        self.status = {
            "message": str(message),
            "progress": max(0.0, min(float(progress), 1.0)),
        }

    def upload(self, stream, length):
        if not 1 <= length <= MAX_BYTES:
            raise ValueError("Select a file under 4 GiB.")
        if shutil.disk_usage(self.folder).free < length + 3 * 1024**3:
            raise ValueError("Leave at least 3 GiB free after importing.")
        tmp = self.folder / "upload.part"
        received = 0
        try:
            with tmp.open("wb") as f:
                while received < length:
                    chunk = stream.read(min(1048576, length - received))
                    if not chunk:
                        raise ValueError("Upload interrupted.")
                    received += f.write(chunk)
                    self.report("Reading the movie", received / length)
            with tmp.open("rb") as src:
                header = src.read(32)
            heic = header[4:8] == b"ftyp" and header[8:12] in (
                b"heic",
                b"heix",
                b"mif1",
                b"avif",
                b"hevc",
            )
            still = (
                heic
                or header.startswith(
                    (b"\x89PNG", b"\xff\xd8\xff", b"BM", b"II*\0", b"MM\0*")
                )
                or header[8:12] == b"WEBP"
            )
            if still:
                if heic and shutil.which("sips"):
                    out = self.folder / "converted.jpg"
                    subprocess.run(
                        [
                            "sips",
                            "-Z",
                            "1920",
                            "-s",
                            "format",
                            "jpeg",
                            tmp,
                            "--out",
                            out,
                        ],
                        check=True,
                        capture_output=True,
                        timeout=40,
                    )
                    out.replace(tmp)
                pixels = cv2.imread(str(tmp), cv2.IMREAD_COLOR)
                if pixels is None:
                    raise ValueError("Try a JPEG or PNG background.")
                h, w = pixels.shape[:2]
                scale = min(1.0, 1920 / max(w, h))
                w, h = [max(2, round(v * scale / 2) * 2) for v in [w, h]]
                pixels = cv2.resize(pixels, (w, h), interpolation=cv2.INTER_AREA)
                tmp.write_bytes(jpeg(pixels, 98))
                duration, fps = 12, 24
            else:
                w, h, duration, fps, video = probe(tmp)
            if (
                not math.isfinite(duration)
                or duration < 0.48
                or min(w, h) < 4
                or max(w, h) > 16384
            ):
                raise ValueError("Select a playable video at least half a second long.")
            tmp.replace(self.folder / "source.mov")
        finally:
            tmp.unlink(missing_ok=True)
        self.file = dict(
            width=w, height=h, duration=duration, fps=fps or 24, image=still
        )
        self.clip = None
        if self.job:
            shutil.rmtree(self.job)
            self.job = None
        return self.file

    def poster(self, time):
        if not self.file:
            raise ValueError("Import a movie first.")
        if self.file.get("image"):
            return (self.folder / "source.mov").read_bytes()
        t = min(
            number(time, 0, self.file["duration"]), max(0, self.file["duration"] - 0.12)
        )
        return subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-threads",
                "2",
                "-ss",
                str(t),
                "-i",
                self.folder / "source.mov",
                "-frames:v",
                "1",
                "-vf",
                "scale=960:960:force_original_aspect_ratio=decrease",
                "-q:v",
                "3",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-",
            ],
            timeout=30,
        )

    def prepare(self, data):
        if not self.file:
            raise ValueError("Import a movie first.")
        start = number(data["start"], 0, self.file["duration"])
        seconds = min(
            number(data["seconds"], 0.45, 12.01), self.file["duration"] - start
        )
        if seconds < 0.45:
            raise ValueError("Choose at least half a second.")
        fps = min(25.0, self.file["fps"])
        count = min(300, max(4, round(fps * seconds)))
        self.report("Decoding the selected range", 0.08)
        with TemporaryDirectory(dir=self.folder) as staging:
            job = Path(staging) / "take"
            job.mkdir()
            video = job / "source.mov"
            video.hardlink_to(self.folder / "source.mov")
            frames = job / "frames"
            frames.mkdir()
            if self.file.get("image"):
                w, h, duration = self.file["width"], self.file["height"], seconds
                for i in range(count):
                    (frames / f"{i}.jpg").hardlink_to(video)
            else:
                w, h, paths, duration = decode(
                    video, start, seconds, count, 1920, frames, studio=True
                )
                for i, src in enumerate(paths):
                    src.rename(frames / f"{i}.jpg")
                count = len(paths)
            meta = dict(
                width=w,
                height=h,
                count=count,
                seconds=duration,
                start=start,
                fps=count / duration,
                image=self.file.get("image", False),
            )
            (job / "clip.json").write_text(json.dumps(meta))
            if not meta["image"]:
                composite.estimate(
                    job, lambda msg, f: self.report(msg, 0.56 + 0.43 * f)
                )
            dest = self.folder / "active"
            if dest.exists():
                dest.rename(Path(staging) / "old")
            try:
                job.rename(dest)
            except OSError:
                if (Path(staging) / "old").exists():
                    (Path(staging) / "old").rename(dest)
                raise
            self.revision = uuid4().hex
            self.job = dest
            self.clip = meta
            return meta

    def frame(self, i):
        if not self.clip or i < 0 or i >= self.clip["count"]:
            raise ValueError("Choose a frame inside the clip.")
        return self.job / "frames" / f"{i}.jpg"

    def asset(self, key, index, kind):
        """Serve only a registered take or the tracked revision of the current clip."""
        if key == self.revision and self.job and self.clip:
            folder, meta = self.job, self.clip
        elif key in self.store.takes:
            folder, meta = self.store.root / key, self.store.takes[key]
        else:
            raise ValueError("The selected take has changed. Refresh the 3D view.")
        if not 0 <= index < meta["count"]:
            raise ValueError("Frame outside the selected clip.")
        if kind in ("shot", "clean"):
            return space.backdrop(folder, index, kind == "clean"), "image/jpeg"
        if kind == "line":
            points = []
            for i in range(meta["count"]):
                m = composite._read(folder / "masks" / f"{i}.png", 0)
                x, y, w, h = cv2.boundingRect((m >= 78).astype(np.uint8))
                points.append([x + w / 2, y + h / 2] if w * h else None)
            return json.dumps(points).encode(), "application/json"
        quality = (160, 1280) if kind == "mesh" else (100, 512)
        return (
            space.packet(space.pose(folder, index, *quality)),
            "application/octet-stream",
        )

    def request(self, route, data, port=0):
        if route in ("/api/space", "/api/space-movie"):
            spec, movie = space.prepare(
                self.store, data, style, self.job, self.revision
            )
            if route == "/api/space":
                return spec
            from .space_movie import render

            return self.deliver(
                render(port, spec, movie, data.get("audio", 1), self.report)
            )
        if route == "/api/background":
            return self.store.background(data["id"])
        if route == "/api/blender":
            from .blender_export import package

            return self.deliver(package(self.store, data, style, self.report, self.job))
        if route == "/api/remove":
            return self.store.remove(data["id"])
        if route == "/api/mix-export":
            return self.deliver(self.store.render(data, style, self.report))
        if route == "/api/prepare":
            return self.prepare(data)
        if not self.clip:
            raise ValueError("Choose a range first.")
        if route == "/api/layer":
            return self.store.add(self.job, data["role"])
        if route == "/api/select":
            i = int(data["i"])
            image = cv2.imread(str(self.frame(i)))
            _, m = next(masks(self.job, data, self.report, once=True))
            if not np.any(m > 90):
                raise ValueError(
                    "No object found. Try a point inside the subject or draw an outline."
                )
            (self.job / f"pick-{i}.jpg").write_bytes(jpeg(marked(image, m)))
            return {"url": f"/pick-{i}.jpg"}
        if route == "/api/track":
            areas = [0.0] * self.clip["count"]
            with TemporaryDirectory(dir=self.job) as temp:
                fresh = Path(temp) / "new"
                fresh.mkdir()
                for i, m in masks(self.job, data, self.report):
                    areas[i] = round(float(np.mean(m > 90)), 6)
                    if not cv2.imwrite(
                        str(fresh / f"{i}.png"), m, [cv2.IMWRITE_PNG_COMPRESSION, 2]
                    ):
                        raise OSError("Unable to save a mask.")
                if not any(areas):
                    raise ValueError(
                        "Could not locate the subject. Try a larger outline."
                    )
                dest = self.job / "masks"
                if dest.exists():
                    dest.rename(Path(temp) / "last")
                fresh.rename(dest)
                self.revision = uuid4().hex
            return {"areas": areas}
        if route == "/api/export":
            if not (self.job / "masks").is_dir():
                raise ValueError("Track the object before exporting.")
            path = composite.export(self.job, style(data), self.report)
            return self.deliver(path)
        raise ValueError("Unknown action.")

    def deliver(self, path):
        exports = ROOT / "runs" / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        if path.parent == exports:
            name = path.name
        else:
            name = datetime.now().strftime("Time-Trails-%Y%m%d-%H%M%S-%f") + path.suffix
            (exports / name).hardlink_to(path)
        self.downloads[name] = exports / name
        return {"url": "/download/" + name}

    def picture(self, kind, i, args):
        path = self.frame(i)
        if kind == "frame":
            return path.read_bytes()
        if kind == "preview":
            settings = style(args)
            settings["edge"] = 960
            return jpeg(composite.preview(self.job, i, settings))
        small = kind in ("thumb", "rawthumb")
        im = cv2.imread(
            str(path), cv2.IMREAD_REDUCED_COLOR_2 if small else cv2.IMREAD_COLOR
        )
        if small:
            scale = min(1, 340 / max(im.shape))
            im = cv2.resize(im, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if kind != "rawthumb":
            f = self.job / "masks" / f"{i}.png"
            if not f.is_file():
                raise ValueError("Track the object before reviewing.")
            m = cv2.imread(str(f), 0)
            if small:
                m = cv2.resize(
                    m, (im.shape[1], im.shape[0]), interpolation=cv2.INTER_AREA
                )
            im = marked(im, m)
        return jpeg(im)


def server(folder, port=0):
    desk = Desk(folder)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def valid(self):
            host = f"127.0.0.1:{self.server.server_port}"
            return (
                self.headers.get("Host") == host
                and self.headers.get("Origin", "http://" + host) == "http://" + host
                and self.headers.get("Sec-Fetch-Site", "same-origin")
                in {"same-origin", "none"}
            )

        def respond(self, payload, kind="application/json", status=200):
            if isinstance(payload, dict):
                payload = json.dumps(payload).encode()
            file = isinstance(payload, Path)
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header(
                "Content-Length", str(payload.stat().st_size if file else len(payload))
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
            if file:
                self.send_header(
                    "Content-Disposition", f'attachment; filename="{payload.name}"'
                )
            self.end_headers()
            try:
                if file:
                    with payload.open("rb") as f:
                        shutil.copyfileobj(f, self.wfile, 524288)
                else:
                    self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def error(self, exc):
            if isinstance(exc, (ValueError, KeyError, TypeError)):
                return self.respond(
                    {"error": str(exc) or "Check the selection."}, status=400
                )
            if isinstance(exc, subprocess.CalledProcessError):
                msg = "Could not read or encode this movie. Check the format and selected range."
            elif isinstance(exc, RuntimeError):
                msg = str(exc)[:230]
            else:
                msg = "Operation failed. Check local disk space and try again."
            print(type(exc).__name__, str(exc)[:400], flush=True)
            return self.respond({"error": msg}, status=500)

        def do_GET(self):
            if not self.valid():
                return self.send_error(403)
            url = urlsplit(self.path)
            path = url.path
            try:
                if path in ENGINE:
                    return self.respond(ENGINE[path].read_bytes(), "text/javascript")
                if path == "/space-stage":
                    return self.respond(
                        b"<!doctype html><title>Time Trails</title><canvas></canvas>",
                        "text/html",
                    )
                if path in FILES:
                    f = BASE / FILES[path]
                    return self.respond(f.read_bytes(), mimetypes.guess_type(f)[0])
                if path == "/api/status":
                    return self.respond(desk.status)
                if path == "/favicon.ico":
                    return self.respond(b"", "image/x-icon", 204)
                if path.startswith("/download/") and path[10:] in desk.downloads:
                    file = desk.downloads[path[10:]]
                    return self.respond(
                        file,
                        "application/zip" if file.suffix == ".zip" else "video/mp4",
                    )
                args = dict(parse_qsl(url.query))
                with desk.readers:
                    asset = re.fullmatch(
                        r"/space/([0-9a-f]{32})/([0-9]{1,4})[.](proxy|mesh|shot|clean|line)",
                        path,
                    )
                    if asset:
                        key, index, kind = asset.groups()
                        return self.respond(*desk.asset(key, int(index), kind))
                    thumb = re.fullmatch(r"/layer/([0-9a-f]{32})\.jpg", path)
                    if thumb:
                        return self.respond(desk.store.thumb(thumb[1]), "image/jpeg")
                    frame = re.fullmatch(r"/mix/([0-9]{1,4})\.jpg", path)
                    if frame:
                        return self.respond(
                            jpeg(
                                desk.store.preview(
                                    json.loads(args["layers"]), int(frame[1]), style
                                )
                            ),
                            "image/jpeg",
                        )
                    if path == "/poster.jpg":
                        return self.respond(
                            desk.poster(args.get("time", 0)), "image/jpeg"
                        )
                    if re.fullmatch(r"/pick-[0-9]{1,4}\.jpg", path) and desk.job:
                        return self.respond(
                            (desk.job / path[1:]).read_bytes(), "image/jpeg"
                        )
                    match = re.fullmatch(
                        r"/(frame|thumb|rawthumb|marked|preview)/([0-9]{1,4})\.jpg",
                        path,
                    )
                    if match:
                        return self.respond(
                            desk.picture(match[1], int(match[2]), args), "image/jpeg"
                        )
                return self.send_error(404)
            except Exception as exc:
                return self.error(exc)

        def do_POST(self):
            if not self.valid() or self.headers.get("X-Time-Trails") != "1":
                return self.send_error(403)
            route = urlsplit(self.path).path
            if not desk.lock.acquire(blocking=False):
                return self.respond(
                    {"error": "Wait for this step to finish."}, status=409
                )
            try:
                self.connection.settimeout(90)
                length = int(self.headers.get("Content-Length", 0))
                desk.report("Checking local resources", 0)
                if route == "/api/video":
                    result = desk.upload(self.rfile, length)
                else:
                    if not 1 <= length <= 8388608:
                        raise ValueError("Invalid request size.")
                    data = json.loads(self.rfile.read(length))
                    if not isinstance(data, dict):
                        raise ValueError("Invalid request data.")
                    if route == "/api/space":
                        result = desk.request(route, data)
                    else:
                        with exclusive():
                            result = desk.request(route, data, self.server.server_port)
                desk.report("Ready", 1)
                return self.respond(result)
            except Exception as exc:
                desk.report("Try again", 0)
                return self.error(exc)
            finally:
                desk.lock.release()

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)
