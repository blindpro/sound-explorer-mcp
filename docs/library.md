# The bundled sound library

The server can ship with its own large, categorized library that every Claude Code project can search and export from. This page covers how to organize it so search works well.

## Where it lives

The library lives in a `library` folder, by default next to this repo or anywhere set in the config. It is added to the config as the library named `lib`.

Audio files are not committed to this git repo. Thousands of binary files would make the repo huge and slow, and git keeps every old version forever. Instead there are three options, in order of preference:

1. Keep the library in a separate folder outside the repo, and back it up on its own, for example with OneDrive. This is the simplest option and the default.
2. Keep it in a separate git repo using Git LFS, if you want versioning and sharing.
3. Commit only the tag files (`_meta.toml`) to this repo, so the categorization is versioned even though the audio is not.

The repo's `.gitignore` excludes common audio formats and the `library` folder for this reason.

## Folder layout

The layout is two levels: category, then subcategory. A third level is allowed for large groups. Folder names are lowercase, with underscores and no spaces.

Starting categories, each with example subcategories:

1. `ui`: click, confirm, cancel, error, notification, open_close, typing, scroll.
2. `footsteps`: concrete, grass, gravel, metal, sand, snow, water, wood, carpet, mud.
3. `movement`: jump, land, cloth, swim, climb, body_fall.
4. `impacts`: metal, wood, stone, glass, flesh, plastic, generic.
5. `weapons`: guns, melee, bows, reloads, shells, explosions.
6. `doors`: open, close, creak, lock, slam, sliding.
7. `ambience`: city, forest, cave, indoor, ocean, wind, crowd, room_tone.
8. `nature`: birds, insects, water, fire, thunder, rain.
9. `vehicles`: car, engine, horn, train, aircraft, boat.
10. `machines`: motors, electrical, computers, alarms, clocks.
11. `creatures`: animals, monsters, insects.
12. `voice`: grunts, screams, laughs, effort, words, numbers, letters.
13. `magic`: spells, power_ups, teleports, shields.
14. `game`: pickups, coins, level_up, game_over, menus, countdown, stingers.
15. `music`: loops, stingers, jingles.
16. `misc`: anything that has not been sorted yet.

The `ui`, `game` and `voice` categories matter most for audio games, so expect those to grow sub-folders such as `voice/numbers/en`.

## File names

File names are lowercase words joined by underscores, from general to specific, ending in a two digit take number:

`<thing>_<material or variant>_<quality>_<nn>.<ext>`

Examples:

1. `step_grass_soft_01.wav`
2. `door_wood_creak_slow_02.ogg`
3. `click_plastic_soft_01.wav`
4. `rain_heavy_loop_01.ogg`

Rules:

1. Every word in the name is searchable, so pick words a person would actually search for.
2. Put `loop` in the name of every seamless loop.
3. Takes of the same sound share a name and differ only by number. That is what makes `sound_similar` find the variations.
4. Never rename files to say where they came from. Source goes in the tag file.

## Tag files

Each folder may hold a `_meta.toml` file. Settings at the top apply to every sound in the folder, and to subfolders unless they override them. Per file sections add tags or descriptions to single sounds.

Example `library/ui/click/_meta.toml`:

```toml
source = "Kenney UI Audio"
license = "CC0"
url = "https://kenney.nl/assets/ui-audio"
tags = ["ui", "menu"]

[files."click_soft_01.wav"]
tags = ["soft", "select"]
description = "Soft plastic click, good for menu movement."

[files."click_hard_01.wav"]
tags = ["hard", "confirm"]
```

A file section can also name a sound in a subfolder by its path relative to the tag file, such as `[files."click/click_soft_01.wav"]` in `library/ui/_meta.toml`. That way one tag file can cover a whole pack. Folder level tags add up as you go down: a sound in `ui/click` gets the tags from `ui/_meta.toml` plus any from `ui/click/_meta.toml`. Source, license and url are replaced by the nearest tag file that sets them.

Tag files are plain text, so they diff cleanly in git and you can edit them by hand. The `sound_admin` tag action writes to these same files.

## Licensing

Only add sounds you have the rights to use. Every pack folder should have a `_meta.toml` with `source` and `license`. `sound_admin stats` warns about sounds that have no license, and `sound_export` writes a credits file listing source and license for everything it copies into a project, so attribution for licenses such as CC BY is never lost.

## Importing new packs

Until an import tool exists (see roadmap.md), the process is:

1. Drop the new pack into `library/misc/<pack_name>`.
2. Add a `_meta.toml` with source and license.
3. Ask Claude to look at it with `sound_ls` and `sound_info`, propose where each file belongs, and move and rename the files following the rules above.
4. Run `sound_admin` with action `reindex`.
