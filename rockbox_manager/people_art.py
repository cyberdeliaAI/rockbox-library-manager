# SPDX-License-Identifier: GPL-2.0-only
# The name reduction follows Anthony Fletcher's PodBox apps-ipod/metadata/art_name.c
# (GPL-2.0-or-later), https://github.com/anthonyfletcher/podbox/blob/a438f3a4f2a1c3894fee99959ba5506760d1a514/apps-ipod/metadata/art_name.c
"""PodBox people pictures in /Artwork/People: who needs one, which exist, and fetching new ones.

PodBox shows a picture for featured (guest) artists, for each artist of a split
album artist ("A; B") and for authors, taken from ``/Artwork/People/<Name>.jpg``
(artwork-guide.md, featured-artists-guide.md). Names are matched the way the
player matches them: letters and digits only, Latin letters lowercased and
unaccented, ``&`` as "and", a leading "The" ignored, and "Last, First" also read
as "First Last".
"""
from __future__ import annotations

import os
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import guest_credits
from .player_content import AUDIO_EXTENSIONS, ContentError, FetchManifest, _skip, fat_name

PEOPLE = ("Artwork", "People")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp")
MAX_DEPTH = 16                 # database/tagcache.c
LATIN_FOLD = ("aaaaaaAceeeeiiiidnooooo-ouuuuyTS" "aaaaaaAceeeeiiiidnooooo-ouuuuyTy"
              "aaaaaaccccccccddddeeeeeeeeeegggg" "gggghhhhiiiiiiiiiiIIjjkkklllllll"
              "lllnnnnnnnnnooooooOOrrrrrrssssss" "ssttttttuuuuuuuuuuuuwwyyyzzzzzzs")
PAIRS = {"A": "ae", "O": "oe", "S": "ss", "T": "th", "I": "ij"}
Progress = Callable[[str], None]


def _char(c: str) -> str:
    """art_name.c add_char(): keep, fold or drop one character."""
    code = ord(c)
    if 0xFF01 <= code <= 0xFF5E:
        code -= 0xFEE0
        c = chr(code)
    if code < 0x80:
        if "A" <= c <= "Z":
            return c.lower()
        if "a" <= c <= "z" or "0" <= c <= "9":
            return c
        return "and" if c == "&" else ""
    if (code < 0xC0 or 0x0300 <= code <= 0x036F or 0x2000 <= code <= 0x2BFF or 0x3000 <= code <= 0x303F
            or 0xFE00 <= code <= 0xFE0F):
        return ""
    if code < 0x180:
        folded = LATIN_FOLD[code - 0xC0]
        return "" if folded == "-" else folded if folded >= "a" else PAIRS[folded]
    return c


def _symbol(c: str) -> str:
    code = ord(c)
    if 0xFF01 <= code <= 0xFF5E:
        c = chr(code - 0xFEE0)
    return "" if ord(c) <= 0x20 or c in " 　" else c.lower() if "A" <= c <= "Z" else c


def _part(text: str, first: bool, rule=_char) -> str:
    if first and len(text.encode("utf-8")) > 4 and text[:4].lower() == "the ":
        text = text[4:]
    return "".join(rule(c) for c in text)


def name_key(name: str) -> str:
    """The reduction PodBox hashes for a person's picture (art_name_hash)."""
    name = unicodedata.normalize("NFC", str(name))
    if len(name.encode("utf-8")) > 5 and name[-5:].lower() == ", the":
        name = name[:-5]
    return _part(name, True) or _part(name, True, _symbol)


def alt_key(name: str) -> str:
    """"Pratchett, Terry" read as "Terry Pratchett" (art_name_alt_hash); empty without exactly one comma."""
    name = unicodedata.normalize("NFC", str(name))
    if name.count(",") != 1:
        return ""
    before, after = name.split(",")
    return _part(after[1:] if after.startswith(" ") else after, True) + _part(before, False)


def keys(name: str) -> set[str]:
    return {k for k in (name_key(name), alt_key(name)) if k}


@dataclass
class Person:
    name: str
    reasons: Counter = field(default_factory=Counter)
    picture: str = ""        # player path of an existing /Artwork/People picture
    source: str = ""         # "fetch_pb" when PodBox's fetch_pb art saved that picture (unchanged since)

    @property
    def why(self) -> str:
        labels = {"split": "artist of a shared album artist", "guest": "featured on {} track(s)",
                  "author": "author of {} e-book(s)"}
        return "; ".join(labels[r].format(n) for r, n in self.reasons.items())


def existing_pictures(device: Path) -> dict[str, str]:
    """Map name keys to /Artwork/People pictures already on the player."""
    folder = Path(device).joinpath(*PEOPLE)
    found: dict[str, str] = {}
    if folder.is_dir() and not folder.is_symlink():
        for path in sorted(folder.iterdir()):
            if path.suffix.casefold() in IMAGE_EXTENSIONS and path.is_file() and not path.is_symlink():
                for key in keys(path.stem):
                    found.setdefault(key, "/" + "/".join(PEOPLE) + "/" + path.name)
    return found


KNOWN_ARTISTS = (".rockbox", "library", "user", "known_artists.txt")   # library_files.h
MAX_KNOWN_BYTES = 256 * 1024


def known_artists_path(device: Path) -> Path:
    return Path(device).joinpath(*KNOWN_ARTISTS)


def known_names(text: str) -> list[str]:
    """Names as db_featured.c read_known_artists() reads them: a BOM dropped, # lines and blanks skipped."""
    return [line.strip(" \t\r") for line in text.lstrip("\ufeff").split("\n")
            if line.strip(" \t\r") and not line.lstrip(" \t").startswith("#")]


def read_known_artists(device: Path) -> tuple[str, Optional[tuple[int, int]]]:
    """The player's known_artists.txt and the stamp to check before saving over it; ("", None) if absent."""
    path = known_artists_path(device)
    if path.is_symlink() or path.exists() and not path.is_file():
        raise ContentError("known_artists.txt is not a regular file; edit it on the player instead.")
    if not path.exists():
        return "", None
    stamp = (path.stat().st_size, path.stat().st_mtime_ns)
    data = path.read_bytes()
    if len(data) > MAX_KNOWN_BYTES:
        raise ContentError("known_artists.txt is larger than 256 KB; edit it in a text editor.")
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n"), stamp
    except UnicodeDecodeError:
        raise ContentError("known_artists.txt isn't UTF-8 text; edit it in a text editor so no names change.") \
            from None


def save_known_artists(device: Path, text: str, stamp: Optional[tuple[int, int]], backups: Path) -> Optional[Path]:
    """Write the reviewed list: a new file, or the old one replaced only if unchanged, after a local backup.

    This is the one file in /.rockbox/library the app writes: PodBox's guide asks owners to keep it."""
    from .player_content import replace_file, write_new_file
    device = Path(device)
    folder = known_artists_path(device).parent
    if not folder.is_dir() or folder.is_symlink():
        raise ContentError("This player has no /.rockbox/library/user folder; start PodBox on it once first.")
    data = (text.replace("\r\n", "\n").rstrip("\n") + "\n").encode("utf-8")
    if len(data) > MAX_KNOWN_BYTES:
        raise ContentError("The list is larger than 256 KB.")
    if stamp is None:
        write_new_file(known_artists_path(device), data, device)
        return None
    return replace_file(known_artists_path(device), data, stamp, backups, device)


def _known_artists(device: Path) -> list[str]:
    try:
        return known_names(read_known_artists(device)[0])
    except (ContentError, OSError):
        return []


@dataclass
class SplitCredit:
    """A guest credit PodBox reads as several people, e.g. "Earth, Wind & Fire" as three."""
    text: str
    parts: list[str]
    tracks: int = 0
    example: str = ""


def split_credits(tracks: list[tuple[str, str, str]], extra_known=()) -> list[SplitCredit]:
    """Credits after "feat." and the like that PodBox cuts into several names, most frequent first."""
    names = {albumartist or artist for artist, albumartist, _ in tracks if albumartist or artist} | set(extra_known)
    known = guest_credits.KnownArtists(names)
    found: dict[str, SplitCredit] = {}
    for artist, _albumartist, title in tracks:
        for text in (title, artist):
            run = " ".join(guest_credits.credit_run(text).split())
            if not run:
                continue
            parts = guest_credits.guest_names(text, known)
            if len(parts) > 1:
                credit = found.setdefault(guest_credits.name_key(run), SplitCredit(run, parts, 0, text))
                credit.tracks += 1
    return sorted(found.values(), key=lambda c: (-c.tracks, c.text.casefold()))


def player_tracks(device: Path, *, cancel: Optional[threading.Event] = None,
                  progress: Progress = lambda _: None) -> list[tuple[str, str, str]]:
    """(artist, album artist, title) of every track on the player; reads tags only."""
    from mutagen import File as MutagenFile

    from .tags import values_from_audio
    device, cancel = Path(device), cancel or threading.Event()
    tracks: list[tuple[str, str, str]] = []
    pending, seen = [(device, 0)], 0
    while pending:
        folder, depth = pending.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if cancel.is_set():
                raise ContentError("Search cancelled.")
            if _skip(entry.name, depth) or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth + 1 < MAX_DEPTH:
                    pending.append((Path(entry.path), depth + 1))
                continue
            if Path(entry.name).suffix.casefold() not in AUDIO_EXTENSIONS:
                continue
            seen += 1
            if seen % 50 == 0:
                progress(f"Reading tags: {seen} tracks")
            try:
                audio = MutagenFile(entry.path, easy=True)
                values = values_from_audio(audio, ("artist", "albumartist", "title")) if audio else {}
            except Exception:
                continue
            tracks.append(tuple((values.get(k) or [""])[0] for k in ("artist", "albumartist", "title")))
    return tracks


def people_needed(device: Path, *, books: Optional[list] = None, cancel: Optional[threading.Event] = None,
                  progress: Progress = lambda _: None) -> list[Person]:
    """Read every track's artist, album artist and title on the player; never writes."""
    tracks = player_tracks(device, cancel=cancel, progress=progress)
    # PodBox knows a track's album artist (its artist when that is empty), as tagcache.c fills it.
    names = {albumartist or artist for artist, albumartist, _ in tracks if albumartist or artist} | \
        set(_known_artists(device))
    known = guest_credits.KnownArtists(names)
    people: dict[str, Person] = {}

    def add(name: str, reason: str) -> None:
        name = " ".join(name.split())
        key = name_key(name)
        if key:
            people.setdefault(key, Person(name)).reasons[reason] += 1

    for artist, albumartist, title in tracks:
        if ";" in albumartist:
            for part in albumartist.split(";"):
                add(part, "split")
        for guest in dict.fromkeys(guest_credits.guest_names(title, known) + guest_credits.guest_names(artist, known)):
            add(guest, "guest")
    for book in books or []:
        for author in (book.book.authors if getattr(book, "book", None) else ())[:1]:
            add(author, "author")
    pictures = existing_pictures(device)
    fetched = FetchManifest(device)
    for person in people.values():
        person.picture = next((pictures[k] for k in keys(person.name) if k in pictures), "")
        if person.picture:
            person.source = fetched.source(Path(device) / person.picture.lstrip("/"), "art_fetch")
    return sorted(people.values(), key=lambda p: (bool(p.picture), p.name.casefold()))


def picture_path(device: Path, name: str) -> Path:
    return Path(device).joinpath(*PEOPLE, fat_name(name, "Person") + ".jpg")


def fetch_pictures(device: Path, names: list[str], work: Path, *, args, creds,
                   cancel: Optional[threading.Event] = None, progress: Progress = lambda _: None) -> dict[str, str]:
    """Fetch and save square baseline JPEG pictures through the existing artwork engine.

    Each image is prepared locally, then copied to the player under a hidden name and
    renamed. Existing pictures are never replaced. Returns name -> result text.
    """
    from . import artwork_engine as engine
    from .player_content import _copy_verified
    device, cancel = Path(device), cancel or threading.Event()
    work.mkdir(parents=True, exist_ok=True)
    existing = existing_pictures(device)
    results: dict[str, str] = {}
    session, limiter = engine.requests.Session(), engine.RateLimiter(args)
    try:
        for name in names:
            if cancel.is_set():
                break
            if any(k in existing for k in keys(name)):
                results[name] = "A picture is already on the player."
                continue
            progress(f"Finding a picture of {name}…")
            local = work / (fat_name(name, "Person") + ".jpg")
            local.unlink(missing_ok=True)
            candidates = engine.artist_candidates(name, creds, args, session, limiter)
            chosen, notes = engine._save_best_candidate(candidates, local, args, session, limiter)
            if chosen is None or not local.is_file():
                results[name] = notes or "No suitable picture found."
                continue
            target = picture_path(device, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                results[name] = "A file with this name already exists; nothing was overwritten."
                continue
            partial = target.parent / f".rlm-{os.getpid()}-{abs(hash(name))}.part"
            try:
                _copy_verified(local, partial)
                os.rename(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            existing.update({k: str(target) for k in keys(name)})
            results[name] = f"Saved from {chosen.source}."
    finally:
        session.close()
    return results
