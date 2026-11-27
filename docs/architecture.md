# Architecture

## Overview

Sound Explorer is a single Python process that Claude Code starts on demand. It talks MCP over stdio, so it opens no network port and nothing outside your machine can reach it.

Its parts, from the bottom up:

1. Libraries are the folders on disk that hold the sound files. There can be several, for example the bundled library plus your own downloads folder.
2. The scanner walks each library, reads each file's audio metadata and tag files, and writes rows into the index.
3. The index is one SQLite file, `index.db`, kept in this folder and ignored by git. It holds a `sounds` table, an FTS5 full text table for search, and a `folders` table with precomputed counts.
4. The query layer turns tool calls into SQL, applies ranking, synonyms and fuzzy fallback, and returns plain Python results.
5. The formatter turns results into compact text lines and enforces the paging and size limits.
6. The MCP layer is a thin wrapper around the SDK's `MCPServer` class that exposes the tools and nothing else. Tools are registered with `structured_output=False`, so each answer is sent once as plain text rather than twice as text plus JSON.

Keeping the query layer separate from MCP means the same functions also power a small command line interface (`sound-explorer search ...`), which is useful for testing and for you to use directly in a terminal.

## Source layout

1. `src/sound_explorer/server.py` holds the MCP tool definitions.
2. `src/sound_explorer/cli.py` holds the command line entry point: `serve`, `index`, `search`, `ls`, `stats`.
3. `src/sound_explorer/config.py` loads `sound_explorer.toml`.
4. `src/sound_explorer/scanner.py` walks folders and reads metadata.
5. `src/sound_explorer/index.py` holds the SQLite schema and write paths.
6. `src/sound_explorer/query.py` holds search, ls, tree and similar.
7. `src/sound_explorer/format.py` holds the line formatting, paging and size budget.
8. `src/sound_explorer/metafile.py` reads and writes `_meta.toml` tag files.
9. `src/sound_explorer/player.py` streams one sound at a time to the default output device.
10. `src/sound_explorer/gui.py` is Sound Tagger.
11. `src/sound_explorer/synonyms.toml` will hold the built-in sound word synonyms.
12. `tests/` holds pytest tests with a small fixture library of tiny generated WAV files and a fake audio device.

The tool descriptions and schemas cost roughly 1,200 tokens per Claude Code session, a little less when playback is off.

## Playback

The player opens the file with soundfile and streams it to a sounddevice output stream in blocks of 2048 frames from a background thread, so nothing is loaded whole into memory and the caller never waits. Each block is scaled by the volume setting. A stop flag is checked between blocks, and stopping aborts the stream at once. When a time cap applies, the last 30 milliseconds are faded out. The MCP server and Sound Tagger each have their own player. The server's is capped at `playback_max_seconds`, and Sound Tagger's has no cap.

## Tagging

Both Sound Tagger and the `tag` action write per-sound entries into the `_meta.toml` in the sound's own folder. If a parent folder's tag file already had an entry for that sound, through a relative path, the entry is copied down and edited, so nothing is lost and the nearest entry wins. After writing, only that folder is rescanned, without reading any audio headers, so the change reaches the index in a fraction of a second. Saving folder information rescans that folder and everything below it, in the background in Sound Tagger.

## Configuration

The config file is `sound_explorer.toml` in this folder. A different path can be given with the `SOUND_EXPLORER_CONFIG` environment variable. The example file `sound_explorer.example.toml` shows every option.

Key settings:

1. `libraries` is a list of named roots, each with a name and a path. Names become path prefixes, so a sound in the bundled library shows as `lib:ui/click/click_soft_01.wav`.
2. `page_size` is the default results per page. The default is 25 and the hard maximum is 100.
3. `max_output_chars` is the hard cap on any single tool response. The default is 6000 characters, roughly 1500 tokens.
4. `extensions` lists the file types to index. The default is wav, ogg, flac, mp3, opus, aiff, aif, m4a and wv.
5. `index_path` sets where the index database lives. The default is `index.db` next to the config. Environment variables work, so `%LOCALAPPDATA%/sound_explorer/index.db` keeps it out of a synced folder such as OneDrive, which would otherwise keep uploading it.
6. `playback_enabled`, `playback_max_seconds` and `playback_volume` control the `sound_play` tool. Playback is off by default.
7. `reindex_on_start` makes the server check for changes each time it starts. The default is true.
8. `export_dir` is the default folder for `sound_export` when Claude gives none. A default set by Claude with `remember=true` is stored in the index and takes priority.

## The index

Table `sounds`, one row per file:

1. `id` is a short integer, shown as `#412`, and is the cheapest way for Claude to refer back to a sound.
2. `library` and `relpath` give where the file lives.
3. `category` is the first folder level, `subcategory` is the second.
4. `name` is the file name without its extension.
5. `ext`, `duration_ms`, `channels`, `sample_rate`, `bit_depth` and `size_bytes` come from the audio header.
6. `tags` holds tags from tag files plus tags derived from the path and name.
7. `description` is optional free text from tag files.
8. `loop` is a flag taken from the tags or from the word loop in the name.
9. `source` and `license` are inherited from the pack's tag file.
10. `mtime` lets the scanner skip unchanged files.

Table `sounds_fts` is an FTS5 table over name, tags, path words and description, with separate column weights so a match in the name or tags counts more than a match in a folder name.

Table `folders` holds each folder's path, how many sounds it holds directly, and how many in total including subfolders. This makes `sound_tree` and the folder lines in `sound_ls` instant, with no disk walk.

### Indexing

Indexing runs in two passes, because on a large library on a slow drive, opening each file is what takes the time.

1. The listing pass walks the folders with `os.scandir` and adds every new or changed sound by name, folder, size and date. On Windows the size and date come with the directory listing, so this pass never opens a sound file. A quarter of a million sounds are listed in minutes, and name, folder, tag and description search works as soon as it ends.
2. The measuring pass then opens each new or changed file to read its duration, channels, sample rate and bit depth. It works in folder order, eight files at a time, and commits every 256 sounds. If it is interrupted, the next run carries on with the sounds still marked as not measured.
3. WAV and FLAC headers are read by small built-in readers that only read the first bytes of the file and never jump to the end. Other formats, and compressed WAV files, go through soundfile, then mutagen.
4. Until a sound is measured, results show it as not measured yet, and length or channel filters leave it out. Search results say how many sounds that affects.
5. Incremental reindexing compares modification times and sizes, so unchanged files are never opened again. Rows for deleted files are removed.
6. Folders whose names start with a dot are skipped, as are the Windows recycle bin and System Volume Information.
7. When `reindex_on_start` is true, the default, the server runs an incremental reindex in a background thread every time it starts. Queries keep working on the old index while that happens. On the very first run, before any sounds are indexed, tools answer that the index is being built.
8. Files that fail to parse are still indexed by name and path, with an `unreadable` flag, so they are never silently missing.

## Paging model

Every tool that can return more than a handful of items is paged.

1. Requests take `page`, starting at 1, and `page_size`.
2. Every response starts with one header line, such as `Page 2 of 12, 287 matches, showing 26 to 50.`
3. Every response that is not the last page ends with a hint line, such as `More: call again with page=3.`
4. Ordering is always stable. Ties are broken by id, so page 3 never repeats items from page 2.

Page numbers were chosen over opaque cursors because they cost fewer tokens, Claude can jump straight to a page, and you can read them aloud and understand them.

## Output budget

Saving context is the whole point, so the formatter enforces these rules on every response:

1. Each sound is one line: id, path, duration, channels and rate, then up to five tags. For example: `#412 lib:ui/click/click_soft_01.wav  0.12s mono 44k  soft, click, ui, short`.
2. Responses are plain text, not JSON. JSON keys repeated on every row roughly double the token cost.
3. If a page would exceed `max_output_chars`, it is cut at a line boundary and the header says how many lines were dropped and suggests a smaller page size.
4. Long tag lists are truncated with a count, such as `+6 more`. `sound_info` shows everything.
5. Library roots are printed as short names, never as full Windows paths.

## Tool count and schema cost

Claude Code loads every MCP tool's name, description and parameter schema into context in every session. More tools means more permanent overhead. So the server exposes eight tools with short descriptions, and rarely used actions such as reindex, stats and tag editing are grouped into one `sound_admin` tool with an `action` parameter.

## Safety

1. The server only reads inside configured library roots. Any path that resolves outside them is rejected.
2. `sound_export` writes only to the destination folder it is given, never overwrites unless allowed, and never deletes anything.
3. `sound_play` is off by default. When on, it plays one sound at a time, stops any sound already playing, caps playback at 10 seconds and caps volume at a configured level, so a mistake cannot blast your speakers or hijack your screen reader's audio for long.
4. Nothing leaves your machine. There are no network calls.
