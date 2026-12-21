"""Original stereo scores. All notes, impulse responses and wind are synthesized locally."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import numpy as np
from scipy.signal import butter, sosfilt, fftconvolve
from .resources import HOME

RATE = 44100
LENGTHS = {"trails": 24, "flight": 60}
# Six-second harmonic fields. Shared pitches link the final cut to the time study.
BOOK = {
    "trails": [
        (38, 45, 53, 60, 64),
        (34, 41, 53, 57, 62),
        (41, 48, 55, 57, 64),
        (36, 43, 52, 55, 62),
    ],
    "flight": [
        (38, 45, 53, 60, 64),
        (38, 45, 53, 57, 65),
        (34, 41, 53, 57, 60),
        (41, 48, 55, 57, 64),
        (36, 43, 52, 55, 62),
        (31, 38, 53, 58, 62),
        (34, 41, 53, 57, 65),
        (41, 48, 55, 60, 69),
        (36, 43, 52, 55, 62),
        (38, 45, 53, 57, 64),
    ],
}


def compose(piece):
    rng = np.random.default_rng(578)
    duration = LENGTHS[piece]
    length = duration * RATE
    mix = np.zeros((length, 2), np.float32)
    looping = piece != "flight"
    tau = np.pi * 2

    def put(at, wave, pan):
        i = round(at * RATE)
        n = min(len(wave), length - i)
        if n <= 0:
            return
        a = (pan + 1) * np.pi / 4
        for c, gain in enumerate([np.cos(a), np.sin(a)]):
            mix[i : i + n, c] += wave[:n] * gain
            if looping and n < len(wave):
                mix[: len(wave) - n, c] += wave[n:] * gain

    def note(start, midi, dur, vol, pan, kind):
        t = np.arange(round(dur * RATE), dtype=np.float32) / RATE
        f = 440 * 2 ** ((midi - 69) / 12)
        a = t * tau * f
        if kind == "felt":
            a += 0.27 * np.sin(2.003 * a) * np.exp(-4 * t)
            wave = (
                np.sin(a)
                + 0.34 * np.sin(2.002 * a) * np.exp(-2 * t)
                + 0.093 * np.sin(a * 5.015) * np.exp(-6 * t)
            )
            env = (1 - np.exp(-97 * t)) * np.exp(-4.3 * t / dur)
        elif kind == "glass":
            wave = (
                np.sin(a)
                + 0.28 * np.sin(2.007 * a) * np.exp(-1.7 * t)
                + 0.16 * np.sin(3.97 * a) * np.exp(-2 * t)
            )
            env = (1 - np.exp(-44 * t)) * np.exp(-5.9 * t / dur)
        else:
            phase = rng.uniform(0, tau)
            vibrato = 0.16 * np.sin(t * tau * 4.15 + phase) + 0.29 * np.sin(
                2.9 * t + phase
            )
            wave = (
                0.6 * np.sin(a + phase + vibrato)
                + 0.32 * np.sin(a * 0.997 + vibrato)
                + 0.35 * np.sin(1.003 * a + 2.1)
            )
            wave += (
                0.22 * np.sin(a * 2 + phase + vibrato)
                + 0.11 * np.sin(3 * a + vibrato)
                + 0.046 * np.sin(4.004 * a + phase)
            )
            env = np.sin(np.pi * t / dur) ** 1.68
        env *= np.clip((dur - t) * 13, 0, 1)
        put(start, wave * env * vol, pan)

    for j, chord in enumerate(BOOK[piece]):
        at = j * 6
        weight = (
            [0.32, 0.56, 0.72, 0.68, 0.46, 0.85, 0.95, 1, 0.68, 0.25][j]
            if piece == "flight"
            else 0.69
        )
        for i, key in enumerate(chord):
            amp = [0.39, 0.16, 0.17, 0.14, 0.1][i]
            note(at + i * 0.088, key, 8.15, weight * amp, (i % 3 - 1) * 0.48, "bow")
        melody = [
            [69, 72, 76, 69],
            [65, 64, 62, 57],
            [60, 65, 69, 72],
            [64, 67, 62, 60],
            [60, 62, 67, 64],
            [62, 65, 70, 74],
            [77, 76, 72, 69],
            [69, 72, 76, 81],
            [79, 74, 72, 64],
            [69, 64, 62, 57],
        ][j]
        for k, k0 in enumerate([0.3, 1.77, 2.51, 4.18]):
            if piece == "flight" and ((j == 0 and k != 3) or (j == 9 and k >= 2)):
                continue
            note(
                at + k0,
                melody[k],
                3.94,
                0.13 * weight + 0.023,
                0.44 * np.sin(j + k * 0.92),
                "glass" if k == 2 else "felt",
            )
        if piece == "flight" and j in (2, 3, 5, 6, 7, 8):
            for k in range(8):
                note(
                    at + 0.75 * k,
                    chord[[0, 1, 2, 3, 4, 3, 2, 1][k]] + 12,
                    2.45,
                    0.077 * weight,
                    -0.34 * np.cos(k),
                    "felt",
                )
        if piece == "flight" and j in (3, 5, 7):
            note(at, chord[0] - 5, 4, 0.21, 0, "felt")
    # Moving air and swells across a wide stereo field.
    clock = np.arange(length, dtype=np.float32) / RATE
    for side in [0, 1]:
        wash = sosfilt(
            butter(3, [190, 3100], fs=RATE, btype="bandpass", output="sos"),
            rng.standard_normal(length).astype("f"),
        )
        swells = 0.33 + 0.19 * np.sin(clock * tau / 6 + 0.4 + side)
        if piece == "flight":
            for instant in [7.4, 14.0, 23.4, 30.1, 36.5, 45.0, 53.4]:
                swells += 1.1 * np.exp(-(((clock - instant - 0.11 * side) / 0.48) ** 2))
        mix[:, side] += wash * swells * 0.012
    send = mix.mean(axis=1)
    for side in [0, 1]:
        t = np.arange(int(3.4 * RATE), dtype=np.float32) / RATE
        impulse = (
            rng.normal(0, 1, len(t)).astype("f")
            * np.exp(-t * 2.32)
            * np.clip((t - 0.042) * 25, 0, 1)
        )
        impulse = sosfilt(
            butter(2, 4700, btype="lowpass", fs=RATE, output="sos"), impulse
        ).astype("f")
        impulse *= 0.30 / max(np.linalg.norm(impulse), 1e-7)
        wet = fftconvolve(send, impulse)
        mix[:, side] += wet[:length]
        if looping:
            mix[: len(wet) - length, side] += wet[length:]
        mix[:, side] += 0.158 * np.roll(send, int(RATE * [0.38, 0.57][side]))
    mix = np.tanh(mix * 0.166 / max(1e-7, float(np.mean(mix**2)) ** 0.5))
    fade = 0.022 if looping else 2.35
    mix *= (
        np.minimum(
            np.clip(clock / fade, 0, 1), np.clip((duration - clock) / fade, 0, 1)
        )[:, None]
        ** 1.5
    )
    return np.rint(mix * 28500).astype("<i2")


def score(piece):
    folder = HOME / "scores"
    folder.mkdir(exist_ok=True, parents=True)
    target = folder / (piece + ".m4a")
    if target.is_file() and target.stat().st_mtime > Path(__file__).stat().st_mtime:
        return target
    print("Scoring", piece, flush=True)
    with TemporaryDirectory(dir=folder) as temp:
        p = Path(temp) / "sound.m4a"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "s16le",
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-i",
                "-",
                "-c:a",
                "aac",
                "-b:a",
                "224k",
                "-movflags",
                "+faststart",
                p,
            ],
            input=compose(piece).tobytes(),
            check=True,
        )
        p.replace(target)
    return target
