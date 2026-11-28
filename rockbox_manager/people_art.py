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
from .player_content import AUDIO_EXTENSIONS, ContentError, _skip, fat_name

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


def _known_artists(device: Path) -> list[str]:
    path = Path(device) / ".rockbox/library/user/known_artists.txt"
    if not path.is_file() or path.is_symlink():
        return []
    with path.open("rb") as fp:
        text = fp.read(256 * 1024).decode("utf-8", "replace")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


def people_needed(device: Path, *, books: Optional[list] = None, cancel: Optional[threading.Event] = None,
                  progress: Progress = lambda _: None) -> list[Person]:
    """Read every track's artist, album artist and title on the player; never writes."""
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
    names = {a for t in tracks for a in t[:2] if a} | set(_known_artists(device))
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
    for person in people.values():
        person.picture = next((pictures[k] for k in keys(person.name) if k in pictures), "")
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
