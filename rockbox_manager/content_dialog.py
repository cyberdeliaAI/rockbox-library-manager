# SPDX-License-Identifier: GPL-2.0-only
"""Tk windows for adding albums, games and e-books to a PodBox player, and the game catalogue."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable, Optional

from . import player_content as pc
from .common import format_bytes
from .ui_theme import C

KIND_LABELS = {"album": "Album", "game": "Game", "book": "E-book"}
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
        tk.Label(body, text="Albums go to /Music/<Album artist>/<Album>, games to /Games and e-books to "
                            "/Books/<Author>. Every item is checked first; nothing on the player is overwritten. "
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
                                                            pc.AUDIO_EXTENSIONS | {".pbg"} | set(pc.ebooks.BOOK_EXTENSIONS)))),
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
                             values=(person.name, person.why, person.picture or "Missing"))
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
