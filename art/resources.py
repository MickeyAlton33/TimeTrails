"""Serialize foreground exports and read macOS memory pressure without touching other apps."""

from contextlib import contextmanager
import fcntl
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PROJECT = os.environ.get("TIME_TRAILS_PROJECT", "default")
if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", PROJECT):
    raise ValueError("Invalid project name.")
HOME = ROOT / "runs" / PROJECT


def conditions(path=HOME):
    disk = shutil.disk_usage(path if path.exists() else ROOT).free / 2**30
    pressure = 1
    if sys.platform == "darwin":
        r = subprocess.run(
            ["sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
            capture_output=True,
            text=True,
        )
        if r.stdout.strip().isdigit():
            pressure = int(r.stdout)
    return {"level": pressure, "gib": round(disk, 2)}


def ensure_room(path=HOME):
    for n in range(16):
        info = conditions(path)
        if info["gib"] < 2:
            raise RuntimeError("Under 2 GiB of disk space left. Stopping this export.")
        if info["level"] <= 1:
            return info
        # On a Mac, transient warning pressure can persist after a large render
        # finishes. Use the OS estimate of reclaimable memory as a second check.
        if (
            info["level"] == 2
            and sys.platform == "darwin"
            and shutil.which("memory_pressure")
        ):
            sample = subprocess.run(
                ["memory_pressure", "-Q"], capture_output=True, text=True
            )
            match = re.search(r"(\d+)%", sample.stdout)
            if match and int(match.group(1)) >= 35:
                time.sleep(0.35)
                return info
        if n == 0:
            print("Waiting for memory pressure to return to normal.", flush=True)
        time.sleep(4)
    raise RuntimeError("High system memory pressure persists. Try again later.")


@contextmanager
def exclusive():
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME.parent / "working.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another Time Trails operation is in progress.")
        info = ensure_room()
        print("Resource check", info, flush=True)
        yield
