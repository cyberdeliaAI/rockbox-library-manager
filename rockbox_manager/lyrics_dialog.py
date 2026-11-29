# SPDX-License-Identifier: GPL-2.0-only
"""Tk window for timed lyrics: what PodBox will show, and reviewed new .lrc files."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any, Callable, Optional

from . import lyrics
from .content_dialog import _Worker
from .ui_theme import C

ON, OFF = "☑", "☐"


class LyricsDialog(_Worker):
    """Check tracks the way PodBox's Lyrics screen looks for lyrics; save timed lyrics as new .lrc files."""

    def __init__(self, app, folders: list[Path], top: Path, title: str, *, cache: Optional[Path] = None,
                 on_done: Callable[[], None] = lambda: None):
        self.app, self.folders, self.top = app, [Path(f) for f in folders], Path(top)
        self.cache_path, self.on_done = cache, on_done
        self.tracks: list[lyrics.TrackLyrics] = []
        self.proposals: dict[str, lyrics.Proposal] = {}
        self.chosen: set[str] = set()
        self.statuses: dict[Path, str] = {}
        self.after_scan: Optional[tuple[str, str]] = None
        self.running = False
        self.cancel = threading.Event()
        self.win = tk.Toplevel(app.root)
        self.win.title(f"Lyrics — {title}")
        self.win.geometry("1060x700")
        self.win.minsize(800, 520)
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.bind("<Escape>", lambda _: self.close())
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.save_btn = ttk.Button(footer, text="Save selected", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.save_btn.state(["disabled"])
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        self.stop_btn.state(["disabled"])
        tk.Label(body, text=title, bg=C["panel"], fg=C["text"], font=app.F.title, anchor="w").pack(fill="x")
        tk.Label(body, text="PodBox shows timed lyrics from a .lrc, .lrc8 or .snc file named after the track (or its "
                            "title) in its folder or a folder above, or from an MP3's SYLT frame. Lyrics kept only in "
                            "tags are not shown. New files are saved as <track>.lrc beside the track, UTF-8 with a "
                            "byte-order mark; existing lyrics files and music files are never changed.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=1000).pack(fill="x", pady=(4, 8))
        row = tk.Frame(body, bg=C["panel"])
        row.pack(fill="x")
        self.check_btn = ttk.Button(row, text="Check again", command=self.scan)
        self.check_btn.pack(side="left")
        self.lookup_btn = ttk.Button(row, text="Look up missing on LRCLIB", command=self.look_up)
        self.lookup_btn.pack(side="left", padx=(7, 0))
        self.retry_var = tk.BooleanVar(value=False)
        tk.Checkbutton(row, text="Ask again about tracks LRCLIB didn't have", variable=self.retry_var,
                       bg=C["panel"], fg=C["text"], selectcolor=C["input"], activebackground=C["panel"],
                       activeforeground=C["text"], font=app.F.small).pack(side="left", padx=(10, 0))
        self.filter_var = tk.StringVar(value="All tracks")
        self.filter_box = ttk.Combobox(row, textvariable=self.filter_var, state="readonly", width=24,
                                       values=("All tracks", "Without lyrics PodBox shows", "Ready to save",
                                               "With lyrics"))
        self.filter_box.pack(side="right")
        self.filter_var.trace_add("write", lambda *_: self.render())
        pane = tk.PanedWindow(body, orient="vertical", bg=C["panel"], sashwidth=6, bd=0)
        pane.pack(fill="both", expand=True, pady=(10, 6))
        box = tk.Frame(pane, bg=C["panel"])
        self.tree = ttk.Treeview(box, columns=("save", "title", "artist", "state", "source"), show="headings",
                                 selectmode="browse", style="Health.Treeview")
        for column, text, width in (("save", "Save", 50), ("title", "Track", 260), ("artist", "Artist", 170),
                                    ("state", "PodBox", 220), ("source", "New lyrics", 300)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=column in ("title", "artist", "source"),
                             anchor="center" if column == "save" else "w")
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.tag_configure("problem", foreground=C["warn"])
        self.tree.tag_configure("shown", foreground=C["muted"])
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.show_selected())
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<space>", lambda _: self.toggle(self.tree.focus()))
        pane.add(box, stretch="always", minsize=200)
        self.preview = tk.Text(pane, height=9, bg=C["input"], fg=C["text"], font=app.F.small, wrap="word",
                               relief="flat", padx=8, pady=8, state="disabled")
        pane.add(self.preview, minsize=90)
        self.summary = tk.Label(body, text="", bg=C["panel"], fg=C["text"], font=app.F.body_b, anchor="w")
        self.summary.pack(fill="x")
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=1000)
        self.status.pack(fill="x")
        self.scan()

    # -- background work ----------------------------------------------------------------------
    def busy(self, on: bool) -> None:
        for button in (self.check_btn, self.lookup_btn, self.close_btn):
            button.state(["disabled"] if on and button is not self.close_btn else ["!disabled"])
        self.stop_btn.state(["!disabled"] if on else ["disabled"])
        self.save_btn.state(["disabled"] if on or not self.chosen else ["!disabled"])
        if not on:
            self.lookup_btn.state(["!disabled"] if any(t.can_look_up for t in self.tracks) else ["disabled"])

    def progress(self, text: str) -> None:
        self.app.ui_queue.put(("ui_callback", (self._progress, (text,))))

    def _progress(self, text: str) -> None:
        if self.alive() and self.running:
            self.status.configure(text=text, fg=C["muted"])

    def scan(self) -> None:
        self.cancel.clear()
        self.start("Checking tracks…", lambda: lyrics.scan(self.folders, self.top, cancel=self.cancel,
                                                            progress=self.progress), self.scanned)

    def scanned(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Could not check the tracks: {result}", fg=C["bad"])
            return
        self.tracks, self.statuses = result, {}
        self.proposals = {str(t.path): lyrics.from_tags(t) for t in self.tracks if t.state == "tags-timed"}
        self.chosen = set(self.proposals)
        self.render()
        note = "Stopped; the list is incomplete. " if self.cancel.is_set() else ""
        message, colour = self.after_scan or ("Nothing has been written. Look up missing lyrics, review them, "
                                              "then save.", C["muted"])
        self.after_scan = None
        self.status.configure(text=note + message, fg=C["warn"] if note else colour)
        self.busy(False)

    def look_up(self) -> None:
        wanted = [t for t in self.tracks if t.can_look_up and str(t.path) not in self.proposals]
        if not wanted:
            self.status.configure(text="Every track has lyrics PodBox shows, or lyrics ready to save.")
            return
        self.cancel.clear()
        cache = lyrics.LookupCache(self.cache_path)
        retry = self.retry_var.get()
        self.start(f"Asking LRCLIB about {len(wanted)} track(s)…",
                   lambda: lyrics.look_up_all(wanted, cache, retry=retry, cancel=self.cancel,
                                              progress=self.progress), self.looked_up)

    def looked_up(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"LRCLIB lookup failed: {result}", fg=C["bad"])
            return
        for proposal in result.proposals:
            key = str(proposal.track.path)
            self.proposals[key] = proposal
            self.chosen.add(key)
        self.statuses.update(result.statuses)
        self.render()
        found = len(result.proposals)
        text = f"LRCLIB had timed lyrics for {found} track(s). Check each one in the preview before saving."
        if result.stopped:
            text = result.stopped + " " + text
        elif result.cancelled:
            text = "Stopped. " + text
        self.status.configure(text=text, fg=C["warn"] if result.stopped else C["muted"])
        self.busy(False)

    def save(self) -> None:
        chosen = [self.proposals[k] for k in sorted(self.chosen) if k in self.proposals]
        if not chosen or self.running:
            return
        if not messagebox.askyesno("Save lyrics", f"Save {len(chosen)} new .lrc file(s) beside their tracks?\n\n"
                                   "No existing file is replaced, and the music files are not changed.",
                                   parent=self.win):
            return
        self.cancel.clear()
        self.start("Saving lyrics…", lambda: lyrics.save(chosen, self.top, cancel=self.cancel,
                                                         progress=self.progress), self.saved, lock=True)

    def saved(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Saving failed: {result}", fg=C["bad"])
            return
        self.app.log_app(f"Saved {len(result.saved)} lyrics file(s)" +
                         (f"; skipped {len(result.skipped)}: " + "; ".join(result.skipped[:5]) if result.skipped else ""))
        message = f"Saved {len(result.saved)} lyrics file(s)."
        if result.skipped:
            message += f" Skipped {len(result.skipped)}: " + "; ".join(result.skipped[:3])
        self.after_scan = (message, C["warn"] if result.skipped else C["ok"])
        self.on_done()
        self.scan()

    # -- list ---------------------------------------------------------------------------------
    def render(self) -> None:
        if not self.alive():
            return
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        mode = self.filter_var.get()
        for track in self.tracks:
            key = str(track.path)
            proposal = self.proposals.get(key)
            keep = {"All tracks": True, "Without lyrics PodBox shows": not track.shown,
                    "Ready to save": proposal is not None, "With lyrics": track.shown}[mode]
            if not keep:
                continue
            if proposal is not None:
                source = proposal.match
            else:
                source = self.statuses.get(track.path, "")
                source = {"not found": "LRCLIB has no lyrics", "plain only": "LRCLIB has only plain (untimed) lyrics",
                          "instrumental": "LRCLIB lists it as instrumental"}.get(source, source)
            state = lyrics.STATE_TEXT.get(track.state, track.state) + (f" · {track.source}" if track.source else "")
            tags = ("problem",) if track.state in ("broken", "unreadable", "above") else \
                ("shown",) if track.shown else ()
            self.tree.insert("", "end", iid=key, tags=tags, values=(
                (ON if key in self.chosen else OFF) if proposal else "", track.title or track.path.name,
                track.artist, state, source))
        for iid in selected:
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
        shown = sum(t.shown for t in self.tracks)
        broken = sum(t.state == "broken" for t in self.tracks)
        self.summary.configure(text=f"{len(self.tracks)} track(s) · {shown} with lyrics PodBox shows · "
                                    f"{len(self.proposals)} ready to save · {len(self.chosen)} selected"
                                    + (f" · {broken} lyrics file(s) PodBox can't show" if broken else ""))
        self.save_btn.state(["!disabled"] if self.chosen and not self.running else ["disabled"])

    def on_click(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#1":
            self.toggle(self.tree.identify_row(event.y))

    def toggle(self, iid: str) -> None:
        if not iid or iid not in self.proposals or self.running:
            return
        self.chosen.symmetric_difference_update({iid})
        self.render()

    def show_selected(self) -> None:
        selection = self.tree.selection()
        lines: list[str] = []
        if selection:
            track = next((t for t in self.tracks if str(t.path) == selection[0]), None)
            if track is not None:
                lines.append(str(track.path))
                if track.file is not None:
                    lines.append(f"Lyrics file: {track.file}" + {
                        "fetch_pb": " (saved by PodBox's fetch_pb lyrics)",
                        "fetch_pb (edited)": " (saved by PodBox's fetch_pb lyrics, edited since)"}.get(track.source, ""))
                if track.detail:
                    lines.append(track.detail)
                proposal = self.proposals.get(selection[0])
                if proposal is not None:
                    lines += [f"Would save {proposal.target.name} · {proposal.match}"
                              + (" · word timing" if proposal.lyrics.word_timed else ""), ""]
                    lines += [f"[{ms // 60000:02}:{ms // 1000 % 60:02}] {text}" for ms, text in proposal.lyrics.lines]
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", "\n".join(lines))
        self.preview.configure(state="disabled")

    def close(self) -> None:
        self.cancel.set()
        if self.running:
            self.status.configure(text="Stopping…")
            self.win.after(200, self.close)
            return
        self.win.destroy()
