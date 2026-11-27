"""Finds the separate sounds inside one file, such as a Boom Library file with
several takes in a row, and saves them as their own files.

Detection works on 10 millisecond windows: a window is loud when its peak is above
the threshold. Loud windows closer together than min_silence belong to the same
sound, and sounds shorter than min_sound are dropped as clicks or noise.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

WINDOW = 0.01
PAD = 0.02
FADE = 0.005
WRITABLE = {"wav": "WAV", "flac": "FLAC", "ogg": "OGG", "aiff": "AIFF", "aif": "AIFF"}


@dataclass
class Segment:
    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


def detect(path: Path | str, threshold_db: float = -45.0, min_silence: float = 0.3,
           min_sound: float = 0.05) -> tuple[list[Segment], float]:
    """Returns (segments, file length in seconds)."""
    import soundfile

    with soundfile.SoundFile(str(path)) as f:
        rate = f.samplerate
        win = max(1, int(rate * WINDOW))
        peaks = []
        for block in f.blocks(blocksize=win * 512, dtype="float32", always_2d=True):
            mono = np.abs(block).max(axis=1)
            n = len(mono) // win * win
            if n:
                peaks.append(mono[:n].reshape(-1, win).max(axis=1))
            if len(mono) > n:
                peaks.append(np.array([mono[n:].max()], dtype="float32"))
        total = f.frames / rate if rate else 0.0
    if not peaks:
        return [], total
    peak = np.concatenate(peaks)
    loud = peak > 10 ** (threshold_db / 20)

    segments: list[Segment] = []
    gap_windows = max(1, int(round(min_silence / WINDOW)))
    start = None
    quiet = 0
    for i, is_loud in enumerate(loud):
        if is_loud:
            if start is None:
                start = i
            quiet = 0
        elif start is not None:
            quiet += 1
            if quiet >= gap_windows:
                segments.append(Segment(start * WINDOW, (i - quiet + 1) * WINDOW))
                start, quiet = None, 0
    if start is not None:
        segments.append(Segment(start * WINDOW, (len(loud) - quiet) * WINDOW))

    out = []
    for s in segments:
        if s.length >= min_sound:
            out.append(Segment(max(0.0, s.start - PAD), min(total, s.end + PAD)))
    return out, total


def pick(segments: list[Segment], which) -> list[int]:
    """Turns '2', [1, 3] or '1-3, 5' into 1-based segment numbers. Empty means all."""
    if which in (None, "", [], "all"):
        return list(range(1, len(segments) + 1))
    items = which if isinstance(which, (list, tuple)) else str(which).split(",")
    nums: list[int] = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        if "-" in text:
            a, _, b = text.partition("-")
            rng = range(int(a), int(b) + 1)
        else:
            rng = [int(text)]
        for n in rng:
            if not 1 <= n <= len(segments):
                raise ValueError(f"Sound {n} does not exist. This file has {len(segments)}.")
            if n not in nums:
                nums.append(n)
    return nums


def write_segment(src: Path, seg: Segment, target: Path) -> Path:
    """Writes one segment with a tiny fade at each end so it does not click.

    Keeps the source format and bit depth where soundfile can write it, else writes WAV.
    """
    import soundfile

    with soundfile.SoundFile(str(src)) as f:
        rate, subtype, fmt = f.samplerate, f.subtype, f.format
        f.seek(int(seg.start * rate))
        data = f.read(int(math.ceil(seg.length * rate)), dtype="float32", always_2d=True)
    fade = min(len(data) // 2, int(FADE * rate))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade, dtype="float32")[:, None]
        data[:fade] *= ramp
        data[-fade:] *= ramp[::-1]
    ext = target.suffix.lstrip(".").lower()
    if ext not in WRITABLE:
        target = target.with_suffix(".wav")
        fmt, subtype = "WAV", "PCM_24" if subtype in ("PCM_24", "PCM_32", "FLOAT", "DOUBLE") else "PCM_16"
    elif not soundfile.check_format(fmt, subtype):
        subtype = soundfile.default_subtype(fmt)
    target.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(str(target), data, rate, subtype=subtype, format=fmt)
    return target
