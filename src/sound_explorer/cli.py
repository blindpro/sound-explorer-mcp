"""Command line interface. The same queries the MCP tools use, for testing and direct use."""

from __future__ import annotations

import argparse
import sys

from .config import ConfigError, load_config
from .index import IndexBusy, connect
from .query import Explorer, QueryError
from .scanner import scan


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sound-explorer", description="Paged browsing and search of sound libraries.")
    p.add_argument("--config", help="path to sound_explorer.toml")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("serve", help="run the MCP server over stdio (Claude Code starts this)")

    s = sub.add_parser("index", help="scan libraries and update the index")
    s.add_argument("--full", action="store_true", help="rebuild from scratch")

    s = sub.add_parser("tree", help="folder structure with counts")
    s.add_argument("path", nargs="?", default="")
    s.add_argument("--depth", type=int, default=2)
    s.add_argument("--page", type=int, default=1)

    s = sub.add_parser("ls", help="list one folder, paged")
    s.add_argument("path", nargs="?", default="")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int)
    s.add_argument("--sort", default="name")
    s.add_argument("--filter")

    s = sub.add_parser("search", help="ranked search with filters")
    s.add_argument("query", nargs="*")
    s.add_argument("--in", dest="in_path")
    s.add_argument("--tag", action="append", dest="tags")
    s.add_argument("--ext", action="append")
    s.add_argument("--min", type=float, dest="min_duration")
    s.add_argument("--max", type=float, dest="max_duration")
    s.add_argument("--channels")
    s.add_argument("--loop", action=argparse.BooleanOptionalAction, default=None)
    s.add_argument("--sort", default="relevance")
    s.add_argument("--page", type=int, default=1)
    s.add_argument("--page-size", type=int)

    s = sub.add_parser("info", help="full details for sounds")
    s.add_argument("ids", nargs="+")

    s = sub.add_parser("play", help="play a sound and wait until it ends")
    s.add_argument("id")
    s.add_argument("--full", action="store_true", help="play the whole sound, not just the first seconds")

    s = sub.add_parser("tag", help="add or remove tags, or set a description")
    s.add_argument("ids", nargs="+")
    s.add_argument("--add", action="append")
    s.add_argument("--remove", action="append")
    s.add_argument("--description")

    s = sub.add_parser("export", help="copy sounds into a project folder")
    s.add_argument("ids", nargs="+")
    s.add_argument("--dest")
    s.add_argument("--rename")
    s.add_argument("--keep-structure", action="store_true")
    s.add_argument("--overwrite", action="store_true")
    s.add_argument("--remember", action="store_true", help="make --dest the default")

    s = sub.add_parser("split", help="list, play or save the separate sounds inside one file")
    s.add_argument("id")
    s.add_argument("action", nargs="?", default="list", choices=["list", "play", "export"])
    s.add_argument("--sounds", help="numbers such as 2 or 1-3,5; all if omitted")
    s.add_argument("--dest")
    s.add_argument("--rename")
    s.add_argument("--threshold-db", type=float, default=-45.0)
    s.add_argument("--min-silence", type=float, default=0.3)
    s.add_argument("--overwrite", action="store_true")
    s.add_argument("--remember", action="store_true")

    sub.add_parser("stats", help="index statistics")
    sub.add_parser("libraries", help="configured libraries")
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)

    if args.command == "serve":
        from .server import serve
        serve(args.config)
        return 0

    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2

    conn = connect(config.index_path)
    try:
        if args.command == "index":
            def progress(report, where):
                if report.phase == "measuring":
                    msg = f"Measuring: {report.measured:,} of {report.to_measure:,} done"
                else:
                    msg = f"Listing: {report.seen:,} sounds found, now in {where.rpartition('/')[0] or '.'}"
                print(msg, file=sys.stderr, flush=True)
            print(scan(conn, config, full=args.full, progress=progress).summary())
            return 0
        ex = Explorer(config, conn)
        if args.command == "tree":
            out = ex.tree(args.path, args.depth, args.page)
        elif args.command == "ls":
            out = ex.ls(args.path, args.page, args.page_size, args.sort, args.filter)
        elif args.command == "search":
            out = ex.search(" ".join(args.query), args.in_path, args.tags, args.ext, args.min_duration,
                            args.max_duration, args.channels, args.loop, args.sort, args.page, args.page_size)
        elif args.command == "info":
            out = ex.info(args.ids)
        elif args.command == "play":
            from .player import PlaybackError, Player
            row = ex.resolve_sound(args.id)
            player = Player(config.playback_volume, None if args.full else config.playback_max_seconds)
            try:
                info = player.play(ex.abs_path(row))
            except PlaybackError as e:
                raise QueryError(str(e)) from e
            print(f"Playing #{row['id']} {row['library']}:{row['relpath']}, {info.seconds:.2f}s.")
            try:
                player.wait()
            except KeyboardInterrupt:
                player.stop()
            return 0
        elif args.command == "tag":
            out = ex.tag(args.ids, args.add, args.remove, args.description)
        elif args.command == "export":
            from .export import export
            out = export(ex, args.ids, args.dest, args.rename, args.keep_structure, args.overwrite, args.remember)
        elif args.command == "split":
            from .export import split_sound
            from .player import Player
            player = Player(config.playback_volume, None) if args.action == "play" else None
            out = split_sound(ex, player, args.id, args.action, args.sounds, args.dest, args.rename,
                              args.threshold_db, args.min_silence, args.overwrite, args.remember)
            print(out)
            if player is not None:
                try:
                    player.wait()
                except KeyboardInterrupt:
                    player.stop()
            return 0
        elif args.command == "stats":
            out = ex.stats()
        else:
            out = ex.libraries()
        print(out)
        return 0
    except (QueryError, ValueError, IndexBusy) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
