# Sound Tagger

Sound Tagger is a small program for going through your sounds by ear and writing down what they are. What you enter is saved in `_meta.toml` tag files next to the sounds, and the index is updated straight away, so Claude can find sounds by your words the next time it searches.

You never have to tag anything. Every sound is already searchable by its file and folder names. Tagging is for making the sounds you care about easy to find.

## Starting it

Run `uv run sound-tagger` in the Sound Explorer folder. You can also make a desktop shortcut to that command.

If there is no `sound_explorer.toml` yet, Sound Tagger asks you to choose your sound folder and writes the config for you. If the index is empty, it offers to build it. You can keep working while the index builds, and a message box tells you when it is done. The status bar shows the progress, first while sounds are listed and then while they are measured. Sounds that are not measured yet say so in the sounds list instead of giving their length.

## The window

The controls, in Tab order:

1. Search box, Alt+S. Type words and press Enter. Results replace the sound list and focus moves there. Press Enter on an empty search box to go back to browsing folders.
2. Folders tree, Alt+R. One top item per library. Right arrow opens a folder, left arrow closes it. Each folder says how many sounds are in it and below it.
3. Sounds list, Alt+N. Its label says which folder or search you are looking at and how many sounds there are. Each item reads the file name, length, mono or stereo, the word loop if it loops, and its description if it has one.
4. Tags for this sound, Alt+T. Words separated by commas, such as `menu, soft, select`.
5. Description, Alt+D. A sentence in your own words, such as `Soft wooden knock, good for a door in a quiet room`.
6. Loop check box, Alt+L. Check it if the sound repeats seamlessly. Sounds with the word loop in their name are checked already.
7. Play, Stop and Save sound buttons.
8. Sound details, Alt+E. A read only box with the length, format, sample rate, the tags inherited from folders, license and the full path. Use the arrow keys to read it.
9. Folder information: source, Alt+U; license, Alt+C; web address, Alt+W; folder tags, Alt+G; and the Save folder information button, Alt+I. These apply to every sound in the selected folder and in its subfolders.

## Keys

1. Space or Enter in the sounds list plays the selected sound.
2. Ctrl+P plays the selected sound from anywhere.
3. Escape stops playback.
4. Ctrl+Shift+A turns on playing each sound as you arrow to it. This is the fastest way to audition a folder.
5. Ctrl+N jumps to the next sound in the list with no description.
6. Ctrl+S saves the current sound. Moving to another sound, folder or search also saves it, so you rarely need this.
7. Ctrl+Shift+S saves the folder information.
8. Ctrl+F goes to the search box, Ctrl+1 to the folders, Ctrl+2 to the sounds list.
9. Ctrl+R updates the index after you add, move or delete sound files.
10. F1 lists these keys.

Status messages such as "Saved" and indexing progress go to the status bar. With NVDA, read the status bar with NVDA+End. With JAWS, use Insert+Page Down.

## A good workflow

1. Pick a pack in the folders tree and give it a source and license in the folder information. This covers every sound in the pack.
2. Add folder tags that describe the whole folder, such as `door, wood` on a folder of wooden door sounds.
3. Move to the sounds list, turn on Ctrl+Shift+A, and arrow through the sounds.
4. When a sound stands out, Tab to Tags and Description, write what it is good for, and arrow on. It saves by itself.
5. Ctrl+N brings you to the next sound you have not described.

## Where the data goes

Each sound's tags and description are written to the `_meta.toml` file in that sound's own folder. Folder information is written to the selected folder's `_meta.toml`. These are plain text files, described in docs/library.md, so you can also read or edit them in any text editor. Sound Tagger keeps any settings it does not know about, but comments you type into a tag file by hand are not kept when Sound Tagger saves it.

Playback in Sound Tagger has no time limit. Escape stops it. The volume comes from `playback_volume` in the config.
