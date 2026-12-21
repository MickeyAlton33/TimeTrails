"""Export one film at a time with an optional original soundtrack."""

import json
import shutil
import subprocess
import threading
from pathlib import Path
from tempfile import TemporaryDirectory

from .resources import ROOT, HOME, exclusive, ensure_room
from .server import PIECES, server
from .score import score, LENGTHS


def mix(silent, music, out, seconds):
    out.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        target = Path(tmp) / "export.mp4"
        tracks = ["-i", music, "-map", "0:v", "-map", "1:a"] if music else ["-an"]
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-i",
                silent,
                *tracks,
                "-c",
                "copy",
                "-bsf:v",
                "h264_metadata=video_full_range_flag=0:colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-movflags",
                "+faststart",
                target,
            ],
            check=True,
        )
        streams = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", target]
            )
        )["streams"]
        assert (
            len(streams) == 1 + int(bool(music)) and streams[0]["codec_name"] == "h264"
        )
        assert int(streams[0]["nb_frames"]) == round(seconds * 24)
        assert all(abs(float(s["duration"]) - seconds) < 0.08 for s in streams)
        target.replace(out)
    print("Saved", out, flush=True)


def export(name, out, width, quiet=False, stills=None, poster=False):
    length = LENGTHS[name]
    out = out.expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    title = PIECES[name]
    dest = out / (title + ".mp4")
    stills = stills or {"trails": [12.0], "flight": [39.0]}[name]
    if any(t < 0 or t >= length for t in stills):
        raise ValueError("Time lies outside the film.")
    if (dest.exists() and not poster) or any(
        (out / f"{title} {t:g}s.png").exists() for t in stills
    ):
        raise FileExistsError("Choose a fresh destination for this export.")
    with exclusive(), server() as web:
        soundtrack = None if quiet or poster else score(name)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        try:
            for edge in dict.fromkeys([width, min(width, 1280)]):
                with TemporaryDirectory(dir=out) as tmp:
                    job = Path(tmp)
                    ensure_room(out)
                    settings = dict(
                        name=name,
                        width=edge,
                        height=edge * 9 // 16,
                        seconds=length,
                        fps=24,
                        stills=stills,
                        video=not poster,
                    )
                    task = job / "task.json"
                    task.write_text(json.dumps(settings))
                    r = subprocess.run(
                        [
                            "node",
                            ROOT / "art/render.mjs",
                            str(web.server_port),
                            job,
                            task,
                        ],
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    if r.returncode != 0:
                        if "MEMORY_PRESSURE" in r.stderr and edge > 1280:
                            print(
                                "Memory pressure rose. Retrying at 1280 after recovery.",
                                flush=True,
                            )
                            continue
                        raise RuntimeError(r.stderr[-1600:] or "Renderer stopped.")
                    if not poster:
                        mix(job / "silent.mp4", soundtrack, dest, length)
                    for t in stills:
                        (job / f"still-{float(t) if t%1 else int(t)}.png").replace(
                            out / f"{title} {t:g}s.png"
                        )
                    return
        finally:
            web.shutdown()
