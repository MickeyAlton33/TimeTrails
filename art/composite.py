"""Overlay tracked subject echoes on each original frame, with optional camera registration."""

from collections import OrderedDict
import colorsys
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from .resources import ensure_room

_ID = np.eye(3, dtype=np.float64)
_CACHE = "camera.npz"


def _metadata(job):
    clip = json.loads((job / "clip.json").read_text())
    w, h, n = (int(clip[k]) for k in ("width", "height", "count"))
    fps = float(clip["fps"])
    if min(w, h) < 2 or n <= 0 or not math.isfinite(fps) or fps <= 0:
        raise ValueError("Invalid clip dimensions or frame rate.")
    return clip, w, h, n, fps


def _read(path, mode):
    image = cv2.imread(str(path), mode)
    if image is None:
        raise ValueError(f"Unable to read {path.parent.name}/{path.name}")
    return image


def _project(matrix, xy):
    return cv2.perspectiveTransform(
        np.asarray(xy, np.float64).reshape(-1, 1, 2), matrix
    )[:, 0]


def _step(prev, frame):
    """Map previous camera to current. Favor widespread background motion over the subject."""
    h, w = frame.shape
    size = np.float32([w, h])

    def uncertain():
        # Freeze the alignment on weak texture. Break history on large discontinuities.
        return _ID, cv2.mean(cv2.absdiff(prev, frame))[0] > 46

    corners = cv2.goodFeaturesToTrack(
        prev, 640, 0.008, max(3, min(w, h) / 55), blockSize=5
    )
    if corners is None or len(corners) < 10:
        return uncertain()
    # A patterned moving subject must not dominate just because it has more features.
    xy = corners[:, 0] / size
    cells = (xy * [8, 6]).astype(int)
    groups = np.zeros((8, 6), np.int32)
    chosen = []
    for i, (u, v) in enumerate(cells):
        if groups[u, v] < 8:
            groups[u, v] += 1
            chosen.append(i)
    a = corners[chosen]
    options = dict(
        winSize=(19, 19),
        maxLevel=3,
        criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 20, 0.035),
    )
    b, good, err = cv2.calcOpticalFlowPyrLK(prev, frame, a, None, **options)
    ok = (
        (good[:, 0] != 0)
        & (err[:, 0] < 31)
        & ((b[:, 0] >= 0) & (b[:, 0] < size)).all(1)
    )
    a, b = a[ok], b[ok]
    if len(a) < 10:
        return uncertain()
    back, good, _ = cv2.calcOpticalFlowPyrLK(frame, prev, b, None, **options)
    ok = (good[:, 0] != 0) & (np.linalg.norm((back - a)[:, 0], axis=1) < 1.2)
    a, b = a[ok, 0], b[ok, 0]
    if len(a) < 10:
        return uncertain()
    border = np.max(np.abs(a / size - 0.5), axis=1) > 0.26
    if border.sum() >= 30 and np.min(np.ptp(a[border] / size, axis=0)) > 0.57:
        a, b = a[border], b[border]
    if np.median(np.linalg.norm(a - b, axis=1)) < 0.115:
        return _ID, False
    quad = np.float64([[0, 0], [w, 0], [w, h], [0, h]])

    def quality(matrix):
        # Constrain unstable perspective estimates and reject localized object tracks.
        if matrix is None or not np.isfinite(matrix).all():
            return None
        denom = quad @ matrix[2, :2] + matrix[2, 2]
        if np.min(denom) < 0.80 or np.max(denom) > 1.22:
            return None
        warped = _project(matrix, quad)
        if np.max(np.abs((warped - quad) / size)) > 0.36:
            return None
        area = cv2.contourArea(np.float32(warped), oriented=True) / (w * h)
        if not 0.67 < area < 1.52:
            return None
        error = np.linalg.norm(_project(matrix, a) - b, axis=1)
        fit = error < 1.75
        if fit.sum() < max(9, len(a) * 0.40):
            return None
        hull = cv2.convexHull(a[fit])
        if cv2.contourArea(hull) < 0.085 * w * h:
            return None
        return np.mean(np.minimum(error, 2.25))

    affine, _ = cv2.estimateAffinePartial2D(
        a, b, method=cv2.RANSAC, ransacReprojThreshold=1.6, maxIters=500
    )
    simple = None if affine is None else np.vstack([affine, [0.0, 0.0, 1.0]])
    simple_error = quality(simple)
    if simple_error is not None and simple_error < 0.18:
        return simple, False
    full, _ = cv2.findHomography(a, b, cv2.RANSAC, 1.6, maxIters=680, confidence=0.995)
    full_error = quality(full)
    if full_error is not None and (
        simple_error is None or full_error + 0.05 < simple_error * 0.87
    ):
        return full, False
    if simple_error is not None:
        return simple, False
    return uncertain()


def _camera(job, shape):
    path = job / _CACHE
    if not path.exists():
        return None
    with np.load(path, allow_pickle=False) as cache:
        if tuple(cache["shape"]) != shape:
            return None
        steps, cuts = cache["steps"], cache["cuts"]
    n = shape[-1]
    if steps.shape != (n, 3, 3) or cuts.shape != (n,):
        return None
    return steps, cuts


def estimate(job, report):
    """Fit adjacent camera transforms once at a 480-pixel long edge."""
    job = Path(job)
    _, w, h, n, _ = _metadata(job)
    shape = (w, h, n)
    if _camera(job, shape) is not None:
        report("Camera motion already measured", 1.0)
        return
    scale = min(1.0, 480 / max(w, h))
    width, height = round(w * scale), round(h * scale)
    sx, sy = width / w, height / h
    small = np.array([[sx, 0, (sx - 1) / 2], [0, sy, (sy - 1) / 2], [0, 0, 1.0]])
    large = np.linalg.inv(small)
    mode = (
        cv2.IMREAD_REDUCED_GRAYSCALE_4
        if scale <= 0.25
        else cv2.IMREAD_REDUCED_GRAYSCALE_2 if scale <= 0.50 else cv2.IMREAD_GRAYSCALE
    )
    steps = np.repeat(_ID[None], n, axis=0)
    cuts = np.zeros(n, bool)
    report("Measuring camera movement", 0.0)
    for i in range(n):
        image = _read(job / "frames" / f"{i}.jpg", mode)
        frame = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
        if i:
            motion, cut = _step(last, frame)
            steps[i] = large @ motion @ small
            cuts[i] = cut
        last = frame
        if i % 8 == 0:
            report("Measuring camera movement", (i + 1) / n)
    with TemporaryDirectory(dir=job) as tmp:
        path = Path(tmp) / _CACHE
        np.savez(path, shape=shape, steps=steps, cuts=cuts)
        path.replace(job / _CACHE)
    report("Camera motion ready", 1.0)


def _palette(mode, u):
    """Make a shadow-to-highlight curve for this age in the trail."""
    if mode == "natural":
        return None
    if mode == "warm":
        tint = np.array([1.0, 0.64 - 0.4 * u, 0.21 - 0.15 * u])
    else:
        tint = np.array(colorsys.hsv_to_rgb((0.495 + 0.59 * u) % 1, 0.91, 1.0))
    v = np.linspace(0.0, 1.0, 256)[:, None]
    color = tint * (0.22 + 0.78 * np.minimum(v / 0.62, 1))
    color += (1.0 - tint) * np.maximum(0.0, v - 0.62) * 1.62
    return np.uint8(np.round(color[:, None, ::-1] * 255))


def _echo(dst, patch, matrix, opacity, lut):
    """Source-over a single old cutout, transforming only its bounded rectangle."""
    if patch is None:
        return
    x, y, image, alpha = patch
    h, w = alpha.shape
    if lut is not None:
        dye = cv2.applyColorMap(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), lut)
        image = cv2.addWeighted(image, 0.24, dye, 0.76, 0)
    if matrix is None or np.max(np.abs(matrix - _ID)) < 1.0e-7:
        region = dst[y : y + h, x : x + w]
        weight = alpha.astype(np.float32) * (opacity / 255.0)
        region[:] = cv2.blendLinear(region, image, 1.0 - weight, weight)
        return

    height, width = dst.shape[:2]
    quad = np.float64([[x - 1, y - 1], [x + w, y - 1], [x + w, y + h], [x - 1, y + h]])
    z = quad @ matrix[2, :2] + matrix[2, 2]
    if not np.isfinite(matrix).all() or z.min() <= 1.0e-6:
        return
    mapped = _project(matrix, quad)
    left, top = np.floor(np.clip(mapped.min(axis=0), 0, [width, height])).astype(int)
    right, bottom = np.ceil(np.clip(mapped.max(axis=0) + 1, 0, [width, height])).astype(
        int
    )
    if left >= right or top >= bottom:
        return
    # Warp premultiplied RGBA so interpolation cannot pull in the former background.
    color = cv2.multiply(
        image, cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR), scale=1.0 / 255.0
    )
    packed = cv2.merge([color, alpha])
    src_to_dst = (
        np.array([[1, 0, -left], [0, 1, -top], [0, 0, 1]])
        @ matrix
        @ np.array([[1, 0, x], [0, 1, y], [0, 0, 1]])
    )
    data = cv2.warpPerspective(
        packed, src_to_dst, (right - left, bottom - top), flags=cv2.INTER_LINEAR
    )
    region = dst[top:bottom, left:right]
    inverse = 1.0 - data[:, :, 3].astype("f") * (opacity / 255.0)
    residual = cv2.multiply(
        region, cv2.cvtColor(inverse, cv2.COLOR_GRAY2BGR), dtype=cv2.CV_32F
    )
    region[:] = cv2.addWeighted(
        residual, 1.0, data[:, :, :3], opacity, 0, dtype=cv2.CV_8U
    )


class _Timeline:
    def __init__(self, job, settings):
        self.job = Path(job)
        self.clip, self.w, self.h, self.n, self.fps = _metadata(self.job)
        self.count = int(settings.get("count", 7))
        self.spacing = int(settings.get("spacing", 3))
        self.opacity = float(settings.get("opacity", 0.6))
        mode = settings.get("color", "natural")
        if not 1 <= self.count <= 24 or not 1 <= self.spacing <= 24:
            raise ValueError("Trail count and spacing must each be between 1 and 24.")
        if not 0.05 <= self.opacity <= 1 or mode not in ("natural", "warm", "spectrum"):
            raise ValueError("Choose a valid opacity and trail color.")
        motion = _camera(self.job, (self.w, self.h, self.n))
        self.stabilize = bool(int(settings.get("stabilize", 0)))
        if motion is None and self.stabilize:
            raise ValueError("Measure the camera path before stabilizing.")
        self.steps, self.cuts = motion if motion else (None, np.zeros(self.n, bool))
        self.layers = []
        for k in range(self.count):
            amount = self.opacity * (1.0 - k / self.count) ** 0.78
            self.layers.append((amount, _palette(mode, k / max(1, self.count - 1))))
        self.cache = OrderedDict()
        self.bytes = 0

    def read(self, i, color):
        item = (
            ("frames", "jpg", cv2.IMREAD_COLOR)
            if color
            else ("masks", "png", cv2.IMREAD_GRAYSCALE)
        )
        folder, ext, flag = item
        image = _read(self.job / folder / f"{i}.{ext}", flag)
        if image.shape[:2] != (self.h, self.w):
            raise ValueError(f"{folder}/{i}.{ext} does not match the clip.")
        return image

    def remember(self, i, image=None, mask=None):
        """Bound RAM by caching only the moving subject's crop, never a stack of full shots."""
        if i in self.cache:
            self.cache.move_to_end(i)
            return self.cache[i][0]
        if mask is None:
            mask = self.read(i, False)
        x, y, w, h = cv2.boundingRect(mask)
        patch = None
        size = 0
        if w * h:
            if image is None:
                image = self.read(i, True)
            crop = np.s_[y : y + h, x : x + w]
            patch = (x, y, image[crop].copy(), mask[crop].copy())
            size = 4 * w * h
        self.cache[i] = (patch, size)
        self.bytes += size
        while (
            self.bytes > 160 * 1024**2
            or len(self.cache) > self.count * self.spacing + 1
        ):
            _, (_, removed) = self.cache.popitem(last=False)
            self.bytes -= removed
        return patch

    def compose(self, i, save_current=False):
        if not 0 <= i < self.n:
            raise ValueError("Choose a frame within the clip.")
        scene = self.read(i, True)
        if i < self.spacing and not save_current:
            return scene
        subject = self.read(i, False)
        if save_current:
            self.remember(i, scene, subject)
        # Steps map i-1 -> i. Compose backwards through the shutter times so
        # the original camera stays fixed and only old poses move with the shot.
        route = []
        H = _ID
        for delta in range(1, min(i, self.count * self.spacing) + 1):
            j = i - delta
            if self.cuts[j + 1]:
                break
            if self.stabilize:
                H = H @ self.steps[j + 1]
                if not np.isfinite(H).all() or H[2, 2] <= 1.0e-6:
                    break
                H = H / H[2, 2]
            if delta % self.spacing == 0:
                strength, lut = self.layers[delta // self.spacing - 1]
                route.append((j, H if self.stabilize else None, strength, lut))
        if not route:
            return scene
        result = scene.copy()
        for j, matrix, amount, lut in reversed(route):
            _echo(result, self.remember(j), matrix, amount, lut)
        # Restore *all* foreground pixels once, including the tracked edge.
        # Repeated ghosts cannot leak through the present-day subject.
        cv2.copyTo(scene, subject, result)
        return result


def preview(job, i, settings):
    """Return a BGR frame. An optional edge limit applies only after compositing."""
    scene = _Timeline(job, settings).compose(int(i))
    limit = int(settings.get("edge", 0))
    if 0 < limit < max(scene.shape[:2]):
        ratio = limit / max(scene.shape[:2])
        size = tuple(max(1, round(x * ratio)) for x in scene.shape[:2][::-1])
        return cv2.resize(scene, size, interpolation=cv2.INTER_AREA)
    return scene


def _encode_args(timeline, path, audio):
    w, h = timeline.w, timeline.h
    scale = min(1.0, 1920 / max(w, h), 1080 / min(w, h))
    width, height = [max(2, round(x * scale / 2) * 2) for x in (w, h)]
    duration = f"{timeline.n/timeline.fps:.9f}"
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-n",
        "-f",
        "rawvideo",
        "-pixel_format",
        "bgr24",
        "-video_size",
        f"{w}x{h}",
        "-framerate",
        str(timeline.fps),
        "-i",
        "pipe:0",
    ]
    source = timeline.job / "source.mov"
    if audio and source.is_file():
        args.extend(
            [
                "-ss",
                str(float(timeline.clip.get("start", 0))),
                "-t",
                duration,
                "-i",
                str(source),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0?",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
            ]
        )
    else:
        args.extend(["-map", "0:v:0", "-an"])
    return [
        *args,
        "-map_metadata",
        "-1",
        "-map_chapters",
        "-1",
        "-vf",
        f"scale={width}:{height}:flags=lanczos:out_color_matrix=bt709:out_range=tv,setsar=1,format=yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "16",
        "-threads",
        "4",
        "-t",
        duration,
        "-movflags",
        "+faststart",
        str(path),
    ]


def export(job, settings, report):
    """Stream frames to FFmpeg. Replace the local MP4 only after validation."""
    timeline = _Timeline(job, settings)
    result = timeline.job / "Trails.mp4"
    report("Compositing trails", 0.0)
    with TemporaryDirectory(dir=timeline.job) as folder:
        target = Path(folder) / "movie.mp4"
        args = _encode_args(timeline, target, bool(int(settings.get("audio", 1))))
        with (Path(folder) / "encode.log").open("w+b") as log:
            process = subprocess.Popen(args, stdin=subprocess.PIPE, stderr=log)
            try:
                for i in range(timeline.n):
                    if i % 30 == 0:
                        ensure_room(timeline.job)
                    process.stdin.write(memoryview(timeline.compose(i, True)).cast("B"))
                    if i % 4 == 0:
                        report(
                            f"Compositing frame {i+1} of {timeline.n}",
                            0.975 * (i + 1) / timeline.n,
                        )
                process.stdin.close()
                if process.wait() != 0:
                    raise BrokenPipeError()
            except BrokenPipeError as exc:
                process.wait()
                log.seek(0)
                raise RuntimeError(
                    "Video encoding failed. "
                    + log.read().decode(errors="replace")[-450:]
                ) from exc
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()
                if not process.stdin.closed:
                    process.stdin.close()
        report("Verifying movie", 0.99)
        raw = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=nb_frames,codec_name",
                "-of",
                "json",
                str(target),
            ]
        )
        streams = json.loads(raw)["streams"]
        if (
            not streams
            or streams[0]["codec_name"] != "h264"
            or int(streams[0]["nb_frames"]) != timeline.n
        ):
            raise RuntimeError("The encoded frame count does not match the clip.")
        target.replace(result)
    report("Movie ready", 1.0)
    return result
