# Roadmap

## Version 0.1, the core, done

1. Project skeleton with uv, the MCP SDK and pytest.
2. Config loading.
3. Scanner and index: metadata, path words, tag files, incremental reindex.
4. `sound_tree`, `sound_ls` and `sound_info` with paging and the output budget.
5. `sound_search` with FTS5, field weights, filters and helpful empty results.
6. Command line interface.
7. Tested end to end over stdio with an MCP client.

## Version 0.2, listening and tagging, done

1. `sound_play` with a time cap, volume scaling and fade out, off by default.
2. `sound_admin` action `tag`, so Claude can save your verdicts.
3. Sound Tagger, the screen reader friendly wx program for tags, descriptions and folder information.
4. Faster scanning for very large libraries: parallel header reads, cheap directory listings, periodic commits and progress reports.
5. M4A and WavPack files are indexed.
6. Single folder refreshes after a tag change.

## Version 0.3, pulling sounds into projects, done

1. `sound_export` with an absolute or remembered destination, renaming, folder structure and a credits file.
2. `sound_split` to find, play and save the separate takes inside one file, split at silence.

## Version 0.4, better search

1. Synonyms, such as whoosh and swoosh, with your own groups in the config.
2. Typo tolerance with rapidfuzz.
3. Format conversion on export.
4. `sound_similar` based on tags, names and duration.
5. `sound_admin` action `untagged`.
6. Splitting files in Sound Tagger too, with each take in the sounds list.
7. Playback of M4A and WavPack, probably by decoding with ffmpeg when it is installed.

## Version 0.5, a curated library

1. Starting taxonomy for a curated library.
2. Import tool that proposes a category and a new name for every file in a new pack, shows the plan a page at a time, and applies it only after approval.
3. License warnings in stats.

## Later ideas

1. Audio analysis at index time: loudness, silence at the start, brightness and a simple fingerprint, for filters like loud or quiet and for better similar sound matching.
2. Automatic tagging with a local audio classifier model, for packs with useless file names.
3. Duplicate detection across libraries.
4. Favorites and collections Claude can export in one call.
5. An MCP resource exposing the folder list, so Claude can read it without a tool call.
6. A Claude Code skill teaching the best workflow: tree, then filtered search, then play, then export.
