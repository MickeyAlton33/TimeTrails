"""Fetch the official tiny SAM 2.1 video checkpoint at a fixed revision."""

import hashlib
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from .resources import ROOT

MODEL = ROOT / "runs" / "models" / "sam2.1-hiera-tiny"
REV = "de431c4043854a71d8101e17995dfe596bf101a5"
DIGEST = "48c14467e5cf9e51870511feb72c89688e82dd74523142c0538b663e193ac2a7"
FILES = (
    "config.json",
    "preprocessor_config.json",
    "processor_config.json",
    "video_preprocessor_config.json",
    "model.safetensors",
)


def valid(path):
    if path.suffix == ".json":
        import json

        return isinstance(json.loads(path.read_text()), dict)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == DIGEST


def install():
    MODEL.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=MODEL) as staging:
        for name in FILES:
            dst = MODEL / name
            if dst.is_file() and valid(dst):
                continue
            print("Downloading SAM 2.1", name, flush=True)
            tmp = Path(staging) / name
            url = f"https://huggingface.co/facebook/sam2.1-hiera-tiny/resolve/{REV}/{name}"
            subprocess.run(
                [
                    "curl",
                    "--proto",
                    "=https",
                    "-fsSL",
                    "--retry",
                    "2",
                    "--max-time",
                    "180",
                    "-o",
                    tmp,
                    url,
                ],
                check=True,
            )
            if not valid(tmp):
                raise RuntimeError("Model file validation failed.")
            tmp.replace(dst)


if __name__ == "__main__":
    install()
