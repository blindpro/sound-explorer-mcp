import asyncio

import pytest

from sound_explorer.server import State, build_server


@pytest.fixture
def server(tmp_path, library):
    cfg = tmp_path / "sound_explorer.toml"
    cfg.write_text(f'[[libraries]]\nname = "lib"\npath = "{library.as_posix()}"\n', encoding="utf-8")
    state = State(str(cfg))
    state.reindex()
    return build_server(state)


def call(server, name, **args):
    result = asyncio.run(server.call_tool(name, args))
    assert not result.is_error
    assert result.structured_content is None
    return "".join(c.text for c in result.content)


def test_tools_listed(server):
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"sound_tree", "sound_ls", "sound_search", "sound_info", "sound_export", "sound_split", "sound_admin"}


def test_tools_return_plain_text(server):
    assert "footsteps  31" in call(server, "sound_tree", path="lib:")
    assert "click_soft_01.wav" in call(server, "sound_search", query="soft click", tags="ui")
    assert "Page 1 of 2" in call(server, "sound_ls", path="lib:footsteps/wood")
    assert "CC0" in call(server, "sound_info", ids="lib:ui/click/click_soft_01.wav")
    assert "38 sounds" in call(server, "sound_admin", action="stats")


def test_errors_are_text(server):
    assert call(server, "sound_ls", path="lib:nope").startswith("Error: No folder lib:nope")


def test_missing_config(tmp_path):
    state = State(str(tmp_path / "missing.toml"))
    out = call(build_server(state), "sound_tree")
    assert out.startswith("Error: No sound_explorer.toml found")
