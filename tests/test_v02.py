"""Tag files, tagging, folder refresh, playback and the Sound Tagger window."""

import asyncio
import threading
import tomllib

import pytest

from sound_explorer import metafile
from sound_explorer.player import PlaybackError, Player
from sound_explorer.scanner import scan


def row(conn, relpath):
    return conn.execute("SELECT * FROM sounds WHERE relpath = ?", (relpath,)).fetchone()


# ---------- tag files ----------

def test_metafile_round_trip(tmp_path):
    metafile.set_folder_fields(tmp_path, {"source": "Pack", "license": "CC0", "tags": ["a", "b"]})
    metafile.set_file_entry(tmp_path, "Hit_01.wav", {"tags": ["x"], "description": "A hit"})
    metafile.set_file_entry(tmp_path, "hit_01.WAV", {"tags": ["y"]})  # same file, other case
    data = tomllib.loads((tmp_path / "_meta.toml").read_text(encoding="utf-8"))
    assert data["source"] == "Pack"
    assert data["files"] == {"hit_01.WAV": {"tags": ["y"]}}
    metafile.set_file_entry(tmp_path, "hit_01.wav", {"tags": [], "description": ""})
    assert "files" not in metafile.read(tmp_path)
    metafile.set_folder_fields(tmp_path, {"source": "", "license": "", "tags": []})
    assert not (tmp_path / "_meta.toml").exists()


def test_parse_tags():
    assert metafile.parse_tags(" Soft, menu,,soft , UI ") == ["soft", "menu", "ui"]


# ---------- tagging through the explorer ----------

def test_tag_writes_own_folder_and_updates_index(ex, conn, library):
    out = ex.tag(["lib:ui/click/click_hard_01.wav"], add=["good", "menu move"], description="Crisp click.")
    assert "tags now: ui, menu, good, menu move, description: Crisp click." in out
    data = metafile.read(library / "ui/click")
    assert data["files"]["click_hard_01.wav"] == {"tags": ["good", "menu move"], "description": "Crisp click."}
    assert "click_hard_01.wav" in ex.search("tag:good")
    assert "click_hard_01.wav" in ex.search("crisp")


def test_tag_keeps_parent_entry_and_reports_inherited(ex, library):
    # click_soft_01 has an entry in ui/_meta.toml; tagging must carry it over.
    out = ex.tag("lib:ui/click/click_soft_01.wav", add="favorite", remove=["select", "ui"])
    assert "kept ui, which come from a folder tag file" in out
    entry = metafile.get_file_entry(library / "ui/click", "click_soft_01.wav")
    assert entry["tags"] == ["soft", "favorite"]
    assert entry["description"].startswith("Soft plastic")


def test_tag_needs_something(ex):
    with pytest.raises(ValueError):
        ex.tag(["#1"])


def test_explicit_loop_false_overrides_name(conn, config, library):
    metafile.set_file_entry(library / "ambience/forest", "forest_birds_loop_01.wav", {"loop": False})
    scan(conn, config, only=("lib", "ambience/forest"), recursive=False)
    assert row(conn, "ambience/forest/forest_birds_loop_01.wav")["loop"] == 0


def test_folder_refresh_only_touches_that_folder(conn, config, library):
    from conftest import write_wav
    write_wav(library / "impacts/metal/hit_08.wav", 0.2)
    write_wav(library / "footsteps/wood/new_step.wav", 0.2)
    report = scan(conn, config, only=("lib", "impacts"))
    assert report.added == 1
    assert row(conn, "footsteps/wood/new_step.wav") is None
    assert row(conn, "impacts/metal/hit_08.wav") is not None
    counts = {r["path"]: r["total_count"] for r in conn.execute("SELECT * FROM folders")}
    assert counts["lib:impacts"] == 2


def test_scan_progress_is_called(conn, config):
    calls = []
    scan(conn, config, full=True, progress=lambda rep, where: calls.append(rep.seen))
    assert calls


# ---------- playback ----------

class FakeStream:
    instances = []

    def __init__(self, samplerate, channels, dtype):
        self.samplerate, self.channels = samplerate, channels
        self.frames = 0
        self.peak = 0.0
        self.aborted = False
        self.gate = None
        FakeStream.instances.append(self)

    def start(self):
        pass

    def write(self, block):
        if self.gate is not None:
            self.gate.wait(1)
        self.frames += len(block)
        self.peak = max(self.peak, float(abs(block).max()) if len(block) else 0.0)

    def abort(self):
        self.aborted = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def fake_audio(monkeypatch):
    import sounddevice
    FakeStream.instances = []
    monkeypatch.setattr(sounddevice, "OutputStream", FakeStream)
    return FakeStream


def test_player_caps_length_and_volume(fake_audio, library):
    import numpy as np
    import soundfile
    loud = library / "loud.wav"
    soundfile.write(str(loud), np.ones(8000, dtype="float32") * 0.9, 8000)
    p = Player(volume=0.5, max_seconds=0.25)
    info = p.play(loud)
    p.wait()
    assert info.capped_at == 0.25
    stream = fake_audio.instances[-1]
    assert stream.frames == 2000
    assert stream.peak <= 0.45 + 1e-6


def test_player_new_sound_stops_old(fake_audio, library):
    p = Player(max_seconds=None)
    gate = threading.Event()
    orig_init = FakeStream.__init__

    def slow_init(self, *a, **k):
        orig_init(self, *a, **k)
        self.gate = gate if len(FakeStream.instances) == 1 else None

    FakeStream.__init__ = slow_init
    try:
        p.play(library / "ambience/forest/forest_birds_loop_01.wav")
        p.play(library / "impacts/metal/hit_07.wav")
        gate.set()
        p.wait()
    finally:
        FakeStream.__init__ = orig_init
    first, second = FakeStream.instances
    assert first.aborted
    assert second.frames == 4000


def test_player_rejects_unreadable(fake_audio, library):
    with pytest.raises(PlaybackError, match="Cannot play wav"):
        Player().play(library / "misc/broken.wav")


# ---------- MCP tools ----------

def _server(tmp_path, library, playback: bool):
    from sound_explorer.server import State, build_server
    cfg = tmp_path / "sound_explorer.toml"
    cfg.write_text(f'playback_enabled = {str(playback).lower()}\nplayback_max_seconds = 0.1\n'
                   f'[[libraries]]\nname = "lib"\npath = "{library.as_posix()}"\n', encoding="utf-8")
    state = State(str(cfg))
    state.reindex()
    return build_server(state)


def _call(server, name, **args):
    result = asyncio.run(server.call_tool(name, args))
    return "".join(c.text for c in result.content)


def test_play_tool_only_when_enabled(tmp_path, library, fake_audio):
    off = _server(tmp_path, library, False)
    assert "sound_play" not in {t.name for t in asyncio.run(off.list_tools())}
    on = _server(tmp_path, library, True)
    out = _call(on, "sound_play", id="lib:ambience/forest/forest_birds_loop_01.wav")
    assert out.startswith("Playing the first 0.1s of #")
    assert "Nothing was playing." in _call(on, "sound_play", stop=True) or "Stopped." in _call(on, "sound_play", stop=True)
    assert _call(on, "sound_play", id="lib:misc/broken.wav").startswith("Error: Cannot play wav")


def test_tag_tool(tmp_path, library):
    server = _server(tmp_path, library, False)
    out = _call(server, "sound_admin", action="tag", ids="lib:impacts/metal/hit_07.wav", add="heavy, clang")
    assert "tags now: heavy, clang" in out


# ---------- Sound Tagger window ----------

def test_tagger_window_saves(config, conn, library, fake_audio):
    wx = pytest.importorskip("wx")
    from sound_explorer.gui import TaggerFrame

    app = wx.App()
    frame = TaggerFrame(config)
    try:
        # Libraries appear at the top of the tree, and opening one loads its folders.
        root = frame.tree.GetRootItem()
        lib_item, _ = frame.tree.GetFirstChild(root)
        assert frame.tree.GetItemText(lib_item) == "lib, 38 sounds"
        frame.show_folder("lib:impacts/metal")
        assert frame.list.GetString(0).startswith("hit_07.wav, 0.50s mono")
        assert frame.current["filename"] == "hit_07.wav"

        frame.tags.SetValue("Heavy, clang")
        frame.description.SetValue("Big metal clang")
        assert frame.dirty
        frame.save_sound()
        assert metafile.get_file_entry(library / "impacts/metal", "hit_07.wav") == {
            "tags": ["heavy", "clang"], "description": "Big metal clang"}
        assert frame.list.GetString(0).endswith("Big metal clang")

        frame.play()
        frame.player.wait()
        assert fake_audio.instances[-1].frames == 4000

        total, rows = frame.ex.search_rows("clang")
        assert total == 1 and rows[0]["filename"] == "hit_07.wav"

        frame.f_license.SetValue("CC0")
        frame.save_folder(quiet=True)
        frame.job.join(10)
        assert metafile.read(library / "impacts/metal")["license"] == "CC0"
    finally:
        frame.player.stop()
        frame.conn.close()
        frame.Destroy()
        app.Destroy()
