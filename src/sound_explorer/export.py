"""Copies sounds from the libraries into a project folder, with a credits file."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .index import get_meta, set_meta
from . import split as splitter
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


def split_sound(ex: Explorer, player, id: str, action: str = "list", sounds=None, dest: str | None = None,
                rename: str | None = None, threshold_db: float = -45.0, min_silence: float = 0.3,
                overwrite: bool = False, remember: bool = False) -> str:
    """Lists, plays or saves the separate sounds inside one file."""
    row = ex.resolve_sound(id)
    src = ex.abs_path(row)
    if not src.is_file():
        raise QueryError(f"The file for #{row['id']} is missing. Run sound_admin action reindex.")
    try:
        segments, total = splitter.detect(src, threshold_db, min_silence)
    except Exception as e:
        raise QueryError(f"Cannot read #{row['id']} as audio: {e}") from e
    what = f"#{row['id']} {row['library']}:{row['relpath']}"
    if not segments:
        return f"{what} is silent at {threshold_db:g} dB. Try a lower threshold_db, such as -60."
    action = (action or "list").strip().lower()

    if action == "list":
        lines = [f"  {i}: {s.start:.2f}s to {s.end:.2f}s, {s.length:.2f}s long" for i, s in enumerate(segments, 1)]
        plural = "s" if len(segments) != 1 else ""
        header = (f"{what} is {total:.1f}s long and has {len(segments)} separate sound{plural}, "
                  f"split at {min_silence:g}s of silence below {threshold_db:g} dB.")
        if len(segments) == 1:
            header += " If you hear more than one, try a smaller min_silence or a higher threshold_db."
        return ex._render(header, lines, 1, 1)

    nums = splitter.pick(segments, sounds)
    if action == "play":
        if player is None:
            raise QueryError("Playback is off. Set playback_enabled = true in the config.")
        n = nums[0]
        seg = segments[n - 1]
        info = player.play(src, start=seg.start, end=seg.end)
        capped = f", the first {info.capped_at:g}s of it" if info.capped_at else ""
        return f"Playing sound {n} of {len(segments)} from {what}: {seg.start:.2f}s to {seg.end:.2f}s{capped}."

    if action != "export":
        raise QueryError("action must be list, play or export.")
    target_dir = resolve_dest(ex, dest)
    pattern = rename or "{name}_{n}"
    if len(nums) > 1 and "{n}" not in pattern:
        raise QueryError("With more than one sound, rename must contain {n} so the names differ.")
    lines: list[str] = []
    credits: dict[str, str] = {}
    for n in nums:
        seg = segments[n - 1]
        try:
            name = pattern.format(name=row["name"], n=n, ext=row["ext"], id=row["id"])
        except (KeyError, IndexError, ValueError) as e:
            raise QueryError(f"Bad rename pattern {pattern!r}: use only {{name}}, {{n}}, {{ext}} and {{id}}.") from e
        name = _BAD_CHARS.sub("_", name.replace("\\", "/").rpartition("/")[2]).strip() or f"{row['name']}_{n}"
        if not os.path.splitext(name)[1]:
            name = f"{name}.{row['ext']}"
        target = target_dir / name
        if target.suffix.lstrip(".").lower() not in splitter.WRITABLE:
            target = target.with_suffix(".wav")
        if target.exists() and not overwrite:
            lines.append(f"  skipped sound {n}: {target.name} already exists. Use overwrite=true.")
            continue
        try:
            written = splitter.write_segment(src, seg, target)
        except Exception as e:
            lines.append(f"  failed sound {n}: {e}")
            continue
        rel = written.relative_to(target_dir).as_posix()
        lines.append(f"  sound {n}, {seg.start:.2f}s to {seg.end:.2f}s -> {rel}")
        credit = ", ".join(x for x in (row["source"], row["license"] and f"license {row['license']}",
                                       row["url"]) if x) or "no source or license recorded"
        credits[rel] = (f"{rel}: {credit}. Cut from {row['library']}:{row['relpath']} "
                        f"at {seg.start:.2f}s to {seg.end:.2f}s")
    if credits:
        _update_credits(target_dir, credits)
    if remember:
        set_meta(ex.conn, "export_dir", str(target_dir))
        ex.conn.commit()
    header = f"Saved {len(credits)} of {len(nums)} sounds from {what} to {target_dir}."
    if remember:
        header += " This folder is now the default for exports."
    return ex._render(header, lines, 1, 1)
