"""Tree, ls, search, info and stats over the index. Every method returns finished text."""

from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import format as fmt
from . import metafile
from .config import MAX_PAGE_SIZE, Config
from .index import FTS_WEIGHTS, get_meta
from .scanner import meta_for_folder, scan, split_words


class QueryError(ValueError):
    """A problem with the request, reported to the caller as plain text."""


FIELD_COLUMNS = {
    "tag": "tags", "tags": "tags",
    "name": "name",
    "path": "pathw", "folder": "pathw",
    "desc": "descr", "description": "descr",
}

SORTS_LS = {
    "name": "filename COLLATE NOCASE, id",
    "duration": "duration_ms IS NULL, duration_ms, id",
    "size": "size_bytes, id",
    "newest": "mtime DESC, id",
}


@dataclass
class ParsedQuery:
    groups: list[list[str]] = field(default_factory=list)  # AND of ORs of FTS clauses
    negatives: list[str] = field(default_factory=list)
    clause_words: dict[str, str] = field(default_factory=dict)  # FTS clause to the text the user typed

    @property
    def match(self) -> str | None:
        if not self.groups:
            return None
        return " AND ".join(g[0] if len(g) == 1 else "(" + " OR ".join(g) + ")" for g in self.groups)

    @property
    def negative_match(self) -> str | None:
        return " OR ".join(self.negatives) if self.negatives else None


_TOKEN = re.compile(r'-?(?:\w+:)?"[^"]*"?|\S+')


def _quote(word: str) -> str:
    return '"' + word.replace('"', '""') + '"'


def parse_query(text: str) -> ParsedQuery:
    """Turns user search text into FTS5 clauses. Never raises: bad syntax becomes plain words."""
    pq = ParsedQuery()
    pending_or = False
    for tok in _TOKEN.findall(text or ""):
        if tok in ("OR", "|"):
            pending_or = bool(pq.groups)
            continue
        original = tok
        neg = tok.startswith("-") and len(tok) > 1
        if neg:
            tok = tok[1:]
        column = None
        m = re.match(r"(\w+):(.+)", tok)
        if m and m.group(1).lower() in FIELD_COLUMNS:
            column, tok = FIELD_COLUMNS[m.group(1).lower()], m.group(2)
        prefix = tok.endswith("*")
        tok = tok.rstrip("*")
        is_phrase = tok.startswith('"')
        words = split_words(tok.strip('"'))
        if not words:
            continue
        if is_phrase:
            clause = _quote(" ".join(words))
            if prefix:
                clause += "*"
        else:
            parts = [_quote(w) for w in words]
            if prefix:
                parts[-1] += "*"
            clause = parts[0] if len(parts) == 1 else "(" + " AND ".join(parts) + ")"
        if column:
            clause = f"{column} : {clause}" if clause.startswith("(") else f"{column} : ({clause})"
        pq.clause_words[clause] = original.lstrip("-")
        if neg:
            pq.negatives.append(clause)
            pending_or = False
        elif pending_or:
            pq.groups[-1].append(clause)
            pending_or = False
        else:
            pq.groups.append([clause])
    return pq


class Explorer:
    def __init__(self, config: Config, conn: sqlite3.Connection):
        self.config = config
        self.conn = conn

    # ---------- shared helpers ----------

    def _page_size(self, page_size: int | None) -> int:
        if page_size is None:
            return self.config.page_size
        return max(1, min(MAX_PAGE_SIZE, int(page_size)))

    def _render(self, header: str, lines: list[str], page: int, pages: int, first: int = 1) -> str:
        return fmt.render(header, lines, page, pages, self.config.max_output_chars, first)

    def resolve_folder(self, path: str | None) -> str:
        """Returns '' for all libraries, 'lib:' for a library root, or 'lib:ui/click'."""
        p = (path or "").strip().replace("\\", "/").strip("/")
        if p in ("", "*", "/", "."):
            return ""
        lib_names = [lib.name for lib in self.config.libraries]
        if ":" in p:
            lib, _, rel = p.partition(":")
            if lib not in lib_names:
                raise QueryError(f"No library named {lib!r}. Libraries: {', '.join(lib_names)}.")
        else:
            first, _, rest = p.partition("/")
            if first in lib_names:
                lib, rel = first, rest
            elif len(lib_names) == 1:
                lib, rel = lib_names[0], p
            else:
                raise QueryError(
                    f"Say which library {p!r} is in, for example {lib_names[0]}:{p}. "
                    f"Libraries: {', '.join(lib_names)}."
                )
        folder = f"{lib}:{rel.strip('/')}"
        if self.conn.execute("SELECT 1 FROM folders WHERE path = ?", (folder,)).fetchone() is None:
            last = rel.strip("/").rpartition("/")[2]
            hint = ""
            if last:
                rows = self.conn.execute(
                    "SELECT path FROM folders WHERE name LIKE ? ORDER BY total_count DESC LIMIT 3",
                    (f"%{last}%",),
                ).fetchall()
                if rows:
                    hint = " Did you mean: " + ", ".join(r["path"] for r in rows) + "?"
            raise QueryError(f"No folder {folder} in the index.{hint}")
        return folder

    def resolve_sound(self, ref: str | int) -> sqlite3.Row:
        r = str(ref).strip()
        m = re.fullmatch(r"#?(\d+)", r)
        if m:
            row = self.conn.execute("SELECT * FROM sounds WHERE id = ?", (int(m.group(1)),)).fetchone()
            if row is None:
                raise QueryError(f"No sound with id #{m.group(1)}.")
            return row
        p = r.replace("\\", "/").strip("/")
        lib_names = [lib.name for lib in self.config.libraries]
        if ":" in p:
            lib, _, rel = p.partition(":")
            row = self.conn.execute(
                "SELECT * FROM sounds WHERE library = ? AND relpath = ?", (lib, rel.strip("/"))
            ).fetchone()
            if row:
                return row
        else:
            first, _, rest = p.partition("/")
            if first in lib_names:
                row = self.conn.execute(
                    "SELECT * FROM sounds WHERE library = ? AND relpath = ?", (first, rest)
                ).fetchone()
                if row:
                    return row
            rows = self.conn.execute(
                "SELECT * FROM sounds WHERE relpath = ? OR filename = ? COLLATE NOCASE LIMIT 2", (p, p)
            ).fetchall()
            if len(rows) == 1:
                return rows[0]
            if len(rows) > 1:
                raise QueryError(f"{p!r} matches more than one sound. Use its id or full path.")
        raise QueryError(f"No sound {r!r} in the index.")

    # ---------- tree ----------

    def tree(self, path: str | None = None, depth: int = 2, page: int = 1, page_size: int | None = None) -> str:
        start = self.resolve_folder(path)
        depth = max(1, min(4, int(depth)))
        size = self._page_size(page_size or 50)
        if start:
            rows = self.conn.execute(
                "SELECT path, parent, name, total_count FROM folders WHERE path = ? OR path LIKE ? ESCAPE '\\'",
                (start, _like_prefix(start)),
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT path, parent, name, total_count FROM folders").fetchall()
        children: dict[str, list[sqlite3.Row]] = {}
        for r in rows:
            children.setdefault(r["parent"], []).append(r)
        for kids in children.values():
            kids.sort(key=lambda r: r["name"].lower())

        lines: list[str] = []

        def walk(folder: str, level: int) -> None:
            if level > depth:
                return
            for kid in children.get(folder, []):
                lines.append("  " * level + f"{kid['name']}  {kid['total_count']:,}")
                walk(kid["path"], level + 1)

        walk(start, 1)
        if start:
            total = next((r["total_count"] for r in rows if r["path"] == start), 0)
            title = start
        else:
            total = sum(r["total_count"] for r in rows if r["parent"] == "")
            title = "All libraries"
        if not lines:
            return f"{title}  {total:,} sounds. No subfolders."
        pages, offset = fmt.page_bounds(len(lines), page, size)
        chunk = lines[offset:offset + size]
        header = f"{title}  {total:,} sounds"
        if pages > 1:
            header += ". " + fmt.page_text(len(lines), page, pages, offset, len(chunk), "folder line")
        return self._render(header, chunk, page, pages, offset + 1)

    # ---------- ls ----------

    def ls(self, path: str | None = None, page: int = 1, page_size: int | None = None,
           sort: str = "name", filter: str | None = None) -> str:
        folder = self.resolve_folder(path)
        size = self._page_size(page_size)
        order = SORTS_LS.get(sort)
        if order is None:
            raise QueryError(f"sort must be one of: {', '.join(SORTS_LS)}.")
        pattern = None
        if filter:
            pattern = filter.lower()
            if not any(c in pattern for c in "*?["):
                pattern = f"*{pattern}*"

        dir_sql = "SELECT path, name, total_count FROM folders WHERE parent = ?"
        dir_args: list = [folder]
        file_where = "folder = ?"
        file_args: list = [folder]
        if pattern:
            dir_sql += " AND lower(name) GLOB ?"
            dir_args.append(pattern)
            file_where += " AND lower(filename) GLOB ?"
            file_args.append(pattern)
        dirs = self.conn.execute(dir_sql + " ORDER BY name COLLATE NOCASE", dir_args).fetchall()
        n_files = self.conn.execute(f"SELECT COUNT(*) FROM sounds WHERE {file_where}", file_args).fetchone()[0]
        total = len(dirs) + n_files
        title = folder or "All libraries"
        if total == 0:
            return f"{title}  empty." if not pattern else f"{title}  nothing matches {filter!r}."
        pages, offset = fmt.page_bounds(total, page, size)

        lines = [f"[dir] {d['name']}  {d['total_count']:,}" for d in dirs[offset:offset + size]]
        file_offset = max(0, offset - len(dirs))
        need = size - len(lines)
        if need > 0 and n_files:
            rows = self.conn.execute(
                f"SELECT * FROM sounds WHERE {file_where} ORDER BY {order} LIMIT ? OFFSET ?",
                (*file_args, need, file_offset),
            ).fetchall()
            lines += [fmt.sound_line(r, full_path=False) for r in rows]

        counts = []
        if dirs:
            counts.append(f"{len(dirs):,} folder{'s' * (len(dirs) != 1)}")
        counts.append(f"{n_files:,} sound{'s' * (n_files != 1)}")
        if pages == 1:
            header = f"{title}  {' and '.join(counts)}."
        else:
            header = (f"{title}  Page {page} of {pages}, {' and '.join(counts)}, "
                      f"showing {offset + 1:,} to {offset + len(lines):,}.")
        if pattern:
            header += f" Filter {filter!r}."
        return self._render(header, lines, page, pages, offset + 1)

    # ---------- search ----------

    def search(self, query: str | None = None, in_path: str | None = None, tags: list[str] | None = None,
               ext: list[str] | None = None, min_duration: float | None = None,
               max_duration: float | None = None, channels: str | None = None, loop: bool | None = None,
               sort: str = "relevance", page: int = 1, page_size: int | None = None) -> str:
        size = self._page_size(page_size)
        pq = parse_query(query or "")
        filters = self._search_filters(in_path, tags, ext, min_duration, max_duration, channels, loop)
        if pq.match is None and not pq.negatives and not filters:
            raise QueryError("Give a query, at least one filter, or both.")

        sorts = {
            "relevance": "score, length(s.relpath), s.id" if pq.match else "s.library, s.relpath",
            "duration": "s.duration_ms IS NULL, s.duration_ms, s.id",
            "name": "s.filename COLLATE NOCASE, s.id",
            "newest": "s.mtime DESC, s.id",
        }
        order = sorts.get(sort)
        if order is None:
            raise QueryError(f"sort must be one of: {', '.join(sorts)}.")

        from_sql, where, args = self._search_sql(pq, filters)
        total = self.conn.execute(f"SELECT COUNT(*) {from_sql} WHERE {where}", args).fetchone()[0]
        description = self._describe_search(query, filters)
        if total == 0:
            return self._explain_empty(description, pq, filters) + self._unmeasured_note(
                min_duration, max_duration, channels)

        pages, offset = fmt.page_bounds(total, page, size)
        rows = self._fetch(pq, from_sql, where, args, order, size, offset)
        lines = [fmt.sound_line(r) for r in rows]
        header = f"{description}. " + fmt.page_text(total, page, pages, offset, len(lines), "match")
        header += self._unmeasured_note(min_duration, max_duration, channels)
        return self._render(header, lines, page, pages, offset + 1)

    def _unmeasured_note(self, min_duration, max_duration, channels) -> str:
        if min_duration is None and max_duration is None and not channels:
            return ""
        n = self.conn.execute("SELECT COUNT(*) FROM sounds WHERE probed = 0").fetchone()[0]
        if not n:
            return ""
        return f" {n:,} sounds are not measured yet, so the length and channel filters leave them out."

    def search_rows(self, query: str, limit: int = 500) -> tuple[int, list[sqlite3.Row]]:
        """Plain ranked search for the GUI: (total matches, first rows)."""
        pq = parse_query(query)
        if pq.match is None and not pq.negatives:
            return 0, []
        from_sql, where, args = self._search_sql(pq, [])
        total = self.conn.execute(f"SELECT COUNT(*) {from_sql} WHERE {where}", args).fetchone()[0]
        order = "score, length(s.relpath), s.id" if pq.match else "s.library, s.relpath"
        return total, self._fetch(pq, from_sql, where, args, order, limit, 0)

    def _fetch(self, pq, from_sql, where, args, order, limit, offset) -> list[sqlite3.Row]:
        score = f"bm25(sounds_fts, {', '.join(str(w) for w in FTS_WEIGHTS)})" if pq.match else "0"
        return self.conn.execute(
            f"SELECT s.*, {score} AS score {from_sql} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()

    def _search_filters(self, in_path, tags, ext, min_duration, max_duration, channels, loop) -> list[tuple]:
        """Each filter is (label, sql, args)."""
        out: list[tuple] = []
        if in_path:
            folder = self.resolve_folder(in_path)
            if folder:
                if folder.endswith(":"):
                    out.append((f"in {folder}", "s.library = ?", [folder[:-1]]))
                else:
                    out.append((f"in {folder}", "(s.folder = ? OR s.folder LIKE ? ESCAPE '\\')",
                                [folder, _like_prefix(folder)]))
        for tag in _as_list(tags):
            t = tag.strip().lower()
            if t:
                out.append((f"tag {t}", "(', ' || s.tags || ',') LIKE ? ESCAPE '\\'", [f"%, {_like_escape(t)},%"]))
        exts = [e.strip().lower().lstrip(".") for e in _as_list(ext) if e.strip()]
        if exts:
            out.append((" or ".join(exts), f"s.ext IN ({','.join('?' * len(exts))})", exts))
        if min_duration is not None:
            out.append((f"min {min_duration:g}s", "s.duration_ms >= ?", [round(float(min_duration) * 1000)]))
        if max_duration is not None:
            out.append((f"max {max_duration:g}s", "s.duration_ms <= ?", [round(float(max_duration) * 1000)]))
        if channels:
            c = str(channels).strip().lower()
            n = {"mono": 1, "stereo": 2}.get(c)
            if n is None:
                if not c.isdigit():
                    raise QueryError("channels must be mono, stereo or a number.")
                n = int(c)
            out.append((fmt.channels(n), "s.channels = ?", [n]))
        if loop is not None:
            out.append(("loops only" if loop else "no loops", "s.loop = ?", [int(bool(loop))]))
        return out

    @staticmethod
    def _search_sql(pq: ParsedQuery, filters: list[tuple], match: str | None = "default") -> tuple[str, str, list]:
        m = pq.match if match == "default" else match
        args: list = []
        if m:
            from_sql = "FROM sounds_fts JOIN sounds s ON s.id = sounds_fts.rowid"
            where = ["sounds_fts MATCH ?"]
            args.append(m)
        else:
            from_sql = "FROM sounds s"
            where = []
        if pq.negative_match:
            where.append("s.id NOT IN (SELECT rowid FROM sounds_fts WHERE sounds_fts MATCH ?)")
            args.append(pq.negative_match)
        for _, sql, a in filters:
            where.append(sql)
            args.extend(a)
        return from_sql, " AND ".join(where) or "1", args

    @staticmethod
    def _describe_search(query: str | None, filters: list[tuple]) -> str:
        text = f'Search "{query.strip()}"' if query and query.strip() else "Search"
        if filters:
            text += " " + ", ".join(label for label, _, _ in filters)
        return text

    def _count(self, pq: ParsedQuery, filters: list[tuple], match: str | None = "default") -> int:
        from_sql, where, args = self._search_sql(pq, filters, match)
        return self.conn.execute(f"SELECT COUNT(*) {from_sql} WHERE {where}", args).fetchone()[0]

    def _explain_empty(self, description: str, pq: ParsedQuery, filters: list[tuple]) -> str:
        out = [f"{description}. No sounds matched."]
        no_filters: list[tuple] = []
        query_count = self._count(pq, no_filters)
        if pq.match or pq.negatives:
            if query_count == 0:
                dead = [pq.clause_words.get(c, c) for g in pq.groups for c in g
                        if self._count(ParsedQuery(groups=[[c]]), no_filters) == 0]
                if dead:
                    out.append("No sound in any library matches: " + ", ".join(dead) + ".")
                out.append("Try fewer or broader words, a trailing * for prefix matching, or sound_tree to see the categories.")
                return "\n".join(out)
            steps = [f"the query matched {query_count:,}"]
        else:
            steps = []
        applied: list[tuple] = []
        for f in filters:
            applied.append(f)
            n = self._count(pq, applied)
            steps.append(f"{f[0]} left {n:,}")
            if n == 0:
                out.append(", ".join(steps) + ".")
                out.append(f"Loosen or drop the {f[0]!r} filter.")
                break
        return "\n".join(out)

    # ---------- info ----------

    def info(self, ids: list[str | int]) -> str:
        refs = _as_list(ids)
        if not refs:
            raise QueryError("Give at least one id or path.")
        if len(refs) > 10:
            raise QueryError("At most 10 sounds per call.")
        blocks = []
        for ref in refs:
            try:
                r = self.resolve_sound(ref)
            except QueryError as e:
                blocks.append(str(e))
                continue
            lib = self.config.library(r["library"])
            lines = [f"#{r['id']} {r['library']}:{r['relpath']}"]
            if r["unreadable"]:
                lines.append(f"  could not read audio header, {fmt.size(r['size_bytes'])}, {r['ext']}")
            elif not r["probed"]:
                lines.append(f"  length and format not measured yet, {fmt.size(r['size_bytes'])}, {r['ext']}")
            else:
                bits = f", {r['bit_depth']} bit" if r["bit_depth"] else ""
                secs = f"{r['duration_ms'] / 1000:.3f}s" if r["duration_ms"] is not None else "unknown length"
                lines.append(
                    f"  {secs}, {fmt.channels(r['channels'])}, {r['sample_rate'] or '?'} Hz{bits}, "
                    f"{fmt.size(r['size_bytes'])}, {r['ext']}" + (", loop" if r["loop"] else "")
                )
            rel_dir = r["folder"].partition(":")[2]
            if rel_dir:
                lines.append(f"  category {' / '.join(rel_dir.split('/'))}")
            if r["tags"]:
                lines.append(f"  tags {r['tags']}")
            if r["description"]:
                lines.append(f"  description {r['description']}")
            credit = ", ".join(x for x in (
                r["source"], f"license {r['license']}" if r["license"] else "", r["url"]) if x)
            lines.append(f"  {credit}" if credit else "  no source or license recorded")
            if lib:
                lines.append(f"  absolute path {lib.path.joinpath(*r['relpath'].split('/'))}")
            blocks.append("\n".join(lines))
        return "\n".join(blocks)

    def abs_path(self, row: sqlite3.Row) -> Path:
        lib = self.config.library(row["library"])
        if lib is None:
            raise QueryError(f"Library {row['library']!r} is no longer configured.")
        return lib.path.joinpath(*row["relpath"].split("/"))

    # ---------- tagging ----------

    def tag(self, ids, add=None, remove=None, description: str | None = None) -> str:
        """Edits per-sound tags and descriptions in each sound's own folder tag file."""
        refs = _as_list(ids)
        if not refs:
            raise QueryError("Give at least one id or path.")
        if len(refs) > 100:
            raise QueryError("At most 100 sounds per call.")
        add_tags = metafile.parse_tags(",".join(_as_list(add)))
        remove_tags = metafile.parse_tags(",".join(_as_list(remove)))
        if not add_tags and not remove_tags and description is None:
            raise QueryError("Give tags to add or remove, or a description.")

        lines: list[str] = []
        touched: dict[tuple[str, str], list[int]] = {}
        for ref in refs:
            try:
                r = self.resolve_sound(ref)
                lib = self.config.library(r["library"])
                if lib is None:
                    raise QueryError(f"Library {r['library']!r} is no longer configured.")
            except QueryError as e:
                lines.append(str(e))
                continue
            rel_dir = r["relpath"].rpartition("/")[0]
            folder = lib.path.joinpath(*rel_dir.split("/")) if rel_dir else lib.path
            meta = meta_for_folder(lib.path, rel_dir)
            entry = metafile.get_file_entry(folder, r["filename"]) or dict(meta.files.get(r["filename"].lower(), {}))
            tags = metafile.parse_tags(",".join(_as_list(entry.get("tags"))))
            tags += [t for t in add_tags if t not in tags]
            kept = [t for t in remove_tags if t in meta.tags]
            tags = [t for t in tags if t not in remove_tags]
            entry["tags"] = tags
            if description is not None:
                entry["description"] = description.strip()
            try:
                metafile.set_file_entry(folder, r["filename"], entry)
            except OSError as e:
                lines.append(f"#{r['id']}: could not write the tag file: {e}")
                continue
            touched.setdefault((r["library"], rel_dir), []).append(r["id"])
            if kept:
                lines.append(f"#{r['id']}: kept {', '.join(kept)}, which come from a folder tag file.")

        for (lib_name, rel_dir) in touched:
            scan(self.conn, self.config, only=(lib_name, rel_dir), recursive=False)
        for sound_ids in touched.values():
            for sid in sound_ids:
                row = self.conn.execute("SELECT * FROM sounds WHERE id = ?", (sid,)).fetchone()
                if row:
                    desc = f", description: {row['description']}" if row["description"] else ""
                    lines.append(f"#{sid} tags now: {row['tags'] or 'none'}{desc}")
        return "\n".join(lines)

    # ---------- admin ----------

    def stats(self) -> str:
        c = self.conn
        total, dur, unreadable, unlicensed = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(duration_ms), 0), COALESCE(SUM(unreadable), 0), "
            "COALESCE(SUM(license = ''), 0) FROM sounds"
        ).fetchone()
        lines = [f"{total:,} sounds, {fmt.duration(dur)} of audio in total."]
        for lib in self.config.libraries:
            n = c.execute("SELECT total_count FROM folders WHERE path = ?", (f"{lib.name}:",)).fetchone()
            cats = c.execute(
                "SELECT name, total_count FROM folders WHERE parent = ? ORDER BY total_count DESC LIMIT 20",
                (f"{lib.name}:",),
            ).fetchall()
            line = f"{lib.name}: {(n[0] if n else 0):,} sounds"
            if cats:
                line += ". Largest folders: " + ", ".join(f"{r['name']} {r['total_count']:,}" for r in cats)
            lines.append(line + ".")
        fmts = c.execute("SELECT ext, COUNT(*) AS n FROM sounds GROUP BY ext ORDER BY n DESC").fetchall()
        if fmts:
            lines.append("Formats: " + ", ".join(f"{r['ext']} {r['n']:,}" for r in fmts) + ".")
        waiting = c.execute("SELECT COUNT(*) FROM sounds WHERE probed = 0").fetchone()[0]
        if waiting:
            lines.append(f"{waiting:,} sounds are still waiting to have their length and format measured.")
        if unreadable:
            lines.append(f"{unreadable:,} sound{'s' * (unreadable != 1)} could not be read and {'is' if unreadable == 1 else 'are'} indexed by name only.")
        if unlicensed:
            lines.append(f"{unlicensed:,} sounds have no license recorded. Add a _meta.toml with source and license.")
        last = get_meta(c, "last_scan")
        if last:
            lines.append("Last indexed " + time.strftime("%Y-%m-%d %H:%M", time.localtime(float(last))) + ".")
        return "\n".join(lines)

    def libraries(self) -> str:
        lines = []
        for lib in self.config.libraries:
            n = self.conn.execute("SELECT total_count FROM folders WHERE path = ?", (f"{lib.name}:",)).fetchone()
            state = "ok" if lib.path.is_dir() else "folder missing"
            lines.append(f"{lib.name}: {lib.path}, {(n[0] if n else 0):,} sounds, {state}.")
        return "\n".join(lines)


def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _like_prefix(folder: str) -> str:
    """LIKE pattern for everything below a folder. 'lib:' becomes 'lib:%', 'lib:ui' becomes 'lib:ui/%'."""
    return _like_escape(folder) + ("%" if folder.endswith(":") else "/%")


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [v for v in str(value).split(",")]
