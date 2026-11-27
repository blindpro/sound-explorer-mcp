"""Copies sounds from the libraries into a project folder, with a credits file."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .index import get_meta, set_meta
from .query import Explorer, QueryError, _as_list

CREDITS_FILE = "sounds_credits.txt"
MAX_EXPORT = 200
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def resolve_dest(ex: Explorer, dest: str | None) -> Path:
    raw = dest or get_meta(ex.conn, "export_dir") or (str(ex.config.export_dir) if ex.config.export_dir else None)
    if not raw:
        raise QueryError("No destination folder. Give dest as an absolute path, such as the project's sounds "
                         "folder, and add remember=true to make it the default.")
    path = Path(os.path.expandvars(os.path.expanduser(raw.strip().strip('"'))))
    if not path.is_absolute():
        raise QueryError(f"dest must be an absolute path, not {raw!r}. The server does not run in your "
                         "project folder, so a relative path would land in the wrong place.")
    return path


def export(ex: Explorer, ids, dest: str | None = None, rename: str | None = None, keep_structure: bool = False,
           overwrite: bool = False, remember: bool = False) -> str:
    refs = _as_list(ids)
    if not refs:
        raise QueryError("Give at least one id or path to export.")
    if len(refs) > MAX_EXPORT:
        raise QueryError(f"At most {MAX_EXPORT} sounds per call.")
    target_dir = resolve_dest(ex, dest)
    if rename and "{n}" not in rename and "{name}" not in rename and "{id}" not in rename and len(refs) > 1:
        raise QueryError("With more than one sound, rename must contain {n}, {name} or {id} so names differ.")

    lines: list[str] = []
    credits: dict[str, str] = {}
    copied = 0
    for n, ref in enumerate(refs, start=1):
        try:
            row = ex.resolve_sound(ref)
            src = ex.abs_path(row)
        except QueryError as e:
            lines.append(f"  skipped {ref}: {e}")
            continue
        if not src.is_file():
            lines.append(f"  skipped #{row['id']}: the file is missing. Run sound_admin action reindex.")
            continue
        ext = row["ext"]
        name = row["filename"]
        if rename:
            try:
                name = rename.format(name=row["name"], n=n, ext=ext, id=row["id"])
            except (KeyError, IndexError, ValueError) as e:
                raise QueryError(f"Bad rename pattern {rename!r}: use only {{name}}, {{n}}, {{ext}} and {{id}}.") from e
            if not os.path.splitext(name)[1]:
                name = f"{name}.{ext}"
        name = _BAD_CHARS.sub("_", name.replace("\\", "/").rpartition("/")[2]).strip() or row["filename"]
        sub = Path(*row["relpath"].split("/")[:-1]) if keep_structure else Path()
        target = target_dir / sub / name
        try:
            target.resolve().relative_to(target_dir.resolve())
        except ValueError:
            lines.append(f"  skipped #{row['id']}: {name} would land outside {target_dir}.")
            continue
        if target.exists() and not overwrite:
            lines.append(f"  skipped #{row['id']}: {target.relative_to(target_dir).as_posix()} already exists. "
                         "Use overwrite=true or another rename pattern.")
            continue
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        except OSError as e:
            lines.append(f"  failed #{row['id']}: {e}")
            continue
        copied += 1
        rel = target.relative_to(target_dir).as_posix()
        lines.append(f"  #{row['id']} {row['filename']} -> {rel}")
        credit = ", ".join(x for x in (row["source"], row["license"] and f"license {row['license']}",
                                       row["url"]) if x) or "no source or license recorded"
        credits[rel] = f"{rel}: {credit}. From {row['library']}:{row['relpath']}"

    if credits:
        _update_credits(target_dir, credits)
    if remember:
        set_meta(ex.conn, "export_dir", str(target_dir))
        ex.conn.commit()

    header = f"Exported {copied} of {len(refs)} to {target_dir}."
    if remember:
        header += " This folder is now the default for exports."
    if credits:
        header += f" Sources and licenses are listed in {CREDITS_FILE}."
    return ex._render(header, lines, 1, 1)


def _update_credits(target_dir: Path, credits: dict[str, str]) -> None:
    path = target_dir / CREDITS_FILE
    entries: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, _ = line.partition(": ")
            if sep and not line.startswith("#"):
                entries[key] = line
    entries.update(credits)
    text = "# Sounds exported by Sound Explorer, with where they came from.\n" + \
        "\n".join(entries[k] for k in sorted(entries, key=str.lower)) + "\n"
    path.write_text(text, encoding="utf-8")
