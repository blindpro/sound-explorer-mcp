"""Loads sound_explorer.toml."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "sound_explorer.toml"
ENV_VAR = "SOUND_EXPLORER_CONFIG"
REPO_ROOT = Path(__file__).resolve().parents[2]

MAX_PAGE_SIZE = 100
DEFAULT_EXTENSIONS = ("wav", "ogg", "flac", "mp3", "opus", "aiff", "aif", "m4a", "wv")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Library:
    name: str
    path: Path


@dataclass
class Config:
    libraries: list[Library]
    index_path: Path
    page_size: int = 25
    max_output_chars: int = 6000
    extensions: tuple[str, ...] = DEFAULT_EXTENSIONS
    playback_enabled: bool = False
    playback_max_seconds: float = 10.0
    playback_volume: float = 0.6
    export_dir: Path | None = None
    reindex_on_start: bool = True
    synonym_groups: list[list[str]] = field(default_factory=list)
    source: Path | None = None

    def library(self, name: str) -> Library | None:
        for lib in self.libraries:
            if lib.name == name:
                return lib
        return None


def find_config_file() -> Path | None:
    env = os.environ.get(ENV_VAR)
    if env:
        return Path(env)
    for candidate in (Path.cwd() / CONFIG_NAME, REPO_ROOT / CONFIG_NAME):
        if candidate.is_file():
            return candidate
    return None


def load_config(path: Path | str | None = None) -> Config:
    path = Path(path) if path else find_config_file()
    if path is None or not path.is_file():
        raise ConfigError(
            f"No {CONFIG_NAME} found. Copy sound_explorer.example.toml to {CONFIG_NAME} "
            f"in {REPO_ROOT} and list your sound folders in it, or set {ENV_VAR}."
        )
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{path}: {e}") from e
    return config_from_dict(data, base=path.parent, source=path)


def config_from_dict(data: dict, base: Path, source: Path | None = None) -> Config:
    libs: list[Library] = []
    seen: set[str] = set()
    for entry in data.get("libraries", []):
        name = str(entry.get("name", "")).strip()
        raw = entry.get("path")
        if not re.fullmatch(r"[A-Za-z0-9_\-]+", name):
            raise ConfigError(f"Library name {name!r} must use only letters, digits, dash and underscore.")
        if name in seen:
            raise ConfigError(f"Library name {name!r} is used twice.")
        if not raw:
            raise ConfigError(f"Library {name!r} has no path.")
        p = Path(os.path.expandvars(os.path.expanduser(str(raw))))
        if not p.is_absolute():
            p = base / p
        seen.add(name)
        libs.append(Library(name, p.resolve()))
    if not libs:
        raise ConfigError("The config lists no libraries. Add at least one [[libraries]] entry.")

    index_path = Path(os.path.expandvars(os.path.expanduser(str(data.get("index_path", "index.db")))))
    if not index_path.is_absolute():
        index_path = base / index_path

    exts = tuple(str(e).lower().lstrip(".") for e in data.get("extensions", DEFAULT_EXTENSIONS))
    page_size = max(1, min(MAX_PAGE_SIZE, int(data.get("page_size", 25))))
    groups = [[str(w).lower() for w in g] for g in data.get("synonyms", {}).get("groups", [])]

    return Config(
        libraries=libs,
        index_path=index_path,
        page_size=page_size,
        max_output_chars=max(1000, int(data.get("max_output_chars", 6000))),
        extensions=exts,
        playback_enabled=bool(data.get("playback_enabled", False)),
        playback_max_seconds=float(data.get("playback_max_seconds", 10)),
        playback_volume=float(data.get("playback_volume", 0.6)),
        export_dir=Path(os.path.expandvars(os.path.expanduser(str(data["export_dir"])))) if data.get("export_dir") else None,
        reindex_on_start=bool(data.get("reindex_on_start", True)),
        synonym_groups=groups,
        source=source,
    )
