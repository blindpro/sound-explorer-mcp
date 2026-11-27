# How search works

The goal is that one `sound_search` call does what would otherwise take several rounds of `find`, `grep` and reading long listings.

## Why it beats grep

1. Grep matches characters in file names. It does not know that `footstep_grass_03.wav` is short and mono, or that a sound in `impacts/metal` is a metal impact even when its file name is `hit_07.wav`.
2. Grep returns every match, unranked and unpaged.
3. Grep finds nothing if you search whoosh and the file says swoosh, or if you type foostep.

Sound Explorer searches the name, the folder path, the tags and the description together, ranks the results, and filters on the audio properties stored in the index.

## What gets searched

Each sound is indexed under these fields, from strongest to weakest weight:

1. Tags, from tag files and from Claude or you adding them with `sound_admin`.
2. Name words. The file name is split on underscores, dashes, spaces, camel case and digits, so `UI_ClickSoft-01` gives the words ui, click and soft.
3. Description, free text from tag files.
4. Path words. Folder names are split the same way, so a file in `impacts/metal/heavy` matches impact, metal and heavy.

Words are lowercased and stemmed, so steps matches step, and running matches run.

## Query syntax

1. Plain words must all match: `metal door slam`.
2. Quotes match a phrase: `"door slam"`.
3. OR matches either word: `click OR tick`.
4. A minus sign excludes a word: `explosion -distant`.
5. A trailing star matches a prefix: `foot*`.
6. A field prefix searches one field: `tag:loop`, `name:hit`, `path:ambience`.

Anything that is not valid syntax is treated as plain words, so a malformed query still works.

## Ranking

1. Results are scored with FTS5's BM25, using the field weights above.
2. Small boosts are added when the query word is the whole file name word rather than part of a longer word, and when the match is a real word rather than a synonym or a fuzzy match.
3. Ties are broken by shorter path, then by id, so ordering is stable across pages.

## Synonyms

A built-in synonym file, `synonyms.toml`, groups common sound words. A few examples:

1. whoosh, swoosh, swish and woosh.
2. click, tick and tap.
3. hit, impact, punch, thud and smack.
4. step, footstep and footfall.
5. explosion, blast and boom.
6. ambience, ambient, atmosphere, atmos and room tone.
7. ui, menu, interface and gui.
8. gun, gunshot, shot, firearm and weapon.
9. soft, gentle, quiet and subtle.

Synonym matches rank below exact matches, and the result line says which synonym matched, so Claude can tell why a sound appeared. You can add your own groups in `sound_explorer.toml`. Synonyms can be turned off per search with `exact` set to true.

## Typo tolerance

If a query returns fewer than five results, each query word that matched nothing is compared against the index's vocabulary using rapidfuzz. Close matches, such as foostep to footstep, are added to the search and reported in the header, for example `Also searched: footstep (for foostep)`. Fuzzy matching only runs when needed, so normal searches stay fast and exact.

## Filters

Filters are applied in SQL before ranking, so they are exact and cheap.

1. `in_path` limits results to a folder and everything below it.
2. `tags` requires every listed tag.
3. `ext` limits results to file formats.
4. `min_duration` and `max_duration` take seconds. This is the most useful filter for games: UI sounds under 0.3 seconds, or ambience loops over 30 seconds.
5. `channels` takes mono or stereo. Audio games often want mono sounds for 3D positioning.
6. `loop` keeps only sounds tagged or named as loops.

Search with only filters and no query is allowed. For example, every mono sound under 0.5 seconds in `lib:ui`, sorted by duration.

## Empty results

When nothing matches, the response:

1. Says no sounds matched.
2. Reports what each filter did, such as `query matched 140, channels mono left 0`.
3. Suggests at most three next steps, such as dropping a filter, a spelling correction or a nearby folder.

This lets Claude adjust in one step instead of guessing.

## Performance target

Any search over a 100,000 sound index should return in under 50 milliseconds on a normal machine. SQLite FTS5 handles this comfortably.
