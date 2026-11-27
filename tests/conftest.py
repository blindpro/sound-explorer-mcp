import wave
from pathlib import Path

import pytest

from sound_explorer.config import config_from_dict
from sound_explorer.index import connect
from sound_explorer.query import Explorer
from sound_explorer.scanner import scan


def write_wav(path: Path, seconds: float, channels: int = 1, rate: int = 8000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * channels * int(seconds * rate))


UI_META = """
source = "Test UI Pack"
license = "CC0"
tags = ["ui", "menu"]

[files."click/click_soft_01.wav"]
tags = ["soft", "select"]
description = "Soft plastic click for menu movement."
"""


def build_library(root: Path) -> None:
    write_wav(root / "ui/click/click_soft_01.wav", 0.12, rate=44100)
    write_wav(root / "ui/click/click_hard_01.wav", 0.10)
    write_wav(root / "ui/click/tick_gentle_03.wav", 0.09)
    write_wav(root / "ui/confirm/confirm_chime_01.wav", 0.4, channels=2)
    (root / "ui/_meta.toml").write_text(UI_META, encoding="utf-8")
    for i in range(1, 31):
        write_wav(root / f"footsteps/wood/step_wood_hollow_{i:02d}.wav", 0.3)
    write_wav(root / "footsteps/grass/StepGrassSoft-01.wav", 0.25)
    write_wav(root / "ambience/forest/forest_birds_loop_01.wav", 2.0, channels=2)
    write_wav(root / "impacts/metal/hit_07.wav", 0.5)
    (root / "misc").mkdir(parents=True, exist_ok=True)
    (root / "misc/broken.wav").write_bytes(b"not really audio")
    (root / "misc/readme.txt").write_text("ignored", encoding="utf-8")


@pytest.fixture
def library(tmp_path) -> Path:
    root = tmp_path / "library"
    build_library(root)
    return root


@pytest.fixture
def config(tmp_path, library):
    return config_from_dict(
        {"libraries": [{"name": "lib", "path": str(library)}], "index_path": "index.db"},
        base=tmp_path,
    )


@pytest.fixture
def conn(config):
    c = connect(config.index_path)
    scan(c, config)
    yield c
    c.close()


@pytest.fixture
def ex(config, conn) -> Explorer:
    return Explorer(config, conn)
