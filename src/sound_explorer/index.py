"""SQLite index: schema, connection and folder counts.

The index is a cache. If the schema version changes it is dropped and rebuilt.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

SCHEMA_VERSION = "2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS sounds (
    id INTEGER PRIMARY KEY,
    library TEXT NOT NULL,
    relpath TEXT NOT NULL,
    folder TEXT NOT NULL,
    name TEXT NOT NULL,
    filename TEXT NOT NULL,
    ext TEXT NOT NULL,
    duration_ms INTEGER,
    channels INTEGER,
    sample_rate INTEGER,
    bit_depth INTEGER,
    size_bytes INTEGER NOT NULL,
    mtime REAL NOT NULL,
    tags TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    loop INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    unreadable INTEGER NOT NULL DEFAULT 0,
    probed INTEGER NOT NULL DEFAULT 0,
    UNIQUE (library, relpath)
);
CREATE INDEX IF NOT EXISTS sounds_folder ON sounds (folder);
CREATE INDEX IF NOT EXISTS sounds_duration ON sounds (duration_ms);
CREATE INDEX IF NOT EXISTS sounds_probed ON sounds (probed);
CREATE VIRTUAL TABLE IF NOT EXISTS sounds_fts USING fts5 (
    name, tags, descr, pathw,
    tokenize = 'porter unicode61',
    prefix = '2 3'
);
CREATE TABLE IF NOT EXISTS folders (
    path TEXT PRIMARY KEY,
    parent TEXT NOT NULL,
    name TEXT NOT NULL,
    direct_count INTEGER NOT NULL,
    total_count INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS folders_parent ON folders (parent);
"""

# Column weights for bm25, in sounds_fts column order: name, tags, descr, pathw.
FTS_WEIGHTS = (8.0, 10.0, 3.0, 2.0)


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    _ensure_schema(conn)
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
    if row is None:
        conn.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        conn.commit()
    elif row["value"] != SCHEMA_VERSION:
        conn.executescript(
            "DROP TABLE IF EXISTS sounds; DROP TABLE IF EXISTS sounds_fts; "
            "DROP TABLE IF EXISTS folders; DELETE FROM meta;"
        )
        _ensure_schema(conn)


class IndexBusy(Exception):
    pass


class IndexLock:
    """Lets only one process at a time run a full index update.

    Uses an operating system file lock, so it is released automatically if the
    process holding it exits or crashes.
    """

    def __init__(self, conn: sqlite3.Connection):
        row = conn.execute("PRAGMA database_list").fetchone()
        db_file = row[2] if row and row[2] else None
        self.path = Path(db_file + ".lock") if db_file else None
        self._f = None

    def __enter__(self) -> "IndexLock":
        if self.path is None:  # in-memory database: nothing to share
            return self
        f = open(self.path, "a+b")
        try:
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise IndexBusy("Another program, such as Sound Tagger or another Claude Code window, "
                            "is already updating the index. Searches still work meanwhile.") from None
        self._f = f
        return self

    def __exit__(self, *exc) -> None:
        if self._f is not None:
            try:
                self._f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self._f.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self._f.close()
            self._f = None


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def folder_of(library: str, relpath: str) -> str:
    """Folder path for a sound: 'lib:' for the library root, else 'lib:ui/click'."""
    head, _, _ = relpath.rpartition("/")
    return f"{library}:{head}"


def parent_folder(folder: str) -> str:
    """Parent of 'lib:ui/click' is 'lib:ui'; of 'lib:ui' is 'lib:'; of 'lib:' is ''."""
    lib, _, rel = folder.partition(":")
    if not rel:
        return ""
    head, _, _ = rel.rpartition("/")
    return f"{lib}:{head}"


def folder_name(folder: str) -> str:
    lib, _, rel = folder.partition(":")
    return rel.rpartition("/")[2] if rel else lib


def rebuild_folders(conn: sqlite3.Connection, libraries: list[str]) -> None:
    direct: dict[str, int] = {}
    for row in conn.execute("SELECT folder, COUNT(*) AS n FROM sounds GROUP BY folder"):
        direct[row["folder"]] = row["n"]

    total: dict[str, int] = {f"{lib}:": 0 for lib in libraries}
    for folder, n in direct.items():
        f = folder
        while f:
            total[f] = total.get(f, 0) + n
            f = parent_folder(f)

    conn.execute("DELETE FROM folders")
    conn.executemany(
        "INSERT INTO folders (path, parent, name, direct_count, total_count) VALUES (?, ?, ?, ?, ?)",
        [(f, parent_folder(f), folder_name(f), direct.get(f, 0), t) for f, t in total.items()],
    )
