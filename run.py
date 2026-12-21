#!/usr/bin/env python3
"""Turn a local video into a 3D movement study and a one-minute film."""

import argparse
from datetime import datetime
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import webbrowser


def play(args):
    from art.resources import exclusive
    from art.server import server
    from art.score import score

    with server(args.port) as app:
        with exclusive():
            for piece in ("trails", "flight"):
                score(piece)
        url = f"http://127.0.0.1:{app.server_port}/" + (
            "?piece=flight" if args.film else ""
        )
        print(url, " Press Control+C to stop.", flush=True)
        if args.open:
            if (
                sys.platform == "darwin"
                and Path("/Applications/Google Chrome.app").is_dir()
            ):
                subprocess.Popen(["open", "-a", "Google Chrome", url])
            else:
                webbrowser.open(url)
        app.serve_forever()


def main():
    os.umask(0o077)
    for key in ["OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"]:
        os.environ.setdefault(key, "2")
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument(
        "--project",
        default="default",
        help="Keep different sets of clips in separate project folders",
    )
    sub = arg.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="sample a movie and cut out its foreground")
    prep.add_argument("video", type=Path)
    prep.add_argument("--start", type=float, default=0)
    prep.add_argument("--seconds", type=float)
    prep.add_argument("--count", type=int, default=96)
    prep.add_argument("--size", type=int, default=960)
    prep.add_argument(
        "--mode",
        choices=("auto", "person", "subject", "motion", "light", "dark"),
        default="auto",
    )
    prep.add_argument("--threshold", type=int, default=26)
    prep.add_argument(
        "--role", choices=("sequence", "portrait", "crossing"), default="sequence"
    )
    studio = sub.add_parser("studio", help="open the local video object editor")
    studio.add_argument("--open", action="store_true")
    studio.add_argument("--port", type=int, default=0)
    view = sub.add_parser("serve", help="start the local player")
    view.add_argument("--open", action="store_true")
    view.add_argument("--film", action="store_true")
    view.add_argument("--port", type=int, default=0)
    render = sub.add_parser("render", help="export to a movie or a set of stills")
    render.add_argument("--film", action="store_true")
    render.add_argument("--poster", action="store_true")
    render.add_argument("--silent", action="store_true")
    render.add_argument("--width", type=int, default=1920)
    render.add_argument("--out", type=Path)
    render.add_argument("--stills", type=float, nargs="+")
    args = arg.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.project):
        arg.error("Use letters, numbers, dashes and underscores for the project.")
    os.environ["TIME_TRAILS_PROJECT"] = args.project
    from art.resources import ROOT, HOME

    if args.command == "studio":
        if not 0 <= args.port <= 65535:
            arg.error("Use a valid port.")
        from tempfile import TemporaryDirectory
        from art.studio import server
        import signal

        signal.signal(signal.SIGTERM, lambda *args: sys.exit(0))
        sessions = ROOT / "runs" / "editor"
        sessions.mkdir(parents=True, exist_ok=True)

        def bind(folder):
            # Keep a stable browser origin for the last-used style in the Mac app.
            if os.environ.get("TIME_TRAILS_APP") == "1" and args.port == 0:
                try:
                    return server(folder, 8771)
                except OSError:
                    pass
            return server(folder, args.port)

        with TemporaryDirectory(dir=sessions) as scratch, bind(Path(scratch)) as app:
            url = f"http://127.0.0.1:{app.server_port}/"
            print(url, " Press Control+C to close your editing session.", flush=True)
            if args.open:
                if (
                    sys.platform == "darwin"
                    and Path("/Applications/Google Chrome.app").is_dir()
                ):
                    subprocess.Popen(["open", "-a", "Google Chrome", url])
                else:
                    webbrowser.open(url)
            app.serve_forever()
        return
    if args.command == "prepare":
        from art.extract import prepare

        prepare(
            args.video,
            args.start,
            args.seconds,
            args.count,
            args.size,
            args.mode,
            args.threshold,
            args.role,
        )
        return
    if not (ROOT / "node_modules/three/build/three.module.js").is_file():
        arg.error("Run ./setup.command first.")
    if args.command == "serve":
        if not 0 <= args.port <= 65535:
            arg.error("Use a valid port.")
        play(args)
    else:
        from art.movie import export

        dest = args.out or HOME / datetime.now().strftime("export-%Y%m%d-%H%M%S")
        if not 320 <= args.width <= 3840 or args.width % 32:
            arg.error("Use a width from 320 through 3840 divisible by 32.")
        if args.stills and not all(math.isfinite(t) for t in args.stills):
            arg.error("Check still times.")
        stills = list(dict.fromkeys(args.stills)) if args.stills else None
        export(
            "flight" if args.film else "trails",
            dest,
            args.width,
            args.silent,
            stills,
            args.poster,
        )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit(130)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(str(exc))
