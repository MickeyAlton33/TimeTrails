"""Bake a portable, editable 2.5D Blender project with an exact reference sequence."""

from datetime import datetime
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import zipfile
import cv2
import numpy as np

from .resources import ROOT, ensure_room
from . import composite as c
from .layers import Mix, Store


def _binary():
    binary = (
        shutil.which("blender") or "/Applications/Blender.app/Contents/MacOS/Blender"
    )
    if not Path(binary).is_file():
        raise RuntimeError(
            "Install Blender in Applications to export a Blender project."
        )
    return binary


def _png(path, pixels):
    if not cv2.imwrite(str(path), pixels, [cv2.IMWRITE_PNG_COMPRESSION, 2]):
        raise OSError("Writing the image sequence failed.")


def _save_pass(path, image, mask, center=False):
    """Convert from premultiplied to straight alpha. Recenter live planes losslessly."""
    x, y, w, h = cv2.boundingRect(mask)
    W, H = image.shape[1], image.shape[0]
    canvas = np.zeros((H, W, 4), np.uint8)
    dx, dy = 0, 0
    if w * h:
        piece = image[y : y + h, x : x + w]
        alpha = mask[y : y + h, x : x + w]
        rgb = cv2.divide(piece, cv2.cvtColor(alpha, cv2.COLOR_GRAY2BGR), scale=255)
        left, top = ((W - w) // 2, (H - h) // 2) if center else (x, y)
        canvas[top : top + h, left : left + w] = cv2.merge([rgb, alpha])
        dx, dy = x - left, y - top
    _png(path, canvas)
    return [dx, dy]


def _sound(movie, root):
    src = movie.job / "source.mov"
    if not src.is_file() or movie.clip.get("image"):
        return None
    has = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            src,
        ]
    )
    if not has.strip():
        return None
    out = "media/audio.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-ss",
            str(movie.clip["start"]),
            "-i",
            src,
            "-t",
            str(movie.n / movie.fps),
            "-map",
            "0:a:0",
            "-vn",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            root / out,
        ],
        check=True,
    )
    return out


def bake(root, store, params, style, report):
    raw = params["layers"]
    mix = Mix(store, raw, style)
    w, h, n = mix.w, mix.h, mix.n

    def path(name):
        f = root / name
        f.mkdir(exist_ok=True, parents=True)
        return f

    reference = path("media/reference")
    spec = dict(
        width=w,
        height=h,
        fps=mix.fps,
        count=n,
        reference="media/reference/000001.png",
        tracks=[],
        audio=None,
    )
    if params.get("audio", 1):
        spec["audio"] = _sound(mix, root)
    # Export hidden object tracks too. Visibility is retained on their Blender collections.
    all_live = (
        mix
        if all(p.get("visible", True) for p in raw)
        else Mix(store, [dict(p, visible=True) for p in raw], style)
    )
    jobs = []

    def add(name, role, live, trails, entry, settings):
        prefix = f"media/track-{len(jobs)+1:02d}"
        path(prefix + "/live")
        if trails:
            path(prefix + "/trails")
        info = dict(
            name=name,
            role=role,
            x=entry.get("x", 0.5),
            y=entry.get("y", 0.5),
            visible=bool(entry.get("visible", True)),
            live=prefix + "/live/000001." + ("jpg" if role == "base" else "png"),
            trails=(prefix + "/trails/000001.png") if trails else None,
            settings=settings,
        )
        if role != "base":
            info["motion"] = []
        spec["tracks"].append(info)
        jobs.append((info, live))

    add(
        "Background",
        "base",
        None,
        mix.trails,
        raw[0],
        style(raw[0].get("settings", {})),
    )
    for index, obj in enumerate(all_live.objects, 1):
        entry = raw[index]
        add(
            f"Object {index:02d}",
            "object",
            obj,
            obj.trails and obj.track.count > 0,
            entry,
            style(entry.get("settings", {})),
        )
    if params.get("solo") and store.takes[raw[0]["id"]]["tracked"]:
        add("Isolated subject", "object", None, False, dict(visible=False), {})
    for i in range(n):
        if i % 6 == 0:
            ensure_room(root)
        report(f"Baking frame {i+1} of {n}", 0.02 + 0.81 * (i / n))
        number = f"{i+1:06d}"
        _png(reference / (number + ".png"), mix.compose(i, True))
        for info, obj in jobs:

            def blank():
                return np.zeros((h, w, 3), np.uint8), np.zeros((h, w), np.uint8)

            if info["role"] == "base":
                dst = (root / info["live"]).with_name(number + ".jpg")
                dst.hardlink_to(mix.job / "frames" / f"{i}.jpg")
            else:
                img, mask = blank()
                if obj:
                    obj.draw(img, i / mix.fps, False, part="live", coverage=mask)
                else:
                    matte = mix.base.read(i, False)
                    c._echo(
                        img,
                        (0, 0, mix.base.read(i, True), matte),
                        None,
                        1,
                        None,
                        coverage=mask,
                    )
                shift = _save_pass(
                    (root / info["live"]).with_name(number + ".png"), img, mask, True
                )
                if not np.any(mask) and info["motion"]:
                    shift = info["motion"][-1]
                info["motion"].append(shift)
            if info["trails"]:
                img, mask = blank()
                if obj:
                    obj.draw(img, i / mix.fps, False, part="trails", coverage=mask)
                else:
                    for j, matrix, opacity, lut in reversed(mix.base.echoes(i)):
                        c._echo(
                            img,
                            mix.base.remember(j),
                            matrix,
                            opacity,
                            lut,
                            mix.base.blend,
                            mix.base.mix,
                            mask,
                        )
                    mask[mix.base.read(i, False) > 0] = 0
                _save_pass(
                    (root / info["trails"]).with_name(number + ".png"), img, mask
                )
    (root / "scene.json").write_text(json.dumps(spec, indent=2))
    (root / "README.txt").write_text(
        "Open Time Trails.blend after extracting the whole ZIP. Keep media beside it.\\n"
        "Scene 01 contains the cutouts, their position curves and trail plates. Move the parents to reposition each pair.\\n"
        "Trails and camera registration are baked. Editing a motion key does not re-simulate the trail.\\n"
        "Scene 02 contains the exact reference pixels from Time Trails for matching special blend modes.\\n"
        "Cutouts are flat and contain only detail visible in the original shots. The project contains images from your clips.\\n".replace(
            "\\n", "\n"
        )
    )
    return spec


def assemble(folder, report):
    report("Building the Blender scenes", 0.86)
    ensure_room(folder)
    r = subprocess.run(
        [
            _binary(),
            "--background",
            "--factory-startup",
            "--threads",
            "2",
            "--python-exit-code",
            "1",
            "--python",
            ROOT / "art/blender_scene.py",
            "--",
            folder,
        ],
        capture_output=True,
        text=True,
        timeout=210,
    )
    if r.returncode or not (folder / "Time Trails.blend").is_file():
        print((r.stdout + r.stderr)[-1100:], flush=True)
        raise RuntimeError(
            "Blender could not build the project. Check the installed Blender version."
        )


def package(store, params, style, report, active=None):
    _binary()
    exports = ROOT / "runs" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=exports) as tmp:
        folder = Path(tmp) / "Time Trails"
        folder.mkdir()
        if "layers" not in params:
            if not active:
                raise ValueError("Prepare a clip before exporting.")
            store = Store(Path(tmp))
            base = store.add(active, "base")
            params = dict(
                params,
                solo=True,
                layers=[
                    dict(
                        id=base["id"],
                        trails=base["tracked"],
                        settings=params["settings"],
                    )
                ],
            )
        with store.lock:
            store.cached = None
            report("Preparing the image sequences", 0.01)
            bake(folder, store, params, style, report)
        assemble(folder, report)
        files = [
            f
            for f in folder.rglob("*")
            if f.is_file() and not f.name.endswith(".blend1")
        ]
        size = sum(f.stat().st_size for f in files)
        if shutil.disk_usage(exports).free < size + 2 * 1024**3:
            raise RuntimeError(
                "Not enough room for the Blender archive. Choose a shorter sequence."
            )
        target = Path(tmp) / "packed.zip"
        with zipfile.ZipFile(target, "w", allowZip64=True) as archive:
            for i, f in enumerate(files):
                if i % 16 == 0:
                    report("Packing sequences", 0.90 + 0.099 * i / len(files))
                archive.write(f, f.relative_to(tmp))
        out = exports / datetime.now().strftime("Time-Trails-%Y%m%d-%H%M%S-%f.zip")
        target.rename(out)
        return out
