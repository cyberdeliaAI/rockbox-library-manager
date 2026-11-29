# SPDX-License-Identifier: GPL-2.0-only
# The source line follows Anthony Fletcher's PodBox tools/fetch/notes_fetch.py (GPL-2.0-or-later),
# https://github.com/anthonyfletcher/podbox/tree/a438f3a4f2a1c3894fee99959ba5506760d1a514
"""Explicit, read-only Wikipedia text for liner notes and biographies.

An album or artist is found on MusicBrainz, its Wikidata item through MusicBrainz's
links, the Wikipedia article through Wikidata, and the article's opening section is
returned as plain paragraphs with the line Wikipedia's CC BY-SA licence asks for.
Nothing is fetched until asked, and nothing here writes a file.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote, unquote

from .sources import MusicBrainz, SourceError, album_score, shared_http, similarity

MAX_TEXT = 8000              # about the size fetch_pb keeps of an article (8 KB)
MATCH = 0.9                  # names must match closely: a wrong article is worse than none
BUSY_WAIT = 5.0
AMBIGUOUS = "ambiguous"              # MusicBrainz answers 503 when busy; wait once before asking again
_QID = re.compile(r"https?://(?:www\.)?wikidata\.org/wiki/(Q[0-9]{1,12})")
_WIKI = re.compile(r"https?://([a-z]{2,12})\.wikipedia\.org/wiki/([^?#]+)")
Progress = Callable[[str], None]


@dataclass
class WikiText:
    kind: str            # album or person
    name: str            # the page name it is for ("Artist - Album" or the person)
    status: str          # found, not found, no article, error
    title: str = ""
    url: str = ""
    text: str = ""
    lang: str = "en"
    note: str = ""


def source_line(lang: str, title: str) -> str:
    """notes_fetch.py source_line(): the attribution Wikipedia's licence asks for."""
    path = re.sub(r'[%?#"<>\s]', lambda m: quote(m.group(0)), title.replace(" ", "_"))
    return f'*Adapted from Wikipedia, "{title}", https://{lang}.wikipedia.org/wiki/{path}, CC BY-SA 4.0.*'


def page_text(found: WikiText) -> str:
    """The article's opening as page paragraphs (one line each, as PodBox wants), cut at MAX_TEXT, then
    the source line."""
    paragraphs = [" ".join(p.split()) for p in found.text.split("\n") if p.strip()]
    kept, size = [], 0
    for paragraph in paragraphs:
        if kept and size + len(paragraph) > MAX_TEXT:
            kept.append("*The article goes on on Wikipedia.*")
            break
        kept.append(paragraph[:MAX_TEXT])
        size += len(paragraph)
    return "\n\n".join(kept + [source_line(found.lang, found.title)]) + "\n"


def _album_mbid(http, artist: str, album: str) -> str:
    query = f"releasegroup:{MusicBrainz._quote(album)} AND artist:{MusicBrainz._quote(artist)}"
    data = http.json(f"{MusicBrainz.API}/release-group", {"query": query, "fmt": "json", "limit": 6}) or {}
    best = None
    for group in data.get("release-groups") or []:
        if not isinstance(group, dict):
            continue
        credit = "".join(str(c.get("name", "")) + str(c.get("joinphrase", ""))
                         for c in group.get("artist-credit") or [] if isinstance(c, dict))
        if similarity(album, group.get("title") or "") < MATCH or similarity(artist, credit) < MATCH:
            continue
        rank = (album_score(artist, album, credit, group.get("title") or ""), group.get("primary-type") == "Album",
                not group.get("secondary-types"))
        if best is None or rank > best[0]:
            best = (rank, str(group.get("id") or ""))
    return best[1] if best else ""


def _artist_mbid(http, name: str) -> str:
    data = http.json(f"{MusicBrainz.API}/artist", {"query": f"artist:{MusicBrainz._quote(name)}", "fmt": "json",
                                                   "limit": 5}) or {}
    matches = [a for a in data.get("artists") or [] if isinstance(a, dict)
               and similarity(name, a.get("name") or "") >= MATCH]
    matches.sort(key=lambda a: (-similarity(name, a.get("name") or ""), -int(a.get("score") or 0)))
    if len(matches) > 1 and similarity(name, matches[1].get("name") or "") == similarity(name, matches[0].get("name")
                                                                                       or ""):
        return AMBIGUOUS  # Several artists of this name (two bands called Nirvana): don't guess.
    return str(matches[0].get("id") or "") if matches else ""


def _article(http, kind: str, mbid: str, lang: str) -> tuple[str, str]:
    """(language, title) of the article MusicBrainz links, through Wikidata; ("", "") if none."""
    if not re.fullmatch(r"[0-9a-f-]{36}", mbid):
        return "", ""
    entity = "release-group" if kind == "album" else "artist"
    data = http.json(f"{MusicBrainz.API}/{entity}/{mbid}", {"inc": "url-rels", "fmt": "json"}) or {}
    urls = [str((r.get("url") or {}).get("resource") or "") for r in data.get("relations") or []
            if isinstance(r, dict) and r.get("type") in ("wikidata", "wikipedia")]
    for url in urls:
        match = _QID.match(url)
        if match:
            item = http.json(f"https://www.wikidata.org/wiki/Special:EntityData/{match.group(1)}.json") or {}
            entities = item.get("entities") if isinstance(item, dict) else None
            for value in (entities or {}).values():
                link = ((value or {}).get("sitelinks") or {}).get(f"{lang}wiki") if isinstance(value, dict) else None
                if isinstance(link, dict) and link.get("title"):
                    return lang, str(link["title"])
    for url in urls:
        match = _WIKI.match(url)
        if match and match.group(1) == lang:
            return lang, unquote(match.group(2)).replace("_", " ")
    return "", ""


def _intro(http, lang: str, title: str) -> str:
    data = http.json(f"https://{lang}.wikipedia.org/w/api.php", {
        "action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "redirects": 1,
        "titles": title, "format": "json", "formatversion": 2}) or {}
    pages = ((data.get("query") or {}).get("pages") or []) if isinstance(data, dict) else []
    page = pages[0] if pages and isinstance(pages[0], dict) else {}
    extract = page.get("extract")
    return extract.strip() if isinstance(extract, str) and not page.get("missing") else ""


def look_up(kind: str, artist: str, album: str = "", *, lang: str = "en", http=None) -> WikiText:
    """The opening of the Wikipedia article for an album ("album") or an artist ("person")."""
    http = http or shared_http()
    name = f"{artist} - {album}" if kind == "album" else artist
    if not artist.strip() or kind == "album" and not album.strip():
        return WikiText(kind, name, "not found", note="An artist (and album) name is needed.")
    mbid = _album_mbid(http, artist, album) if kind == "album" else _artist_mbid(http, artist)
    if mbid == AMBIGUOUS:
        return WikiText(kind, name, "not found", note="Several artists on MusicBrainz have this name; write "
                                                         "this page yourself.")
    if not mbid:
        return WikiText(kind, name, "not found", note="No close match on MusicBrainz.")
    lang, title = _article(http, kind, mbid, lang)
    if not title:
        return WikiText(kind, name, "no article", note="MusicBrainz links no Wikipedia article.")
    text = _intro(http, lang, title)
    if not text:
        return WikiText(kind, name, "no article", title=title, note="The article has no opening text.")
    return WikiText(kind, name, "found", title, f"https://{lang}.wikipedia.org/wiki/{title.replace(' ', '_')}",
                    text, lang)


@dataclass
class Wanted:
    kind: str
    artist: str
    album: str = ""

    @property
    def name(self) -> str:
        return f"{self.artist} - {self.album}" if self.kind == "album" else self.artist


@dataclass
class BatchResult:
    found: list[WikiText] = field(default_factory=list)
    cancelled: bool = False
    stopped: str = ""


def look_up_all(wanted: list[Wanted], *, lang: str = "en", http=None, cancel: Optional[threading.Event] = None,
                progress: Progress = lambda _: None) -> BatchResult:
    """Look up each album and artist in turn (MusicBrainz allows one request a second); nothing is written."""
    cancel, result, failures = cancel or threading.Event(), BatchResult(), 0
    for number, item in enumerate(wanted, 1):
        if cancel.is_set():
            result.cancelled = True
            break
        progress(f"Looking up {number} of {len(wanted)}: {item.name}")
        try:
            try:
                found = look_up(item.kind, item.artist, item.album, lang=lang, http=http)
            except SourceError as exc:
                if "busy" not in str(exc) or cancel.wait(BUSY_WAIT):
                    raise
                found = look_up(item.kind, item.artist, item.album, lang=lang, http=http)  # one retry
            result.found.append(found)
            failures = 0
        except SourceError as exc:
            result.found.append(WikiText(item.kind, item.name, "error", note=str(exc)))
            failures += 1
            if failures >= 3:
                result.stopped = "Stopped after 3 failed lookups in a row; MusicBrainz or Wikipedia looks unavailable."
                break
    return result


def player_albums(device: Path, *, cancel: Optional[threading.Event] = None) -> list[tuple[str, str]]:
    """(album artist, album) of each album folder in /Music on the player, from one track's tags each."""
    import os

    from mutagen import File as MutagenFile

    from . import player_content as pc
    from .tags import values_from_audio
    cancel = cancel or threading.Event()
    music = pc._existing(Path(device), "/Music")
    found: dict[str, tuple[str, str]] = {}
    if music is None:
        return []
    for parent, directories, names in os.walk(music):
        if cancel.is_set():
            break
        depth = len(Path(parent).relative_to(music).parts)
        directories[:] = sorted(d for d in directories if not pc._skip(d, depth + 1)) if depth < pc.MAX_DEPTH else []
        track = next((n for n in sorted(names) if Path(n).suffix.casefold() in pc.AUDIO_EXTENSIONS
                      and not pc._skip(n, depth + 1)), None)
        if track is None:
            continue
        try:
            audio = MutagenFile(str(Path(parent) / track), easy=True)
            values = values_from_audio(audio, ("artist", "albumartist", "album")) if audio else {}
        except Exception:  # damaged tags: this folder is left out
            continue
        artist = (values.get("albumartist") or values.get("artist") or [""])[0]
        album = (values.get("album") or [""])[0]
        if artist and album:
            found.setdefault(f"{artist.casefold()}\0{album.casefold()}", (artist, album))
    return sorted(found.values(), key=lambda a: (a[0].casefold(), a[1].casefold()))
