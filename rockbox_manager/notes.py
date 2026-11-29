# SPDX-License-Identifier: GPL-2.0-only
# Page naming and matching follow Anthony Fletcher's PodBox apps-ipod/viewers/notes_viewer/notes_files.c
# and docs/podbox/notes-guide.md (GPL-2.0-or-later),
# https://github.com/anthonyfletcher/podbox/tree/a438f3a4f2a1c3894fee99959ba5506760d1a514
"""PodBox liner notes and biographies: which pages the player has, and writing new ones.

Pages are Markdown (or .txt) files: ``/Notes/Albums/<Artist> - <Album>.md`` for an
album, ``/Notes/People/<Name>.md`` for a person, any other folder of ``/Notes`` for
anything else, or ``notes.md`` / ``bio.md`` beside the music, named after their
folders. A page in /Notes wins over the same page beside the music, and ``.md`` over
``.txt``. Names are matched with the reduction /Artwork's pictures use, so capitals,
accents, punctuation and a leading "The" don't matter.

Nothing here is written without a review: new pages never replace a file, and an
edited page is replaced only if it hasn't changed since it was opened, after a
verified local backup.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Optional

from . import player_content as pc
from .people_art import _part, alt_key, name_key

NOTES_DIR = "Notes"
READ_LIMIT = 32 * 1024        # a page is read only up to its first 32 KB
MAX_LINKS = 512               # names past the 512th on a page stay plain text
MAX_NAME = 192                # a longer name in brackets stays plain text
CONFIG_KEY = "liner notes"
FETCH_MANIFEST = (".rockbox", "fetch", "fetch-manifest.json")
PIECES = {"albums", "tracks", "mentions", "pages", "played", "contents", "artist", "album", "year", "genre",
          "composer", "grouping", "comment", "tracks.count", "discs", "length", "plays", "track"}
_PIECE = re.compile(r"\{\{\s*([A-Za-z.]+)")
_LINK = re.compile(r"\[([^\[\]\n]+)\](?!\()")
ENABLE_HINT = "Settings > Library > Music > Liner Notes and Biographies > Enabled"


class NotesError(RuntimeError):
    pass


def work_key(artist: str, title: str) -> str:
    """The reduction art_name_work_hash() hashes: artist then title, "The" skipped at the start."""
    kept = _part(artist, True) if artist else ""
    return kept + _part(title, not kept) if title else ""


def page_name(relative: str) -> tuple[str, str, str]:
    """(kind, name, folder) of a page file, as notes_files.c names it."""
    parts = PurePosixPath(relative).parts
    stem = parts[-1].rpartition(".")[0]
    if len(parts) >= 3 and parts[1].casefold() == NOTES_DIR.casefold():
        folder = parts[2] if len(parts) > 3 else ""
        if folder.casefold() == "people":
            return "person", stem, "People"
        if folder.casefold() == "albums":
            return "album", stem, "Albums"
        return "other", stem, folder
    folder, parent = parts[-2], parts[-3] if len(parts) > 3 else ""
    if stem.casefold() == "bio":
        return "person", folder, "beside the music"
    return "album", f"{parent} - {folder}" if parent else folder, "beside the music"


def _split(name: str) -> tuple[str, str]:
    artist, dash, title = name.partition(" - ")
    return (artist, title) if dash else ("", name)


def page_keys(kind: str, name: str, folder: str) -> set[str]:
    """Keys a lookup can find this page by (people: name, "Last, First" and, in /Notes, the name without a
    "(qualifier)"; albums: artist+title, title)."""
    if kind == "person":
        bare = re.sub(r" \([^()]*\)$", "", name) if folder != "beside the music" else name
        return {k for k in (name_key(name), alt_key(name), name_key(bare)) if k}
    if kind == "album":
        artist, title = _split(name)
        return {k for k in ("w:" + work_key(artist, title), "t:" + name_key(title)) if len(k) > 2}
    return {f"o:{name_key(folder)}/{name_key(name)}"}


def primary_key(kind: str, name: str, folder: str) -> str:
    """The key two pages of the same name share (one of them is used)."""
    if kind == "person":
        return name_key(name)
    if kind == "album":
        artist, title = _split(name)
        return "w:" + work_key(artist, title)
    return f"o:{name_key(folder)}/{name_key(name)}"


def person_matches(page: "Page", name: str) -> bool:
    """nw_person_is(): the name's key against the page's name, "Last, First" and bare name; its
    "Last, First" key against the page's name and "Last, First"."""
    key, alt = name_key(name), alt_key(name)
    full = {k for k in (name_key(page.name), alt_key(page.name)) if k}
    return bool(key and key in page_keys("person", page.name, page.folder) or alt and alt in full)


def album_keys(artist: str, album: str) -> tuple[str, str]:
    """How the player looks for an album's page: album artist (else artist) and title, else the title."""
    return "w:" + work_key(artist, album), "t:" + name_key(album)


@dataclass
class Page:
    relative: str
    path: Path
    kind: str                      # album, person or other
    name: str
    folder: str
    size: int = 0
    used: bool = True
    note: str = ""
    source: str = "yours"          # yours, fetch_pb, fetch_pb (edited)

    @property
    def beside(self) -> bool:
        return self.folder == "beside the music"

    @property
    def rank(self) -> int:
        return 2 if self.path.suffix.casefold() == ".md" else 1


@dataclass
class NotesIndex:
    pages: list[Page] = field(default_factory=list)
    enabled: Optional[bool] = None
    warnings: list[str] = field(default_factory=list)

    def for_album(self, artist: str, album: str) -> Optional[Page]:
        """The page the player opens for an album: by artist and title, else by title; /Notes first."""
        for key in album_keys(artist, album):
            matches = [p for p in self.pages if p.used and p.kind == "album" and key in page_keys("album", p.name, "")]
            if matches:
                matches.sort(key=lambda p: (p.beside, -p.rank))
                return matches[0]
        return None

    def for_person(self, name: str) -> Optional[Page]:
        matches = [p for p in self.pages if p.used and p.kind == "person" and person_matches(p, name)]
        matches.sort(key=lambda p: (p.beside, -p.rank))
        return matches[0] if matches else None


def liner_notes_enabled(device: Path) -> Optional[bool]:
    """The player's "liner notes" setting from config.cfg; off unless it says on. None without a config."""
    config = Path(device) / ".rockbox" / "config.cfg"
    if config.is_symlink() or not config.is_file():
        return None
    try:
        lines = config.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        key, colon, value = line.partition(":")
        if colon and key.strip().casefold() == CONFIG_KEY:
            return value.strip().casefold() in ("on", "yes", "true")
    return False


def _fetch_manifest(device: Path) -> dict:
    path = Path(device).joinpath(*FETCH_MANIFEST)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        files = data.get("files") if isinstance(data, dict) else None
        return {str(k).casefold(): v for k, v in files.items() if isinstance(v, dict)} if isinstance(files, dict) else {}
    except (OSError, ValueError):
        return {}


def read_pages(device: Path, files: list[Path]) -> NotesIndex:
    """Pages from the file list the player listing found, with which one the player uses for each name."""
    device = Path(device)
    index = NotesIndex(enabled=liner_notes_enabled(device))
    fetched = _fetch_manifest(device)
    for path in files:
        relative = pc._relative(device, path)
        kind, name, folder = page_name(relative)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        page = Page(relative, path, kind, name, folder, size)
        entry = fetched.get(relative.lstrip("/").casefold())
        if entry and entry.get("tool") == "notes_fetch":
            try:
                same = hashlib.sha1(path.read_bytes()).hexdigest() == entry.get("sha1")
            except OSError:
                same = False
            page.source = "fetch_pb" if same else "fetch_pb (edited)"
        if size > READ_LIMIT:
            page.note = "Larger than 32 KB: PodBox reads only the first 32 KB."
        index.pages.append(page)
    # Which page wins where two have the same name: /Notes over beside the music, .md over .txt.
    groups: dict[tuple, list[Page]] = {}
    for page in index.pages:
        identity = (page.kind, primary_key(page.kind, page.name, page.folder) or page.relative.casefold())
        if page.beside:
            identity += (str(PurePosixPath(page.relative).parent).casefold(),)
        groups.setdefault(identity, []).append(page)
    for pages in groups.values():
        pages.sort(key=lambda p: (p.beside, -p.rank, p.relative.casefold()))
        for loser in pages[1:]:
            loser.used = False
            loser.note = f"{pages[0].relative} is used instead."
    for page in [p for p in index.pages if p.beside and p.used]:
        # The player looks in /Notes first, by the album's (or artist's) own name; a page there wins.
        if page.kind == "person":
            winner = next((p for p in index.pages if not p.beside and p.used and p.kind == "person"
                           and person_matches(p, page.name)), None)
        else:
            artist, title = _split(page.name)
            keys = set(album_keys(artist, title))
            winner = next((p for p in index.pages if not p.beside and p.used and p.kind == "album"
                           and keys & page_keys("album", p.name, "")), None)
        if winner is not None:
            page.used, page.note = False, f"{winner.relative} is used instead."
    index.pages.sort(key=lambda p: ({"album": 0, "person": 1, "other": 2}[p.kind], p.name.casefold()))
    if index.pages and index.enabled is False:
        index.warnings.append(f"Liner notes are off on the player: {ENABLE_HINT}.")
    return index


# ----------------------------------------------------------------------------------------------
# Writing pages
# ----------------------------------------------------------------------------------------------
def new_page_path(kind: str, name: str, folder: str = "") -> str:
    """The player path of a new page: /Notes/Albums, /Notes/People, or another /Notes folder."""
    name = " ".join(str(name).split())
    if not name or not name_key(name):
        raise NotesError("Give the page a name with letters or digits.")
    if kind == "album" and " - " not in name:
        raise NotesError('Name album notes "Artist - Album", as the player matches them.')
    sub = {"album": "Albums", "person": "People"}.get(kind) or pc.fat_name(folder, "")
    if not sub or sub.casefold() in ("albums", "people") and kind == "other":
        raise NotesError("Choose a folder other than Albums or People for other pages.")
    relative = f"/{NOTES_DIR}/{sub}/{pc.fat_name(name, 'Page', 180)}.md"
    if len(relative.encode("utf-8")) > pc.MAX_PATH_BYTES:
        raise NotesError("The name is too long for the player.")
    return relative


def album_template(tracks: list[tuple[int, int, str]]) -> str:
    """Notes with a section a track ("## 2. Aja"), under "# Disc N" headings for more than one disc."""
    lines = ["<!-- Write about the album here. Each section below opens with its track in PodBox;",
             "     delete the ones you don't need, or all of them for a single essay. -->", ""]
    discs = sorted({disc for disc, _, _ in tracks})
    for disc in discs:
        if len(discs) > 1:
            lines += [f"# Disc {disc}", ""]
        for _, number, title in sorted(t for t in tracks if t[0] == disc):
            lines += [f"## {number}. {title}" if number else f"## {title}", ""]
    return "\n".join(lines).rstrip() + "\n"


PERSON_TEMPLATE = ("<!-- A few dimmed facts, then the story. [Names in brackets] become links;\n"
                   "     the player adds the albums and the pages that mention this one. -->\n\n*Born *\n\n")


def check_text(text: str, name: str = "") -> list[str]:
    """What PodBox will make of a page, in plain words."""
    notes = []
    size = len(text.encode("utf-8"))
    if size > READ_LIMIT:
        notes.append(f"{size // 1024} KB: PodBox reads only the first 32 KB. Put the rest in a page of its own "
                     "with front matter naming the album (album: Artist - Album).")
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if name and first.startswith("# ") and name_key(first[2:]) == name_key(name):
        notes.append("The player shows the page's name at the top already; the first heading repeats it.")
    links = _LINK.findall(text)
    if len(links) > MAX_LINKS:
        notes.append(f"{len(links)} links: names past the 512th stay plain text.")
    long = [link for link in links if len(link.encode("utf-8")) > MAX_NAME]
    if long:
        notes.append(f"{len(long)} bracketed name(s) longer than 192 bytes stay plain text.")
    unknown = sorted({p for p in _PIECE.findall(text) if p.casefold() not in PIECES})
    if unknown:
        notes.append("PodBox doesn't know these pieces: " + ", ".join("{{" + p + "}}" for p in unknown))
    return notes


def page_bytes(text: str) -> bytes:
    text = text.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
    return text.encode("utf-8")


def save_new(target: Path, text: str, device: Optional[Path] = None) -> None:
    """Create a new page, never over an existing file. Only folders inside the player's /Notes are created;
    a page beside the music needs its folder to still be there."""
    created = []
    notes_root = Path(device) / NOTES_DIR if device is not None else None
    if notes_root is not None and (target.parent == notes_root or notes_root in target.parents):
        if not notes_root.exists():
            notes_root.mkdir()
            created.append(notes_root)
        for parent in reversed([p for p in target.parents if notes_root in p.parents]):
            if not parent.exists():
                parent.mkdir()
                created.append(parent)
    elif not target.parent.is_dir():
        raise NotesError(f"{target.parent} is no longer there; nothing was saved.")
    try:
        pc.write_new_file(target, page_bytes(text), device)
    except BaseException:
        for folder in reversed(created):
            try:
                folder.rmdir()
            except OSError:
                pass
        raise


def save_existing(target: Path, text: str, stamp: tuple[int, int], backup_root: Path,
                  device: Optional[Path] = None) -> Path:
    """Replace a page read earlier: only if unchanged since, after a verified local backup."""
    return pc.replace_file(target, page_bytes(text), stamp, backup_root, device)


def read_page(path: Path) -> tuple[str, tuple[int, int]]:
    """A page's text (a byte-order mark dropped) and the stamp to check before saving over it."""
    stamp = pc._stamp(path)
    data = path.read_bytes()
    if len(data) > 4 * READ_LIMIT:
        raise NotesError("This page is larger than 128 KB; edit it in a text editor.")
    try:
        return data.decode("utf-8-sig"), stamp
    except UnicodeDecodeError:
        raise NotesError("This page isn't UTF-8 text; edit it in a text editor so no characters change.") from None
