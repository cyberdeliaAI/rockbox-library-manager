# SPDX-License-Identifier: GPL-2.0-only
"""Tk windows for PodBox liner notes and biographies: a new page, and the page editor."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Callable, Optional

from . import notes
from . import player_content as pc
from .content_dialog import _Worker
from .ui_theme import C

AFTER_SAVE = ("PodBox shows a change to a page the next time it is opened. A new or renamed page appears after "
              "the player next connects to a computer, or after Settings > Library > Maintenance > Rebuild File "
              "Index.")
KIND_LABELS = {"album": "Album notes", "person": "Biography", "other": "Other page"}
ON, OFF = "☑", "☐"


def album_tracks(folder: Path, cancel: threading.Event) -> list[tuple[int, int, str]]:
    """(disc, number, title) of an album folder's tracks, read from tags; nothing is written."""
    from .album_details import read_album
    from .track_checks import position
    result = read_album(folder, cancel)
    tracks = []
    for track in result.tracks:
        title = track.value("title") or track.path.stem
        tracks.append((position(track.value("discnumber")) or 1, position(track.value("tracknumber")) or 0, title))
    return tracks


class NotesEditor(_Worker):
    """Write or edit one page. Saving creates a new file, or replaces the page only if it is unchanged
    since it was opened, after a verified local backup."""

    def __init__(self, app, target: Path, *, label: str, kind: str, name: str, backups: Path,
                 device: Optional[Path] = None, template: str = "", album_folder: Optional[Path] = None,
                 artist: str = "", album: str = "", on_saved: Callable[[], None] = lambda: None):
        self.app, self.target, self.kind, self.name = app, Path(target), kind, name
        self.backups, self.device, self.album_folder = Path(backups), device, album_folder
        self.artist, self.album, self.on_saved = artist, album, on_saved
        self.running = False
        self.cancel = threading.Event()
        self.stamp: Optional[tuple[int, int]] = None
        text = template
        error = ""
        if self.target.exists():
            try:
                text, self.stamp = notes.read_page(self.target)
            except (OSError, notes.NotesError) as exc:
                error = str(exc)
        self.win = tk.Toplevel(app.root)
        self.win.title(f"{KIND_LABELS.get(kind, 'Page')} — {name}")
        self.win.geometry("940x720")
        self.win.minsize(700, 500)
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.save_btn = ttk.Button(footer, text="Save", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        tk.Label(body, text=name, bg=C["panel"], fg=C["text"], font=app.F.title, anchor="w").pack(fill="x")
        tk.Label(body, text=f"{KIND_LABELS.get(kind, 'Page')} · {label}", bg=C["panel"], fg=C["muted"],
                 font=app.F.small, anchor="w", justify="left", wraplength=880).pack(fill="x", pady=(2, 6))
        bar = tk.Frame(body, bg=C["panel"])
        bar.pack(fill="x")
        self.insert_btn = ttk.Menubutton(bar, text="Insert")
        menu = tk.Menu(self.insert_btn, tearoff=False)
        if kind == "album" and album_folder is not None:
            menu.add_command(label="A section for each track (from the album's tags)", command=self.insert_sections)
            menu.add_separator()
        for label_text, piece in (("Track list  {{tracks}}", "{{tracks|group=disc}}"),
                                  ("Albums  {{albums}}", "{{albums}}"),
                                  ("Pages that mention this one  {{mentions}}", "{{mentions}}"),
                                  ("Contents of this page  {{contents}}", "{{contents|style=inline}}"),
                                  ("Album details line  {{artist}} · {{year}} · {{genre}}",
                                   "[{{artist}}] · {{year}} · {{genre}}"),
                                  ("Link  [Name]", "[Name]"), ("Pull line  > …", "> "),
                                  ("Dimmed text  *…*", "**"), ("Comment  <!-- … -->", "<!--  -->")):
            menu.add_command(label=label_text, command=lambda p=piece: self.insert(p))
        if kind in ("album", "person") and artist:
            menu.add_separator()
            menu.add_command(label="Opening of the Wikipedia article", command=self.insert_wikipedia)
            menu.add_command(label="Background text from TheAudioDB", command=self.insert_background)
        self.insert_btn["menu"] = menu
        self.insert_btn.pack(side="left")
        tk.Label(bar, text="Markdown: # and ## headings, *dimmed*, **bold**, > pull lines, - lists, [Name] links. "
                           "Write each paragraph on one line.", bg=C["panel"], fg=C["faint"],
                 font=app.F.tiny).pack(side="left", padx=(10, 0))
        box = tk.Frame(body, bg=C["panel"])
        box.pack(fill="both", expand=True, pady=(8, 6))
        self.text = tk.Text(box, bg=C["input"], fg=C["text"], insertbackground=C["text"], font=app.F.mono,
                            wrap="word", relief="flat", padx=10, pady=10, undo=True)
        scroll = ttk.Scrollbar(box, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(fill="both", expand=True)
        self.text.insert("1.0", text)
        self.loaded = text if self.stamp is not None else None
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.text.bind("<KeyRelease>", lambda _: self.schedule_check())
        self.checks = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=880)
        self.checks.pack(fill="x")
        self.status = tk.Label(body, text=f"Saves to {self.target}", bg=C["panel"], fg=C["faint"], font=app.F.tiny,
                               anchor="w", justify="left", wraplength=880)
        self.status.pack(fill="x", pady=(4, 0))
        self._check_job: Optional[str] = None
        if error:
            self.text.configure(state="disabled")
            self.save_btn.state(["disabled"])
            self.insert_btn.state(["disabled"])
            self.status.configure(text=f"Can't edit this page here: {error}", fg=C["warn"])
        self.check()

    # -- editing ------------------------------------------------------------------------------
    def busy(self, on: bool) -> None:
        for widget in (self.save_btn, self.insert_btn):
            widget.state(["disabled"] if on else ["!disabled"])
        self.text.configure(state="disabled" if on else "normal")

    def insert(self, piece: str) -> None:
        self.text.insert("insert", piece)
        self.text.focus_set()
        self.schedule_check()

    def schedule_check(self) -> None:
        if self._check_job is not None:
            self.win.after_cancel(self._check_job)
        self._check_job = self.win.after(400, self.check)

    def check(self) -> None:
        self._check_job = None
        if not self.alive():
            return
        value = self.text.get("1.0", "end-1c")
        size = len(value.encode("utf-8"))
        found = notes.check_text(value, self.name)
        text = f"{size / 1024:.1f} KB of 32 KB the player reads." + ("  " + "  ".join(found) if found else "")
        self.checks.configure(text=text, fg=C["warn"] if found else C["muted"])

    def dirty(self) -> bool:
        return bool(self.text.edit_modified())

    def insert_sections(self) -> None:
        folder = self.album_folder
        if folder is None:
            return
        self.cancel.clear()
        self.start("Reading the album's tracks…", lambda: album_tracks(folder, self.cancel), self._sections)

    def _sections(self, result: Any) -> None:
        if isinstance(result, Exception) or not result:
            self.status.configure(text=f"Could not read the album's tracks: {result or 'none found'}", fg=C["warn"])
            return
        template = notes.album_template(result)
        self.text.insert("insert", ("\n" if self.text.get("1.0", "end-1c").strip() else "") + template)
        self.schedule_check()
        self.status.configure(text=f"Added a section for each of {len(result)} track(s).", fg=C["muted"])

    def insert_wikipedia(self) -> None:
        from . import wiki_notes
        kind = "album" if self.kind == "album" and self.album else "person"
        artist, album = self.artist, self.album if kind == "album" else ""
        self.start("Asking MusicBrainz and Wikipedia…", lambda: wiki_notes.look_up(kind, artist, album),
                   self._wikipedia)

    def _wikipedia(self, result: Any) -> None:
        from . import wiki_notes
        if isinstance(result, Exception):
            self.status.configure(text=f"Wikipedia lookup failed: {result}", fg=C["warn"])
            return
        if result.status != "found":
            self.status.configure(text=f"Nothing inserted: {result.note or result.status}", fg=C["warn"])
            return
        self.text.insert("insert", wiki_notes.page_text(result))
        self.schedule_check()
        self.status.configure(text=f"Inserted the opening of \"{result.title}\" with its source line, which "
                                   "Wikipedia's licence asks you to keep. Check it before saving.", fg=C["muted"])

    def insert_background(self) -> None:
        information = getattr(self.app, "online_information", None)
        if information is None:
            return
        kind = "album" if self.kind == "album" and self.album else "artist"
        artist, album = self.artist, self.album if kind == "album" else ""
        self.start("Asking TheAudioDB…", lambda: information.get(kind, artist, album), self._background)

    def _background(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"TheAudioDB: {result}", fg=C["warn"])
            return
        if result.get("status") != "ready" or not result.get("text"):
            reason = {"missing": "has no exact match", "ambiguous": "has more than one match",
                      "unavailable": "has no text for it"}.get(result.get("status"), "has nothing")
            self.status.configure(text=f"TheAudioDB {reason}; nothing was inserted.", fg=C["warn"])
            return
        paragraphs = [" ".join(p.split()) for p in str(result["text"]).split("\n\n") if p.strip()]
        source = f"*Text: TheAudioDB, {result.get('url')}*" if result.get("url") else "*Text: TheAudioDB*"
        self.text.insert("insert", "\n\n".join(paragraphs) + "\n\n" + source + "\n")
        self.schedule_check()
        self.status.configure(text="Inserted TheAudioDB's text with its source. Check it before saving.",
                              fg=C["muted"])

    # -- saving -------------------------------------------------------------------------------
    def save(self) -> None:
        if self.running:
            return
        value = self.text.get("1.0", "end-1c")
        if not value.strip():
            self.status.configure(text="The page is empty; nothing was saved.", fg=C["warn"])
            return
        if value == self.loaded:
            self.status.configure(text="No changes to save.", fg=C["muted"])
            return
        replacing = self.stamp is not None
        question = (f"Replace {self.target.name}?\n\nThe current version is first copied to a verified backup in\n"
                    f"{self.backups}" if replacing else f"Save the new page {self.target.name}?\n\n{self.target}")
        if not messagebox.askyesno("Save page", question, parent=self.win):
            return
        target, stamp, device, backups = self.target, self.stamp, self.device, self.backups

        def work() -> Any:
            if stamp is not None:
                backup = notes.save_existing(target, value, stamp, backups, device)
            else:
                notes.save_new(target, value, device)
                backup = None
            return backup, pc._stamp(target)

        self.saving = value
        self.start("Saving…", work, self.saved, lock=True)

    def saved(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Not saved: {result}", fg=C["bad"])
            return
        backup, self.stamp = result
        self.loaded = self.saving
        self.text.edit_modified(self.text.get("1.0", "end-1c") != self.saving)
        self.app.log_app(f"Saved liner notes page {self.target}" + (f"; previous version backed up to {backup}"
                                                                    if backup else ""))
        self.status.configure(text="Saved. " + AFTER_SAVE, fg=C["ok"])
        self.on_saved()

    def close(self) -> None:
        if self.running:
            self.status.configure(text="Wait until saving finishes.")
            return
        if self.dirty() and str(self.text.cget("state")) == "normal" and not messagebox.askyesno(
                "Close", "Close without saving your changes?", parent=self.win):
            return
        self.cancel.set()
        self.win.destroy()


class NewPageDialog:
    """Choose what kind of page to write on the player, and its name."""

    def __init__(self, app, device: Path, *, on_open: Callable[[str, str, str, str], None],
                 kind: str = "album", name: str = ""):
        self.app, self.device, self.on_open = app, Path(device), on_open
        self.win = tk.Toplevel(app.root)
        self.win.title("New notes page")
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.resizable(False, False)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        self.kind = tk.StringVar(value=kind)
        for value, text in (("album", "Album notes — name it Artist - Album"),
                            ("person", "Biography — an artist, a producer, anyone"),
                            ("other", "Other page — a studio, a label, anything, in a folder of your choice")):
            tk.Radiobutton(body, text=text, value=value, variable=self.kind, command=self.update, bg=C["panel"],
                           fg=C["text"], selectcolor=C["input"], activebackground=C["panel"],
                           activeforeground=C["text"], font=app.F.small, anchor="w").pack(fill="x")
        grid = tk.Frame(body, bg=C["panel"])
        grid.pack(fill="x", pady=(10, 0))
        self.name = tk.StringVar(value=name)
        self.folder = tk.StringVar(value="Studios")
        tk.Label(grid, text="Name", bg=C["panel"], fg=C["text"], font=app.F.small).grid(row=0, column=0, sticky="w")
        self.name_entry = ttk.Entry(grid, textvariable=self.name, width=48)
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=(8, 0), pady=3)
        self.folder_label = tk.Label(grid, text="Folder", bg=C["panel"], fg=C["text"], font=app.F.small)
        self.folder_entry = ttk.Entry(grid, textvariable=self.folder, width=48)
        self.where = tk.Label(body, text="", bg=C["panel"], fg=C["faint"], font=app.F.tiny, anchor="w",
                              justify="left", wraplength=460)
        self.where.pack(fill="x", pady=(8, 0))
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["warn"], font=app.F.small, anchor="w",
                               justify="left", wraplength=460)
        self.status.pack(fill="x")
        buttons = tk.Frame(body, bg=C["panel"])
        buttons.pack(fill="x", pady=(12, 0))
        self.open_btn = ttk.Button(buttons, text="Write page…", style="Accent.TButton", command=self.open)
        self.open_btn.pack(side="left")
        ttk.Button(buttons, text="Cancel", command=self.win.destroy).pack(side="right")
        self.name.trace_add("write", lambda *_: self.update())
        self.folder.trace_add("write", lambda *_: self.update())
        self.win.bind("<Return>", lambda _: self.open())
        self.win.bind("<Escape>", lambda _: self.win.destroy())
        self.update()
        self.name_entry.focus_set()

    def alive(self) -> bool:
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def relative(self) -> str:
        return notes.new_page_path(self.kind.get(), self.name.get(), self.folder.get())

    def update(self) -> None:
        if self.kind.get() == "other":
            self.folder_label.grid(row=1, column=0, sticky="w")
            self.folder_entry.grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=3)
        else:
            self.folder_label.grid_remove()
            self.folder_entry.grid_remove()
        try:
            relative = self.relative()
        except notes.NotesError as exc:
            self.where.configure(text="")
            self.status.configure(text=str(exc) if self.name.get().strip() else "")
            self.open_btn.state(["disabled"])
            return
        exists = pc._existing(self.device, relative) is not None
        self.where.configure(text=f"On the player: {relative}" + (" · exists, opens it to edit" if exists else ""))
        self.status.configure(text="")
        self.open_btn.state(["!disabled"])

    def open(self) -> None:
        try:
            relative = self.relative()
        except notes.NotesError as exc:
            self.status.configure(text=str(exc))
            return
        kind, name = self.kind.get(), " ".join(self.name.get().split())
        self.win.destroy()
        self.on_open(relative, kind, name, self.folder.get())


class WikiNotesDialog(_Worker):
    """Pages from Wikipedia for the player's albums and album artists that have none, after a review."""

    def __init__(self, app, device: Path, *, on_saved: Callable[[], None] = lambda: None):
        from . import wiki_notes
        self.wiki = wiki_notes
        self.app, self.device, self.on_saved = app, Path(device), on_saved
        self.running = False
        self.cancel = threading.Event()
        self.wanted: list = []
        self.results: dict[str, Any] = {}
        self.chosen: set[str] = set()
        self.win = tk.Toplevel(app.root)
        self.win.title("Notes from Wikipedia")
        self.win.geometry("980x680")
        self.win.minsize(760, 500)
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.save_btn = ttk.Button(footer, text="Save selected pages", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.save_btn.state(["disabled"])
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        tk.Label(body, text="Notes from Wikipedia", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        tk.Label(body, text="Lists the player's albums and album artists without a page. Look up finds each on "
                            "MusicBrainz, follows its link to Wikipedia and takes the opening of the article (one "
                            "request a second, only when you ask). Saved pages go to /Notes/Albums and /Notes/People "
                            "with the source line Wikipedia's CC BY-SA licence asks for; no page is replaced. "
                            "PodBox adds the track list and the pages that mention each one.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=940).pack(fill="x", pady=(4, 8))
        row = tk.Frame(body, bg=C["panel"])
        row.pack(fill="x")
        self.lookup_btn = ttk.Button(row, text="Look up selected (or all)", command=self.look_up)
        self.lookup_btn.pack(side="left")
        pane = tk.PanedWindow(body, orient="vertical", bg=C["panel"], sashwidth=6, bd=0)
        pane.pack(fill="both", expand=True, pady=(8, 6))
        box = tk.Frame(pane, bg=C["panel"])
        self.tree = ttk.Treeview(box, columns=("save", "kind", "name", "result"), show="headings",
                                 selectmode="extended", style="Health.Treeview")
        for column, text, width in (("save", "Save", 50), ("kind", "Page", 100), ("name", "Name", 330),
                                    ("result", "Wikipedia", 380)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=column in ("name", "result"),
                             anchor="center" if column == "save" else "w")
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.show_selected())
        self.tree.bind("<Button-1>", self.on_click)
        pane.add(box, stretch="always", minsize=200)
        self.preview = tk.Text(pane, height=9, bg=C["input"], fg=C["text"], font=app.F.small, wrap="word",
                               relief="flat", padx=8, pady=8, state="disabled")
        pane.add(self.preview, minsize=90)
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=940)
        self.status.pack(fill="x")
        self.load()

    def busy(self, on: bool) -> None:
        self.lookup_btn.state(["disabled"] if on or not self.wanted else ["!disabled"])
        self.save_btn.state(["disabled"] if on or not self.chosen else ["!disabled"])
        self.stop_btn.state(["!disabled"] if on else ["disabled"])

    def progress(self, text: str) -> None:
        self.app.ui_queue.put(("ui_callback", (lambda: self.alive() and self.running and
                                               self.status.configure(text=text), ())))

    def load(self) -> None:
        def work() -> Any:
            pages = notes.read_pages(self.device, pc.scan_content(self.device, cancel=self.cancel).notes)
            wanted, seen = [], set()
            for artist, album in self.wiki.player_albums(self.device, cancel=self.cancel):
                if artist.casefold() in ("various artists", "various") or pages.for_album(artist, album):
                    pass
                elif ("album", artist.casefold(), album.casefold()) not in seen:
                    seen.add(("album", artist.casefold(), album.casefold()))
                    wanted.append(self.wiki.Wanted("album", artist, album))
                if artist.casefold() not in ("various artists", "various") and not pages.for_person(artist) \
                        and ("person", artist.casefold()) not in seen:
                    seen.add(("person", artist.casefold()))
                    wanted.append(self.wiki.Wanted("person", artist))
            return wanted

        self.start("Reading the player's albums and pages…", work, self.loaded)

    def loaded(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Could not read the player: {result}", fg=C["bad"])
            return
        self.wanted = result
        self.render()
        self.status.configure(text=f"{len(result)} album(s) and artist(s) without a page. Select some and look "
                                   "them up, or look up all of them.", fg=C["muted"])
        self.busy(False)

    def key(self, item) -> str:
        return f"{item.kind}:{item.name}"

    def render(self) -> None:
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for item in self.wanted:
            key = self.key(item)
            found = self.results.get(key)
            result = "" if found is None else (f"{found.title} · {len(found.text) // 100 / 10:g} KB"
                                               if found.status == "found" else found.note or found.status)
            mark = (ON if key in self.chosen else OFF) if found is not None and found.status == "found" else ""
            self.tree.insert("", "end", iid=key, values=(mark, "Album notes" if item.kind == "album" else "Biography",
                                                         item.name, result))
        for iid in selected:
            if self.tree.exists(iid):
                self.tree.selection_add(iid)
        self.save_btn.state(["!disabled"] if self.chosen and not self.running else ["disabled"])

    def look_up(self) -> None:
        keys = set(self.tree.selection())
        wanted = [w for w in self.wanted if not keys or self.key(w) in keys]
        wanted = [w for w in wanted if self.key(w) not in self.results or self.results[self.key(w)].status == "error"]
        if not wanted:
            self.status.configure(text="These have been looked up already.")
            return
        self.cancel.clear()
        self.start(f"Looking up {len(wanted)} on MusicBrainz and Wikipedia…",
                   lambda: self.wiki.look_up_all(wanted, cancel=self.cancel, progress=self.progress), self.looked_up)

    def looked_up(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Lookup failed: {result}", fg=C["bad"])
            return
        for found in result.found:
            key = f"{found.kind}:{found.name}"
            self.results[key] = found
            if found.status == "found":
                self.chosen.add(key)
        self.render()
        count = sum(f.status == "found" for f in result.found)
        text = f"Found articles for {count} of {len(result.found)}. Read each in the preview before saving."
        self.status.configure(text=(result.stopped + " " if result.stopped else "Stopped. " if result.cancelled
                                    else "") + text, fg=C["warn"] if result.stopped else C["muted"])

    def on_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#1":
            key = self.tree.identify_row(event.y)
            found = self.results.get(key)
            if found is not None and found.status == "found" and not self.running:
                self.chosen.symmetric_difference_update({key})
                self.render()

    def show_selected(self) -> None:
        selection = self.tree.selection()
        found = self.results.get(selection[0]) if selection else None
        text = self.wiki.page_text(found) if found is not None and found.status == "found" else \
            (found.note if found is not None else "")
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")

    def save(self) -> None:
        chosen = [self.results[k] for k in sorted(self.chosen) if k in self.results]
        if not chosen or self.running:
            return
        if not messagebox.askyesno("Save pages", f"Save {len(chosen)} new page(s) to /Notes on the player?\n\n"
                                   "Existing pages are never replaced.", parent=self.win):
            return
        device, wiki = self.device, self.wiki

        def work() -> Any:
            saved, skipped = [], []
            for found in chosen:
                try:
                    relative = notes.new_page_path(found.kind, found.name)
                except notes.NotesError as exc:
                    skipped.append(f"{found.name}: {exc}")
                    continue
                if pc._existing(device, relative) is not None:
                    skipped.append(f"{relative} exists")
                    continue
                try:
                    notes.save_new(device.joinpath(*relative.lstrip("/").split("/")), wiki.page_text(found), device)
                    saved.append(relative)
                except (OSError, pc.ContentError, notes.NotesError) as exc:
                    skipped.append(f"{relative}: {exc}")
            return saved, skipped

        self.start("Saving pages…", work, self.saved, lock=True)

    def saved(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Saving failed: {result}", fg=C["bad"])
            return
        saved, skipped = result
        self.app.log_app(f"Saved {len(saved)} notes page(s) from Wikipedia" + (f"; skipped {len(skipped)}"
                                                                               if skipped else ""))
        saved_keys = {pc.name_key(relative) for relative in saved}
        done = set()
        for found in self.results.values():
            try:
                if pc.name_key(notes.new_page_path(found.kind, found.name)) in saved_keys:
                    done.add(f"{found.kind}:{found.name}")
            except notes.NotesError:
                pass
        self.wanted = [w for w in self.wanted if self.key(w) not in done]
        self.chosen -= done
        self.render()
        self.status.configure(text=f"Saved {len(saved)} page(s). " + (f"Skipped {len(skipped)}: " +
                                                                     "; ".join(skipped[:3]) + ". " if skipped else "")
                              + AFTER_SAVE, fg=C["warn"] if skipped else C["ok"])
        self.on_saved()

    def close(self) -> None:
        self.cancel.set()
        if self.running:
            self.status.configure(text="Stopping…")
            self.win.after(200, self.close)
            return
        self.win.destroy()
