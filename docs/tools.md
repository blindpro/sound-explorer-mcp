# Tool reference

Every tool returns plain text. Sounds can be referred to by id, such as `412` or `#412`, or by path, such as `lib:ui/click/click_soft_01.wav`. Paging rules are described in architecture.md.

## sound_tree

Shows the folder structure with counts and never lists files. This is the cheap first look at a library.

Parameters:

1. `path`, optional, defaults to all libraries. It names the folder to start from, such as `lib:footsteps`.
2. `depth`, optional, defaults to 2, maximum 4. It sets how many folder levels to show.

Example output:

```
lib:footsteps  1,284 sounds
  concrete  212
  grass  188
  gravel  160
  metal  141
  snow  97
  wood  301
  water  185
7 folders.
```

Large trees are paged like everything else, 50 folder lines per page, using a `page` parameter.

## sound_ls

Lists one folder, like `ls`, but paged. Subfolders come first with their counts, then sounds.

Parameters:

1. `path`, required. It names the folder to list, such as `lib:footsteps/wood`.
2. `page`, optional, defaults to 1.
3. `page_size`, optional, defaults to 25, maximum 100.
4. `sort`, optional. One of `name`, `duration`, `size` or `newest`. Defaults to `name`.
5. `filter`, optional. It is a simple name pattern such as `*run*`.

Example output:

```
lib:footsteps/wood  Page 1 of 13, 301 sounds, showing 1 to 25.
[dir] boots  88
[dir] bare  64
#2201 step_wood_hollow_01.wav  0.31s mono 44k  hollow, wood, step
#2202 step_wood_hollow_02.wav  0.29s mono 44k  hollow, wood, step
...
More: call again with page=2.
```

## sound_search

Ranked search with filters. It is described fully in search.md.

Parameters:

1. `query`, optional if filters are given. It holds the search words and supports quoted phrases, OR, a minus sign to exclude a word, and a trailing star for prefix matching.
2. `in_path`, optional. It limits the search to a folder, such as `lib:ui`.
3. `tags`, optional. It is a list of tags that must all be present.
4. `ext`, optional. It is a list of formats, such as `wav, ogg`.
5. `min_duration` and `max_duration`, optional, in seconds.
6. `channels`, optional. Either `mono` or `stereo`.
7. `loop`, optional. True or false.
8. `sort`, optional. One of `relevance`, `duration`, `name` or `newest`. Defaults to `relevance`.
9. `page` and `page_size`, as in `sound_ls`.

Example call: query `soft click`, in_path `lib:ui`, max_duration 0.3, channels mono.

Example output:

```
Search "soft click" in lib:ui, max 0.3s, mono. Page 1 of 3, 61 matches.
#412 lib:ui/click/click_soft_01.wav  0.12s mono 44k  soft, click, short
#418 lib:ui/click/tick_gentle_03.wav  0.09s mono 44k  gentle, tick  (synonym: soft~gentle, click~tick)
...
More: call again with page=2.
```

When a search finds nothing, the response says so, says which filter removed the most results, and offers up to three suggestions such as a corrected spelling or a looser filter. It does not dump unrelated sounds.

## sound_info

Full details for one or more sounds, up to 10 per call.

Parameters:

1. `ids`, required. It holds ids or paths.

Example output:

```
#412 lib:ui/click/click_soft_01.wav
  duration 0.124s, mono, 44100 Hz, 16 bit, 10.9 KB, wav
  category ui / click
  tags soft, click, short, menu, select, ui
  description Soft plastic click, good for menu movement.
  source Kenney UI Audio, license CC0
  absolute path C:\Sounds\library\ui\click\click_soft_01.wav
```

The absolute path is only shown here, so Claude can hand it to other tools when needed.

## sound_similar

Finds sounds similar to a given one. It starts with shared tags, the same folder and similar names, and narrows by similar duration and channel count. A later version may compare the audio itself; see roadmap.md.

Parameters:

1. `id`, required.
2. `same_folder`, optional. True keeps results to the same folder.
3. `page` and `page_size`.

The main use is variations, for example finding the other footstep takes after Claude finds one good one.

## sound_export

Copies sounds into a project folder. This is how Claude Code pulls sounds from the server's library into your game.

Parameters:

1. `ids`, required. Up to 200 ids or paths.
2. `dest`, optional. An absolute folder path, usually the current project's sounds folder, such as `D:/Projects/my_game/sounds/ui`. It must be absolute because the server does not run in your project folder. Missing folders are created.
3. `remember`, optional. True makes dest the default, so later exports can leave dest out. The default is kept in the index, so it lasts across sessions until it is changed.
4. `rename`, optional. A pattern for new file names, using `{name}` for the original name without its extension, `{n}` for the position in the ids list starting at 1, `{id}` and `{ext}`. The extension is added if the pattern leaves it out, so `menu_{n}` gives menu_1.wav, menu_2.wav and so on. With more than one sound, the pattern must contain `{n}`, `{name}` or `{id}`.
5. `keep_structure`, optional. True recreates the library subfolders under dest.
6. `overwrite`, optional. Defaults to false. Existing files are skipped and reported unless it is true.

When dest is left out, the folder used is the one last saved with `remember`, otherwise `export_dir` from the config. If neither is set, the tool asks for a dest.

Example output:

```
Exported 2 of 2 to D:\Projects\my_game\sounds\ui. Sources and licenses are listed in sounds_credits.txt.
  #412 click_soft_01.wav -> menu_1.wav
  #418 tick_gentle_03.wav -> menu_2.wav
```

Export writes or updates a `sounds_credits.txt` in dest, with one line per exported file giving its source, license, web address and the library path it came from. Earlier lines are kept, so the file builds up as you export more. Files are copied, never moved, and nothing in the libraries is changed. Converting formats on export is planned.

## sound_split

Many commercial packs, Boom Library among them, put several takes of a sound in one file with silence between them. This tool finds the separate sounds in a file and lets Claude play or save each one.

Parameters:

1. `id`, required. The sound file.
2. `action`, optional. `list`, the default, `play` or `export`.
3. `sounds`, optional. Which sounds, by their numbers in the list, such as `[2]` or `"1-3, 5"`. For export, leaving it out saves all of them. For play, the first number given is played.
4. `dest`, `remember`, `overwrite`, as in `sound_export`.
5. `rename`, optional. Defaults to `{name}_{n}`, so the third take of `door_slam.flac` becomes `door_slam_3.flac`.
6. `threshold_db`, optional, default -45. Anything quieter counts as silence.
7. `min_silence`, optional, default 0.3 seconds. Gaps shorter than this stay inside one sound. Raise it to keep parts such as a handle clack and its door slam together, lower it to split sounds that are close together.

Sounds shorter than 50 milliseconds are ignored as clicks. Each saved sound has 20 milliseconds of the original kept before and after it, and a 5 millisecond fade at each end so it does not click. Saved files keep the original format and bit depth. MP3, M4A and other formats that cannot be written are saved as WAV. The credits file notes which file and which seconds each part came from. Playback follows the `sound_play` limits and only works when playback is on.

Example output for `list`:

```
#84666 more:boom library/Cinematic Metal Titan/Construction Kit/CTCK IMPACT Door Slam.flac is 20.8s long and has 6 separate sounds, split at 0.3s of silence below -45 dB.
  1: 0.34s to 1.61s, 1.27s long
  2: 3.47s to 4.67s, 1.20s long
  ...
```

## sound_play

Plays a sound on your speakers so you can hear it. It only exists when `playback_enabled` is true in the config. When it exists, the server also tells Claude to play one candidate at a time, ask you what you think, and save useful verdicts with `sound_admin` action `tag`.

Parameters:

1. `id`. The id or path of the sound to play.
2. `stop`, optional. True stops whatever is playing. Calling with no id also stops.

Behavior:

1. One sound plays at a time. Starting another stops the first.
2. Sounds longer than `playback_max_seconds`, 10 by default, only play their beginning, with a short fade out so they do not end in a click.
3. Volume is scaled by `playback_volume`, 0.6 by default.
4. The tool returns at once, so Claude is not blocked while you listen.
5. Files with more than two channels play their first two. M4A and WavPack files cannot be played yet, and the tool says so.

Example output:

```
Playing the first 10s of #8812 packs:doors/wood/door_wood_creak_slow_02.wav, which is 14.2s long.
```

## sound_admin

Rarely used maintenance actions, grouped together to keep tool schema cost down.

Parameters:

1. `action`, required. One of the following:
   1. `reindex` rescans changed files. With `full` set to true it rebuilds everything.
   2. `stats` reports sounds per library and largest folders, formats, total duration, unreadable files and sounds with no license.
   3. `libraries` lists the configured libraries and their status.
   4. `tag` edits up to 100 sounds. It takes `ids`, plus `add` and `remove` as lists of tags, and `description` to set or, with an empty string, clear the description. Changes are written to the `_meta.toml` in each sound's own folder, the same file Sound Tagger writes, and that folder is reindexed at once.
2. Other parameters depend on the action, as listed above.

Tags that come from a folder's tag file cannot be removed from a single sound. The tool says so, and those tags are kept.

Example output for `tag`:

```
#412 tags now: ui, menu, soft, good for menus, description: Soft click, the user's favorite.
```

An `untagged` action, listing sounds with no tags or description, is planned.
