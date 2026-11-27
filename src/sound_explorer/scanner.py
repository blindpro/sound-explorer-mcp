"""Walks libraries, reads audio headers and tag files, and updates the index."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import Config
from .index import folder_of, rebuild_folders, set_meta

log = logging.getLogger(__name__)

META_FILE = "_meta.toml"
COMMIT_EVERY = 2000
READ_THREADS = 8

_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_WORD = re.compile(r"[a-z]+")


def split_words(text: str) -> list[str]:
    """'UI_ClickSoft-01' gives ['ui', 'click', 'soft']. Digits are dropped."""
    return _WORD.findall(_CAMEL.sub(" ", text).lower())


# ---------- audio headers ----------

@dataclass
class AudioInfo:
    duration_ms: int | None = None
    channels: int | None = None
    sample_rate: int | None = None
    bit_depth: int | None = None


_PCM = re.compile(r"PCM_(\d+)")


def read_audio_info(path: Path | str) -> AudioInfo | None:
    """Reads only the header. Returns None if the file cannot be parsed."""
    try:
        import soundfile

        info = soundfile.info(str(path))
        if info.samplerate and info.frames >= 0:
            bits = None
            m = _PCM.match(info.subtype or "")
            if m:
                bits = int(m.group(1))
            elif info.subtype == "PCM_U8":
                bits = 8
            elif info.subtype == "FLOAT":
                bits = 32
            elif info.subtype == "DOUBLE":
                bits = 64
            return AudioInfo(round(info.frames * 1000 / info.samplerate), info.channels, info.samplerate, bits)
    except Exception:
        pass
    try:
        import mutagen

        f = mutagen.File(str(path))
        if f is not None and getattr(f, "info", None) is not None:
            i = f.info
            length = getattr(i, "length", None)
            return AudioInfo(
                round(length * 1000) if length else None,
                getattr(i, "channels", None),
                getattr(i, "sample_rate", None),
                getattr(i, "bits_per_sample", None) or None,
            )
    except Exception:
        pass
    return None


# ---------- tag files ----------

def _tag_list(value) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        value = value.split(",")
    return [str(t).strip().lower() for t in value if str(t).strip()]


@dataclass
class FolderMeta:
    """Effective tag file settings for one folder, after inheritance."""
    source: str = ""
    license: str = ""
    url: str = ""
    tags: tuple[str, ...] = ()
    loop: bool = False
    files: dict = field(default_factory=dict)  # lowercased path relative to this folder -> entry

    def child(self, data: dict) -> "FolderMeta":
        tags = list(self.tags)
        for t in _tag_list(data.get("tags")):
            if t not in tags:
                tags.append(t)
        return FolderMeta(
            source=str(data.get("source", self.source)),
            license=str(data.get("license", self.license)),
            url=str(data.get("url", self.url)),
            tags=tuple(tags),
            loop=bool(data.get("loop", self.loop)),
            files={k.lower().replace("\\", "/").strip("/"): v
                   for k, v in data.get("files", {}).items() if isinstance(v, dict)},
        )


def folder_meta(parent: FolderMeta, dir_path: Path, dir_name: str, has_meta_file: bool | None = None,
                errors: list[str] | None = None) -> FolderMeta:
    """Applies one folder's _meta.toml on top of its parent's settings."""
    prefix = dir_name.lower() + "/"
    inherited = {k[len(prefix):]: v for k, v in parent.files.items() if k.startswith(prefix)} if dir_name else {}
    meta = FolderMeta(parent.source, parent.license, parent.url, parent.tags, parent.loop, inherited)
    meta_path = dir_path / META_FILE
    if has_meta_file is None:
        has_meta_file = meta_path.is_file()
    if has_meta_file:
        try:
            with meta_path.open("rb") as f:
                own = parent.child(tomllib.load(f))
            own.files = {**inherited, **own.files}
            meta = own
        except (OSError, tomllib.TOMLDecodeError) as e:
            log.warning("Bad tag file %s: %s", meta_path, e)
            if errors is not None:
                errors.append(str(meta_path))
    return meta


def meta_for_folder(root: Path, rel_dir: str) -> FolderMeta:
    """Effective settings for a folder, reading every tag file from the library root down."""
    meta = folder_meta(FolderMeta(), root, "")
    path = root
    for part in [p for p in rel_dir.split("/") if p]:
        path = path / part
        meta = folder_meta(meta, path, part)
    return meta


def effective_fields(meta: FolderMeta, filename: str, stem: str) -> dict:
    file_meta = meta.files.get(filename.lower(), {})
    tags = list(meta.tags)
    for t in _tag_list(file_meta.get("tags")):
        if t not in tags:
            tags.append(t)
    if "loop" in file_meta:
        loop = bool(file_meta["loop"])
    else:
        loop = meta.loop or "loop" in split_words(stem) or "loop" in tags
    return {
        "tags": ", ".join(tags),
        "description": str(file_meta.get("description", "")),
        "loop": int(loop),
        "source": str(file_meta.get("source", meta.source)),
        "license": str(file_meta.get("license", meta.license)),
        "url": str(file_meta.get("url", meta.url)),
    }


# ---------- scanning ----------

@dataclass
class ScanReport:
    added: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    unreadable: int = 0
    seconds: float = 0.0
    missing_libraries: list[str] = field(default_factory=list)
    bad_meta_files: list[str] = field(default_factory=list)

    @property
    def seen(self) -> int:
        return self.added + self.updated + self.unchanged

    def summary(self) -> str:
        parts = [
            f"Index updated in {self.seconds:.1f}s: {self.added:,} added, {self.updated:,} updated, "
            f"{self.removed:,} removed, {self.unchanged:,} unchanged."
        ]
        if self.unreadable:
            parts.append(f"{self.unreadable:,} file{'s' * (self.unreadable != 1)} could not be read and "
                         f"{'is' if self.unreadable == 1 else 'are'} indexed by name only.")
        if self.missing_libraries:
            parts.append("Missing library folders, left as they were: " + ", ".join(self.missing_libraries) + ".")
        if self.bad_meta_files:
            parts.append("Tag files with errors, ignored: " + ", ".join(self.bad_meta_files[:5]) + ".")
        return " ".join(parts)


Progress = Callable[[ScanReport, str], None]
_SAVED_FIELDS = ("tags", "description", "loop", "source", "license", "url")


def scan(conn: sqlite3.Connection, config: Config, full: bool = False, progress: Progress | None = None,
         only: tuple[str, str] | None = None, recursive: bool = True) -> ScanReport:
    """Updates the index.

    only: (library name, folder relative to its root) to refresh just that folder,
      and everything below it unless recursive is False.
    """
    start = time.monotonic()
    report = ScanReport()
    exts = {"." + e for e in config.extensions}
    names = [lib.name for lib in config.libraries]

    with ThreadPoolExecutor(READ_THREADS) as pool:
        job = _Job(conn, exts, report, pool, progress)
        if only is None:
            if full:
                conn.execute("DELETE FROM sounds")
                conn.execute("DELETE FROM sounds_fts")
            placeholders = ",".join("?" * len(names))
            cur = conn.execute(f"SELECT id FROM sounds WHERE library NOT IN ({placeholders})", names)
            job.delete([r["id"] for r in cur])
            for lib in config.libraries:
                if not lib.path.is_dir():
                    report.missing_libraries.append(f"{lib.name} ({lib.path})")
                    continue
                job.library(lib.name, lib.path, "", FolderMeta(), True)
        else:
            lib_name, rel_dir = only
            lib = config.library(lib_name)
            if lib is None or not lib.path.is_dir():
                raise ValueError(f"Library {lib_name!r} is not available.")
            rel_dir = rel_dir.strip("/")
            parent_rel, _, _ = rel_dir.rpartition("/")
            parent = meta_for_folder(lib.path, parent_rel) if rel_dir else FolderMeta()
            job.library(lib_name, lib.path, rel_dir, parent, recursive)
        job.flush()

    rebuild_folders(conn, names)
    set_meta(conn, "last_scan", str(time.time()))
    conn.commit()
    report.seconds = time.monotonic() - start
    return report


class _Job:
    def __init__(self, conn, exts, report: ScanReport, pool: ThreadPoolExecutor, progress: Progress | None):
        self.conn, self.exts, self.report, self.pool, self.progress = conn, exts, report, pool, progress
        self.pending: list[tuple] = []
        self.since_commit = 0
        self.last_progress = 0.0

    def library(self, lib_name: str, root: Path, start_rel: str, parent: FolderMeta, recursive: bool) -> None:
        if start_rel:
            like = start_rel.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            if recursive:
                where, args = "(relpath LIKE ? ESCAPE '\\')", [like + "/%"]
            else:
                where, args = "folder = ?", [f"{lib_name}:{start_rel}"]
        else:
            where, args = ("1", []) if recursive else ("folder = ?", [f"{lib_name}:"])
        existing = {
            r["relpath"]: r
            for r in self.conn.execute(
                "SELECT id, relpath, mtime, size_bytes, tags, description, loop, source, license, url "
                f"FROM sounds WHERE library = ? AND {where}",
                (lib_name, *args),
            )
        }
        seen: set[str] = set()
        start_dir = root.joinpath(*start_rel.split("/")) if start_rel else root
        dir_name = start_rel.rpartition("/")[2]
        self._walk(lib_name, start_dir, start_rel, dir_name, parent, existing, seen, recursive)
        self.flush()
        self.delete([r["id"] for rp, r in existing.items() if rp not in seen])

    def _walk(self, lib_name, dir_path: Path, rel_dir: str, dir_name: str, parent: FolderMeta,
              existing, seen, recursive: bool) -> None:
        try:
            with os.scandir(dir_path) as it:
                entries = sorted(it, key=lambda e: e.name.lower())
        except OSError as e:
            log.warning("Cannot read folder %s: %s", dir_path, e)
            return
        names = {e.name for e in entries}
        meta = folder_meta(parent, dir_path, dir_name, META_FILE in names, self.report.bad_meta_files)

        subdirs = []
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not entry.name.startswith(".") and entry.name not in ("$RECYCLE.BIN", "System Volume Information"):
                        subdirs.append(entry)
                    continue
                stem, ext = os.path.splitext(entry.name)
                if ext.lower() not in self.exts:
                    continue
                st = entry.stat()  # free on Windows: comes from the directory listing
            except OSError:
                continue
            relpath = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            seen.add(relpath)
            saved = effective_fields(meta, entry.name, stem)
            old = existing.get(relpath)
            if old is not None and old["mtime"] == st.st_mtime and old["size_bytes"] == st.st_size:
                if any(old[k] != saved[k] for k in _SAVED_FIELDS):
                    self._update_saved(old["id"], relpath, stem, saved)
                    self.report.updated += 1
                else:
                    self.report.unchanged += 1
            else:
                self.pending.append((old["id"] if old else None, lib_name, relpath, stem, entry.name, ext,
                                     st, entry.path, saved))
                if len(self.pending) >= 64:
                    self.flush()
            self._tick(relpath)

        if recursive:
            for sub in subdirs:
                sub_rel = f"{rel_dir}/{sub.name}" if rel_dir else sub.name
                self._walk(lib_name, Path(sub.path), sub_rel, sub.name, meta, existing, seen, True)

    def _tick(self, where: str) -> None:
        if self.progress is None:
            return
        now = time.monotonic()
        if now - self.last_progress >= 1.0:
            self.last_progress = now
            self.progress(self.report, where)

    def flush(self) -> None:
        if not self.pending:
            return
        batch, self.pending = self.pending, []
        infos = self.pool.map(lambda item: read_audio_info(item[7]), batch)
        for item, info in zip(batch, infos):
            sound_id, lib_name, relpath, stem, filename, ext, st, _, saved = item
            if info is None:
                self.report.unreadable += 1
            self._upsert(sound_id, lib_name, relpath, stem, filename, ext, st, info, saved)
            if sound_id is None:
                self.report.added += 1
            else:
                self.report.updated += 1
        self._maybe_commit(len(batch))

    def _maybe_commit(self, n: int) -> None:
        self.since_commit += n
        if self.since_commit >= COMMIT_EVERY:
            self.conn.commit()
            self.since_commit = 0

    @staticmethod
    def _fts_row(relpath: str, stem: str, saved: dict) -> tuple:
        folder = relpath.rpartition("/")[0]
        return (
            " ".join(split_words(stem)),
            " ".join(split_words(saved["tags"].replace(",", " "))),
            saved["description"],
            " ".join(split_words(folder)),
        )

    def _upsert(self, sound_id, lib_name, relpath, stem, filename, ext, st, info: AudioInfo | None, saved):
        unreadable = int(info is None)
        info = info or AudioInfo()
        values = (
            lib_name, relpath, folder_of(lib_name, relpath), stem, filename, ext.lower().lstrip("."),
            info.duration_ms, info.channels, info.sample_rate, info.bit_depth, st.st_size, st.st_mtime,
            saved["tags"], saved["description"], saved["loop"], saved["source"], saved["license"], saved["url"],
            unreadable,
        )
        cols = (
            "library, relpath, folder, name, filename, ext, duration_ms, channels, sample_rate, bit_depth, "
            "size_bytes, mtime, tags, description, loop, source, license, url, unreadable"
        )
        if sound_id is None:
            cur = self.conn.execute(f"INSERT INTO sounds ({cols}) VALUES ({','.join('?' * len(values))})", values)
            sound_id = cur.lastrowid
        else:
            sets = ", ".join(f"{c.strip()} = ?" for c in cols.split(","))
            self.conn.execute(f"UPDATE sounds SET {sets} WHERE id = ?", (*values, sound_id))
            self.conn.execute("DELETE FROM sounds_fts WHERE rowid = ?", (sound_id,))
        self.conn.execute(
            "INSERT INTO sounds_fts (rowid, name, tags, descr, pathw) VALUES (?, ?, ?, ?, ?)",
            (sound_id, *self._fts_row(relpath, stem, saved)),
        )

    def _update_saved(self, sound_id, relpath, stem, saved) -> None:
        self.conn.execute(
            "UPDATE sounds SET tags = ?, description = ?, loop = ?, source = ?, license = ?, url = ? WHERE id = ?",
            (*(saved[k] for k in _SAVED_FIELDS), sound_id),
        )
        self.conn.execute("DELETE FROM sounds_fts WHERE rowid = ?", (sound_id,))
        self.conn.execute(
            "INSERT INTO sounds_fts (rowid, name, tags, descr, pathw) VALUES (?, ?, ?, ?, ?)",
            (sound_id, *self._fts_row(relpath, stem, saved)),
        )
        self._maybe_commit(1)

    def delete(self, ids: list[int]) -> None:
        if not ids:
            return
        self.conn.executemany("DELETE FROM sounds WHERE id = ?", [(i,) for i in ids])
        self.conn.executemany("DELETE FROM sounds_fts WHERE rowid = ?", [(i,) for i in ids])
        self.report.removed += len(ids)
