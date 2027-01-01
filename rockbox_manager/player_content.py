# SPDX-License-Identifier: GPL-2.0-only
"""PodBox player content: games and e-books, reviewed additions and backed-up removals.

PodBox finds games (``.pbg``) and e-books anywhere on the disk after each USB
session; ``/Games`` and ``/Books/<Author>`` are conventions. Albums go to
``/Music/<Album artist>/<Album>`` so the existing Rockbox database updater keeps
supporting them. Nothing under ``.rockbox/library`` (``games.dat``, ``books.dat``,
reading positions) is ever written: those belong to the player.

Additions are planned first (FAT names, path length, case-insensitive collisions,
free space, format checks) and copied only after review: each file is written
under a hidden ``.rlm-…part`` name, which PodBox's scans skip, verified by
re-reading and then renamed. A journal on the player lets an interrupted copy be
cleaned up. Existing files are never overwritten, except a game with the same
cart id, which is an explicit update whose previous file is backed up first.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

import requests

from . import ebooks, pbg
from . import self_update
from .common import DISC_FOLDER
from .media_tools import linked

JOURNAL = "rockbox-library-manager-content-journal.json"
MAX_DEPTH = 12               # apps-ipod/files/file_index.c
MAX_ENTRIES = 200_000
CARTS_MAX = 64               # apps-ipod/games/arcade/shelf.c
FAT_MAX_FILE = 4 * 1024**3 - 1
MAX_PATH_BYTES = 259         # MAX_PATH 260 including the terminator
PARTIAL_EXAMPLE = ".rlm-0123abcd.part"
FREE_MARGIN = 64 * 1024**2
AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".mp2", ".mpa", ".m4a", ".m4b", ".mp4", ".aac", ".alac", ".flac", ".ogg", ".oga", ".opus", ".spx",
    ".wv", ".ape", ".wma", ".wav", ".aif", ".aiff", ".mpc", ".ac3", ".shn", ".tta"})
COMPANION_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".lrc", ".lrc8", ".snc",
                                  ".cue", ".md"})
LYRICS_EXTENSIONS = (".lrc", ".lrc8", ".snc")
SPOKEN_GENRES = ("audiobook", "audio book", "spoken word")
SPOKEN_EXACT = {"book", "books", "spoken", "speech", "non-music", "nonmusic"}
PODCAST_GENRES = {"podcast", "podcasts"}
GAMES_RELEASE_API = "https://api.github.com/repos/cyberdeliaAI/podbox-games/releases/latest"
GAMES_DOWNLOAD = "https://github.com/cyberdeliaAI/podbox-games/releases/download/"
_FAT_BAD = re.compile(r'[\x00-\x1f\x7f:<>*?/|"\\]')
_FIX_PART = str.maketrans({c: "_" for c in "*/:<>?\\|"} | {'"': "'"})

Progress = Callable[[str], None]


class ContentError(RuntimeError):
    pass


def name_key(text: str) -> str:
    """How FAT (and PodBox) compare names: case-insensitive. macOS lists names on FAT
    and APFS in decomposed Unicode (NFD) while tags are precomposed (NFC), so both
    are normalised before comparing."""
    return unicodedata.normalize("NFC", str(text)).casefold()


def _skip(name: str, depth: int) -> bool:
    """PodBox's scan rules (database/scan_skip.h, files/file_index.c)."""
    if (len(name) > 1 and name[0] == "." and name[1].isalpha()) or name.startswith("._") or name == "__MACOSX":
        return True
    return depth == 0 and name.casefold() in ("$recycle.bin", "recycled", "artwork", "system volume information")


def _relative(device: Path, path: Path) -> str:
    return "/" + path.relative_to(device).as_posix()


class FetchManifest:
    """A read-only view of the files PodBox's fetch_pb wrote (tools/fetch/fetchlib.py Manifest): on a player
    /.rockbox/fetch/fetch-manifest.json, on a music folder on this computer fetch-manifest.json at its top.
    Paths are relative to that root; a file is fetch_pb's only while its SHA-1 still matches."""

    NAME = "fetch-manifest.json"
    MAX_BYTES = 32 * 1024 * 1024

    def __init__(self, folder: Path) -> None:
        folder = Path(folder).resolve()
        player = next((p for p in (folder, *folder.parents) if (p / ".rockbox").is_dir()), None)
        self.root = player or folder
        path = (player / ".rockbox" / "fetch" if player else folder) / self.NAME
        self.files: dict[str, dict] = {}
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_size <= self.MAX_BYTES:
                data = json.loads(path.read_text(encoding="utf-8"))
                files = data.get("files") if isinstance(data, dict) else None
                if isinstance(files, dict):
                    self.files = {name_key(str(k)): v for k, v in files.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            self.files = {}

    def source(self, path: Path, tool: str) -> str:
        """"fetch_pb" for a file the tool wrote and nobody changed since, "fetch_pb (edited)" once changed,
        else "". Tools: lyric_fetch, notes_fetch, art_fetch."""
        if not self.files:
            return ""
        path = Path(path).resolve()
        try:
            relative = path.relative_to(self.root).as_posix()
        except ValueError:
            relative = path.as_posix()
        entry = self.files.get(name_key(relative))
        if not entry or entry.get("tool") != tool:
            return ""
        try:
            digest = hashlib.sha1()
            with path.open("rb") as fp:
                for block in iter(lambda: fp.read(1 << 16), b""):
                    digest.update(block)
            same = digest.hexdigest() == entry.get("sha1")
        except OSError:
            same = False
        return "fetch_pb" if same else "fetch_pb (edited)"


def lyrics_title_name(title: str) -> str:
    """A track title as PodBox names its lyrics file (strutil.c fix_path_part)."""
    return title.translate(_FIX_PART)


def is_notes_page(relative: str) -> bool:
    """A PodBox liner-notes page: a .md or .txt in /Notes, or notes.* / bio.* in a folder (notes_files.c)."""
    parts = PurePosixPath(relative).parts
    name = parts[-1] if len(parts) > 1 else ""
    stem, dot, extension = name.rpartition(".")
    if not dot or ("." + extension).casefold() not in (".md", ".txt") or name.startswith(".") or not stem:
        return False
    if len(parts) >= 3 and parts[1].casefold() == "notes":
        return True
    return len(parts) >= 3 and stem.casefold() in ("notes", "bio")


# ----------------------------------------------------------------------------------------------
# Listing
# ----------------------------------------------------------------------------------------------
@dataclass
class GameEntry:
    relative: str
    size: int
    cart: Optional[pbg.Cart] = None
    error: str = ""
    builtin: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.cart.display_name(PurePosixPath(self.relative).name) if self.cart else PurePosixPath(self.relative).stem


@dataclass
class BookEntry:
    relative: str
    size: int
    book: Optional[ebooks.Book] = None
    error: str = ""


@dataclass
class ContentIndex:
    device: Path
    games: list[GameEntry]
    books: list[BookEntry]
    warnings: list[str]
    playlists: list = field(default_factory=list)   # playlists.PlayerPlaylist, filled by the GUI listing
    synced: set = field(default_factory=set)         # casefolded player paths copied by Sync
    notes: list = field(default_factory=list)        # liner-notes page files (notes.read_pages makes pages)


def scan_content(device: Path, *, cancel: Optional[threading.Event] = None,
                 progress: Progress = lambda _: None) -> ContentIndex:
    """List games and e-books as PodBox finds them; reads only file headers and metadata."""
    device = Path(device)
    if not (device / ".rockbox").is_dir():
        raise ContentError("Choose a player root containing .rockbox.")
    cancel = cancel or threading.Event()
    games: list[GameEntry] = []
    books: list[BookEntry] = []
    notes: list[Path] = []
    pending = [(device, 0)]
    seen = 0
    while pending:
        folder, depth = pending.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if cancel.is_set():
                raise ContentError("Listing cancelled.")
            seen += 1
            if seen > MAX_ENTRIES:
                raise ContentError("The player holds too many files to list.")
            if _skip(entry.name, depth) or entry.is_symlink():
                continue
            path = Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                if depth + 1 < MAX_DEPTH:
                    pending.append((path, depth + 1))
                continue
            suffix = path.suffix.casefold()
            if suffix == ".pbg":
                games.append(_game(device, path))
            elif suffix in ebooks.BOOK_EXTENSIONS:
                progress(f"Reading {path.name}")
                books.append(_book(device, path))
            elif suffix in (".md", ".txt") and is_notes_page(_relative(device, path)):
                notes.append(path)
    builtin = device / ".rockbox" / "games"
    if builtin.is_dir() and not builtin.is_symlink():
        for path in sorted(builtin.iterdir()):
            if path.suffix.casefold() == ".pbg" and path.is_file() and not path.is_symlink():
                entry = _game(device, path)
                entry.builtin = True
                games.append(entry)
    warnings = _game_warnings(games)
    games.sort(key=lambda g: (g.builtin, g.name.casefold()))
    books.sort(key=lambda b: ((b.book.authors[0] if b.book and b.book.authors else "~").casefold(),
                              (b.book.title if b.book else b.relative).casefold()))
    return ContentIndex(device, games, books, warnings, notes=notes)


def _game(device: Path, path: Path) -> GameEntry:
    entry = GameEntry(_relative(device, path), path.stat().st_size)
    try:
        entry.cart = pbg.read_cart(path)
        entry.notes.extend(entry.cart.problems)
    except (pbg.CartError, OSError) as exc:
        entry.error = str(exc)
    return entry


def _book(device: Path, path: Path) -> BookEntry:
    entry = BookEntry(_relative(device, path), path.stat().st_size)
    try:
        entry.book = ebooks.read_book(path)
    except (ebooks.BookError, OSError) as exc:
        entry.error = str(exc)
    return entry


def _game_warnings(games: list[GameEntry]) -> list[str]:
    warnings = []
    ids = Counter(g.cart.cart_id for g in games if g.cart)
    for cart_id, count in sorted(ids.items()):
        if count > 1:
            names = ", ".join(g.relative for g in games if g.cart and g.cart.cart_id == cart_id)
            warnings.append(f"{count} games share save id {cart_id} ({names}); they share saved games and scores.")
            for game in games:
                if game.cart and game.cart.cart_id == cart_id:
                    game.notes.append("Shares its save id with another game.")
    if len(games) > CARTS_MAX:
        warnings.append(f"The Arcade menu lists at most {CARTS_MAX} games; {len(games)} were found.")
    return warnings


# ----------------------------------------------------------------------------------------------
# Planning additions
# ----------------------------------------------------------------------------------------------
@dataclass
class PlanItem:
    kind: str                                  # "album" | "game" | "book"
    title: str
    sources: list[Path]
    destinations: list[str]                    # player-relative POSIX paths, "/Music/…"
    size: int
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    replaces: Optional[str] = None             # a game update replacing this player path
    skipped: list[str] = field(default_factory=list)  # identical files already on the player
    tracks_from: list["PlanItem"] = field(default_factory=list)  # a playlist's album items

    @property
    def ready(self) -> bool:
        return not self.problems


@dataclass
class AddPlan:
    device: Path
    items: list[PlanItem]
    free: int
    stamps: dict[str, tuple[int, int]]

    @property
    def ready_items(self) -> list[PlanItem]:
        """Items that will copy something; identical items already on the player are left out."""
        return [item for item in self.items if item.ready and item.sources]

    @property
    def size(self) -> int:
        return sum(item.size for item in self.ready_items)

    @property
    def fits(self) -> bool:
        return self.size + FREE_MARGIN <= self.free

    def summary(self) -> str:
        counts = Counter(item.kind for item in self.ready_items)
        words = {"album": ("album", "albums"), "game": ("game", "games"), "book": ("e-book", "e-books"),
                 "playlist": ("playlist", "playlists")}
        parts = [f"{counts[k]} {words[k][counts[k] != 1]}" for k in ("album", "game", "book", "playlist") if counts[k]]
        blocked = sum(1 for item in self.items if item.problems)
        present = sum(1 for item in self.items if not item.problems and not item.sources)
        from .common import format_bytes
        text = " · ".join(parts or ["Nothing to copy"]) + f" · {format_bytes(self.size)}"
        text += f" · {'fits' if self.fits else 'does not fit'} ({format_bytes(self.free)} free)"
        return (text + (f" · {present} already on the player" if present else "")
                + (f" · {blocked} blocked" if blocked else ""))


def fat_name(text: str, fallback: str, limit: int = 96) -> str:
    """A FAT-safe, visible path component: no reserved characters, no trailing dots/spaces."""
    value = _FAT_BAD.sub("_", " ".join(str(text).split()))[:limit].rstrip(". ")
    value = value or fallback
    if value.startswith("."):
        value = "_" + value[1:]
    if value.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                       *(f"LPT{i}" for i in range(1, 10))}:
        value = "_" + value
    return value


def classify(paths: list[Path]) -> list[tuple[str, Path, Optional[list[Path]]]]:
    """Group dropped files/folders into albums (folders of audio), games and e-books.

    Loose audio files become one album per source folder that holds only those tracks.
    """
    found: list[tuple[str, Path, Optional[list[Path]]]] = []
    loose_audio: dict[Path, list[Path]] = {}
    for path in map(Path, paths):
        if path.is_symlink():
            continue
        if path.is_dir():
            for root, dirs, files in os.walk(path):
                dirs[:] = sorted(d for d in dirs if not _skip(d, 1) and not (Path(root) / d).is_symlink())
                names = sorted(f for f in files if not _skip(f, 1))
                if any(Path(f).suffix.casefold() in AUDIO_EXTENSIONS for f in names):
                    found.append(("album", Path(root), None))
                for name in names:
                    suffix = Path(name).suffix.casefold()
                    if suffix == ".pbg":
                        found.append(("game", Path(root) / name, None))
                    elif suffix in ebooks.BOOK_EXTENSIONS:
                        found.append(("book", Path(root) / name, None))
        elif path.is_file():
            suffix = path.suffix.casefold()
            if suffix in (".m3u", ".m3u8"):
                found.append(("playlist", path, None))
            elif suffix == ".pbg":
                found.append(("game", path, None))
            elif suffix in ebooks.BOOK_EXTENSIONS:
                found.append(("book", path, None))
            elif suffix in AUDIO_EXTENSIONS:
                loose_audio.setdefault(path.parent, []).append(path)
    for folder, files in loose_audio.items():
        found.append(("album", folder, sorted(set(files))))
    unique, seen = [], set()
    for kind, path, files in found:
        key = (kind, str(path), tuple(map(str, files or ())))
        if key not in seen:
            seen.add(key)
            unique.append((kind, path, files))
    return unique


def _first(values: dict[str, list[str]], *keys: str) -> str:
    for key in keys:
        if values.get(key):
            return values[key][0]
    return ""


def _album(folder: Path, files: Optional[list[Path]] = None) -> PlanItem:
    from .tags import read_values
    audio = files or sorted(p for p in folder.iterdir() if p.is_file() and not p.is_symlink()
                            and p.suffix.casefold() in AUDIO_EXTENSIONS and not _skip(p.name, 1))
    stems = {name_key(p.stem) for p in files} if files else set()
    artists, albums, genres, unreadable = Counter(), Counter(), Counter(), 0
    for track in audio:
        try:
            values = read_values(track, ("artist", "albumartist", "album", "genre", "title"))
        except Exception:  # TagError or a parser failure; never guess values from a broken file
            unreadable += 1
            continue
        if files and values.get("title"):
            stems.add(name_key(lyrics_title_name(values["title"][0])))  # lyrics may be named after the title
        if _first(values, "albumartist", "artist"):
            artists[_first(values, "albumartist", "artist")] += 1
        if values.get("album"):
            albums[values["album"][0]] += 1
        for genre in values.get("genre", []):
            genres[genre.strip().casefold()] += 1
    companions = sorted(
        p for p in folder.iterdir() if p.is_file() and not p.is_symlink()
        and p.suffix.casefold() in COMPANION_EXTENSIONS and not _skip(p.name, 1)
        and (not files or p.suffix.casefold() in LYRICS_EXTENSIONS and name_key(p.stem) in stems))
    artist = artists.most_common(1)[0][0] if artists else ""
    album = albums.most_common(1)[0][0] if albums else ""
    item = PlanItem("album", f"{artist or folder.parent.name} – {album or folder.name}", [], [], 0)
    if not artist or not album:
        item.notes.append("Album artist or album tag missing; the folder name is used for the player folder. "
                          "Review tags first for a correct PodBox library.")
    if unreadable:
        item.notes.append(f"{unreadable} track(s) have unreadable tags.")
    if len(artists) > 1:
        item.notes.append("Tracks name different album artists; the most common one is used for the folder.")
    disc = bool(DISC_FOLDER.fullmatch(folder.name))
    album_folder = folder.parent if disc else folder
    target = PurePosixPath("/Music") / fat_name(artist, fat_name(album_folder.parent.name, "Unknown Artist")) / \
        fat_name(album, fat_name(album_folder.name, "Unknown Album"))
    if disc:
        target = target / fat_name(folder.name, "Disc")
        item.title += f" ({folder.name})"
    if any(g.startswith(SPOKEN_GENRES) or g in SPOKEN_EXACT for g in genres):
        item.notes.append("Spoken-word genre: PodBox files it as an audiobook when every track's genre says so.")
    if any(g in PODCAST_GENRES for g in genres):
        item.notes.append("Podcast genre: PodBox files it as a podcast show.")
    for source in audio + companions:
        item.sources.append(source)
        item.destinations.append(str(target / (fat_name(source.stem, "Track") + source.suffix)))
        item.size += source.stat().st_size
        if source.stat().st_size > FAT_MAX_FILE:
            item.problems.append(f"{source.name} is larger than FAT32's 4 GiB file limit.")
    unsupported = sorted({p.suffix.lower() for p in audio if p.suffix.casefold() in (".wma", ".tta", ".alac")})
    if unsupported:
        item.notes.append(f"PodBox may not play {', '.join(unsupported)} files.")
    return item


def _game_item(path: Path, device_games: dict[str, str]) -> PlanItem:
    item = PlanItem("game", path.stem, [path], [], path.stat().st_size)
    try:
        cart = pbg.read_cart(path)
    except (pbg.CartError, OSError) as exc:
        item.problems.append(f"Not a valid PodBox game: {exc}")
        item.destinations.append("")
        return item
    item.title = cart.display_name(path.name) + (f" {cart.version}" if cart.version else "")
    item.problems.extend(cart.problems)
    existing = device_games.get(cart.cart_id)
    if existing and existing.startswith("/.rockbox/"):
        item.problems.append("A built-in game uses the same save id; it cannot be replaced.")
        item.destinations.append(existing)
    elif existing:
        item.replaces = existing
        item.destinations.append(existing)
        item.notes.append(f"Updates {existing}; saved games and scores are kept (same save id {cart.cart_id}).")
    else:
        item.destinations.append(str(PurePosixPath("/Games") / (fat_name(cart.name or path.stem, "Game") + ".pbg")))
    return item


def _book_item(path: Path) -> PlanItem:
    item = PlanItem("book", path.stem, [path], [], path.stat().st_size)
    try:
        book = ebooks.read_book(path)
    except (ebooks.BookError, OSError) as exc:
        item.problems.append(f"Not a readable e-book: {exc}")
        item.destinations.append("")
        return item
    author = book.authors[0] if book.authors else ""
    item.title = f"{book.title or path.stem}" + (f" — {author}" if author else "")
    item.problems.extend(book.problems)
    item.notes.extend(book.warnings)
    folder = PurePosixPath("/Books") / fat_name(author, "Unknown Author")
    item.destinations.append(str(folder / (fat_name(book.title or path.stem, "Book") + path.suffix.lower())))
    return item


def _playlist_work(reset: bool = False) -> Path:
    import tempfile
    root = Path(tempfile.gettempdir()) / f"rlm-playlists-{os.getpid()}"
    if reset:
        shutil.rmtree(root, ignore_errors=True)
    root.mkdir(mode=0o700, exist_ok=True)
    return root


def _playlist_items(path: Path) -> list[PlanItem]:
    """A playlist from this computer: its tracks (per album folder) plus a PodBox .m3u8 for /Playlists."""
    import tempfile

    from . import playlists
    try:
        playlist = playlists.read_local(path)
    except (playlists.PlaylistError, OSError) as exc:
        item = PlanItem("playlist", path.stem, [], [""], 0, problems=[f"Not a readable playlist: {exc}"])
        return [item]
    by_folder: dict[Path, list[Path]] = {}
    for track in playlist.tracks:
        by_folder.setdefault(track.parent, []).append(track)
    albums = [_album(folder, sorted(set(tracks))) for folder, tracks in by_folder.items()]
    players = {source.resolve(): dest for album in albums for source, dest in zip(album.sources, album.destinations)}
    entries = [(players[t.resolve()], *playlists.track_label(t)) for t in playlist.tracks if t.resolve() in players]
    work = Path(tempfile.mkdtemp(prefix="playlist-", dir=_playlist_work()))
    generated = work / (fat_name(playlist.name, "Playlist") + ".m3u8")
    generated.write_bytes(playlists.render(entries))
    item = PlanItem("playlist", f"{playlist.name} ({len(entries)} tracks)", [generated],
                    [f"{playlists.PLAYLIST_DIR}/{generated.name}"], generated.stat().st_size)
    if playlist.missing:
        item.notes.append(f"{len(playlist.missing)} entries were not found and are left out.")
    if not entries:
        item.problems.append("None of its tracks were found on this computer.")
    item.tracks_from = albums
    return albums + [item]


def plan_add(device: Path, paths: list[Path], *, index: Optional[ContentIndex] = None,
             cancel: Optional[threading.Event] = None, progress: Progress = lambda _: None) -> AddPlan:
    device = Path(device).resolve(strict=True)
    cancel = cancel or threading.Event()
    if not (device / ".rockbox").is_dir():
        raise ContentError("Choose a player root containing .rockbox.")
    for path in map(Path, paths):
        resolved = path.resolve()
        if resolved == device or device in resolved.parents:
            raise ContentError(f"{path} is already on the player.")
    index = index or scan_content(device, cancel=cancel)
    _playlist_work(reset=True)  # Generated playlists of an earlier review are no longer needed.
    device_games = {g.cart.cart_id: g.relative for g in index.games if g.cart}
    items: list[PlanItem] = []
    for kind, path, files in classify(list(paths)):
        if cancel.is_set():
            raise ContentError("Review cancelled.")
        progress(f"Checking {path.name}")
        if kind == "album":
            items.append(_album(path, files))
        elif kind == "game":
            items.append(_game_item(path, device_games))
        elif kind == "playlist":
            items.extend(_playlist_items(path))
        else:
            items.append(_book_item(path))
    _check_destinations(device, items)
    for item in items:
        blocked = [t for t in item.tracks_from if t.problems]
        if item.kind == "playlist" and blocked:
            item.problems.append(f"{len(blocked)} of its album folders cannot be copied; fix those first.")
    stamps = {str(s): _stamp(s) for item in items for s in item.sources}
    return AddPlan(device, items, shutil.disk_usage(device).free, stamps)


def _stamp(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _existing(device: Path, relative: str) -> Optional[Path]:
    """Find a file at this player path, matching each component case-insensitively like FAT."""
    path = device
    for part in PurePosixPath(relative).parts[1:]:
        try:
            names = {name_key(name): name for name in os.listdir(path)}
        except (FileNotFoundError, NotADirectoryError):
            return None
        if name_key(part) not in names:
            return None
        path = path / names[name_key(part)]
    return path


def _host_path_ok(device: Path, relative: str) -> bool:
    """FAT's 259-byte player path, and on Windows the full host path including the partial name."""
    if len(relative.encode("utf-8")) > MAX_PATH_BYTES:
        return False
    if os.name == "nt":
        target = device.joinpath(*PurePosixPath(relative).parts[1:])
        return len(str(target.parent / PARTIAL_EXAMPLE)) <= 259 and len(str(target)) <= 259
    return True


def _check_destinations(device: Path, items: list[PlanItem]) -> None:
    claimed: dict[str, tuple[int, str, Path]] = {}
    music_ignored = _existing(device, "/Music/database.ignore") is not None
    for item in items:
        keep_sources, keep_destinations = [], []
        for source, relative in zip(item.sources, item.destinations):
            if not relative:
                continue
            if not _host_path_ok(device, relative):
                item.problems.append(f"The player path for {source.name} is too long for FAT (259 bytes).")
                continue
            key = name_key(relative)
            if key in claimed:
                owner, title, first = claimed[key]
                if source.stat().st_size == first.stat().st_size and _sha256(source) == _sha256(first):
                    item.skipped.append(relative)  # The same bytes are already part of this copy.
                    item.size -= source.stat().st_size
                    continue
                item.problems.append(f"{relative} is also used by {title}" if owner != id(item)
                                     else f"Two files in {item.title} would both become {relative}.")
                continue
            claimed[key] = (id(item), item.title, source)
            existing = _existing(device, relative)
            if existing is not None and existing.is_file() and existing.stat().st_size == source.stat().st_size \
                    and _sha256(existing) == _sha256(source):
                item.skipped.append(relative)
                item.size -= source.stat().st_size
                continue
            if existing is not None and item.replaces is None:
                if source.suffix.casefold() in LYRICS_EXTENSIONS:
                    item.notes.append(f"The player already has other lyrics at {relative}; they are kept.")
                    continue
                item.problems.append(f"A different file already exists at {relative}; nothing is overwritten.")
                continue
            keep_sources.append(source)
            keep_destinations.append(relative)
        item.sources, item.destinations = keep_sources, keep_destinations
        if item.skipped and not item.sources and not item.problems:
            item.replaces = None
            item.notes = ["Already on the player; nothing to copy."]
        if item.kind == "album" and music_ignored:
            item.notes.append("/Music contains database.ignore, so PodBox's database skips this folder.")


# ----------------------------------------------------------------------------------------------
# Copying
# ----------------------------------------------------------------------------------------------
@dataclass
class AddResult:
    copied: list[str]
    replaced: list[str]
    backup: Optional[Path]
    cancelled: bool


def _journal_path(device: Path) -> Path:
    return device / ".rockbox" / JOURNAL


def _write_json_atomic(path: Path, data: dict) -> None:
    """Create our own temporary file beside the journal or sync manifest."""
    if linked(path.parent) or linked(path):
        raise ContentError("The player state folder and file must not be links.")
    temporary = path.with_name(f".rlm-{uuid.uuid4().hex}.tmp")
    fp = temporary.open("x", encoding="utf-8")
    try:
        with fp:
            json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_journal(device: Path, data: dict) -> None:
    _write_json_atomic(_journal_path(device), data)


def _player_path(device: Path, relative: str) -> Path:
    parts = PurePosixPath(relative).parts
    if not relative.startswith("/") or ".." in parts or len(parts) < 2:
        raise ContentError(f"Unsafe player path: {relative}")
    path = device
    for part in parts[1:]:
        path /= part
        if linked(path):
            raise ContentError(f"Player path contains a link: {relative}")
    if not path.resolve().is_relative_to(device):
        raise ContentError(f"Player path escapes the player: {relative}")
    return path


def apply_add(plan: AddPlan, backup_root: Path, *, cancel: Optional[threading.Event] = None,
              progress: Progress = lambda _: None) -> AddResult:
    """Copy reviewed items; stop between files when cancelled. Never overwrites other files."""
    device, cancel = plan.device, cancel or threading.Event()
    if _journal_path(device).exists():
        raise ContentError("An interrupted copy needs cleaning up first (Recover interrupted copy).")
    items = plan.ready_items
    if not plan.fits:
        raise ContentError("The reviewed content does not fit on the player.")
    for item in items:
        for source in item.sources:
            if _stamp(source) != plan.stamps.get(str(source)):
                raise ContentError(f"{source.name} changed after review. Review again.")
    copied, replaced, created_dirs = [], [], []
    backup: Optional[Path] = None
    journal = {"schema": 1, "started": time.time(), "partials": []}
    _write_journal(device, journal)
    try:
        for item in items:
            for source, relative in zip(item.sources, item.destinations):
                if cancel.is_set():
                    return AddResult(copied, replaced, backup, True)
                target = _player_path(device, relative)
                if item.replaces is None and _existing(device, relative) is not None:
                    raise ContentError(f"{relative} appeared on the player after review; nothing was overwritten.")
                for parent in reversed([p for p in target.parents if device in p.parents]):
                    if not parent.exists():
                        parent.mkdir()
                        created_dirs.append(parent)
                partial = target.parent / f".rlm-{uuid.uuid4().hex[:8]}.part"
                journal["partials"].append(_relative(device, partial))
                _write_journal(device, journal)
                progress(f"Copying {source.name}")
                digest = _copy_verified(source, partial)
                if item.replaces is not None:
                    previous = _player_path(device, item.replaces)
                    if previous.exists():
                        backup = backup or _new_backup(backup_root, "replaced")
                        _backup_file(device, previous, backup)
                    os.replace(partial, target)
                    replaced.append(relative)
                else:
                    if target.exists() or _existing(device, relative) is not None:
                        partial.unlink()
                        raise ContentError(f"{relative} appeared on the player during the copy.")
                    _rename_new(partial, target)
                    copied.append(relative)
                if _sha256(target) != digest:
                    raise ContentError(f"{relative} could not be verified after renaming.")
                journal["partials"].remove(_relative(device, partial))
                _write_journal(device, journal)
        return AddResult(copied, replaced, backup, False)
    finally:
        _cleanup_partials(device, journal["partials"])
        for folder in reversed(created_dirs):
            try:
                folder.rmdir()  # only if still empty (cancelled before anything landed)
            except OSError:
                pass
        _journal_path(device).unlink(missing_ok=True)


def _copy_verified(source: Path, partial: Path) -> str:
    digest = hashlib.sha256()
    with source.open("rb") as reader, partial.open("xb") as writer:
        for block in iter(lambda: reader.read(1024 * 1024), b""):
            digest.update(block)
            writer.write(block)
        writer.flush()
        os.fsync(writer.fileno())
    stat = source.stat()
    os.utime(partial, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    if _sha256(partial) != digest.hexdigest():
        raise ContentError(f"Copy of {source.name} did not verify; it was removed.")
    return digest.hexdigest()


def _cleanup_partials(device: Path, partials: list[str]) -> None:
    for relative in list(partials):
        try:
            path = _player_path(device, relative)
            if path.name.startswith(".rlm-") and path.name.endswith(".part"):
                path.unlink(missing_ok=True)
        except (ContentError, OSError):
            pass


def write_new_file(target: Path, data: bytes, device: Optional[Path] = None) -> None:
    """Write small new content (lyrics, notes) through a hidden verified partial, never over a file.

    On a player the partial is journaled first, so an interruption is cleaned up by recover_add."""
    folder = target.parent
    if name_key(target.name) in {name_key(n) for n in os.listdir(folder)}:
        raise ContentError("a file of that name exists; nothing was overwritten")
    _write_small(target, data, device, replace=False)


def replace_file(target: Path, data: bytes, stamp: tuple[int, int], backup_root: Path,
                 device: Optional[Path] = None) -> Path:
    """Replace a reviewed text file: refuse if it changed since it was read, keep a verified local backup."""
    if target.is_symlink() or not target.is_file():
        raise ContentError(f"{target.name} is no longer there; nothing was written.")
    if _stamp(target) != tuple(stamp):
        raise ContentError(f"{target.name} changed after it was opened; nothing was written.")
    backup_root = Path(backup_root).resolve()
    if device is not None and (backup_root == device.resolve() or device.resolve() in backup_root.parents):
        raise ContentError("Backups must be local, outside the player.")
    backup = _new_backup(backup_root, "replaced")
    destination = backup / target.name
    shutil.copy2(target, destination)
    if _sha256(destination) != _sha256(target):
        raise ContentError(f"Backup of {target.name} did not verify; nothing was written.")
    (backup / "manifest.json").write_text(json.dumps({"schema": 1, "kind": "replaced-text",
                                                      "file": str(target)}, indent=2))
    _write_small(target, data, device, replace=True, stamp=stamp)
    return backup


def _rename_new(partial: Path, target: Path) -> None:
    """Move a verified partial to a new name without ever replacing a file: a hard link fails if the
    name exists (in any case on a case-insensitive disk); FAT has no links, so it falls back to rename."""
    try:
        os.link(partial, target)
    except FileExistsError:
        raise ContentError("a file of that name appeared; nothing was overwritten") from None
    except OSError:
        os.rename(partial, target)
        return
    partial.unlink()


def _write_small(target: Path, data: bytes, device: Optional[Path], *, replace: bool,
                 stamp: Optional[tuple[int, int]] = None) -> None:
    folder = target.parent
    if device is not None and interrupted(device):
        raise ContentError("An interrupted copy on the player needs cleaning up first: open Add to player… "
                           "and choose Clean up interrupted copy.")
    partial = folder / f".rlm-{uuid.uuid4().hex[:8]}.part"
    if device is not None:
        _write_journal(device, {"schema": 1, "started": time.time(), "partials": [_relative(device, partial)]})
    try:
        with partial.open("xb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        if partial.read_bytes() != data:
            raise ContentError("The new file did not verify.")
        if replace:
            if _stamp(target) != tuple(stamp or ()):
                raise ContentError(f"{target.name} changed while saving; nothing was written.")
            os.replace(partial, target)
        else:
            if name_key(target.name) in {name_key(n) for n in os.listdir(folder)}:
                raise ContentError("a file of that name appeared; nothing was overwritten")
            _rename_new(partial, target)
        if target.read_bytes() != data:
            raise ContentError(f"{target.name} did not verify after saving.")
    finally:
        partial.unlink(missing_ok=True)
        if device is not None:
            _journal_path(device).unlink(missing_ok=True)


def recover_add(device: Path) -> int:
    """Remove hidden partial files left by an interrupted copy; complete files stay."""
    path = _journal_path(Path(device))
    if linked(path.parent) or linked(path):
        raise ContentError("The player state folder and file must not be links.")
    if not path.exists():
        return 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        partials = [p for p in data.get("partials", []) if isinstance(p, str)]
    except (OSError, ValueError, AttributeError):
        partials = []
    _cleanup_partials(Path(device), partials)
    path.unlink()
    return len(partials)


def interrupted(device: Path) -> bool:
    return _journal_path(Path(device)).exists()


# ----------------------------------------------------------------------------------------------
# Removing and save backups
# ----------------------------------------------------------------------------------------------
def _new_backup(backup_root: Path, kind: str) -> Path:
    folder = Path(backup_root) / f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{uuid.uuid4().hex[:8]}"
    folder.mkdir(parents=True, mode=0o700)
    return folder


def _backup_file(device: Path, path: Path, backup: Path) -> Path:
    destination = backup / path.relative_to(device)
    if destination.exists():
        raise ContentError(f"A backup of {path.name} already exists in this backup; nothing was replaced.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)
    if _sha256(destination) != _sha256(path):
        raise ContentError(f"Backup of {path.name} did not verify; nothing was removed.")
    return destination


def remove_content(device: Path, relatives: list[str], backup_root: Path) -> Path:
    """Move games or e-books into a verified local backup, then delete them from the player."""
    device = Path(device).resolve(strict=True)
    backup_root = Path(backup_root).resolve()
    if backup_root == device or device in backup_root.parents:
        raise ContentError("Backups must be local, outside the player.")
    paths = []
    for relative in relatives:
        if relative.casefold().startswith("/.rockbox/"):
            raise ContentError("Built-in games and player files cannot be removed here.")
        path = _player_path(device, relative)
        allowed = {".pbg", *ebooks.BOOK_EXTENSIONS, ".m3u", ".m3u8"}
        if (path.suffix.casefold() not in allowed and not is_notes_page(relative)) or path.is_symlink() \
                or not path.is_file():
            raise ContentError(f"Only games, e-books, playlists and notes pages can be removed here: {relative}")
        paths.append(path)
    backup = _new_backup(backup_root, "removed")
    for path in paths:
        _backup_file(device, path, backup)
    (backup / "manifest.json").write_text(json.dumps({"schema": 1, "kind": "removed-player-content",
                                                      "device": str(device), "files": relatives}, indent=2))
    for path in paths:
        path.unlink()
    return backup


def backup_game_saves(device: Path, cart_ids: list[str], backup_root: Path) -> tuple[Path, int]:
    """Copy saves, scores, options and data for these cart ids (not one-time resume snapshots)."""
    games = Path(device) / ".rockbox" / "games"
    backup = _new_backup(backup_root, "game-saves")
    count = 0
    for cart_id in cart_ids:
        if not re.fullmatch(r"[0-9a-f]{16}", cart_id):
            raise ContentError(f"Invalid save id {cart_id}")
        candidates = [games / "saves" / f"{cart_id}.sav", games / "scores" / f"{cart_id}.sco",
                      games / "options" / f"{cart_id}.opt"]
        data = games / "data" / cart_id
        if data.is_dir() and not data.is_symlink():
            candidates.extend(p for p in sorted(data.rglob("*")) if p.is_file() and not p.is_symlink())
        for path in candidates:
            if path.is_file() and not path.is_symlink():
                _backup_file(Path(device), path, backup)
                count += 1
    (backup / "manifest.json").write_text(json.dumps({"schema": 1, "kind": "podbox-game-saves",
                                                      "device": str(device), "carts": cart_ids}, indent=2))
    return backup, count


# ----------------------------------------------------------------------------------------------
# Game catalogue (cyberdeliaAI/podbox-games)
# ----------------------------------------------------------------------------------------------
def game_catalog(session_factory=requests.Session) -> tuple[str, list[dict]]:
    """Latest podbox-games release: .pbg assets with sizes and SHA-256 digests; no credentials."""
    try:
        return _game_catalog(session_factory)
    except (requests.RequestException, ValueError) as exc:
        raise ContentError("The game catalogue is unavailable. Check the connection and try again later.") from exc


def _game_catalog(session_factory) -> tuple[str, list[dict]]:
    with session_factory() as session:
        session.trust_env = False
        with session.get(GAMES_RELEASE_API, timeout=(3.05, 10), stream=True, allow_redirects=False,
                         headers={"Accept": "application/vnd.github+json",
                                  "User-Agent": "Rockbox Library Manager"}) as response:
            if response.status_code != 200:
                raise ContentError("The game catalogue is unavailable. Try again later.")
            chunks, size = [], 0
            for chunk in response.iter_content(8192):
                size += len(chunk)
                if size > 1024 * 1024:
                    raise ContentError("The game catalogue response is too large.")
                chunks.append(chunk)
    data = json.loads(b"".join(chunks))
    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not re.fullmatch(r"v[\w.-]{1,40}", tag) or data.get("draft"):
        raise ContentError("The game catalogue release is not recognised.")
    games = []
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict):
            continue
        name, digest, size = asset.get("name"), asset.get("digest"), asset.get("size")
        if (isinstance(name, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}\.pbg", name)
                and isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
                and type(size) is int and 0 < size <= pbg.MAX_CART_BYTES):
            games.append({"name": name, "size": size, "sha256": digest[7:]})
    return tag, sorted(games, key=lambda g: g["name"])


def download_game(tag: str, asset: dict, folder: Path, *, cancel: Optional[threading.Event] = None,
                  session_factory=requests.Session) -> Path:
    if not re.fullmatch(r"v[\w.-]{1,40}", tag) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}\.pbg", asset["name"]):
        raise ContentError("Unsupported game download.")
    path = self_update.fetch_verified(f"{GAMES_DOWNLOAD}{tag}/{asset['name']}", asset, folder, cancel=cancel,
                                      session_factory=session_factory, max_bytes=pbg.MAX_CART_BYTES)
    pbg.read_cart(path)  # Reject anything that is not a valid cart before it can be reviewed.
    return path
