"""Plays one sound at a time on the default output device, streamed from disk.

Starting a new sound stops the current one. Playback can be capped in length,
and the volume is scaled down, so a mistake cannot blast the speakers.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

BLOCK_FRAMES = 2048
FADE_SECONDS = 0.03


class PlaybackError(Exception):
    pass


@dataclass
class PlayInfo:
    seconds: float
    capped_at: float | None  # set when only the first part will play


class Player:
    def __init__(self, volume: float = 0.6, max_seconds: float | None = 10.0):
        self.volume = max(0.0, min(1.0, volume))
        self.max_seconds = max_seconds
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def play(self, path: Path | str, max_seconds: float | None = ..., volume: float | None = None,
             start: float = 0.0, end: float | None = None) -> PlayInfo:
        import soundfile

        cap = self.max_seconds if max_seconds is ... else max_seconds
        vol = self.volume if volume is None else max(0.0, min(1.0, volume))
        try:
            f = soundfile.SoundFile(str(path))
        except Exception as e:
            ext = Path(path).suffix.lstrip(".").lower() or "this"
            raise PlaybackError(f"Cannot play {ext} files: {e}") from e
        total = f.frames / f.samplerate if f.samplerate else 0.0
        start = max(0.0, min(start, total))
        end = total if end is None else max(start, min(end, total))
        seconds = end - start
        if start:
            f.seek(int(start * f.samplerate))
        limit = int(seconds * f.samplerate) if end < total else None
        if cap is not None and seconds > cap:
            limit = int(cap * f.samplerate)
        with self._lock:
            self._stop_locked()
            self._stop = threading.Event()
            started = threading.Event()
            errors: list[Exception] = []
            self._thread = threading.Thread(
                target=self._run, args=(f, limit, vol, self._stop, started, errors),
                name="sound-player", daemon=True,
            )
            self._thread.start()
            started.wait(2.0)
            if errors:
                raise PlaybackError(f"Audio device error: {errors[0]}")
        return PlayInfo(seconds, cap if cap is not None and seconds > cap else None)

    def stop(self) -> bool:
        with self._lock:
            was = self.playing
            self._stop_locked()
            return was

    def wait(self) -> None:
        t = self._thread
        if t is not None:
            t.join()

    def _stop_locked(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None

    @staticmethod
    def _run(f, limit: int | None, vol: float, stop: threading.Event, started: threading.Event,
             errors: list) -> None:
        import numpy as np
        import sounddevice as sd

        try:
            with f:
                out_channels = min(f.channels, 2)
                try:
                    stream = sd.OutputStream(samplerate=f.samplerate, channels=out_channels, dtype="float32")
                    stream.start()
                except Exception as e:
                    errors.append(e)
                    return
                finally:
                    started.set()
                fade = max(1, int(FADE_SECONDS * f.samplerate))
                played = 0
                with stream:
                    while not stop.is_set():
                        want = BLOCK_FRAMES if limit is None else min(BLOCK_FRAMES, limit - played)
                        if want <= 0:
                            break
                        block = f.read(want, dtype="float32", always_2d=True)
                        if not len(block):
                            break
                        block = block[:, :out_channels] * vol
                        if limit is not None and played + len(block) > limit - fade:
                            # Fade out the last few milliseconds so a capped sound does not click.
                            pos = np.arange(played, played + len(block))
                            gain = np.clip((limit - pos) / fade, 0.0, 1.0).astype("float32")
                            block = block * gain[:, None]
                        stream.write(np.ascontiguousarray(block))
                        played += len(block)
                    if stop.is_set():
                        stream.abort()
        except Exception as e:  # never let a bad file kill the host process
            errors.append(e)
            started.set()
