"""Reads and writes _meta.toml tag files.

Writing keeps every key it does not know about, but comments are not preserved.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import tomli_w

META_FILE = "_meta.toml"
HEADER = "# Sound Explorer tag file. Edit by hand or with Sound Tagger. See docs/library.md.\n\n"
FOLDER_KEYS = ("source", "license", "url", "tags", "loop")


def read(folder: Path) -> dict:
    path = folder / META_FILE
    if not path.is_file():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def write(folder: Path, data: dict) -> None:
    path = folder / META_FILE
    clean = {k: v for k, v in data.items() if v not in ("", [], {}, None)}
    if not clean:
        if path.exists():
            path.unlink()
        return
    # Folder settings first, then the files table, so the file reads naturally.
    ordered = {k: clean[k] for k in FOLDER_KEYS if k in clean}
    ordered.update({k: v for k, v in clean.items() if k not in ordered and k != "files"})
    if "files" in clean:
        ordered["files"] = dict(sorted(clean["files"].items(), key=lambda kv: kv[0].lower()))
    tmp = path.with_name(META_FILE + ".tmp")
    tmp.write_text(HEADER + tomli_w.dumps(ordered), encoding="utf-8")
    os.replace(tmp, path)


def _find_key(files: dict, filename: str) -> str | None:
    low = filename.lower()
    return next((k for k in files if k.lower() == low), None)


def get_file_entry(folder: Path, filename: str) -> dict:
    files = read(folder).get("files", {})
    key = _find_key(files, filename)
    return dict(files[key]) if key else {}


def set_file_entry(folder: Path, filename: str, entry: dict) -> None:
    """Replaces one sound's entry in its own folder's tag file. Empty values are dropped."""
    data = read(folder)
    files = dict(data.get("files", {}))
    key = _find_key(files, filename)
    if key:
        del files[key]
    entry = {k: v for k, v in entry.items() if v not in ("", [], None)}
    if entry:
        files[filename] = entry
    data["files"] = files
    write(folder, data)


def set_folder_fields(folder: Path, fields: dict) -> None:
    """Sets folder level keys such as source, license, url and tags. Empty values remove the key."""
    data = read(folder)
    for k, v in fields.items():
        if v in ("", [], None):
            data.pop(k, None)
        else:
            data[k] = v
    write(folder, data)


def parse_tags(text: str) -> list[str]:
    out: list[str] = []
    for t in text.split(","):
        t = t.strip().lower()
        if t and t not in out:
            out.append(t)
    return out
