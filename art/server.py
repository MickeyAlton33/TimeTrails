"""Loopback-only gallery. Never serve a directory or a source recording."""

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from .resources import ROOT, HOME

ART = ROOT / "art"
THREE = ROOT / "node_modules/three"
PIECES = {"trails": "Time Trails", "flight": "After the Turn"}


def bindings():
    files = {}
    for role in ("sequence", "portrait", "crossing"):
        folder = HOME / role
        if folder.is_symlink():
            continue
        meta = folder / "sequence.json"
        if not meta.exists() or meta.is_symlink():
            continue
        prefix = "/private/" if role == "sequence" else "/private/" + role + "/"
        count = int(json.loads(meta.read_text())["count"])
        if not 4 <= count <= 180:
            raise ValueError("Invalid sequence length.")
        files[prefix + "sequence.json"] = meta
        files.update(
            {
                prefix + f"frame-{i}.webp": folder / f"frame-{i}.webp"
                for i in range(count)
            }
        )
    return files


def server(port=0):
    files = {
        f"/{n}": ART / n
        for n in ["index.html", "stage.css", "stage.js", "trails.js", "flight.js"]
    }
    files["/"] = ART / "index.html"
    files.update(
        {
            "/three.js": THREE / "build/three.module.js",
            "/three.core.js": THREE / "build/three.core.js",
        }
    )
    for piece in PIECES:
        files[f"/music/{piece}.m4a"] = HOME / "scores" / (piece + ".m4a")
    files.update(bindings())
    if "/private/sequence.json" not in files:
        raise ValueError("Prepare a video before starting the player.")
    config = {
        role: "/private/" + role + "/sequence.json" in files
        for role in ("portrait", "crossing")
    }

    class Gallery(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                return self.send_error(403)
            route = urlsplit(self.path).path
            path = files.get(route)
            data = None
            if route == "/settings.json":
                data = json.dumps(config).encode()
            elif not path or not path.is_file() or path.is_symlink():
                return self.send_error(404)
            self.send_response(200)
            mimetype = mimetypes.guess_type(route)[0] if route != "/" else "text/html"
            self.send_header("Content-Type", mimetype or "application/octet-stream")
            self.send_header(
                "Content-Length",
                str(len(data) if data is not None else path.stat().st_size),
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline' blob:; connect-src 'self' blob: data:; img-src 'self' blob: data:; worker-src 'self' blob:; media-src 'self' blob:; object-src 'none'; base-uri 'none'",
            )
            self.end_headers()
            try:
                if data is not None:
                    self.wfile.write(data)
                else:
                    with path.open("rb") as f:
                        shutil.copyfileobj(f, self.wfile, 524288)
            except (BrokenPipeError, ConnectionResetError):
                pass

    return ThreadingHTTPServer(("127.0.0.1", port), Gallery)
