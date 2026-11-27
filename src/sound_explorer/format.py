"""Compact text output: one line per sound, paging lines, and the size cap."""

from __future__ import annotations

import math
import sqlite3


def duration(ms: int | None) -> str:
    if ms is None:
        return "?s"
    s = ms / 1000
    if s < 10:
        return f"{s:.2f}s"
    if s < 60:
        return f"{s:.1f}s"
    m, sec = divmod(round(s), 60)
    if m < 60:
        return f"{m}m{sec:02d}s"
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m"


def channels(n: int | None) -> str:
    return {None: "?ch", 1: "mono", 2: "stereo"}.get(n, f"{n}ch")


def rate(hz: int | None) -> str:
    if not hz:
        return "?k"
    return f"{hz // 1000}k" if hz % 1000 < 100 or hz >= 20000 else f"{hz / 1000:.1f}k"


def size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} GB"


def tag_list(tags: str, limit: int = 5) -> str:
    items = [t for t in (x.strip() for x in tags.split(",")) if t]
    if len(items) > limit:
        return ", ".join(items[:limit]) + f" +{len(items) - limit} more"
    return ", ".join(items)


def sound_line(row: sqlite3.Row, full_path: bool = True, note: str = "") -> str:
    where = f"{row['library']}:{row['relpath']}" if full_path else row["filename"]
    if row["unreadable"]:
        props = "unreadable"
    elif not row["probed"]:
        props = "not measured yet"
    else:
        props = f"{duration(row['duration_ms'])} {channels(row['channels'])} {rate(row['sample_rate'])}"
    if row["loop"]:
        props += " loop"
    line = f"#{row['id']} {where}  {props}"
    tags = tag_list(row["tags"])
    if tags:
        line += f"  {tags}"
    if note:
        line += f"  ({note})"
    return line


def page_bounds(total: int, page: int, page_size: int) -> tuple[int, int]:
    """Returns (page_count, offset). Raises ValueError for a page past the end."""
    pages = max(1, math.ceil(total / page_size))
    if page < 1:
        raise ValueError("page starts at 1.")
    if page > pages:
        raise ValueError(f"Page {page} is past the end. There {'is' if pages == 1 else 'are'} {pages} page{'s' * (pages != 1)}.")
    return pages, (page - 1) * page_size


def page_text(total: int, page: int, pages: int, offset: int, shown: int, noun: str) -> str:
    noun_s = noun if total == 1 else noun + ("es" if noun.endswith(("ch", "sh", "s", "x")) else "s")
    if pages == 1:
        return f"{total:,} {noun_s}."
    return f"Page {page} of {pages}, {total:,} {noun_s}, showing {offset + 1:,} to {offset + shown:,}."


def render(header: str, lines: list[str], page: int, pages: int, max_chars: int, first_item: int = 1) -> str:
    """Joins header, lines and the paging hint, cutting lines at the size cap."""
    footer = f"More: call again with page={page + 1}." if page < pages else ""
    budget = max_chars - len(header) - len(footer) - 200
    kept: list[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        kept.append(line)
        used += len(line) + 1
    out = [header, *kept]
    if len(kept) < len(lines):
        last = first_item + len(kept) - 1
        out.append(
            f"Output size limit reached: stopped after item {last:,}, {len(lines) - len(kept)} lines of this page "
            f"not shown. Use page_size={max(1, len(kept))} or less to see every item."
        )
    if footer:
        out.append(footer)
    return "\n".join(out)
