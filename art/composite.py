"""Overlay tracked subject echoes on each original frame, with optional camera registration."""

from collections import OrderedDict
import colorsys
import json
import math
import re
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


def _palette(mode, u, near="#ff963e", far="#42bcff"):
    """Make a shadow-to-highlight curve for this age in the trail."""
    if mode == "natural":
        return None
    v = np.linspace(0.0, 1.0, 256)[:, None]
    if mode == "mono":
        return np.repeat(np.arange(256, dtype=np.uint8)[:, None, None], 3, axis=2)
    if mode == "warm":
        tint = np.array([1.0, 0.64 - 0.4 * u, 0.21 - 0.15 * u])
    elif mode == "cool":
        tint = np.array([0.12 + 0.22 * u, 0.97 - 0.66 * u, 1.0])
    elif mode == "gradient":

        def rgb(s):
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", s):
                raise ValueError("Use six-digit hex colors.")
            return np.array(list(bytes.fromhex(s[1:]))) / 255

        # Interpolate the short hue arc so complementary endpoints do not turn gray.
        a, b = [colorsys.rgb_to_hsv(*rgb(c)) for c in (near, far)]
        start = a[0] if a[1] else b[0]
        end = b[0] if b[1] else start
        hue = start + u * ((end - start + 0.5) % 1 - 0.5)
        tint = np.array(
            colorsys.hsv_to_rgb(
                hue % 1, (1 - u) * a[1] + u * b[1], (1 - u) * a[2] + u * b[2]
            )
        )
    else:
        tint = np.array(colorsys.hsv_to_rgb((0.495 + 0.59 * u) % 1, 0.91, 1.0))
    color = tint * (0.22 + 0.78 * np.minimum(v / 0.62, 1))
    color += (1.0 - tint) * np.maximum(0.0, v - 0.62) * 1.62
    return np.uint8(np.round(np.clip(color[:, None, ::-1], 0, 1) * 255))


def _soften(image, alpha, sigma):
    """Blur the premultiplied patch so camera pixels cannot bleed into the trail."""
    if sigma < 0.25:
        return image, alpha
    packed = cv2.merge(
        [
            cv2.multiply(image, cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR), scale=1 / 255),
            alpha,
        ]
    )
    # Three equal box filters are a fast approximation at wider radii.
    if sigma >= 2:
        r = round(sigma - 0.45)
        for _ in range(3):
            packed = cv2.blur(
                packed, (2 * r + 1, 2 * r + 1), borderType=cv2.BORDER_CONSTANT
            )
    else:
        packed = cv2.GaussianBlur(packed, (0, 0), sigma, borderType=cv2.BORDER_CONSTANT)
    opacity = packed[:, :, 3].copy()
    value = cv2.divide(
        packed[:, :, :3], cv2.cvtColor(opacity, cv2.COLOR_GRAY2BGR), scale=255
    )
    return value, opacity


def _finish_patch(image, mask, shape, blur, scale):
    if shape == "outline":
        width = max(1, round(3 * scale))
        inside = cv2.erode(
            mask,
            cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (width * 2 + 1, width * 2 + 1)
            ),
            borderType=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        mask = cv2.subtract(mask, inside)
        image = cv2.convertScaleAbs(image, alpha=0.65, beta=95)
    if shape == "glow":
        diffuse, spread = _soften(image, mask, max(1.0, scale * 10))
        # Retain detail at the center and emit a wider, translucent fringe.
        halo = cv2.subtract(spread, mask)
        affected = halo > 1
        image[affected] = cv2.convertScaleAbs(diffuse, alpha=1.16, beta=62)[affected]
        mask = cv2.addWeighted(mask, 1.0, halo, 1.28, 0)
    return _soften(image, mask, blur * scale)


def _blend(region, image, alpha, opacity, mode, premultiplied=False):
    if mode == "normal" and not premultiplied:
        weight = alpha.astype(np.float32) * (opacity / 255.0)
        region[:] = cv2.blendLinear(region, image, 1.0 - weight, weight)
        return
    mask = cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR)
    premul = image if premultiplied else cv2.multiply(image, mask, scale=1 / 255)
    if mode == "add":
        region[:] = cv2.addWeighted(region, 1.0, premul, opacity, 0.0)
    elif mode == "screen":
        lift = cv2.multiply(cv2.bitwise_not(region), premul, scale=1 / 255)
        region[:] = cv2.addWeighted(region, 1.0, lift, opacity, 0.0)
    elif mode == "lighten":
        lift = cv2.subtract(premul, cv2.multiply(region, mask, scale=1 / 255))
        region[:] = cv2.addWeighted(region, 1.0, lift, opacity, 0.0)
    else:
        inverse = 1.0 - mask.astype("f") * (opacity / 255.0)
        residual = cv2.multiply(region, inverse, dtype=cv2.CV_32F)
        region[:] = cv2.addWeighted(residual, 1.0, premul, opacity, 0, dtype=cv2.CV_8U)


def _cover(matte, alpha, strength):
    # Alpha union for an isolated transparent pass.
    contribution = cv2.multiply(cv2.bitwise_not(matte), alpha, scale=strength / 255.0)
    cv2.add(matte, contribution, dst=matte)


def _echo(dst, patch, matrix, opacity, lut, blend="normal", mix=0.75, coverage=None):
    """Source-over a single old cutout, transforming only its bounded rectangle."""
    if patch is None:
        return
    x, y, image, alpha = patch
    h, w = alpha.shape
    if lut is not None:
        dye = cv2.applyColorMap(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), lut)
        image = cv2.addWeighted(image, 1 - mix, dye, mix, 0)
    if matrix is None or np.max(np.abs(matrix - _ID)) < 1.0e-7:
        region = dst[y : y + h, x : x + w]
        if coverage is not None:
            _cover(coverage[y : y + h, x : x + w], alpha, opacity)
        _blend(region, image, alpha, opacity, blend)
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
    if coverage is not None:
        _cover(coverage[top:bottom, left:right], data[:, :, 3], opacity)
    _blend(region, data[:, :, :3], data[:, :, 3], opacity, blend, True)


class _Timeline:
    def __init__(self, job, settings):
        self.job = Path(job)
        self.clip, self.w, self.h, self.n, self.fps = _metadata(self.job)
        self.count = int(settings.get("count", 7))
        self.spacing = int(settings.get("spacing", 3))
        self.opacity = float(settings.get("opacity", 0.6))
        mode = settings.get("color", "natural")
        if not 0 <= self.count <= 48 or not 1 <= self.spacing <= 48:
            raise ValueError("Trail count must be 0–48 and spacing must be 1–48.")
        if not 0.05 <= self.opacity <= 1 or mode not in (
            "natural",
            "warm",
            "spectrum",
            "cool",
            "mono",
            "gradient",
        ):
            raise ValueError("Choose a valid opacity and trail color.")
        motion = _camera(self.job, (self.w, self.h, self.n))
        self.stabilize = bool(int(settings.get("stabilize", 0)))
        if motion is None and self.stabilize:
            raise ValueError("Measure the camera path before stabilizing.")
        self.steps, self.cuts = motion if motion else (None, np.zeros(self.n, bool))
        self.shape = settings.get("shape", "solid")
        self.mix = float(settings.get("mix", 0.75))
        self.blur = float(settings.get("blur", 0))
        self.scale = max(self.w, self.h) / 1920
        self.blend = settings.get("blend", "normal")
        fade = float(settings.get("fade", 0.8))
        near = settings.get("nearColor", "#ff963e")
        far = settings.get("farColor", "#42bcff")
        if not 0 <= self.blur <= 12 or not 0 <= fade <= 3 or not 0 <= self.mix <= 1:
            raise ValueError("Check the blur, fade and color mix.")
        if self.shape not in ("solid", "glow", "outline") or self.blend not in (
            "normal",
            "screen",
            "add",
            "lighten",
        ):
            raise ValueError("Unknown effect.")
        self.layers = []
        for k in range(self.count):
            amount = self.opacity * (1.0 - k / self.count) ** fade
            self.layers.append(
                (amount, _palette(mode, k / max(1, self.count - 1), near, far))
            )
        self.cache = OrderedDict()
        self.bytes = 0
        self.cache_limit = 160 * 1024**2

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
            pad = math.ceil(
                (self.blur * 3 + (32 if self.shape == "glow" else 0)) * self.scale
            )
            right, bottom = min(self.w, x + w + pad), min(self.h, y + h + pad)
            x, y = max(0, x - pad), max(0, y - pad)
            w, h = right - x, bottom - y
            crop = np.s_[y:bottom, x:right]
            patch = (
                x,
                y,
                *_finish_patch(
                    image[crop].copy(),
                    mask[crop].copy(),
                    self.shape,
                    self.blur,
                    self.scale,
                ),
            )
            size = 4 * w * h
        self.cache[i] = (patch, size)
        self.bytes += size
        while (
            self.bytes > self.cache_limit
            or len(self.cache) > self.count * self.spacing + 1
        ):
            _, (_, removed) = self.cache.popitem(last=False)
            self.bytes -= removed
        return patch

    def echoes(self, i):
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
        return route

    def compose(self, i, save_current=False):
        if not 0 <= i < self.n:
            raise ValueError("Choose a frame within the clip.")
        scene = self.read(i, True)
        if self.count == 0 or (i < self.spacing and not save_current):
            return scene
        subject = self.read(i, False)
        if save_current:
            self.remember(i, scene, subject)
        route = self.echoes(i)
        if not route:
            return scene
        result = scene.copy()
        for j, matrix, amount, lut in reversed(route):
            _echo(result, self.remember(j), matrix, amount, lut, self.blend, self.mix)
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
    if audio and source.is_file() and not timeline.clip.get("image"):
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
    return encode(_Timeline(job, settings), settings, report)


def encode(timeline, settings, report):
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
