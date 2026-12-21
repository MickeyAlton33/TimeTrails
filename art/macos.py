"""Build a local launcher next to the installed project. No binaries go into Git."""

from pathlib import Path
import plistlib
from tempfile import TemporaryDirectory
import subprocess
import os
from .resources import ROOT


def build():
    ident = "local.timetrails.editor"
    target = ROOT / "Time Trails.app"
    if target.exists():
        plist = target / "Contents/Info.plist"
        if (
            target.is_symlink()
            or not plist.is_file()
            or plistlib.loads(plist.read_bytes()).get("CFBundleIdentifier") != ident
        ):
            raise FileExistsError(
                "There is already another app here. Keep using Launch.command."
            )
    with TemporaryDirectory(dir=ROOT) as tmp:
        folder = Path(tmp)
        app = folder / target.name
        contents = app / "Contents"
        binary = contents / "MacOS" / "TimeTrails"
        icon = contents / "Resources" / "Trails.icns"
        binary.parent.mkdir(parents=True)
        icon.parent.mkdir()
        icons = folder / "Trails.iconset"
        icons.mkdir()
        info = dict(
            CFBundleExecutable=binary.name,
            CFBundleIconFile=icon.name,
            CFBundleIdentifier=ident,
            CFBundleName="Time Trails",
            CFBundleDisplayName="Time Trails",
            CFBundleVersion="1",
            CFBundleShortVersionString="1.0",
            CFBundlePackageType="APPL",
            NSHighResolutionCapable=True,
            LSUIElement=True,
        )
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        subprocess.run(
            [
                "swiftc",
                "-swift-version",
                "5",
                ROOT / "art/Launcher.swift",
                "-o",
                binary,
            ],
            check=True,
        )
        subprocess.run([binary, "--icons", icons], check=True)
        subprocess.run(["iconutil", "-c", "icns", "-o", icon, icons], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
        old = folder / "old.app"
        if target.exists():
            target.rename(old)
        try:
            app.rename(target)
        except OSError:
            if old.exists():
                old.rename(target)
            raise
    print("Ready", target)


if __name__ == "__main__":
    os.umask(0o077)
    build()
