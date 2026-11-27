"""MCP server: a thin layer that exposes the Explorer as tools over stdio."""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import __version__
from .config import Config, ConfigError, load_config
from .index import IndexBusy, connect
from .player import PlaybackError, Player
from .query import Explorer, QueryError
from .export import export as export_sounds
from .export import split_sound
from .scanner import scan

log = logging.getLogger(__name__)

INSTRUCTIONS = (
    "Browse and search local sound libraries without listing whole folders. "
    "Start with sound_tree to see categories, then sound_search with filters such as "
    "max_duration and channels. Refer to sounds by #id. Results are paged: only ask for "
    "the next page if the current one has nothing suitable."
)
PLAY_INSTRUCTIONS = (
    " sound_play plays a sound on the user's speakers: play one candidate, then ask the user "
    "what they think before playing the next, and record useful verdicts with sound_admin action tag."
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


class State:
    def __init__(self, config_path: str | None = None):
        self.config_path = config_path
        self.config: Config | None = None
        self.config_error: str | None = None
        self.scan_lock = threading.Lock()
        self.scanning = False
        self.last_scan_summary = ""
        self.player: Player | None = None
        self.reload()

    def reload(self) -> None:
        try:
            self.config = load_config(self.config_path)
            self.config_error = None
            self.player = Player(self.config.playback_volume, self.config.playback_max_seconds)
        except ConfigError as e:
            self.config, self.config_error = None, str(e)

    def reindex(self, full: bool = False) -> str:
        if self.config is None:
            raise QueryError(self.config_error or "No config loaded.")
        with self.scan_lock:
            self.scanning = True
            try:
                conn = connect(self.config.index_path)
                try:
                    self.last_scan_summary = scan(conn, self.config, full=full).summary()
                except IndexBusy as e:
                    return str(e)
                finally:
                    conn.close()
            finally:
                self.scanning = False
        return self.last_scan_summary

    def start_background_reindex(self) -> None:
        def run() -> None:
            try:
                log.info(self.reindex())
            except Exception:
                log.exception("Background reindex failed")

        if self.config is not None:
            self.scanning = True
            threading.Thread(target=run, name="sound-explorer-reindex", daemon=True).start()

    @contextmanager
    def explorer(self):
        if self.config is None:
            raise QueryError(self.config_error or "No config loaded.")
        conn = connect(self.config.index_path)
        try:
            ex = Explorer(self.config, conn)
            if self.scanning and conn.execute("SELECT 1 FROM sounds LIMIT 1").fetchone() is None:
                raise QueryError("The sound index is being built for the first time. Try again in a few seconds.")
            yield ex
        finally:
            conn.close()


def _run(state: State, fn) -> str:
    """Runs a query and turns expected problems into plain text answers."""
    try:
        with state.explorer() as ex:
            return fn(ex)
    except (QueryError, ValueError) as e:
        return f"Error: {e}"


def build_server(state: State) -> MCPServer:
    playback = state.config is not None and state.config.playback_enabled
    mcp = MCPServer("sound-explorer", version=__version__,
                    instructions=INSTRUCTIONS + (PLAY_INSTRUCTIONS if playback else ""))

    @mcp.tool(annotations=READ_ONLY, structured_output=False)
    def sound_tree(path: str = "", depth: int = 2, page: int = 1) -> str:
        """Folder structure with sound counts per folder. Never lists files.

        path: folder to start at, like "lib:footsteps"; empty for all libraries.
        depth: folder levels to show, 1 to 4.
        """
        return _run(state, lambda ex: ex.tree(path, depth, page))

    @mcp.tool(annotations=READ_ONLY, structured_output=False)
    def sound_ls(path: str, page: int = 1, page_size: int | None = None,
                 sort: str = "name", filter: str | None = None) -> str:
        """List one folder a page at a time: subfolders with counts first, then sounds.

        path: like "lib:footsteps/wood". sort: name, duration, size or newest.
        filter: file name pattern such as "*run*".
        """
        return _run(state, lambda ex: ex.ls(path, page, page_size, sort, filter))

    @mcp.tool(annotations=READ_ONLY, structured_output=False)
    def sound_search(query: str = "", in_path: str | None = None, tags: list[str] | str | None = None,
                     ext: list[str] | str | None = None, min_duration: float | None = None,
                     max_duration: float | None = None, channels: str | None = None,
                     loop: bool | None = None, sort: str = "relevance", page: int = 1,
                     page_size: int | None = None) -> str:
        """Ranked search over names, tags, descriptions and folders, with filters.

        query: words (all must match), "quoted phrase", a OR b, -exclude, prefix*,
          or field:word with field tag, name, path or desc.
        in_path: limit to a folder. tags: all must be present. ext: like ["wav", "ogg"].
        min_duration, max_duration: seconds. channels: mono or stereo.
        sort: relevance, duration, name or newest.
        """
        return _run(state, lambda ex: ex.search(query, in_path, tags, ext, min_duration, max_duration,
                                                channels, loop, sort, page, page_size))

    @mcp.tool(annotations=READ_ONLY, structured_output=False)
    def sound_info(ids: list[str] | str) -> str:
        """Full details for up to 10 sounds: format, tags, description, license and absolute path.

        ids: ids like "#412" or paths like "lib:ui/click/click_soft_01.wav".
        """
        return _run(state, lambda ex: ex.info(ids))

    if playback:
        @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False), structured_output=False)
        def sound_play(id: str = "", stop: bool = False) -> str:
            """Play one sound on the user's speakers so they can judge it, or stop=true to stop.

            Returns at once. Long sounds play only their first seconds.
            """
            player = state.player
            if player is None:
                return "Error: no config loaded."
            if stop or not id:
                return "Stopped." if player.stop() else "Nothing was playing."

            def go(ex: Explorer) -> str:
                row = ex.resolve_sound(id)
                path = ex.abs_path(row)
                if not path.is_file():
                    raise QueryError(f"The file for #{row['id']} is missing. Run sound_admin action reindex.")
                try:
                    info = player.play(path)
                except PlaybackError as e:
                    raise QueryError(str(e)) from e
                what = f"#{row['id']} {row['library']}:{row['relpath']}"
                if info.capped_at is not None:
                    return f"Playing the first {info.capped_at:g}s of {what}, which is {info.seconds:.1f}s long."
                return f"Playing {what}, {info.seconds:.2f}s."

            return _run(state, go)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
              structured_output=False)
    def sound_export(ids: list[str] | str, dest: str | None = None, rename: str | None = None,
                     keep_structure: bool = False, overwrite: bool = False, remember: bool = False) -> str:
        """Copy sounds into a project folder and update its sounds_credits.txt.

        dest: absolute folder path, such as the project's sounds folder. Omit to use the default.
        remember: true makes dest the default for later exports.
        rename: pattern with {name}, {n}, {ext}, {id}, such as "menu_{n}".
        keep_structure: recreate the library subfolders under dest. Existing files are skipped unless overwrite.
        """
        return _run(state, lambda ex: export_sounds(ex, ids, dest, rename, keep_structure, overwrite, remember))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
              structured_output=False)
    def sound_split(id: str, action: str = "list", sounds: list[int] | str | None = None, dest: str | None = None,
                    rename: str | None = None, threshold_db: float = -45.0, min_silence: float = 0.3,
                    overwrite: bool = False, remember: bool = False) -> str:
        """Find the separate sounds inside one file, split at silence, as in packs with several takes per file.

        action: list (default) shows each sound's start and length; play plays sound number `sounds`;
          export saves the chosen sounds (all if omitted) as separate files in dest, like sound_export.
        sounds: numbers from the list, such as [2] or "1-3, 5".
        rename: default "{name}_{n}". threshold_db and min_silence tune the splitting.
        """
        player = state.player if playback else None
        return _run(state, lambda ex: split_sound(ex, player, id, action, sounds, dest, rename,
                                                  threshold_db, min_silence, overwrite, remember))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
              structured_output=False)
    def sound_admin(action: str, full: bool = False, ids: list[str] | str | None = None,
                    add: list[str] | str | None = None, remove: list[str] | str | None = None,
                    description: str | None = None) -> str:
        """Maintenance. action is one of:
        reindex: rescan changed files; full=true rebuilds everything.
        stats: counts, formats, missing licenses.
        libraries: configured folders.
        tag: for ids, add or remove tags and optionally set a description, saved in the sound's tag file.
        """
        action = action.strip().lower()
        if action == "reindex":
            state.reload()
            try:
                return state.reindex(full=full)
            except QueryError as e:
                return f"Error: {e}"
        if action == "stats":
            return _run(state, lambda ex: ex.stats())
        if action == "libraries":
            return _run(state, lambda ex: ex.libraries())
        if action == "tag":
            # No scan lock here: a long background reindex commits often, and SQLite's
            # busy timeout lets this small one-folder update slot in between.
            return _run(state, lambda ex: ex.tag(ids, add, remove, description))
        return "Error: action must be reindex, stats, libraries or tag."

    return mcp


def serve(config_path: str | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="sound-explorer: %(message)s")  # stderr, not stdout
    state = State(config_path)
    if state.config_error:
        log.warning(state.config_error)
    elif state.config.reindex_on_start:
        state.start_background_reindex()
    build_server(state).run("stdio")
