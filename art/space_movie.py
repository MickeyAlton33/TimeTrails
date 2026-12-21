"""Render the studio's WebGL view, one requested output frame at a time."""

from pathlib import Path
import json
import subprocess
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from . import composite as c
from .resources import ROOT


class Frames:
    def __init__(self, movie, process):
        self.job, self.clip = movie.job, movie.clip
        self.w, self.h, self.n, self.fps = movie.w, movie.h, movie.n, movie.fps
        self.process = process

    def compose(self, i, save_current=False):
        pipe = self.process.stdout
        size = int.from_bytes(pipe.read(4), "little")
        if not (0 < size <= 32 * 1024**2):
            raise RuntimeError("Could not render the 3D view. Check Chrome and WebGL.")
        jpg = pipe.read(size)
        frame = (
            cv2.imdecode(np.frombuffer(jpg, np.uint8), 1) if len(jpg) == size else None
        )
        if frame is None or frame.shape[:2] != (self.h, self.w):
            raise RuntimeError(f"Incomplete 3D frame {i+1}.")
        return frame


def render(port, spec, movie, audio, report):
    with TemporaryDirectory(dir=movie.job) as stage:
        task = Path(stage) / "spec.json"
        task.write_text(json.dumps(spec))
        with (Path(stage) / "stage.log").open("w+b") as log:
            process = subprocess.Popen(
                ["node", ROOT / "art/space_movie.mjs", str(port), task],
                stdout=subprocess.PIPE,
                stderr=log,
                cwd=ROOT,
            )
            try:
                result = c.encode(
                    Frames(movie, process), {"audio": int(bool(audio))}, report
                )
                if process.wait(timeout=25) != 0:
                    raise RuntimeError("Could not finish 3D video.")
                return result
            except RuntimeError:
                log.seek(0)
                print(log.read().decode(errors="replace")[-900:], flush=True)
                raise
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
