import numpy as np
import pytest
import soundfile

from sound_explorer import split as splitter
from sound_explorer.export import split_sound
from sound_explorer.player import Player
from sound_explorer.query import QueryError
from sound_explorer.scanner import scan

RATE = 8000


def tone(seconds, amp=0.5):
    t = np.arange(int(seconds * RATE)) / RATE
    return (amp * np.sin(2 * np.pi * 440 * t)).astype("float32")


def silence(seconds):
    return np.zeros(int(seconds * RATE), dtype="float32")


@pytest.fixture
def takes(library, conn, config):
    """A Boom style file: three takes with silence between, plus a quiet tail click."""
    data = np.concatenate([silence(0.2), tone(0.5), silence(0.6), tone(0.3), silence(0.5),
                           tone(0.8, 0.2), silence(0.4), tone(0.01), silence(0.3)])
    path = library / "impacts/metal/clang_takes.wav"
    soundfile.write(str(path), data, RATE, subtype="PCM_24")
    scan(conn, config, only=("lib", "impacts/metal"), recursive=False)
    return path


def test_detect_finds_each_take(takes):
    segs, total = splitter.detect(takes)
    assert len(segs) == 3  # the 10 ms click is dropped
    assert segs[0].start == pytest.approx(0.18, abs=0.02)
    assert segs[0].length == pytest.approx(0.54, abs=0.03)
    assert segs[2].length == pytest.approx(0.84, abs=0.03)
    assert total == pytest.approx(3.61, abs=0.01)
    # A long min_silence merges takes.
    merged, _ = splitter.detect(takes, min_silence=0.55)
    assert len(merged) == 2


def test_pick():
    segs = [splitter.Segment(0, 1)] * 5
    assert splitter.pick(segs, None) == [1, 2, 3, 4, 5]
    assert splitter.pick(segs, "1-3, 5") == [1, 2, 3, 5]
    assert splitter.pick(segs, [2]) == [2]
    with pytest.raises(ValueError, match="has 5"):
        splitter.pick(segs, "6")


def test_split_list_and_export(ex, takes, tmp_path):
    out = split_sound(ex, None, "lib:impacts/metal/clang_takes.wav")
    assert "has 3 separate sounds" in out
    assert "  2: " in out

    dest = tmp_path / "proj"
    out = split_sound(ex, None, "clang_takes.wav", "export", "1, 3", str(dest))
    assert out.startswith("Saved 2 of 2 sounds")
    first = soundfile.info(str(dest / "clang_takes_1.wav"))
    assert first.duration == pytest.approx(0.54, abs=0.03)
    assert first.subtype == "PCM_24"
    assert not (dest / "clang_takes_2.wav").exists()
    credits = (dest / "sounds_credits.txt").read_text(encoding="utf-8")
    assert "Cut from lib:impacts/metal/clang_takes.wav at" in credits

    again = split_sound(ex, None, "clang_takes.wav", "export", "1", str(dest))
    assert "already exists" in again
    out = split_sound(ex, None, "clang_takes.wav", "export", "2", str(dest), rename="hit_short")
    assert (dest / "hit_short.wav").is_file()


def test_split_export_has_no_clicks(ex, takes, tmp_path):
    split_sound(ex, None, "clang_takes.wav", "export", "1", str(tmp_path))
    data, _ = soundfile.read(str(tmp_path / "clang_takes_1.wav"))
    assert abs(data[0]) < 0.01 and abs(data[-1]) < 0.01


def test_split_play_and_errors(ex, takes, monkeypatch):
    import sounddevice
    from test_v02 import FakeStream
    FakeStream.instances = []
    monkeypatch.setattr(sounddevice, "OutputStream", FakeStream)
    player = Player(max_seconds=10)
    out = split_sound(ex, player, "clang_takes.wav", "play", "2")
    player.wait()
    assert out.startswith("Playing sound 2 of 3")
    assert FakeStream.instances[-1].frames == pytest.approx(0.34 * RATE, abs=0.03 * RATE)
    with pytest.raises(QueryError, match="Playback is off"):
        split_sound(ex, None, "clang_takes.wav", "play", "1")
    with pytest.raises(QueryError, match="must contain"):
        split_sound(ex, None, "clang_takes.wav", "export", None, "C:/x", rename="same")


def test_silent_file(ex, library, conn, config):
    soundfile.write(str(library / "misc/quiet.wav"), silence(1), RATE)
    scan(conn, config, only=("lib", "misc"), recursive=False)
    assert "is silent" in split_sound(ex, None, "quiet.wav")
