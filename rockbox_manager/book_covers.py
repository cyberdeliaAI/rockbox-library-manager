# SPDX-License-Identifier: GPL-2.0-only
# Adapted from Anthony Fletcher's PodBox tools/fetch/art_books.py and fetchlib.py (GPL-2.0-or-later),
# https://github.com/anthonyfletcher/podbox/tree/a438f3a4f2a1c3894fee99959ba5506760d1a514
"""Covers for the e-books, audiobooks and podcasts on a PodBox player, in /Artwork/Covers.

A book's cover is saved as ``/Artwork/Covers/<Author> - <Title>.jpg`` and a show's as
``/Artwork/Covers/<Show>.jpg``, because a folder image belongs to a book only when the book
has the folder to itself. Pictures of authors go to ``/Artwork/People/<Author>.jpg``.
Nothing is looked up for anything the player can already show a picture for, and nothing
is fetched until asked: candidates from Audible (through Audnexus, with an ASIN), Apple,
Open Library and a podcast's own feed are matched by ISBN, else by title and author, and
shown for review. Saved covers are new files only, whole (the player crops them), as
baseline JPEG; music, books and existing pictures are never changed.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PIL import Image

from . import player_content as pc
from .notes import work_key
from .people_art import IMAGE_EXTENSIONS, existing_pictures, keys as person_keys, name_key
from .sources import SourceError, shared_http, similarity

EBOOK, AUDIOBOOK, PODCAST, AUTHOR = "ebook", "audiobook", "podcast", "author"
KIND_LABELS = {EBOOK: "E-book", AUDIOBOOK: "Audiobook", PODCAST: "Podcast", AUTHOR: "Author picture"}
COVERS = ("Artwork", "Covers")
APPLE_SEARCH = "https://itunes.apple.com/search"
AUDNEXUS = "https://api.audnex.us/books"
OL_SEARCH = "https://openlibrary.org/search.json"
OL_AUTHORS = "https://openlibrary.org/search/authors.json"
OL_COVERS = "https://covers.openlibrary.org"
AUTO_ACCEPT = 0.85            # art_fetch --auto-accept: how closely names must match to be used
MIN_SIDE = 200                # smaller covers are refused
MAX_FEED_BYTES = 400_000
MAX_XML = 2 * 1024 * 1024
RETRY_AFTER = 30 * 86400
MAX_CACHE = 20000
Progress = Callable[[str], None]
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
ART_EXTENSIONS = (".jpeg", ".jpg", ".bmp", ".png", ".gif", ".webp")   # albumart.c, in its order
CENTRAL_MAX = 2048            # files the player reads from /Artwork/People and /Artwork/Covers together
MAX_PIXELS = 50_000_000       # larger images are refused before decoding
ALBUM_ARTIST_KEYS = ("albumartist", "album artist", "album_artist", "ensemble", "txxx:album artist",
                     "----:com.apple.itunes:album artist", "aart")


class CoverError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------
# What the player holds
# ----------------------------------------------------------------------------------------------
@dataclass
class Work:
    kind: str                       # ebook, audiobook, podcast or author
    author: str                     # the author, or a show's host
    title: str                      # the book or the show; empty for an author
    files: list[Path] = field(default_factory=list)
    isbn: str = ""
    asin: str = ""
    has_cover: bool = False         # an e-book with a cover inside it
    status: str = ""                # why the player already shows a picture, else ""
    shared: bool = False            # its folder holds another book of its kind

    @property
    def label(self) -> str:
        if self.kind == AUTHOR:
            return self.author
        return f"{self.author} - {self.title}" if self.author and self.kind != PODCAST else self.title

    @property
    def key(self) -> str:
        return f"{self.kind}|{work_key(self.author, self.title) if self.kind != AUTHOR else name_key(self.author)}"

    @property
    def relative(self) -> str:
        """The new picture's player path."""
        if self.kind == AUTHOR:
            return f"/Artwork/People/{pc.fat_name(self.author, 'Person', 180)}.jpg"
        return f"/Artwork/Covers/{pc.fat_name(self.label, 'Cover', 180)}.jpg"


def isbn_valid(text: str) -> bool:
    digits = re.sub(r"[^0-9Xx]", "", text)
    if len(digits) == 13 and digits.isdigit():
        return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(digits)) % 10 == 0
    if len(digits) == 10 and digits[:9].isdigit() and (digits[9].isdigit() or digits[9] in "Xx"):
        return sum((10 - i) * (10 if c in "Xx" else int(c)) for i, c in enumerate(digits)) % 11 == 0
    return False


def find_isbn(text: str) -> str:
    for match in re.finditer(r"(97[89][0-9\- ]{10,16}|\b[0-9]{9}[0-9Xx]\b)", text or ""):
        candidate = re.sub(r"[^0-9Xx]", "", match.group(1))
        if isbn_valid(candidate):
            return candidate.upper()
    return ""


def find_asin(text: str) -> str:
    match = re.search(r"\b(B0[0-9A-Z]{8})\b", text or "")
    return match.group(1) if match else ""


def kind_of_genre(genre: str) -> str:
    """fetchlib.kind_of_genre(): the player's genre rules for podcasts and audiobooks."""
    g = (genre or "").translate(_ASCII_LOWER)
    if g in pc.PODCAST_GENRES:
        return PODCAST
    if g in pc.SPOKEN_EXACT or any(word in g for word in pc.SPOKEN_GENRES):
        return AUDIOBOOK
    return ""


def tag_ids(path: Path) -> tuple[str, str]:
    """An ISBN and an Audible ASIN from a file's own tags, where a tagger or ripper put them."""
    try:
        from mutagen import File as MutagenFile
        tags = getattr(MutagenFile(str(path)), "tags", None)
        if not tags:
            return "", ""
        values: dict[str, str] = {}
        if hasattr(tags, "getall"):                       # ID3
            for frame in tags.getall("TXXX"):
                values[str(frame.desc).casefold()] = str(frame.text[0]) if frame.text else ""
        else:                                             # MP4, Vorbis, FLAC, APE
            for key, value in tags.items():
                key = str(key).casefold().replace("----:com.apple.itunes:", "")
                value = value[0] if isinstance(value, list) and value else value
                value = getattr(value, "value", value)
                values[key] = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        return find_isbn(values.get("isbn", "")), find_asin(values.get("asin", "") or values.get("audible_asin", ""))
    except Exception:  # tags that can't be read carry no identifiers
        return "", ""


def has_embedded_art(path: Path) -> bool:
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(str(path))
        tags = getattr(audio, "tags", None)
        if not tags:
            return bool(getattr(audio, "pictures", None))
        if hasattr(tags, "getall"):
            return bool(tags.getall("APIC"))
        if getattr(audio, "pictures", None):
            return True
        names = {str(k).casefold() for k in tags.keys()}
        return bool(names & {"covr", "metadata_block_picture", "wm/picture", "cover art (front)"})
    except Exception:
        return False


def _album_artist(path: Path) -> str:
    """The album artist under the other names the player reads (Vorbis/APE "ALBUM ARTIST" and "ENSEMBLE",
    ID3 TXXX:ALBUM ARTIST, MP4's freeform "album artist"), for files the easy tags leave without one."""
    try:
        from mutagen import File as MutagenFile
        tags = getattr(MutagenFile(str(path)), "tags", None)
        if not tags:
            return ""
        if hasattr(tags, "getall"):
            for frame in tags.getall("TXXX"):
                if str(frame.desc).casefold() in ("album artist", "albumartist") and frame.text:
                    return str(frame.text[0]).strip()
            return ""
        for key, value in tags.items():
            if str(key).casefold() in ALBUM_ARTIST_KEYS:
                value = value[0] if isinstance(value, list) and value else value
                value = getattr(value, "value", value)
                text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
                if text.strip():
                    return text.strip()
    except Exception:  # unreadable tags: no album artist
        pass
    return ""


def _ebook_ids(path: Path) -> tuple[str, str]:
    """An ISBN (and ASIN) from an e-book's own details, read with bounded sizes."""
    suffix = path.suffix.casefold()
    text = ""
    try:
        if suffix == ".epub":
            with zipfile.ZipFile(path) as archive:
                container = archive.getinfo("META-INF/container.xml")
                if container.file_size <= MAX_XML:
                    match = re.search(rb'full-path="([^"]+)"', archive.read(container))
                    if match:
                        opf = archive.getinfo(match.group(1).decode("utf-8", "replace"))
                        if opf.file_size <= MAX_XML:
                            text = archive.read(opf).decode("utf-8", "replace")
            text = " ".join(re.findall(r"<(?:dc:)?identifier[^>]*>([^<]*)<", text))
        elif suffix == ".fb2":
            with path.open("rb") as fp:
                head = fp.read(MAX_XML).decode("utf-8", "replace")
            text = " ".join(re.findall(r"<isbn>([^<]*)</isbn>", head))
        elif suffix in (".mobi", ".azw", ".azw3", ".prc", ".pdb"):
            with path.open("rb") as fp:
                data = fp.read(1 << 20)
            if len(data) >= 82:
                exth = data.find(b"EXTH", int.from_bytes(data[78:82], "big"))
                if exth >= 0 and exth + 12 <= len(data):
                    pos, count = exth + 12, int.from_bytes(data[exth + 8:exth + 12], "big")
                    for _ in range(min(count, 512)):
                        kind = int.from_bytes(data[pos:pos + 4], "big")
                        size = int.from_bytes(data[pos + 4:pos + 8], "big")
                        if size < 8 or pos + size > len(data):
                            break
                        if kind in (104, 113):    # ISBN, ASIN
                            text += " " + data[pos + 8:pos + size].decode("utf-8", "replace")
                        pos += size
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError):
        text = ""
    return find_isbn(text) or find_isbn(path.stem), find_asin(text) or find_asin(path.stem)


def _audio_works(device: Path, cancel: threading.Event, progress: Progress) -> list[Work]:
    from mutagen import File as MutagenFile

    from .tags import values_from_audio
    works: dict[tuple[str, str, str], Work] = {}
    pending, seen = [(device, 0)], 0
    while pending:
        folder, depth = pending.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
        except OSError:
            continue
        for entry in entries:
            if cancel.is_set():
                raise CoverError("Stopped.")
            if pc._skip(entry.name, depth) or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                if depth + 1 < pc.MAX_DEPTH:
                    pending.append((Path(entry.path), depth + 1))
                continue
            if Path(entry.name).suffix.casefold() not in pc.AUDIO_EXTENSIONS:
                continue
            seen += 1
            if seen % 100 == 0:
                progress(f"Reading tags: {seen} tracks")
            try:
                audio = MutagenFile(entry.path, easy=True)
                values = values_from_audio(audio, ("artist", "albumartist", "album", "genre")) if audio else {}
            except Exception:  # damaged tags: the player can't file it as a book either
                continue
            kind = kind_of_genre((values.get("genre") or [""])[0])
            album = (values.get("album") or [""])[0]
            if not kind or not album:
                continue
            author = (values.get("albumartist") or [""])[0] or _album_artist(Path(entry.path)) or \
                (values.get("artist") or [""])[0]
            key = (kind, name_key(author) if kind != PODCAST else "", name_key(album) or album.casefold())
            works.setdefault(key, Work(kind, author, album)).files.append(Path(entry.path))
    for work in works.values():
        work.files.sort(key=lambda p: str(p).casefold())
        for path in work.files[:5]:
            isbn, asin = tag_ids(path)
            work.isbn, work.asin = work.isbn or isbn, work.asin or asin
        names = " ".join({p.parent.name for p in work.files} | {p.name for p in work.files[:5]})
        work.isbn, work.asin = work.isbn or find_isbn(names), work.asin or find_asin(names)
    return list(works.values())


def cover_keys(device: Path) -> set[str]:
    """The keys of the pictures in /Artwork/Covers, as the player reads their names."""
    folder = pc._existing(Path(device), "/Artwork/Covers")
    found: set[str] = set()
    if folder is not None and folder.is_dir():
        for path in folder.iterdir():
            if path.suffix.casefold() in IMAGE_EXTENSIONS and path.is_file() and not path.name.startswith("."):
                found.add(name_key(path.stem))
    return found - {""}


def _image_named(folder: Path, stem: str, names: Optional[dict] = None) -> Optional[Path]:
    """albumart.c try_named(): ``stem`` plus an image extension in ``folder``, compared like FAT."""
    if names is None:
        try:
            names = {pc.name_key(n): n for n in os.listdir(folder)}
        except OSError:
            return None
    for extension in ART_EXTENSIONS:
        found = names.get(pc.name_key(stem + extension))
        if found:
            return folder / found
    return None


def _folder_image(folder: Path) -> Optional[Path]:
    return _image_named(folder, "cover") or _image_named(folder, "folder")


def folder_file(path: Path) -> Optional[Path]:
    """albumart.c folder_file(): an image named after the file, then cover.* or folder.* in its folder,
    or above it when the folder is a disc folder (CD1, Disc 2)."""
    image = _image_named(path.parent, path.stem) or _folder_image(path.parent)
    if image is None and pc.DISC_FOLDER.fullmatch(path.parent.name) and path.parent.parent != path.parent:
        image = _folder_image(path.parent.parent)
    return image


def _same_person(a: str, b: str) -> bool:
    return bool(person_keys(a) & person_keys(b))


def _shared_folders(works: list[Work]) -> set[tuple[str, Path]]:
    """Folders that hold more than one book of a kind (art_cache.c aa_bookdirs): their images stand for
    no single book."""
    owners: dict[tuple[str, Path], set[str]] = {}
    for work in works:
        if work.kind in (EBOOK, AUDIOBOOK):
            for path in work.files:
                owners.setdefault((work.kind, path.parent), set()).add(work.key + "|" + str(work.files[0]))
    return {folder for folder, who in owners.items() if len(who) > 1}


def shown_cover(work: Work, covers: set[str]) -> str:
    """Why the player already shows a cover for a book or show, else "" (art_cache.c aa_book_visit for
    e-books, aa_book_track_cover for audiobooks and aa_cache_dir with folder images for podcasts, with
    the default album art source, files first)."""
    if {work_key(work.author, work.title), name_key(work.title)} & covers:
        return "/Artwork/Covers has one"
    first = work.files[0]
    alone = not work.shared and not _same_person(first.parent.name, work.author)
    if work.kind == EBOOK:
        image = _image_named(first.parent, first.stem) or (folder_file(first) if alone else None)
        if image is not None:
            return f"an image beside it: {image.name}"
        return "the e-book has a cover inside it" if work.has_cover else ""
    if work.kind == AUDIOBOOK:
        image = _image_named(first.parent, first.stem) if len(work.files) == 1 else None
        image = image or (folder_file(first) if alone else None)
    else:  # a podcast takes its folder's image whatever the folder is called
        image = folder_file(first)
    if image is not None:
        return f"an image beside it: {image.name}"
    return "its first file carries a cover" if has_embedded_art(first) else ""


def central_count(device: Path) -> int:
    """Pictures in /Artwork/People and /Artwork/Covers, of which the player reads 2048."""
    count = 0
    for relative in ("/Artwork/People", "/Artwork/Covers"):
        folder = pc._existing(Path(device), relative)
        if folder is not None and folder.is_dir():
            count += sum(1 for p in folder.iterdir() if p.suffix.casefold() in IMAGE_EXTENSIONS
                         and not p.name.startswith("."))
    return count


def scan_works(device: Path, books: Optional[list] = None, *, cancel: Optional[threading.Event] = None,
               progress: Progress = lambda _: None) -> list[Work]:
    """The player's e-books (from the content listing), audiobooks and podcasts, and their authors,
    each with why it already has a picture; nothing is written."""
    device, cancel = Path(device), cancel or threading.Event()
    if books is None:
        books = pc.scan_content(device, cancel=cancel, progress=progress).books
    works = _audio_works(device, cancel, progress)
    for entry in books:
        book = entry.book
        if book is None or not book.title:
            continue
        path = device / entry.relative.lstrip("/")
        isbn, asin = _ebook_ids(path)
        works.append(Work(EBOOK, book.authors[0] if book.authors else "", book.title, [path], isbn, asin,
                          book.has_cover))
    covers, shared = cover_keys(device), _shared_folders(works)
    for work in works:
        work.shared = work.kind in (EBOOK, AUDIOBOOK) and any((work.kind, p.parent) in shared for p in work.files)
        work.status = shown_cover(work, covers)
    pictures = existing_pictures(device)
    authors: dict[str, Work] = {}
    for work in works:
        if work.kind != PODCAST and work.author and name_key(work.author):
            author = authors.setdefault(name_key(work.author), Work(AUTHOR, work.author, "", []))
            author.files.extend(work.files)
    for author in authors.values():
        if any(k in pictures for k in person_keys(author.author)):
            author.status = "/Artwork/People has one"
            continue
        # art_cache.c aa_people_note(): a folder up to four levels above any of their tracks or books,
        # named for them, with an image
        folders = {folder for path in author.files for folder in list(path.parents)[:4]}
        for folder in sorted(folders, key=lambda f: str(f)):
            if folder != device and device in folder.parents and _same_person(folder.name, author.author) \
                    and _folder_image(folder) is not None:
                author.status = f"the folder {folder.name} has a picture"
                break
        author.files = author.files[:1]
    order = {AUDIOBOOK: 0, EBOOK: 1, PODCAST: 2, AUTHOR: 3}
    return sorted(works + list(authors.values()), key=lambda w: (order[w.kind], w.label.casefold()))


# ----------------------------------------------------------------------------------------------
# Looking up covers (only on request)
# ----------------------------------------------------------------------------------------------
@dataclass
class Candidate:
    source: str
    artist: str
    title: str
    url: str
    match: float
    feed: str = ""


def plain_book_title(title: str) -> str:
    """'Guards! Guards! (Discworld #8) [Unabridged]' -> 'Guards! Guards!'"""
    text = re.sub(r"\([^)]*\)|\[[^]]*\]", " ", title or "")
    text = re.sub(r"\b(unabridged|abridged|a novel)\b", " ", text, flags=re.IGNORECASE)
    return " ".join(text.split()).strip(" -:") or (title or "")


def book_match(work: Work, title: str, author: str) -> float:
    """0.6 the title (its subtitle optional) and 0.4 the author."""
    ours, theirs = plain_book_title(work.title), plain_book_title(title)
    score = max(similarity(ours, theirs), similarity(ours.split(":")[0], theirs.split(":")[0]))
    if not work.author:
        return score
    names = [x for x in re.split(r"\s*(?:&|,| and )\s*", author or "") if x]
    person = 1.0 if any(_same_person(work.author, x) for x in names) else similarity(work.author, author)
    return 0.6 * score + 0.4 * person


def _bigger_apple(url: str) -> str:
    return re.sub(r"/\d+x\d+bb\.(jpg|png)$", r"/1200x1200bb.\1", url or "")


def _apple(http, work: Work) -> list[Candidate]:
    if work.kind == PODCAST:
        params = {"term": work.title, "media": "podcast", "entity": "podcast", "limit": 10}
    elif work.kind == AUDIOBOOK:
        params = {"term": f"{plain_book_title(work.title)} {work.author}".strip(), "media": "audiobook",
                  "entity": "audiobook", "limit": 10}
    else:
        return []
    out = []
    for row in (http.json(APPLE_SEARCH, params) or {}).get("results") or []:
        if not isinstance(row, dict):
            continue
        title, artist = str(row.get("collectionName") or ""), str(row.get("artistName") or "")
        if work.kind == PODCAST:
            match = similarity(work.title, title)   # shows' names are often generic, so the host counts too
            if work.author:
                match = 0.6 * match + 0.4 * (1.0 if _same_person(work.author, artist) else similarity(work.author, artist))
        else:
            match = book_match(work, title, artist)
        url = row.get("artworkUrl600") or row.get("artworkUrl100") or ""
        if url:
            out.append(Candidate("Apple", artist, title, _bigger_apple(str(url)), match, str(row.get("feedUrl") or "")))
    return sorted(out, key=lambda c: -c.match)[:2]


def _audnexus(http, work: Work) -> list[Candidate]:
    if not work.asin or work.kind == PODCAST:
        return []
    for region in ("us", "uk", "ca", "au", "de", "fr"):
        data = http.json(f"{AUDNEXUS}/{work.asin}", {"region": region}) or {}
        if isinstance(data, dict) and data.get("image"):
            authors = ", ".join(str(a.get("name") or "") for a in data.get("authors") or [] if isinstance(a, dict))
            return [Candidate("Audible", authors, str(data.get("title") or ""), str(data["image"]),
                              book_match(work, str(data.get("title") or ""), authors))]
    return []


def _open_library(http, work: Work, author_keys: dict[str, str]) -> list[Candidate]:
    """The work by ISBN and by title and author: the ISBN's own edition may have only a small scan.
    Covers are fetched by cover id, which Open Library does not rate-limit."""
    if work.kind == PODCAST:
        return []
    searches = ([{"isbn": work.isbn}] if work.isbn else []) + [
        {"title": plain_book_title(work.title), **({"author": work.author} if work.author else {})}]
    out, seen = [], set()
    for query in searches:
        data = http.json(OL_SEARCH, {"fields": "key,title,author_name,author_key,cover_i", "limit": 5, **query}) or {}
        for doc in data.get("docs") or []:
            if not isinstance(doc, dict):
                continue
            authors = ", ".join(str(a) for a in doc.get("author_name") or [])
            match = 1.0 if "isbn" in query else book_match(work, str(doc.get("title") or ""), authors)
            for name, key in zip(doc.get("author_name") or [], doc.get("author_key") or []):
                author_keys.setdefault(name_key(str(name)), str(key))
            cover = doc.get("cover_i")
            if isinstance(cover, int) and cover not in seen:
                seen.add(cover)
                out.append(Candidate("Open Library", authors, str(doc.get("title") or ""),
                                     f"{OL_COVERS}/b/id/{cover}-L.jpg?default=false", match))
    if not out and work.isbn:
        out.append(Candidate("Open Library", work.author, work.title,
                             f"{OL_COVERS}/b/isbn/{work.isbn}-L.jpg?default=false", 1.0))
    return sorted(out, key=lambda c: -c.match)[:3]


def _author_photo(http, author: str, author_keys: dict[str, str]) -> list[Candidate]:
    key = author_keys.get(name_key(author))
    if not key:
        for doc in (http.json(OL_AUTHORS, {"q": author, "limit": 5}) or {}).get("docs") or []:
            if isinstance(doc, dict) and _same_person(str(doc.get("name") or ""), author):
                key = str(doc.get("key") or "")
                break
    if not key or not re.fullmatch(r"OL[0-9]+A", key):
        return []
    return [Candidate("Open Library", author, "", f"{OL_COVERS}/a/olid/{key}-L.jpg?default=false", 1.0)]


def _feed_image(session, candidate: Candidate) -> Optional[Candidate]:
    """A show's own art from its RSS feed: usually larger than Apple's copy."""
    if not candidate.feed.startswith("https://"):
        return None
    from .sources import USER_AGENT
    with session.get(candidate.feed, stream=True, timeout=30, headers={"User-Agent": USER_AGENT}) as response:
        if response.status_code != 200:
            return None
        head = response.raw.read(MAX_FEED_BYTES, decode_content=True).decode("utf-8", "replace")
    match = re.search(r'<itunes:image[^>]*href=["\']([^"\']+)', head)
    url = match.group(1).replace("&amp;", "&") if match else ""
    return Candidate("Podcast feed", candidate.artist, candidate.title, url, candidate.match) \
        if url.startswith("https://") else None


@dataclass
class Found:
    work: Work
    status: str                      # found, not found, error
    candidate: Optional[Candidate] = None
    data: bytes = b""                # the JPEG to save
    size: tuple[int, int] = (0, 0)
    note: str = ""


def cover_jpeg(image: Image.Image, size: int) -> bytes:
    """Baseline JPEG kept whole (the player crops), its short edge brought down to ``size`` but never
    enlarged."""
    image = image.convert("RGB")
    short = min(image.size)
    if short > size:
        scale = size / short
        image = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                             Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92, optimize=True, progressive=False)
    return out.getvalue()


def _download(session, candidate: Candidate) -> Image.Image:
    from . import artwork_engine as engine
    data = engine.download_image_bytes(session, candidate.url, 45)
    with Image.open(io.BytesIO(data)) as probe:     # reads the header only
        if probe.width * probe.height > MAX_PIXELS:
            raise CoverError(f"{candidate.source}'s image is too large to open ({probe.width}×{probe.height})")
    image = engine.image_from_bytes(data)
    if min(image.size) < MIN_SIDE:
        raise CoverError(f"{candidate.source}'s image is only {image.width}×{image.height}")
    return image


def look_up(work: Work, *, size: int, http=None, session=None, author_keys: Optional[dict] = None,
            cancel: Optional[threading.Event] = None) -> Found:
    """Candidates from each source that match closely enough; the largest image that downloads wins.
    When a source or a download fails for the network, the result is an error (asked again next time),
    not "not found"."""
    import requests
    http, author_keys = http or shared_http(), author_keys if author_keys is not None else {}
    cancel = cancel or threading.Event()
    own = session is None
    session = session or requests.Session()
    failures: list[str] = []
    try:
        if work.kind == AUTHOR:
            try:
                pool = _author_photo(http, work.author, author_keys)
            except SourceError as exc:
                return Found(work, "error", note=f"Open Library {exc}")
        else:
            pool = []
            for source in ((_apple,) if work.kind == PODCAST else (_audnexus, _apple, _open_library)):
                if cancel.is_set():
                    return Found(work, "error", note="Stopped.")
                try:
                    found = source(http, work, author_keys) if source is _open_library else source(http, work)
                except SourceError as exc:
                    failures.append(str(exc))
                    continue
                pool += [c for c in found if c.match >= AUTO_ACCEPT]
            if work.kind == PODCAST:
                for candidate in list(pool):
                    try:
                        feed = _feed_image(session, candidate)
                    except (requests.RequestException, OSError):
                        feed = None
                    if feed is not None:
                        pool.append(feed)
                        break
        best: Optional[tuple[int, Candidate, Image.Image]] = None
        notes = []
        for candidate in pool:
            if cancel.is_set():
                return Found(work, "error", note="Stopped.")
            try:
                image = _download(session, candidate)
            except requests.HTTPError as exc:  # a 404 for "default=false": that source has no cover
                notes.append(f"{candidate.source}: {exc}".split("\n")[0][:160])
                continue
            except requests.RequestException as exc:
                failures.append(f"{candidate.source}: {exc.__class__.__name__}")
                continue
            except Exception as exc:  # unreadable, tiny or huge images
                notes.append(f"{candidate.source}: {exc}".split("\n")[0][:160])
                continue
            area = image.width * image.height
            if best is None or area > best[0]:
                best = (area, candidate, image)
        if best is None:
            if failures:
                return Found(work, "error", note="Couldn't reach every source (" + "; ".join(failures[:2]) +
                                                 "); try again later.")
            return Found(work, "not found", note="; ".join(notes[:3]) or "No close match.")
        _, candidate, image = best
        return Found(work, "found", candidate, cover_jpeg(image, size), image.size)
    finally:
        if own:
            session.close()


class MissCache:
    """What no source had, kept privately so a second run asks only about new books."""

    def __init__(self, path: Optional[Path]) -> None:
        self.path, self.entries = path, {}
        if path is not None:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("works"), dict):
                    self.entries = data["works"]
            except (OSError, ValueError):
                pass

    def known(self, work: Work, now: float) -> bool:
        entry = self.entries.get(work.key)
        try:
            return isinstance(entry, dict) and now - float(entry.get("time") or 0) < RETRY_AFTER
        except (TypeError, ValueError):
            return False

    def remember(self, work: Work, found: bool, now: float) -> None:
        if found:
            self.entries.pop(work.key, None)
        else:
            self.entries[work.key] = {"status": "not found", "time": now}

    def save(self) -> None:
        if self.path is None:
            return
        if len(self.entries) > MAX_CACHE:
            def stamp(item) -> float:
                try:
                    return float(item[1].get("time") or 0)
                except (AttributeError, TypeError, ValueError):
                    return 0.0
            newest = sorted(self.entries.items(), key=lambda kv: -stamp(kv))[:MAX_CACHE]
            self.entries = dict(newest)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump({"version": 1, "works": self.entries}, fp)
        os.replace(temporary, self.path)


def look_up_all(works: list[Work], *, size: int, cache: Optional[MissCache] = None, retry: bool = False, http=None,
                cancel: Optional[threading.Event] = None, progress: Progress = lambda _: None) -> list[Found]:
    """Look up each work without a picture in turn; nothing is written to the player."""
    import requests
    cancel, cache, results = cancel or threading.Event(), cache or MissCache(None), []
    author_keys: dict[str, str] = {}
    now = time.time()
    # Books before authors, so Open Library's book results name the authors' records.
    ordered = sorted((w for w in works if not w.status), key=lambda w: w.kind == AUTHOR)
    with requests.Session() as session:
        for number, work in enumerate(ordered, 1):
            if cancel.is_set():
                break
            if not retry and cache.known(work, now):
                results.append(Found(work, "not found", note="Not found before (asked again after 30 days)."))
                continue
            progress(f"Looking up {number} of {len(ordered)}: {work.label}")
            try:
                found = look_up(work, size=size, http=http, session=session, author_keys=author_keys,
                                cancel=cancel)
            except Exception as exc:  # an unexpected source reply: report it for this work only
                found = Found(work, "error", note=str(exc).split("\n")[0][:200])
            if found.status != "error":
                cache.remember(work, found.status == "found", now)
            results.append(found)
    cache.save()
    return results


# ----------------------------------------------------------------------------------------------
# Saving
# ----------------------------------------------------------------------------------------------
@dataclass
class SaveResult:
    saved: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def save(device: Path, found: list[Found], *, cancel: Optional[threading.Event] = None,
         progress: Progress = lambda _: None) -> SaveResult:
    """Write each reviewed picture as a new file; skip anything that gained a picture since the review."""
    device, cancel, result = Path(device), cancel or threading.Event(), SaveResult()
    covers, pictures = cover_keys(device), existing_pictures(device)
    for item in found:
        if cancel.is_set():
            break
        work, relative = item.work, item.work.relative
        if item.status != "found" or not item.data:
            continue
        if work.kind == AUTHOR:
            already = any(k in pictures for k in person_keys(work.author))
        else:
            already = bool(shown_cover(work, covers))
        if already:
            result.skipped.append(f"{work.label}: the player has a picture now")
            continue
        if not pc._host_path_ok(device, relative):
            result.skipped.append(f"{work.label}: the path is too long for the player")
            continue
        target = pc._player_path(device, relative)
        progress(f"Saving {target.name}")
        try:
            for parent in reversed([p for p in target.parents if device in p.parents]):
                if not parent.exists():
                    parent.mkdir()
            pc.write_new_file(target, item.data, device)
        except (OSError, pc.ContentError) as exc:
            result.skipped.append(f"{work.label}: {exc}")
            continue
        if work.kind == AUTHOR:
            pictures.update({k: relative for k in person_keys(work.author)})
        else:
            covers.add(name_key(target.stem))
        result.saved.append(relative)
    return result


def preview(data: bytes, box: int = 220) -> Optional[Image.Image]:
    try:
        image = Image.open(io.BytesIO(data))
        image.thumbnail((box, box))
        return image.convert("RGB")
    except Exception:
        return None
