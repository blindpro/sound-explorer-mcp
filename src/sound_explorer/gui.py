"""Sound Tagger: a screen reader friendly wx program for describing and tagging sounds.

It edits the same _meta.toml tag files the scanner reads, and refreshes the index
for each folder it changes, so Claude sees the new descriptions right away.

Only standard native controls are used, each with a visible label and an Alt key,
so NVDA, JAWS and Narrator read everything without extra work.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import wx

from . import format as fmt
from . import metafile
from .config import CONFIG_NAME, REPO_ROOT, Config, ConfigError, find_config_file, load_config
from .index import connect
from .player import PlaybackError, Player
from .query import Explorer, QueryError
from .scanner import meta_for_folder, scan, split_words

APP_NAME = "Sound Tagger"
SEARCH_LIMIT = 500

KEYS_HELP = """Sound Tagger keys

Tab and Shift+Tab move between the controls. Alt plus the underlined letter jumps to a control.

Ctrl+F  go to the search box. Type words and press Enter. Enter on an empty box goes back to folders.
Ctrl+1  go to the folder tree. Right arrow opens a folder.
Ctrl+2  go to the sound list.
Space or Enter in the sound list  play the sound.
Ctrl+P  play the selected sound.
Escape  stop playback.
Ctrl+Shift+A  turn on or off playing each sound as you arrow to it.
Ctrl+N  go to the next sound that has no description.
Ctrl+S  save the sound's tags and description. Moving to another sound also saves.
Ctrl+Shift+S  save the folder information.
Ctrl+R  update the index after adding or removing sound files.
F1  this help."""


def _label(parent, text: str) -> wx.StaticText:
    # The label must be created right before its control: Windows screen readers
    # take a control's name from the static text just before it.
    return wx.StaticText(parent, label=text)


class TaggerFrame(wx.Frame):
    def __init__(self, config: Config):
        super().__init__(None, title=APP_NAME, size=(1000, 760))
        self.config = config
        self.conn = connect(config.index_path)
        self.ex = Explorer(config, self.conn)
        self.player = Player(config.playback_volume, None)
        self.rows: list[sqlite3.Row] = []
        self.current: sqlite3.Row | None = None
        self.current_folder: str | None = None
        self.search_mode = False
        self.dirty = False
        self.folder_dirty = False
        self.loading = False
        self.job: threading.Thread | None = None

        self._build_menu()
        self._build_controls()
        self.CreateStatusBar()
        self.Bind(wx.EVT_CLOSE, self.on_close)
        self.fill_tree()
        if self.conn.execute("SELECT 1 FROM sounds LIMIT 1").fetchone() is None:
            wx.CallAfter(self.offer_first_index)
        else:
            self.status("Ready. Press F1 for keys.")

    # ---------- layout ----------

    def _build_menu(self) -> None:
        bar = wx.MenuBar()
        file_menu = wx.Menu()
        self._item(file_menu, "&Update index\tCtrl+R", lambda e: self.start_index(False))
        self._item(file_menu, "&Rebuild index from scratch", lambda e: self.start_index(True))
        file_menu.AppendSeparator()
        self._item(file_menu, "E&xit", lambda e: self.Close(), wx.ID_EXIT)
        bar.Append(file_menu, "&File")

        actions = wx.Menu()
        self._item(actions, "&Play selected sound\tCtrl+P", lambda e: self.play())
        self._item(actions, "&Stop playback\tEscape", lambda e: self.stop())
        self.autoplay = actions.AppendCheckItem(wx.ID_ANY, "Play each sound when &selected\tCtrl+Shift+A")
        actions.AppendSeparator()
        self._item(actions, "Save sound &tags and description\tCtrl+S", lambda e: self.save_sound())
        self._item(actions, "Save &folder information\tCtrl+Shift+S", lambda e: self.save_folder())
        self._item(actions, "&Next sound without a description\tCtrl+N", lambda e: self.next_undescribed())
        actions.AppendSeparator()
        self._item(actions, "Go to s&earch\tCtrl+F", lambda e: self.search.SetFocus())
        self._item(actions, "Go to f&olders\tCtrl+1", lambda e: self.tree.SetFocus())
        self._item(actions, "Go to so&unds\tCtrl+2", lambda e: self.list.SetFocus())
        bar.Append(actions, "&Actions")

        help_menu = wx.Menu()
        self._item(help_menu, "&Keys\tF1", lambda e: wx.MessageBox(KEYS_HELP, "Keys", parent=self))
        self._item(help_menu, "&About", lambda e: wx.MessageBox(
            f"{APP_NAME}\nDescribe and tag sounds for Sound Explorer.\nIndex: {self.config.index_path}",
            "About", parent=self))
        bar.Append(help_menu, "&Help")
        self.SetMenuBar(bar)

    def _item(self, menu: wx.Menu, text: str, handler, item_id: int = wx.ID_ANY) -> None:
        item = menu.Append(item_id, text)
        self.Bind(wx.EVT_MENU, handler, item)

    def _build_controls(self) -> None:
        p = wx.Panel(self)
        main = wx.BoxSizer(wx.VERTICAL)
        top = wx.BoxSizer(wx.HORIZONTAL)

        left = wx.BoxSizer(wx.VERTICAL)
        left.Add(_label(p, "&Search all sounds, then press Enter:"), 0, wx.LEFT | wx.TOP, 4)
        self.search = wx.TextCtrl(p, style=wx.TE_PROCESS_ENTER)
        self.search.Bind(wx.EVT_TEXT_ENTER, self.on_search)
        left.Add(self.search, 0, wx.EXPAND | wx.ALL, 4)
        left.Add(_label(p, "Folde&rs:"), 0, wx.LEFT, 4)
        self.tree = wx.TreeCtrl(p, style=wx.TR_HIDE_ROOT | wx.TR_HAS_BUTTONS | wx.TR_LINES_AT_ROOT | wx.TR_SINGLE)
        self.tree.Bind(wx.EVT_TREE_ITEM_EXPANDING, self.on_expanding)
        self.tree.Bind(wx.EVT_TREE_SEL_CHANGED, self.on_folder_selected)
        left.Add(self.tree, 1, wx.EXPAND | wx.ALL, 4)
        top.Add(left, 1, wx.EXPAND)

        right = wx.BoxSizer(wx.VERTICAL)
        self.list_label = _label(p, "Sou&nds:")
        right.Add(self.list_label, 0, wx.LEFT | wx.TOP, 4)
        self.list = wx.ListBox(p, style=wx.LB_SINGLE)
        self.list.Bind(wx.EVT_LISTBOX, self.on_sound_selected)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.play())
        self.list.Bind(wx.EVT_KEY_DOWN, self.on_list_key)
        right.Add(self.list, 1, wx.EXPAND | wx.ALL, 4)

        right.Add(_label(p, "&Tags for this sound, separated by commas:"), 0, wx.LEFT, 4)
        self.tags = wx.TextCtrl(p)
        right.Add(self.tags, 0, wx.EXPAND | wx.ALL, 4)
        right.Add(_label(p, "&Description:"), 0, wx.LEFT, 4)
        self.description = wx.TextCtrl(p, style=wx.TE_MULTILINE, size=(-1, 60))
        right.Add(self.description, 0, wx.EXPAND | wx.ALL, 4)
        self.loop = wx.CheckBox(p, label="&Loop, this sound repeats seamlessly")
        right.Add(self.loop, 0, wx.ALL, 4)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        for text, handler in (("&Play", lambda e: self.play()), ("St&op", lambda e: self.stop()),
                              ("Sa&ve sound", lambda e: self.save_sound())):
            b = wx.Button(p, label=text)
            b.Bind(wx.EVT_BUTTON, handler)
            buttons.Add(b, 0, wx.RIGHT, 6)
        right.Add(buttons, 0, wx.ALL, 4)

        right.Add(_label(p, "Sound d&etails:"), 0, wx.LEFT, 4)
        self.details = wx.TextCtrl(p, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP, size=(-1, 110))
        right.Add(self.details, 0, wx.EXPAND | wx.ALL, 4)
        top.Add(right, 2, wx.EXPAND)
        main.Add(top, 1, wx.EXPAND)

        box = wx.StaticBoxSizer(wx.VERTICAL, p, "Folder information, applies to every sound in the folder")
        sb = box.GetStaticBox()
        grid = wx.FlexGridSizer(cols=2, vgap=4, hgap=6)
        grid.AddGrowableCol(1)
        self.f_source = self._field(sb, grid, "Folder so&urce, such as the pack name:")
        self.f_license = self._field(sb, grid, "Folder li&cense, such as CC0:")
        self.f_url = self._field(sb, grid, "Folder &web address:")
        self.f_tags = self._field(sb, grid, "Folder ta&gs, separated by commas:")
        box.Add(grid, 0, wx.EXPAND | wx.ALL, 4)
        save_folder = wx.Button(sb, label="Save folder &information")
        save_folder.Bind(wx.EVT_BUTTON, lambda e: self.save_folder())
        box.Add(save_folder, 0, wx.ALL, 4)
        main.Add(box, 0, wx.EXPAND | wx.ALL, 4)

        for ctrl in (self.tags, self.description):
            ctrl.Bind(wx.EVT_TEXT, self.on_sound_edit)
        self.loop.Bind(wx.EVT_CHECKBOX, self.on_sound_edit)
        for ctrl in (self.f_source, self.f_license, self.f_url, self.f_tags):
            ctrl.Bind(wx.EVT_TEXT, self.on_folder_edit)
        self._enable_sound_fields(False)
        p.SetSizer(main)

    def _field(self, parent, grid, text: str) -> wx.TextCtrl:
        grid.Add(_label(parent, text), 0, wx.ALIGN_CENTER_VERTICAL)
        ctrl = wx.TextCtrl(parent)
        grid.Add(ctrl, 1, wx.EXPAND)
        return ctrl

    def status(self, text: str) -> None:
        self.SetStatusText(text)

    # ---------- folders ----------

    def fill_tree(self) -> None:
        self.tree.DeleteAllItems()
        root = self.tree.AddRoot("Libraries")
        self._add_children(root, "")
        first, _ = self.tree.GetFirstChild(root)
        if first.IsOk():
            self.tree.SelectItem(first)

    def _add_children(self, parent_item, folder: str) -> None:
        rows = self.conn.execute(
            "SELECT f.path, f.name, f.total_count, "
            "EXISTS (SELECT 1 FROM folders c WHERE c.parent = f.path) AS kids "
            "FROM folders f WHERE f.parent = ? ORDER BY f.name COLLATE NOCASE",
            (folder,),
        ).fetchall()
        for r in rows:
            item = self.tree.AppendItem(parent_item, f"{r['name']}, {r['total_count']:,} sounds", data=r["path"])
            if r["kids"]:
                self.tree.AppendItem(item, "loading")  # placeholder so the folder can be opened

    def on_expanding(self, event) -> None:
        item = event.GetItem()
        child, _ = self.tree.GetFirstChild(item)
        if child.IsOk() and self.tree.GetItemData(child) is None:
            self.tree.DeleteChildren(item)
            self._add_children(item, self.tree.GetItemData(item))

    def on_folder_selected(self, event) -> None:
        item = event.GetItem()
        if not item.IsOk():
            return
        folder = self.tree.GetItemData(item)
        if folder is None:
            return
        self.autosave()
        self.search_mode = False
        self.show_folder(folder)

    def show_folder(self, folder: str) -> None:
        self.current_folder = folder
        self.rows = self.conn.execute(
            "SELECT * FROM sounds WHERE folder = ? ORDER BY filename COLLATE NOCASE", (folder,)
        ).fetchall()
        name = folder.partition(":")[2].rpartition("/")[2] or folder
        self.list_label.SetLabel(f"Sou&nds in {name}, {len(self.rows):,}:")
        self._fill_list(full_path=False)
        self.load_folder_fields(folder)

    def _fill_list(self, full_path: bool) -> None:
        self.list.Set([self._row_label(r, full_path) for r in self.rows])
        self.current = None
        self._clear_sound_fields()
        if self.rows:
            self.list.SetSelection(0)
            self.load_sound(self.rows[0])

    @staticmethod
    def _row_label(r: sqlite3.Row, full_path: bool) -> str:
        name = f"{r['library']}:{r['relpath']}" if full_path else r["filename"]
        parts = [name]
        if r["unreadable"]:
            parts.append("unreadable")
        elif not r["probed"]:
            parts.append("not measured yet")
        else:
            parts.append(f"{fmt.duration(r['duration_ms'])} {fmt.channels(r['channels'])}")
        if r["loop"]:
            parts.append("loop")
        if r["description"]:
            parts.append(r["description"])
        return ", ".join(parts)

    # ---------- search ----------

    def on_search(self, event) -> None:
        text = self.search.GetValue().strip()
        self.autosave()
        if not text:
            self.search_mode = False
            if self.current_folder:
                self.show_folder(self.current_folder)
            self.tree.SetFocus()
            return
        total, rows = self.ex.search_rows(text, SEARCH_LIMIT)
        if not rows:
            wx.MessageBox(f"No sounds match {text}.", "Search", parent=self)
            return
        self.search_mode = True
        self.rows = rows
        shown = f", showing the first {len(rows):,}" if total > len(rows) else ""
        self.list_label.SetLabel(f"Sou&nds, {total:,} matches for {text}{shown}:")
        self._fill_list(full_path=True)
        self.status(f"{total:,} matches.")
        self.list.SetFocus()

    # ---------- sounds ----------

    def on_list_key(self, event) -> None:
        key = event.GetKeyCode()
        if key in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.HasAnyModifiers():
            self.play()
        else:
            event.Skip()

    def on_sound_selected(self, event) -> None:
        i = self.list.GetSelection()
        if i == wx.NOT_FOUND or i >= len(self.rows):
            return
        self.autosave()
        self.load_sound(self.rows[i])
        if self.autoplay.IsChecked():
            self.play()

    def _sound_place(self, r: sqlite3.Row) -> tuple[Path, Path, str]:
        """Returns (library root, folder on disk, folder relative to the library)."""
        lib = self.config.library(r["library"])
        if lib is None:
            raise QueryError(f"Library {r['library']} is not in the config.")
        rel_dir = r["relpath"].rpartition("/")[0]
        return lib.path, (lib.path.joinpath(*rel_dir.split("/")) if rel_dir else lib.path), rel_dir

    def _entry_for(self, r: sqlite3.Row) -> tuple[dict, object]:
        root, folder, rel_dir = self._sound_place(r)
        meta = meta_for_folder(root, rel_dir)
        entry = metafile.get_file_entry(folder, r["filename"]) or dict(meta.files.get(r["filename"].lower(), {}))
        return entry, meta

    def load_sound(self, r: sqlite3.Row) -> None:
        self.loading = True
        try:
            self.current = r
            entry, meta = self._entry_for(r)
            self.tags.SetValue(", ".join(metafile.parse_tags(",".join(_listify(entry.get("tags"))))))
            self.description.SetValue(str(entry.get("description", "")))
            self.loop.SetValue(bool(r["loop"]))
            info = self.ex.info([r["id"]])
            if meta.tags:
                info += "\n  tags from folder tag files: " + ", ".join(meta.tags)
            self.details.SetValue(info)
            self._enable_sound_fields(True)
            if self.search_mode:
                self.load_folder_fields(r["folder"])
        except (QueryError, OSError, ValueError) as e:
            self.details.SetValue(f"Could not load this sound: {e}")
        finally:
            self.loading = False
            self.dirty = False

    def _clear_sound_fields(self) -> None:
        self.loading = True
        for ctrl in (self.tags, self.description, self.details):
            ctrl.SetValue("")
        self.loop.SetValue(False)
        self.loading = False
        self.dirty = False
        self._enable_sound_fields(False)

    def _enable_sound_fields(self, on: bool) -> None:
        for ctrl in (self.tags, self.description, self.loop):
            ctrl.Enable(on)

    def on_sound_edit(self, event) -> None:
        if not self.loading:
            self.dirty = True
        event.Skip()

    def autosave(self) -> None:
        if self.dirty and self.current is not None:
            self.save_sound()
        if self.folder_dirty and self.current_folder:
            self.save_folder(quiet=True)

    def save_sound(self) -> None:
        r = self.current
        if r is None:
            return
        try:
            root, folder, rel_dir = self._sound_place(r)
            entry, meta = self._entry_for(r)
            tags = metafile.parse_tags(self.tags.GetValue())
            entry["tags"] = tags
            entry["description"] = " ".join(self.description.GetValue().split())
            derived_loop = meta.loop or "loop" in split_words(r["name"]) or "loop" in [*meta.tags, *tags]
            if self.loop.GetValue() == derived_loop:
                entry.pop("loop", None)
            else:
                entry["loop"] = self.loop.GetValue()
            metafile.set_file_entry(folder, r["filename"], entry)
            scan(self.conn, self.config, only=(r["library"], rel_dir), recursive=False)
        except (OSError, QueryError, ValueError) as e:
            wx.MessageBox(f"Could not save {r['filename']}: {e}", "Save failed", wx.ICON_ERROR, parent=self)
            return
        self.dirty = False
        new = self.conn.execute("SELECT * FROM sounds WHERE id = ?", (r["id"],)).fetchone()
        if new is not None:
            idx = next((i for i, x in enumerate(self.rows) if x["id"] == r["id"]), None)
            if idx is not None:
                self.rows[idx] = new
                self.list.SetString(idx, self._row_label(new, self.search_mode))
            if self.current is not None and self.current["id"] == r["id"]:
                self.current = new
        self.status(f"Saved {r['filename']}.")

    def next_undescribed(self) -> None:
        if not self.rows:
            return
        self.autosave()
        start = self.list.GetSelection()
        start = -1 if start == wx.NOT_FOUND else start
        for i in range(start + 1, len(self.rows)):
            if not self.rows[i]["description"]:
                self.list.SetSelection(i)
                self.load_sound(self.rows[i])
                self.list.SetFocus()
                if self.autoplay.IsChecked():
                    self.play()
                return
        wx.MessageBox("Every sound after this one in the list has a description.", APP_NAME, parent=self)

    # ---------- playback ----------

    def play(self) -> None:
        r = self.current
        if r is None:
            return
        try:
            path = self.ex.abs_path(r)
            self.player.play(path)
            self.status(f"Playing {r['filename']}. Escape stops.")
        except (PlaybackError, QueryError) as e:
            self.status(str(e))
            wx.MessageBox(str(e), "Cannot play", wx.ICON_WARNING, parent=self)

    def stop(self) -> None:
        if self.player.stop():
            self.status("Stopped.")

    # ---------- folder information ----------

    def _folder_place(self, folder: str) -> tuple[str, Path, str]:
        lib_name, _, rel_dir = folder.partition(":")
        lib = self.config.library(lib_name)
        if lib is None:
            raise QueryError(f"Library {lib_name} is not in the config.")
        return lib_name, (lib.path.joinpath(*rel_dir.split("/")) if rel_dir else lib.path), rel_dir

    def load_folder_fields(self, folder: str) -> None:
        self.current_folder = folder
        self.loading = True
        try:
            _, path, _ = self._folder_place(folder)
            data = metafile.read(path)
        except Exception:
            data = {}
        self.f_source.SetValue(str(data.get("source", "")))
        self.f_license.SetValue(str(data.get("license", "")))
        self.f_url.SetValue(str(data.get("url", "")))
        self.f_tags.SetValue(", ".join(metafile.parse_tags(",".join(_listify(data.get("tags"))))))
        self.loading = False
        self.folder_dirty = False

    def on_folder_edit(self, event) -> None:
        if not self.loading:
            self.folder_dirty = True
        event.Skip()

    def save_folder(self, quiet: bool = False) -> None:
        folder = self.current_folder
        if not folder:
            return
        if self.job is not None and self.job.is_alive():
            wx.MessageBox("Wait for the index update to finish first.", APP_NAME, parent=self)
            return
        try:
            lib_name, path, rel_dir = self._folder_place(folder)
            metafile.set_folder_fields(path, {
                "source": self.f_source.GetValue().strip(),
                "license": self.f_license.GetValue().strip(),
                "url": self.f_url.GetValue().strip(),
                "tags": metafile.parse_tags(self.f_tags.GetValue()),
            })
        except (OSError, QueryError, ValueError) as e:
            wx.MessageBox(f"Could not save the folder information: {e}", "Save failed", wx.ICON_ERROR, parent=self)
            return
        self.folder_dirty = False
        # Folder settings reach every sound below, which can be many, so update in the background.
        self.run_job(lambda conn, progress: scan(conn, self.config, progress=progress, only=(lib_name, rel_dir)),
                     announce=not quiet, what="Folder information saved")

    # ---------- indexing ----------

    def offer_first_index(self) -> None:
        names = "\n".join(f"{lib.name}: {lib.path}" for lib in self.config.libraries)
        answer = wx.MessageBox(
            f"The sound index is empty. Build it now?\n\n{names}\n\n"
            "This reads every sound file's header once and can take several minutes for a big library. "
            "You can keep using the program while it runs.",
            "Build index", wx.YES_NO | wx.ICON_QUESTION, parent=self)
        if answer == wx.YES:
            self.start_index(False)

    def start_index(self, full: bool) -> None:
        if self.job is not None and self.job.is_alive():
            wx.MessageBox("The index is already being updated.", APP_NAME, parent=self)
            return
        self.autosave()
        self.run_job(lambda conn, progress: scan(conn, self.config, full=full, progress=progress),
                     announce=True, what="Index updated", refill=True)

    def run_job(self, work, announce: bool, what: str, refill: bool = False) -> None:
        def progress(report, where):
            if report.phase == "measuring":
                text = f"Measuring sounds: {report.measured:,} of {report.to_measure:,} done."
            else:
                text = f"Listing sounds: {report.seen:,} found so far."
            wx.CallAfter(self.status, text)

        def target():
            conn = connect(self.config.index_path)
            try:
                summary = work(conn, progress).summary()
                error = None
            except Exception as e:
                summary, error = "", e
            finally:
                conn.close()
            wx.CallAfter(self.job_done, what, summary, error, announce, refill)

        self.status("Indexing started.")
        self.job = threading.Thread(target=target, name="tagger-index", daemon=True)
        self.job.start()

    def job_done(self, what: str, summary: str, error, announce: bool, refill: bool) -> None:
        if error is not None:
            self.status(f"Index update failed: {error}")
            wx.MessageBox(f"Index update failed: {error}", APP_NAME, wx.ICON_ERROR, parent=self)
            return
        self.status(f"{what}. {summary}")
        if refill:
            self.fill_tree()
        elif self.current is not None:
            # Refresh what is on screen so inherited tags and licenses show up.
            fresh = self.conn.execute("SELECT * FROM sounds WHERE id = ?", (self.current["id"],)).fetchone()
            if fresh is not None:
                self.load_sound(fresh)
        if announce:
            wx.MessageBox(f"{what}.\n{summary}", APP_NAME, parent=self)

    # ---------- closing ----------

    def on_close(self, event) -> None:
        self.autosave()
        self.player.stop()
        self.conn.close()
        event.Skip()


def _listify(value) -> list:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return list(value)


def _first_run_config() -> Config | None:
    """Without a config, ask for a sound folder and write a minimal sound_explorer.toml."""
    msg = (f"Sound Tagger needs to know where your sounds are. No {CONFIG_NAME} was found.\n\n"
           "Choose your main sound folder next. You can add more folders later by editing "
           f"{CONFIG_NAME} in {REPO_ROOT}.")
    if wx.MessageBox(msg, APP_NAME, wx.OK | wx.CANCEL | wx.ICON_INFORMATION) != wx.OK:
        return None
    with wx.DirDialog(None, "Choose your sound folder") as dlg:
        if dlg.ShowModal() != wx.ID_OK:
            return None
        folder = Path(dlg.GetPath())
    path = REPO_ROOT / CONFIG_NAME
    path.write_text(
        "# Written by Sound Tagger. See sound_explorer.example.toml for every option.\n\n"
        f"[[libraries]]\nname = \"lib\"\npath = \"{folder.as_posix()}\"\n",
        encoding="utf-8",
    )
    return load_config(path)


def main() -> None:
    app = wx.App()
    try:
        config = load_config() if find_config_file() else _first_run_config()
    except ConfigError as e:
        wx.MessageBox(str(e), APP_NAME, wx.ICON_ERROR)
        return
    if config is None:
        return
    frame = TaggerFrame(config)
    frame.Show()
    app.MainLoop()


if __name__ == "__main__":
    main()
