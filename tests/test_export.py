import asyncio

import pytest

from sound_explorer.export import export
from sound_explorer.query import QueryError


def test_export_copies_and_writes_credits(ex, tmp_path):
    dest = tmp_path / "game" / "sounds"
    out = export(ex, ["lib:ui/click/click_soft_01.wav", "lib:impacts/metal/hit_07.wav"], str(dest))
    assert out.startswith(f"Exported 2 of 2 to {dest}.")
    assert (dest / "click_soft_01.wav").stat().st_size > 0
    credits = (dest / "sounds_credits.txt").read_text(encoding="utf-8")
    assert "click_soft_01.wav: Test UI Pack, license CC0. From lib:ui/click/click_soft_01.wav" in credits
    assert "hit_07.wav: no source or license recorded" in credits


def test_export_rename_structure_and_skip(ex, tmp_path):
    dest = tmp_path / "out"
    out = export(ex, ["lib:ui/click/click_soft_01.wav", "lib:ui/click/click_hard_01.wav"], str(dest),
                 rename="menu_{n}")
    assert "-> menu_1.wav" in out and "-> menu_2.wav" in out
    again = export(ex, ["lib:ui/click/click_soft_01.wav"], str(dest), rename="menu_{n}")
    assert "Exported 0 of 1" in again and "menu_1.wav already exists" in again
    assert "Exported 1 of 1" in export(ex, ["lib:ui/click/click_soft_01.wav"], str(dest), rename="menu_{n}",
                                       overwrite=True)
    export(ex, ["lib:footsteps/wood/step_wood_hollow_01.wav"], str(dest), keep_structure=True)
    assert (dest / "footsteps" / "wood" / "step_wood_hollow_01.wav").is_file()
    # Credits keep earlier entries.
    credits = (dest / "sounds_credits.txt").read_text(encoding="utf-8")
    assert "menu_2.wav" in credits and "footsteps/wood/step_wood_hollow_01.wav" in credits


def test_export_default_folder(ex, tmp_path):
    with pytest.raises(QueryError, match="No destination folder"):
        export(ex, ["#1"])
    with pytest.raises(QueryError, match="absolute path"):
        export(ex, ["#1"], "sounds")
    dest = tmp_path / "remembered"
    assert "now the default" in export(ex, ["#1"], str(dest), remember=True)
    assert f"to {dest}" in export(ex, ["#2"])
    ex.config.export_dir = tmp_path / "configured"
    assert f"to {dest}" in export(ex, ["#3"])  # remembered wins over the config


def test_export_rejects_escape_and_bad_patterns(ex, tmp_path):
    out = export(ex, ["#1"], str(tmp_path), rename="../../evil")
    assert (tmp_path / "evil.wav").exists() or "outside" in out
    assert not (tmp_path.parent.parent / "evil.wav").exists()
    with pytest.raises(QueryError, match="must contain"):
        export(ex, ["#1", "#2"], str(tmp_path), rename="same")
    with pytest.raises(QueryError, match="Bad rename pattern"):
        export(ex, ["#1"], str(tmp_path), rename="{nope}")


def test_export_tool(tmp_path, library):
    from sound_explorer.server import State, build_server
    cfg = tmp_path / "sound_explorer.toml"
    cfg.write_text(f'[[libraries]]\nname = "lib"\npath = "{library.as_posix()}"\n', encoding="utf-8")
    state = State(str(cfg))
    state.reindex()
    server = build_server(state)
    result = asyncio.run(server.call_tool("sound_export", {"ids": "lib:impacts/metal/hit_07.wav",
                                                           "dest": str(tmp_path / "proj")}))
    assert result.content[0].text.startswith("Exported 1 of 1")
