"""Bake a portable 3D motion study with an exact reference sequence."""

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
from . import space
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
    """Bake each unique source frame once. Blender shares it across the delay lines."""
    raw = params["layers"]
    mix = Mix(store, raw, style)
    spec, _ = space.prepare(store, params, style)
    spec["reference"] = "media/reference/000001.png"
    (root / "media").mkdir(parents=True, exist_ok=True)
    spec["audio"] = _sound(mix, root) if params.get("audio", 1) else None
    spec["background"] = "media/stage/000001.jpg"
    reference = root / "media/reference"
    stage = root / "media/stage"
    reference.mkdir(parents=True)
    stage.mkdir(parents=True)
    for i in range(mix.n):
        if i % 8 == 0:
            ensure_room(root)
        report(f"Reference frame {i+1} of {mix.n}", 0.02 + 0.48 * i / mix.n)
        number = f"{i+1:06d}"
        _png(reference / (number + ".png"), mix.compose(i, True))
        dst = stage / (number + ".jpg")
        if spec["clean"]:
            dst.write_bytes(space.backdrop(mix.job, i, True))
        else:
            dst.hardlink_to(mix.job / "frames" / f"{i}.jpg")
    # Deduplicate repeated takes. Geometry lives in the blend after assembly.
    used = {}
    for track in spec["tracks"]:
        slots = used.setdefault(track["id"], set())
        slots.update(f[0] for e in track["exposures"] for f in e["frames"] if f)
    total = sum(map(len, used.values()))
    resolution = max(60, min(168, int(2300 / max(1, total) ** 0.5)))
    done, library = 0, {}
    for num, (key, indices) in enumerate(used.items(), 1):
        prefix = f"media/take-{num:02d}"
        folder = root / prefix
        folder.mkdir()
        origins = {}
        for i in sorted(indices):
            if done % 12 == 0:
                ensure_room(root)
            report(
                f"Sculpting pose {done+1} of {total}", 0.5 + 0.32 * done / max(1, total)
            )
            done += 1
            asset = space.pose(store.root / key, i, resolution, 1920)
            if asset is None:
                continue
            vertices, triangles, origin, jpg = asset
            path = folder / f"{i+1:06d}.jpg"
            path.write_bytes(jpg)
            np.savez(path.with_suffix(".npz"), vertices=vertices, triangles=triangles)
            origins[str(i)] = origin
        library[key] = (prefix, origins)
    for track in spec["tracks"]:
        track["folder"], track["origins"] = library[track.pop("id")]
    (root / "scene.json").write_text(json.dumps(spec, indent=1))
    (root / "README.txt").write_text(
        "Open Time Trails.blend after extracting the entire ZIP. Keep media beside it.\n"
        "01 · Motion in time opens on an angled view. Press Space to play. Orbit with the middle mouse button.\n"
        "Select a Now or Echo mesh in the Outliner. Each has editable XYZ keys, opacity and a Geometry Nodes frame selector.\n"
        "Use the view layer menu to isolate one exposure. Scale a subject control on Z to stretch its history.\n"
        "02 · Exact composite plays the original flat edit with its effects. 03 · Pose library contains the individual meshes.\n"
        "X/Y come from the recording. Z encodes playback time. Shell thickness and hidden surfaces are approximations.\n"
        "Original colors and optional audio are included. See the Start here text in Blender for details.\n"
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
        timeout=600,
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
            if f.is_file() and f.suffix not in (".npz", ".blend1")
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
