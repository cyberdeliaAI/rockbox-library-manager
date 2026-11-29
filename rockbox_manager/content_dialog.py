# SPDX-License-Identifier: GPL-2.0-only
"""Tk windows for adding albums, games and e-books to a PodBox player, and the game catalogue."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Optional

from . import player_content as pc
from .common import format_bytes
from .ui_theme import C

KIND_LABELS = {"album": "Album", "game": "Game", "book": "E-book", "playlist": "Playlist"}
AFTER_COPY = ("Safely eject the player. PodBox adds new music, games and e-books after the USB session. If a game "
              "or e-book does not appear, run Settings → Library → Maintenance → Rebuild File Index on the player.")


class _Worker:
    """Shared worker/queue pattern: one background task at a time, results on the Tk thread."""

    app: Any
    win: tk.Toplevel
    running: bool

    def start(self, text: str, work: Callable[[], Any], done: Callable[[Any], None], *, lock: bool = False) -> bool:
        if self.running:
            return False
        if lock and not self.app.operation_lock.acquire(blocking=False):
            self.status.configure(text="Another operation is running. Try again when it finishes.")
            return False
        self.running = True
        self.status.configure(text=text)
        self.busy(True)
        if lock:
            self.app._set_busy("player_content", text)
            self.app.cancel_btn.state(["disabled"])

        def worker() -> None:
            try:
                result = work()
            except Exception as exc:
                result = exc
            self.app.ui_queue.put(("ui_callback", (self._finish, (result, done, lock))))

        threading.Thread(target=worker, name="player-content", daemon=True).start()
        return True

    def _finish(self, result: Any, done: Callable[[Any], None], lock: bool) -> None:
        self.running = False
        if lock:
            self.app.operation_lock.release()
            self.app._end_busy("Ready")
        if not self.alive():
            return
        self.busy(False)
        done(result)

    def alive(self) -> bool:
        try:
            return bool(self.win.winfo_exists())
        except tk.TclError:
            return False

    def busy(self, on: bool) -> None:  # pragma: no cover - overridden
        pass

    status: tk.Label


class AddContentDialog(_Worker):
    """Review, then copy albums, games and e-books to the player."""

    def __init__(self, app, device: Path, paths: Optional[list[Path]] = None, *, backups: Path,
                 on_done: Callable[[], None] = lambda: None):
        self.app, self.device, self.backups, self.on_done = app, Path(device), Path(backups), on_done
        self.paths: list[Path] = []
        self.plan: Optional[pc.AddPlan] = None
        self.running = False
        self.cancel = threading.Event()
        self.win = tk.Toplevel(app.root)
        self.win.title("Add to player")
        self.win.geometry("1040x660")
        self.win.minsize(780, 480)
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(12, 0))
        self.copy_btn = ttk.Button(footer, text="Copy to player", style="Accent.TButton", command=self.copy)
        self.copy_btn.pack(side="left")
        self.copy_btn.state(["disabled"])
        self.recover_btn = ttk.Button(footer, text="Clean up interrupted copy", command=self.recover)
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop after this file", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        self.stop_btn.state(["disabled"])
        tk.Label(body, text="Add to player", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        tk.Label(body, text="Albums go to /Music/<Album artist>/<Album>, games to /Games, e-books to "
                            "/Books/<Author> and playlists (with their tracks) to /Playlists. Every item is checked first; nothing on the player is overwritten. "
                            "Files are copied under hidden names and verified before they appear. A game with the "
                            "same save id is updated in place and its previous file is backed up.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=980).pack(fill="x", pady=(4, 8))
        row = tk.Frame(body, bg=C["panel"])
        row.pack(fill="x")
        self.add_files_btn = ttk.Button(row, text="Add files…", command=self.choose_files)
        self.add_files_btn.pack(side="left")
        self.add_folder_btn = ttk.Button(row, text="Add folder…", command=self.choose_folder)
        self.add_folder_btn.pack(side="left", padx=(7, 0))
        self.clear_btn = ttk.Button(row, text="Clear", command=self.clear)
        self.clear_btn.pack(side="left", padx=(7, 0))
        tk.Label(row, text=f"Player: {self.device}", bg=C["panel"], fg=C["faint"], font=app.F.tiny).pack(
            side="right")
        box = tk.Frame(body, bg=C["panel"])
        box.pack(fill="both", expand=True, pady=(10, 6))
        self.tree = ttk.Treeview(box, columns=("kind", "title", "destination", "size", "status"), show="headings",
                                 selectmode="browse", style="Health.Treeview")
        for column, text, width in (("kind", "Type", 70), ("title", "Item", 250), ("destination", "On the player", 300),
                                    ("size", "Size", 80), ("status", "Check", 320)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=column in ("title", "destination", "status"))
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.tag_configure("blocked", foreground=C["warn"])
        self.tree.tag_configure("present", foreground=C["muted"])
        self.summary = tk.Label(body, text="Drop or add albums, .pbg games and e-books.", bg=C["panel"],
                                fg=C["text"], font=app.F.body_b, anchor="w")
        self.summary.pack(fill="x")
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=980)
        self.status.pack(fill="x")
        app._register_drop_target(self.tree, self.on_drop)
        if pc.interrupted(self.device):
            self.recover_btn.pack(side="left", padx=8)
            self.status.configure(text="A previous copy was interrupted. Clean it up before copying again.")
        if paths:
            self.add_paths(paths)

    def busy(self, on: bool) -> None:
        for widget in (self.add_files_btn, self.add_folder_btn, self.clear_btn, self.close_btn, self.recover_btn):
            widget.state(["disabled"] if on else ["!disabled"])
        if on:
            self.copy_btn.state(["disabled"])

    def close(self) -> None:
        if self.running:
            messagebox.showinfo("Add to player", "Wait for the current step to finish. A copy can be stopped "
                                "after the current file.", parent=self.win)
            return
        self.win.destroy()

    def on_drop(self, event: Any) -> None:
        try:
            paths = [Path(p) for p in self.win.tk.splitlist(event.data)]
        except tk.TclError:
            return
        self.add_paths(paths)

    def choose_files(self) -> None:
        names = filedialog.askopenfilenames(parent=self.win, title="Choose audio files, games or e-books",
                                            filetypes=[("Music, games and e-books",
                                                        " ".join("*" + e for e in sorted(
                                                            pc.AUDIO_EXTENSIONS | {".pbg", ".m3u", ".m3u8"} | set(pc.ebooks.BOOK_EXTENSIONS)))),
                                                       ("All files", "*")])
        if names:
            self.add_paths([Path(n) for n in names])

    def choose_folder(self) -> None:
        name = filedialog.askdirectory(parent=self.win, title="Choose an album, artist or collection folder")
        if name:
            self.add_paths([Path(name)])

    def clear(self) -> None:
        self.paths, self.plan = [], None
        self.tree.delete(*self.tree.get_children())
        self.summary.configure(text="Drop or add albums, .pbg games and e-books.")
        self.copy_btn.state(["disabled"])

    def add_paths(self, paths: list[Path]) -> None:
        for path in paths:
            if path not in self.paths:
                self.paths.append(path)
        if self.running:
            self._review_pending = True  # Reviewed as soon as the current step finishes.
            self.status.configure(text="Added items are reviewed when the current step finishes.")
            return
        self.review()

    def _review_if_pending(self) -> None:
        if getattr(self, "_review_pending", False) and not self.running:
            self._review_pending = False
            self.review()

    def review(self) -> None:
        paths = list(self.paths)
        self.start("Checking the items and the player…", lambda: pc.plan_add(self.device, paths, cancel=self.cancel),
                   self.show_plan)

    def show_plan(self, result: Any) -> None:
        self.tree.delete(*self.tree.get_children())
        if isinstance(result, Exception):
            self.plan = None
            self.summary.configure(text="The items could not be reviewed.")
            self.status.configure(text=str(result))
            self._review_if_pending()
            return
        self.plan = result
        for index, item in enumerate(result.items):
            if item.problems:
                state, tag = "Blocked: " + item.problems[0], "blocked"
            elif not item.sources:
                state, tag = "Already on the player", "present"
            else:
                state, tag = ("Update · " if item.replaces else "Ready") + ("" if not item.notes else
                                                                           " · " + item.notes[0]), ""
            destination = item.destinations[0] if item.destinations else (item.skipped[0] if item.skipped else "")
            if len(item.destinations) > 1:
                destination = str(Path(destination).parent) + f"/  ({len(item.destinations)} files)"
            self.tree.insert("", "end", iid=str(index), tags=(tag,), values=(
                KIND_LABELS[item.kind], item.title, destination, format_bytes(max(0, item.size)), state))
        self.summary.configure(text=result.summary(), fg=C["text"] if result.fits else C["warn"])
        notes = [f"{item.title}: {note}" for item in result.items for note in item.notes[1:] + item.problems[1:]]
        self.status.configure(text="Review the list, then copy. " + " ".join(notes[:4]))
        ready = result.fits and result.size > 0 and not pc.interrupted(self.device)
        self.copy_btn.state(["!disabled"] if ready else ["disabled"])
        self._review_if_pending()

    def copy(self) -> None:
        plan = self.plan
        if plan is None or self.running:
            return
        if not messagebox.askyesno("Copy to player", f"{plan.summary()}\n\nCopy these items to {self.device}? "
                                   "Keep the player connected until the copy finishes.", parent=self.win):
            return
        self.cancel.clear()
        self.stop_btn.state(["!disabled"])

        def show(text: str) -> None:
            if self.alive():
                self.status.configure(text=text)

        def progress(text: str) -> None:  # worker thread: hand the text to the Tk thread
            self.app.ui_queue.put(("ui_callback", (show, (text,))))

        self.start("Copying to the player… Keep it connected.",
                   lambda: pc.apply_add(plan, self.backups, cancel=self.cancel, progress=progress),
                   self.copied, lock=True)

    def copied(self, result: Any) -> None:
        self.stop_btn.state(["disabled"])
        self.plan = None
        self.copy_btn.state(["disabled"])
        if isinstance(result, Exception):
            self.summary.configure(text="The copy stopped.", fg=C["warn"])
            self.status.configure(text=f"{result} Completed files stay; hidden partial files were removed.")
            self.app.log_app(f"Add to player stopped: {result}")
        else:
            count = len(result.copied) + len(result.replaced)
            word = "file" if count == 1 else "files"
            head = f"Stopped after {count} {word}." if result.cancelled else f"Copied {count} {word} to the player."
            backup = f" Replaced games were backed up to {result.backup}." if result.backup else ""
            self.summary.configure(text=head, fg=C["accent"])
            self.status.configure(text=AFTER_COPY + backup)
            self.app.log_app(f"Add to player: {head}{backup}")
        if pc.interrupted(self.device):
            self.recover_btn.pack(side="left", padx=8)
        self.on_done()
        self._review_if_pending()

    def recover(self) -> None:
        self.start("Removing hidden partial files…", lambda: pc.recover_add(self.device), self.recovered, lock=True)

    def recovered(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=str(result))
            return
        self.recover_btn.pack_forget()
        self.status.configure(text=f"Cleaned up {result} partial file(s). Completed files were kept.")
        if self.paths:
            self.review()


class GameCatalogDialog(_Worker):
    """Choose games from the cyberdeliaAI/podbox-games release; downloads are digest-verified."""

    def __init__(self, app, folder: Path, on_downloaded: Callable[[list[Path]], None]):
        self.app, self.folder, self.on_downloaded = app, Path(folder), on_downloaded
        self.running, self.tag, self.games = False, "", []
        self.cancel = threading.Event()
        self.win = tk.Toplevel(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.win.title("Get PodBox games")
        self.win.geometry("560x520")
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        tk.Label(body, text="Get PodBox games", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        tk.Label(body, text="Games from the latest cyberdeliaAI/podbox-games release (MIT licence). Downloads come "
                            "only from that release and must match the SHA-256 digest GitHub publishes. You review "
                            "them before anything is copied to the player.", bg=C["panel"], fg=C["muted"],
                 font=app.F.small, justify="left", anchor="w", wraplength=520).pack(fill="x", pady=(4, 8))
        self.tree = ttk.Treeview(body, columns=("name", "size"), show="headings", selectmode="extended", height=12,
                                 style="Health.Treeview")
        self.tree.heading("name", text="Game")
        self.tree.heading("size", text="Size")
        self.tree.column("size", width=90, stretch=False)
        self.tree.pack(fill="both", expand=True)
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=520)
        self.status.pack(fill="x", pady=(6, 0))
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(fill="x", pady=(10, 0))
        self.download_btn = ttk.Button(footer, text="Download and review…", style="Accent.TButton",
                                       command=self.download)
        self.download_btn.pack(side="left")
        self.download_btn.state(["disabled"])
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.start("Reading the game catalogue…", pc.game_catalog, self.show_catalog)

    def busy(self, on: bool) -> None:
        self.download_btn.state(["disabled"] if on or not self.games else ["!disabled"])

    def close(self) -> None:
        self.cancel.set()
        if not self.running:
            self.win.destroy()

    def show_catalog(self, result: Any) -> None:
        if self.cancel.is_set():
            self.win.destroy()  # Closed while the catalogue was loading.
            return
        if isinstance(result, Exception):
            self.status.configure(text=f"{result}")
            return
        self.tag, self.games = result
        for index, game in enumerate(self.games):
            self.tree.insert("", "end", iid=str(index), values=(game["name"][:-4], format_bytes(game["size"])))
        self.status.configure(text=f"Release {self.tag}: {len(self.games)} games. Select the games to download.")
        self.busy(False)

    def download(self) -> None:
        chosen = [self.games[int(i)] for i in self.tree.selection()]
        if not chosen:
            self.status.configure(text="Select one or more games first.")
            return
        tag, folder = self.tag, self.folder / self.tag
        self.cancel.clear()

        def work() -> list[Path]:
            return [pc.download_game(tag, game, folder, cancel=self.cancel) for game in chosen]

        self.start(f"Downloading and verifying {len(chosen)} game(s)…", work, self.downloaded)

    def downloaded(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Download stopped: {result}")
            return
        self.win.destroy()
        self.on_downloaded(result)


class PeopleDialog(_Worker):
    """Find who PodBox shows a picture for and fetch the missing ones into /Artwork/People."""

    def __init__(self, app, device: Path, *, work: Path, engine_args: Any, open_folder: Callable[[Path], None]):
        from . import people_art
        self.people_art = people_art
        self.app, self.device, self.work, self.engine_args = app, Path(device), Path(work), engine_args
        self.running, self.people = False, []
        self.cancel = threading.Event()
        self.win = tk.Toplevel(app.root)
        self.win.title("People pictures")
        self.win.geometry("900x600")
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.fetch_btn = ttk.Button(footer, text="Fetch missing pictures", style="Accent.TButton", command=self.fetch)
        self.fetch_btn.pack(side="left")
        self.fetch_btn.state(["disabled"])
        ttk.Button(footer, text="Open Artwork/People", command=lambda: open_folder(
            self.device.joinpath(*people_art.PEOPLE)) if self.device.joinpath(*people_art.PEOPLE).is_dir()
            else open_folder(self.device)).pack(side="left", padx=8)
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        tk.Label(body, text="People pictures", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        tk.Label(body, text="PodBox shows a picture for featured artists, for each artist of a shared album artist "
                            "(\"A; B\") and for authors, from /Artwork/People/<Name>.jpg. Names match the way PodBox "
                            "matches them (case, accents, punctuation, a leading \"The\", & and \"Last, First\"). "
                            "Missing pictures are found with the same online sources as artist artwork and saved "
                            "as square baseline JPEG; existing pictures are never replaced.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=860).pack(fill="x", pady=(4, 8))
        self.tree = ttk.Treeview(body, columns=("name", "why", "picture"), show="headings", selectmode="extended",
                                 style="Health.Treeview")
        for column, text, width in (("name", "Person", 220), ("why", "Why PodBox shows them", 300),
                                    ("picture", "Picture on the player", 300)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=True)
        self.tree.pack(fill="both", expand=True)
        self.tree.tag_configure("missing", foreground=C["warn"])
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=860)
        self.status.pack(fill="x", pady=(6, 0))
        self.find()

    def busy(self, on: bool) -> None:
        missing = any(not p.picture for p in self.people)
        self.fetch_btn.state(["disabled"] if on or not missing else ["!disabled"])
        self.stop_btn.state(["!disabled"] if on else ["disabled"])

    def close(self) -> None:
        self.closing = True
        self.cancel.set()
        if not self.running:
            self.win.destroy()

    def _progress(self, text: str) -> None:
        def show() -> None:
            if self.alive():
                self.status.configure(text=text)
        self.app.ui_queue.put(("ui_callback", (show, ())))

    def find(self) -> None:
        device, cancel = self.device, self.cancel

        def work() -> list:
            index = pc.scan_content(device, cancel=cancel)
            return self.people_art.people_needed(device, books=index.books, cancel=cancel, progress=self._progress)

        self.cancel.clear()
        self.start("Reading tags on the player…", work, self.show_people)

    def show_people(self, result: Any) -> None:
        if getattr(self, "closing", False):
            self.win.destroy()
            return
        if isinstance(result, Exception):
            self.status.configure(text=str(result))
            return
        self.people = result
        self.tree.delete(*self.tree.get_children())
        for index, person in enumerate(result):
            self.tree.insert("", "end", iid=str(index), tags=() if person.picture else ("missing",),
                             values=(person.name, person.why, (person.picture + (f" · {person.source}"
                                                                                  if person.source else ""))
                                     or "Missing"))
        missing = sum(not p.picture for p in result)
        self.status.configure(text=f"{len(result)} people; {missing} without a picture. Select some, or fetch all "
                                   "missing pictures.")
        self.busy(False)

    def fetch(self) -> None:
        from . import artwork_engine as engine
        selected = [self.people[int(i)] for i in self.tree.selection()] or self.people
        names = [p.name for p in selected if not p.picture]
        if not names:
            self.status.configure(text="The selected people already have pictures.")
            return
        if not messagebox.askyesno("People pictures", f"Search online for pictures of {len(names)} people and save "
                                   f"them to /Artwork/People on the player?", parent=self.win):
            return
        device, cancel, args = self.device, self.cancel, self.engine_args
        cancel.clear()

        def work() -> dict:
            return self.people_art.fetch_pictures(device, names, self.work, args=args, creds=engine.load_credentials(),
                                                  cancel=cancel, progress=self._progress)

        self.start(f"Fetching pictures for {len(names)} people…", work, self.fetched, lock=True)

    def fetched(self, result: Any) -> None:
        if getattr(self, "closing", False):
            self.win.destroy()
            return
        if isinstance(result, Exception):
            self.status.configure(text=f"Stopped: {result}")
            return
        saved = sum(1 for text in result.values() if text.startswith("Saved"))
        self.app.log_app(f"People pictures: saved {saved} of {len(result)}")
        self.find()
        self.status.configure(text=f"Saved {saved} of {len(result)} pictures. On the player run Settings → Library → "
                                   "Maintenance → Update Art Cache, or PodBox preparation → Prepare artwork cache.")


ACTION_LABELS = {"add": "Add", "update": "Update", "merge": "Merge", "rebase": "Record", "remove": "Remove",
                 "conflict": "Kept", "kept": "Kept",
                 "present": "Present", "keep": "Up to date", "forget": "Forget"}


class SyncDialog(_Worker):
    """Choose music and playlists from a library on this computer and sync them after review."""

    ON, OFF = "☑", "☐"

    def __init__(self, app, device: Path, *, library: str = "", on_done: Callable[[], None] = lambda: None,
                 backups: Optional[Path] = None):
        from . import sync
        self.sync = sync
        self.app, self.device, self.on_done = app, Path(device), on_done
        self.backups = Path(backups) if backups is not None else None
        self.running, self.plan, self.closing = False, None, False
        self.cancel = threading.Event()
        remembered, selection, last = sync.remembered(self.device)
        self.selection = selection
        self.win = tk.Toplevel(app.root)
        self.win.title("Sync with player")
        self.win.geometry("1120x760")
        self.win.minsize(860, 600)
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=14)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.sync_btn = ttk.Button(footer, text="Sync now", style="Accent.TButton", command=self.apply)
        self.sync_btn.pack(side="left")
        self.sync_btn.state(["disabled"])
        self.review_btn = ttk.Button(footer, text="Review changes", command=self.review)
        self.review_btn.pack(side="left", padx=8)
        self.recover_btn = ttk.Button(footer, text="Clean up interrupted copy", command=self.recover)
        if pc.interrupted(self.device):
            self.recover_btn.pack(side="left")
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop after this file", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        self.stop_btn.state(["disabled"])
        tk.Label(body, text="Sync with player", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else "never"
        tk.Label(body, text="Copies the selected albums and playlists from a library on this computer. Files this app "
                            "did not copy are never changed. Removing is optional and only removes unchanged copies "
                            f"whose source is still on this computer. Last sync with this player: {when}.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=1060).pack(fill="x", pady=(4, 8))
        row = tk.Frame(body, bg=C["panel"])
        row.pack(fill="x")
        tk.Label(row, text="Library on this computer:", bg=C["panel"], fg=C["text"], font=app.F.small).pack(side="left")
        self.library_var = tk.StringVar(value=remembered or library)
        self.library_entry = ttk.Entry(row, textvariable=self.library_var)
        self.library_entry.pack(side="left", fill="x", expand=True, padx=8)
        self.choose_btn = ttk.Button(row, text="Choose…", command=self.choose)
        self.choose_btn.pack(side="left")
        self.load_btn = ttk.Button(row, text="Load", command=self.load)
        self.load_btn.pack(side="left", padx=(7, 0))
        options = tk.Frame(body, bg=C["panel"])
        options.pack(fill="x", pady=(8, 4))
        self.everything_var = tk.BooleanVar(value=selection.everything)
        ttk.Checkbutton(options, text="Sync all music in the library", variable=self.everything_var,
                        command=self.selection_changed).pack(side="left")
        self.remove_var = tk.BooleanVar(value=selection.remove_unselected)
        ttk.Checkbutton(options, text="Remove music this app copied that is no longer selected",
                        variable=self.remove_var, command=self.selection_changed).pack(side="left", padx=(18, 0))
        self.convert_var = tk.BooleanVar(value=selection.convert_hires)
        ttk.Checkbutton(options, text="Convert hi-res FLAC to 16-bit / 44.1 kHz (FFmpeg)",
                        variable=self.convert_var, command=self.selection_changed).pack(side="left", padx=(18, 0))
        panes = tk.Frame(body, bg=C["panel"])
        panes.pack(fill="both", expand=True)
        panes.columnconfigure(0, weight=3)
        panes.columnconfigure(1, weight=2)
        panes.rowconfigure(0, weight=1)
        panes.rowconfigure(1, weight=1)
        self.music_tree = self._tree(panes, "Music (click to select)", 0, 0)
        self.playlist_tree = self._tree(panes, "Playlists", 0, 1)
        self.changes = ttk.Treeview(panes, columns=("action", "player", "size", "note"), show="headings",
                                    style="Health.Treeview", height=8)
        for column, text, width in (("action", "Change", 90), ("player", "On the player", 420), ("size", "Size", 80),
                                    ("note", "Note", 360)):
            self.changes.heading(column, text=text)
            self.changes.column(column, width=width, stretch=column in ("player", "note"))
        self.changes.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        self.changes.tag_configure("kept", foreground=C["warn"])
        self.summary = tk.Label(body, text="", bg=C["panel"], fg=C["text"], font=app.F.body_b, anchor="w")
        self.summary.pack(fill="x", pady=(6, 0))
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=1060)
        self.status.pack(fill="x")
        if self.library_var.get():
            self.load()
        else:
            self.status.configure(text="Choose the music library on this computer.")

    def _tree(self, parent, heading: str, row: int, column: int) -> ttk.Treeview:
        tree = ttk.Treeview(parent, show="tree headings", selectmode="browse", style="Health.Treeview", height=10)
        tree.heading("#0", text=heading)
        tree.grid(row=row, column=column, sticky="nsew", padx=(0, 8) if column == 0 else 0)
        tree.bind("<Button-1>", lambda event, t=tree: None if "indicator" in t.identify("element", event.x, event.y)
                  else self.toggle(t, t.identify_row(event.y)))
        tree.bind("<space>", lambda _e, t=tree: self.toggle(t, t.focus()))
        return tree

    def busy(self, on: bool) -> None:
        for widget in (self.choose_btn, self.load_btn, self.review_btn, self.close_btn):
            widget.state(["disabled"] if on else ["!disabled"])
        if on:
            self.sync_btn.state(["disabled"])

    def close(self) -> None:
        self.closing = True
        self.cancel.set()
        if not self.running:
            self.win.destroy()

    def choose(self) -> None:
        name = filedialog.askdirectory(parent=self.win, title="Choose the music library on this computer")
        if name:
            self.library_var.set(name)
            self.load()

    def _library(self) -> Optional[Path]:
        text = self.library_var.get().strip()
        if not text:
            self.status.configure(text="Choose the music library on this computer.")
            return None
        return Path(text).expanduser()

    def recover(self) -> None:
        def done(result: Any) -> None:
            if isinstance(result, Exception):
                self.status.configure(text=str(result))
                return
            self.recover_btn.pack_forget()
            self.status.configure(text=f"Cleaned up {result} partial file(s). Completed files were kept.")
        self.start("Removing hidden partial files…", lambda: pc.recover_add(self.device), done, lock=True)

    def load(self) -> None:
        library = self._library()
        if library is None:
            return
        self.cancel.clear()
        self.start("Reading the library…", lambda: self.sync.library_contents(library, self.cancel), self.loaded)

    def loaded(self, result: Any) -> None:
        if self.closing:
            self.win.destroy()
            return
        if isinstance(result, Exception):
            self.status.configure(text=f"The library could not be read: {result}")
            return
        albums, playlists = result
        self.plan = None  # A review of another library must not be applied to this one.
        self.sync_btn.state(["disabled"])
        self.changes.delete(*self.changes.get_children())
        self.summary.configure(text="")
        self.music_tree.delete(*self.music_tree.get_children())
        self.playlist_tree.delete(*self.playlist_tree.get_children())
        artists: dict[str, str] = {}
        for relative in albums:
            parts = relative.split("/") if relative else ["(library folder)"]
            artist = parts[0]
            if artist not in artists:
                artists[artist] = self.music_tree.insert("", "end", iid="artist:" + artist, text=artist, open=False)
            label = "/".join(parts[1:]) or "(tracks in this folder)"
            self.music_tree.insert(artists[artist], "end", iid="album:" + relative, text=label)
        for relative in playlists:
            self.playlist_tree.insert("", "end", iid="playlist:" + relative, text=relative)
        self.refresh_marks()
        self.status.configure(text=f"{len(albums)} album folders and {len(playlists)} playlists. Select what to sync, "
                                   "then review the changes.")

    def refresh_marks(self) -> None:
        everything = self.everything_var.get()
        for artist in self.music_tree.get_children():
            children = self.music_tree.get_children(artist)
            chosen = 0
            for album in children:
                on = everything or album[6:] in self.selection.albums
                chosen += on
                self.music_tree.item(album, text=f"{self.ON if on else self.OFF}  " + self._label(album))
            mark = self.ON if chosen == len(children) else ("◩" if chosen else self.OFF)
            self.music_tree.item(artist, text=f"{mark}  {artist[7:]}")
        for playlist in self.playlist_tree.get_children():
            on = playlist[9:] in self.selection.playlists
            self.playlist_tree.item(playlist, text=f"{self.ON if on else self.OFF}  {playlist[9:]}")

    def _label(self, album: str) -> str:
        relative = album[6:]
        return "/".join(relative.split("/")[1:]) or "(tracks in this folder)"

    def toggle(self, tree: ttk.Treeview, iid: str) -> Optional[str]:
        if not iid or self.running:
            return None
        if iid.startswith("playlist:"):
            self.selection.playlists ^= {iid[9:]}
        elif not self.everything_var.get():
            albums = [iid[6:]] if iid.startswith("album:") else [c[6:] for c in self.music_tree.get_children(iid)]
            if all(a in self.selection.albums for a in albums):
                self.selection.albums -= set(albums)
            else:
                self.selection.albums |= set(albums)
        self.selection_changed()
        return None

    def selection_changed(self) -> None:
        self.selection.everything = self.everything_var.get()
        self.selection.remove_unselected = self.remove_var.get()
        self.selection.convert_hires = self.convert_var.get()
        self.refresh_marks()
        self.plan = None
        self.sync_btn.state(["disabled"])
        self.changes.delete(*self.changes.get_children())
        self.summary.configure(text="")

    def review(self) -> None:
        library = self._library()
        if library is None:
            return
        selection = self.sync.Selection(self.selection.everything, set(self.selection.albums),
                                        set(self.selection.playlists), self.selection.remove_unselected,
                                        self.selection.convert_hires)
        ffmpeg = self.app.ffmpeg_path_var.get().strip() if hasattr(self.app, "ffmpeg_path_var") else ""
        self.cancel.clear()
        self.start("Comparing the library with the player…",
                   lambda: self.sync.plan_sync(self.device, library, selection, cancel=self.cancel,
                                               progress=self._progress, ffmpeg=ffmpeg), self.reviewed)

    def _progress(self, text: str) -> None:
        def show() -> None:
            if self.alive():
                self.status.configure(text=text)
        self.app.ui_queue.put(("ui_callback", (show, ())))

    def reviewed(self, result: Any) -> None:
        if self.closing:
            self.win.destroy()
            return
        self.changes.delete(*self.changes.get_children())
        if isinstance(result, Exception):
            self.plan = None
            self.summary.configure(text="The changes could not be reviewed.")
            self.status.configure(text=str(result))
            return
        self.plan = result
        order = {"remove": 0, "update": 1, "merge": 1, "rebase": 1, "add": 2, "conflict": 3, "kept": 4, "present": 5}
        shown = sorted((a for a in result.actions if a.kind in order), key=lambda a: (order[a.kind], a.player))
        for index, action in enumerate(shown[:5000]):
            self.changes.insert("", "end", iid=str(index), tags=("kept",) if action.kind in ("conflict", "kept") else (),
                                values=(ACTION_LABELS[action.kind], action.player,
                                        format_bytes(action.size) if action.size else "", action.note))
        self.summary.configure(text=result.summary(), fg=C["text"] if result.fits else C["warn"])
        self.status.configure(text=" ".join(result.warnings) or "Review the changes, then sync.")
        self.sync_btn.state(["!disabled"] if result.changes and result.fits else ["disabled"])

    def apply(self) -> None:
        plan = self.plan
        if plan is None or self.running:
            return
        removals = len(plan.of("remove"))
        warning = f"\n\n{removals} file(s) this app copied earlier will be deleted from the player." if removals else ""
        if not messagebox.askyesno("Sync with player", f"{plan.summary()}{warning}\n\nSync now? Keep the player "
                                   "connected until it finishes.", parent=self.win):
            return
        self.cancel.clear()
        self.stop_btn.state(["!disabled"])
        self.start("Syncing… Keep the player connected.",
                   lambda: self.sync.apply_sync(plan, cancel=self.cancel, progress=self._progress,
                                                backups=self.backups), self.applied,
                   lock=True)

    def applied(self, result: Any) -> None:
        self.stop_btn.state(["disabled"])
        self.plan = None
        self.sync_btn.state(["disabled"])
        self.app.config["sync_source"] = self.library_var.get()
        if isinstance(result, Exception):
            self.summary.configure(text="The sync stopped.", fg=C["warn"])
            self.status.configure(text=f"{result} Completed files are recorded; hidden partial files were removed.")
            self.app.log_app(f"Sync stopped: {result}")
        else:
            head = (f"{'Stopped' if result.cancelled else 'Synced'}: {result.added} added, {result.updated} updated, "
                    f"{result.removed} removed" + (f", {result.merged} playlist(s) merged" if result.merged else "")
                    + (f", {result.converted} converted" if result.converted else "")
                    + (f", {len(result.skipped)} skipped" if result.skipped else "") + ".")
            self.summary.configure(text=head, fg=C["accent"])
            self.status.configure(text=(" ".join(result.skipped[:3]) + " " if result.skipped else "") + AFTER_COPY
                                  + (f" The player's earlier playlist versions are backed up in {result.backup}."
                                     if result.backup else ""))
            self.app.log_app(f"Sync with player: {head}")
        self.on_done()
        if self.closing:
            self.win.destroy()


class KnownArtistsDialog(_Worker):
    """Edit /.rockbox/library/user/known_artists.txt: names PodBox keeps whole in guest credits."""

    def __init__(self, app, device: Path, *, backups: Path):
        from . import people_art
        self.people_art = people_art
        self.app, self.device, self.backups = app, Path(device), Path(backups)
        self.running, self.credits = False, []
        self.cancel = threading.Event()
        self.stamp: Optional[tuple[int, int]] = None
        self.loaded = ""
        self.win = tk.Toplevel(app.root)
        self.win.title("Known artists")
        self.win.geometry("940x640")
        self.win.configure(bg=C["panel"])
        self.win.transient(app.root)
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        body = tk.Frame(self.win, bg=C["panel"], padx=18, pady=16)
        body.pack(fill="both", expand=True)
        footer = tk.Frame(body, bg=C["panel"])
        footer.pack(side="bottom", fill="x", pady=(10, 0))
        self.save_btn = ttk.Button(footer, text="Save list", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.close_btn = ttk.Button(footer, text="Close", command=self.close)
        self.close_btn.pack(side="right")
        self.stop_btn = ttk.Button(footer, text="Stop", command=self.cancel.set)
        self.stop_btn.pack(side="right", padx=8)
        self.stop_btn.state(["disabled"])
        tk.Label(body, text="Known artists", bg=C["panel"], fg=C["text"], font=app.F.title).pack(anchor="w")
        tk.Label(body, text="PodBox reads guest credits (\"feat. …\") and cuts them at commas, & and \"and\", unless "
                            "the name is an artist with albums on the player or is listed here, one name per line, "
                            "spelt as in the tags (lines starting with # are notes). Find split credits reads every "
                            "track's tags; tick the ones that are one name. The list applies after the next boot, or "
                            "after switching Featured Artists off and on.",
                 bg=C["panel"], fg=C["muted"], font=app.F.small, justify="left", anchor="w",
                 wraplength=900).pack(fill="x", pady=(4, 8))
        pane = tk.PanedWindow(body, orient="horizontal", bg=C["panel"], sashwidth=6, bd=0)
        pane.pack(fill="both", expand=True)
        left = tk.Frame(pane, bg=C["panel"])
        tk.Label(left, text=f"/{'/'.join(people_art.KNOWN_ARTISTS)}", bg=C["panel"], fg=C["faint"],
                 font=app.F.tiny, anchor="w").pack(fill="x")
        self.text = tk.Text(left, bg=C["input"], fg=C["text"], insertbackground=C["text"], font=app.F.mono,
                            wrap="none", relief="flat", padx=8, pady=8, undo=True, width=40)
        self.text.pack(fill="both", expand=True)
        pane.add(left, minsize=260)
        right = tk.Frame(pane, bg=C["panel"])
        row = tk.Frame(right, bg=C["panel"])
        row.pack(fill="x")
        self.find_btn = ttk.Button(row, text="Find split credits", command=self.find)
        self.find_btn.pack(side="left")
        self.add_btn = ttk.Button(row, text="Add selected to the list", command=self.add_selected)
        self.add_btn.pack(side="left", padx=(7, 0))
        self.tree = ttk.Treeview(right, columns=("credit", "read", "tracks"), show="headings", selectmode="extended",
                                 style="Health.Treeview")
        for column, text, width in (("credit", "Credit", 200), ("read", "PodBox reads", 220), ("tracks", "Tracks", 60)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=column != "tracks")
        self.tree.pack(fill="both", expand=True, pady=(6, 0))
        pane.add(right, minsize=320)
        self.status = tk.Label(body, text="", bg=C["panel"], fg=C["muted"], font=app.F.small, anchor="w",
                               justify="left", wraplength=900)
        self.status.pack(fill="x", pady=(6, 0))
        try:
            self.loaded, self.stamp = people_art.read_known_artists(self.device)
        except (pc.ContentError, OSError) as exc:
            self.readable = False
            self.text.configure(state="disabled")
            self.save_btn.state(["disabled"])
            self.status.configure(text=str(exc), fg=C["warn"])
        else:
            self.readable = True
            self.text.insert("1.0", self.loaded or "# Names PodBox should keep whole in guest credits\n")
            self.text.edit_modified(False)
            self.status.configure(text=f"{len(people_art.known_names(self.loaded))} name(s) listed." if self.stamp
                                  else "The player has no known_artists.txt yet; saving creates it.")

    def busy(self, on: bool) -> None:
        for button in (self.find_btn, self.add_btn, self.save_btn):
            button.state(["disabled"] if on or button is self.save_btn and not self.readable else ["!disabled"])
        self.stop_btn.state(["!disabled"] if on else ["disabled"])
        if self.readable:
            self.text.configure(state="disabled" if on else "normal")

    def progress(self, text: str) -> None:
        self.app.ui_queue.put(("ui_callback", (lambda: self.alive() and self.running and
                                               self.status.configure(text=text), ())))

    def find(self) -> None:
        self.cancel.clear()
        extra = self.people_art.known_names(self.text.get("1.0", "end-1c"))

        def work() -> Any:
            tracks = self.people_art.player_tracks(self.device, cancel=self.cancel, progress=self.progress)
            return self.people_art.split_credits(tracks, extra)

        self.start("Reading the player's tags…", work, self.found)

    def found(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Could not read the player: {result}", fg=C["bad"])
            return
        self.credits = result
        self.tree.delete(*self.tree.get_children())
        for index, credit in enumerate(result):
            self.tree.insert("", "end", iid=str(index), values=(credit.text, " · ".join(credit.parts), credit.tracks))
        self.status.configure(text=f"{len(result)} credit(s) PodBox reads as several people. Select the ones that "
                                   "are one name and add them; the others are really several guests.", fg=C["muted"])

    def add_selected(self) -> None:
        chosen = [self.credits[int(i)].text for i in self.tree.selection()]
        present = {name.casefold() for name in self.people_art.known_names(self.text.get("1.0", "end-1c"))}
        new = [name for name in dict.fromkeys(chosen) if name.casefold() not in present]
        if not new:
            self.status.configure(text="Select credits that aren't listed yet.", fg=C["warn"])
            return
        current = self.text.get("1.0", "end-1c")
        self.text.insert("end", ("" if not current or current.endswith("\n") else "\n") + "\n".join(new) + "\n")
        self.status.configure(text=f"Added {len(new)} name(s). Review the list, then save it.", fg=C["muted"])

    def save(self) -> None:
        value = self.text.get("1.0", "end-1c")
        before = self.people_art.known_names(self.loaded)
        after = self.people_art.known_names(value)
        if value == self.loaded or (not self.stamp and not after):
            self.status.configure(text="No changes to save.", fg=C["muted"])
            return
        added = [n for n in after if n.casefold() not in {b.casefold() for b in before}]
        removed = [n for n in before if n.casefold() not in {a.casefold() for a in after}]
        detail = "\n".join([f"+ {n}" for n in added[:15]] + [f"− {n}" for n in removed[:15]]) or "Comments changed."
        backup = f"\n\nThe current file is first copied to a verified backup in\n{self.backups}" if self.stamp else ""
        if not messagebox.askyesno("Save known artists", f"Save {len(after)} name(s) to the player?\n\n{detail}"
                                   + backup, parent=self.win):
            return
        stamp = self.stamp
        self.start("Saving…", lambda: (self.people_art.save_known_artists(self.device, value, stamp, self.backups),
                                       self.people_art.read_known_artists(self.device)), self.saved, lock=True)

    def saved(self, result: Any) -> None:
        if isinstance(result, Exception):
            self.status.configure(text=f"Not saved: {result}", fg=C["bad"])
            return
        backup, (self.loaded, self.stamp) = result
        self.text.edit_modified(self.text.get("1.0", "end-1c") != self.loaded)
        self.app.log_app("Saved known_artists.txt on the player" + (f"; backup: {backup}" if backup else ""))
        self.status.configure(text="Saved. PodBox reads it at the next boot, or after switching Featured Artists "
                                   "off and on.", fg=C["ok"])

    def close(self) -> None:
        self.cancel.set()
        if self.running:
            self.status.configure(text="Stopping…")
            self.win.after(200, self.close)
            return
        if str(self.text.cget("state")) == "normal" and self.text.edit_modified() and \
                self.text.get("1.0", "end-1c") != self.loaded and \
                not messagebox.askyesno("Close", "Close without saving your changes?", parent=self.win):
            return
        self.win.destroy()
