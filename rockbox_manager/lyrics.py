# SPDX-License-Identifier: GPL-2.0-only
# The lyrics search and the LRCLIB matching follow Anthony Fletcher's PodBox
# apps-ipod/viewers/lyric_viewer/lyrics.c and tools/fetch/lyric_fetch.py (GPL-2.0-or-later),
# https://github.com/anthonyfletcher/podbox/tree/a438f3a4f2a1c3894fee99959ba5506760d1a514
# lyrics.c is in turn adapted from Rockbox apps/plugins/lrcplayer.c,
# Copyright (C) 2008-2009 Teruaki Kawashima (GPL-2.0-or-later).
"""Timed lyrics the way PodBox's Lyrics screen finds them, and reviewed new .lrc files.

PodBox shows only timed lyrics: a ``.lrc``, ``.lrc8`` or ``.snc`` file named after the
track (or after its title) in the track's folder or any folder above it, else an
MP3's ID3v2 SYLT frame. The first file found is the one used; a UTF-16 file is
skipped by the Lyrics screen, and a ``.lrc`` without a byte-order mark is read in
the player's default codepage. Plain lyrics in tags are never shown.

This module reports which tracks have lyrics PodBox can show, turns timed lyrics
kept in tags into a ``.lrc`` beside the track, and looks up missing ones on LRCLIB
when asked. It only ever creates new files: existing lyrics files and music files
are never changed.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from . import player_content as pc
from .sources import SourceError, shared_http, similarity

LYRICS_EXTENSIONS = pc.LYRICS_EXTENSIONS    # searched in this order, by name
LRCLIB = "https://lrclib.net/api"
DURATION_SLACK = 2.0           # LRCLIB matches durations only to about 2 s
MAX_FAILURES = 5               # lookups failing one after another: the service is down
MAX_FILE = 512 * 1024          # read at most this much of a lyrics file or tag
MAX_RECORD = 256 * 1024        # largest synced text accepted from LRCLIB
RETRY_AFTER = 30 * 86400       # ask again about "not found" after 30 days
MAX_CACHE = 20000
MPEG_EXTENSIONS = (".mp3", ".mp2", ".mp1", ".mpa")
BOM = "﻿"
_TIME = re.compile(r"([0-9]{1,2}):([0-9]{2})(?:[.:]([0-9]{2,3}))?")
_WORD = re.compile(r"<[0-9]{1,2}:[0-9]{2}(?:[.:][0-9]{2,3})?>")
Progress = Callable[[str], None]


class LyricsError(RuntimeError):
    pass


# ----------------------------------------------------------------------------------------------
# Reading .lrc text
# ----------------------------------------------------------------------------------------------
@dataclass
class Lyrics:
    lines: list[tuple[int, str]] = field(default_factory=list)   # ms, text without word tags
    tags: dict[str, str] = field(default_factory=dict)
    word_timed: bool = False

    @property
    def text(self) -> str:
        return "\n".join(text for _, text in self.lines)


def _time(tag: str) -> Optional[int]:
    """[mm:ss], [mm:ss.xx] or [mm:ss.xxx] in ms (lyrics.c get_time_value), else None."""
    match = _TIME.fullmatch(tag)
    if not match:
        return None
    minutes, seconds, fraction = match.groups()
    ms = (int(minutes) * 60 + int(seconds)) * 1000
    if fraction:
        ms += int(fraction) if len(fraction) == 3 else int(fraction) * 10
    return ms


def parse_lrc(text: str) -> Lyrics:
    """Timed lines as PodBox reads them: leading [time] tags, then text with optional <time> words."""
    result = Lyrics()
    for raw in text.lstrip(BOM).split("\n"):   # the player splits lines on LF only
        line, times = raw.strip("\r"), []
        while line.startswith("["):
            end = line.find("]")
            if end < 0:
                break
            tag = line[1:end]
            ms = _time(tag)
            if ms is None:
                key, colon, value = tag.partition(":")
                if not times and colon and key.strip().isalpha():
                    result.tags.setdefault(key.strip().casefold(), value.strip())
                break
            times.append(ms)
            line = line[end + 1:]
        if not times:
            continue
        if _WORD.search(line):
            result.word_timed = True
        words = _WORD.sub("", line).strip()
        result.lines.extend((ms // 10 * 10, words) for ms in times)
    result.lines.sort(key=lambda item: item[0])
    return result


def is_timed(text: str) -> bool:
    return len(parse_lrc(text).lines) >= 2


@dataclass
class FileCheck:
    text: str = ""
    problem: str = ""     # why PodBox's Lyrics screen shows nothing from this file
    note: str = ""        # shown, but worth knowing


def check_file(path: Path) -> FileCheck:
    """Decode a lyrics file the way lyrics.c does and say whether it will show."""
    try:
        with path.open("rb") as fp:
            data = fp.read(MAX_FILE + 1)
    except OSError as exc:
        return FileCheck(problem=f"cannot be read ({exc.strerror or exc})")
    suffix = path.suffix.casefold()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return FileCheck(problem="UTF-16: PodBox's Lyrics screen skips UTF-16 files")
    note = "Larger than 512 KB; only the start was checked." if len(data) > MAX_FILE else ""
    data = data[:MAX_FILE]
    if data.startswith(BOM.encode("utf-8")) or suffix == ".lrc8":
        text = data.decode("utf-8", errors="replace")
    else:
        try:
            text = data.decode("utf-8")
            if not text.isascii():
                note = ("UTF-8 without a byte-order mark: PodBox reads it in the player's default codepage, "
                        "so accented letters may show wrongly.")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
            note = "Not UTF-8: PodBox reads it in the player's default codepage."
    if suffix == ".snc":
        if b"\xa2\xe2" not in data or b"\xa2\xd0" not in data:
            return FileCheck(text, "no .snc time markers, so PodBox's Lyrics screen has nothing to show", note)
        return FileCheck(text, "", note)
    if not parse_lrc(text).lines:
        return FileCheck(text, "no timed lines, so PodBox's Lyrics screen has nothing to show", note)
    return FileCheck(text, "", note)


# ----------------------------------------------------------------------------------------------
# Finding lyrics the way the player does
# ----------------------------------------------------------------------------------------------
def title_name(title: str) -> str:
    """The track's title as a file name (strutil.c fix_path_part)."""
    return pc.lyrics_title_name(title)


class Listings:
    """Folder listings by FAT name key, kept because every track of an album asks the same folders."""

    def __init__(self) -> None:
        self.names: dict[Path, dict[str, str]] = {}

    def __call__(self, folder: Path) -> dict[str, str]:
        if folder not in self.names:
            try:
                self.names[folder] = {pc.name_key(name): name for name in os.listdir(folder)}
            except OSError:
                self.names[folder] = {}
        return self.names[folder]

    def forget(self, folder: Path) -> None:
        self.names.pop(folder, None)


def counts(found: Optional[Path], track: Path, top: Path) -> bool:
    """A lyrics file counts unless the music is on this computer and the file is in a folder above the
    album: Add to player and Sync copy an album folder, so the player would not get it."""
    return found is not None and (found.parent == track.parent or (top / ".rockbox").is_dir())


def find_lyrics(track: Path, title: str, top: Path, listings: Optional[Listings] = None) -> Optional[Path]:
    """The lyrics file PodBox would open: by extension, then name, from the track's folder up to ``top``."""
    listings = listings or Listings()
    stems = [track.stem]
    if title and title != track.stem:
        stems.append(title_name(title))
    folder = track.parent
    while True:
        names = listings(folder)
        for extension in LYRICS_EXTENSIONS:
            for stem in stems:
                found = names.get(pc.name_key(stem + extension))
                if found:
                    return folder / found
        if folder == top or folder.parent == folder or top not in folder.parents:
            return None
        folder = folder.parent


# ----------------------------------------------------------------------------------------------
# Tracks
# ----------------------------------------------------------------------------------------------
STATE_TEXT = {
    "file": "Timed lyrics file",
    "above": "Lyrics file in a folder above",
    "sylt": "Timed lyrics in the MP3",
    "broken": "Lyrics file PodBox can't show",
    "tags-timed": "Timed lyrics in tags only",
    "tags-plain": "Plain lyrics in tags only",
    "none": "No lyrics",
    "spoken": "Audiobook or podcast",
    "untagged": "No artist, title or length",
    "unreadable": "Tags can't be read",
}
SHOWN = ("file", "sylt")


@dataclass
class TrackLyrics:
    path: Path
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: float = 0.0
    state: str = "none"
    file: Optional[Path] = None
    detail: str = ""
    tag_text: str = ""             # timed lyrics found in a tag, to save as .lrc
    stamp: tuple[int, int] = (0, 0)
    source: str = ""               # "fetch_pb" when PodBox's fetch_pb lyrics saved the file (unchanged since)

    @property
    def shown(self) -> bool:
        return self.state in SHOWN

    @property
    def can_look_up(self) -> bool:
        return self.state in ("none", "tags-plain", "above")


def _embedded(path: Path) -> tuple[bool, list[str]]:
    """(an ID3 SYLT frame, lyrics texts in tags) for one track, without changing it."""
    from mutagen import File as MutagenFile
    audio = MutagenFile(str(path))
    tags = getattr(audio, "tags", None) if audio is not None else None
    if tags is None:
        return False, []
    texts: list[str] = []
    if hasattr(tags, "getall"):  # ID3
        sylt = any(frame.text for frame in tags.getall("SYLT"))
        texts = [str(frame.text) for frame in tags.getall("USLT")]
        return sylt, [t for t in texts if t.strip()]
    wanted = {"lyrics", "unsyncedlyrics", "syncedlyrics", "\xa9lyr", "wm/lyrics"}
    try:
        items = list(tags.items())
    except Exception:
        return False, []
    for key, value in items:
        if str(key).casefold() not in wanted:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            text = getattr(item, "value", item)
            text = text.decode("utf-8", "replace") if isinstance(text, bytes) else str(text)
            if text.strip():
                texts.append(text[:MAX_FILE])
    return False, texts


def _spoken(genres: list[str]) -> bool:
    keys = [g.strip().casefold() for g in genres if g.strip()]
    return bool(keys) and all(g.startswith(pc.SPOKEN_GENRES) or g in pc.SPOKEN_EXACT or g in pc.PODCAST_GENRES
                              for g in keys)


def inspect_track(path: Path, top: Path, listings: Listings,
                  fetched: Optional[pc.FetchManifest] = None) -> TrackLyrics:
    from mutagen import File as MutagenFile
    from .tags import values_from_audio
    item = TrackLyrics(path)
    try:
        item.stamp = pc._stamp(path)
        audio = MutagenFile(str(path), easy=True)
        if audio is None:
            raise ValueError("unsupported metadata")
        values = values_from_audio(audio, ("title", "artist", "albumartist", "album", "genre"))
        length = getattr(audio.info, "length", 0) or 0
        item.duration = float(length) if isinstance(length, (int, float)) and math.isfinite(length) else 0.0
    except Exception as exc:  # mutagen raises many types for damaged files
        item.state, item.detail = "unreadable", str(exc)
        return item
    item.title = (values.get("title") or [""])[0]
    item.artist = (values.get("artist") or values.get("albumartist") or [""])[0]
    item.album = (values.get("album") or [""])[0]
    found = find_lyrics(path, item.title, top, listings)
    if found is not None and not counts(found, path, top):
        item.file, item.state = found, "above"
        item.detail = ("In a folder above the album. Add to player and Sync copy the album folder, so the player "
                       "won't have this file; lyrics saved beside the track are used first.")
        return item
    if found is not None:
        item.file = found
        item.source = fetched.source(found, "lyric_fetch") if fetched is not None else ""
        check = check_file(found)
        item.state = "broken" if check.problem else "file"
        item.detail = check.problem or check.note
        return item
    try:
        sylt, texts = _embedded(path)
    except Exception:
        sylt, texts = False, []
    if sylt and path.suffix.casefold() in MPEG_EXTENSIONS:
        item.state = "sylt"
        return item
    timed = next((t for t in texts if is_timed(t)), "")
    if timed:
        item.state, item.tag_text = "tags-timed", timed
        item.detail = "PodBox doesn't read lyrics in tags; saving them as a .lrc file lets it show them."
    elif texts:
        item.state = "tags-plain"
        item.detail = "PodBox shows only timed lyrics."
    if _spoken(values.get("genre", [])):
        item.state, item.detail = "spoken", "Skipped like the player skips audiobooks and podcasts."
    elif item.state == "none" and (not item.artist or not item.title or item.duration <= 0):
        item.state = "untagged"
    return item


def audio_files(folders: list[Path], cancel: threading.Event) -> list[Path]:
    found: list[Path] = []
    for folder in folders:
        for parent, directories, names in os.walk(folder):
            if cancel.is_set():
                return found
            depth = len(Path(parent).relative_to(folder).parts)
            directories[:] = sorted(d for d in directories if not pc._skip(d, depth + 1))
            for name in sorted(names):
                path = Path(parent) / name
                if path.suffix.casefold() in pc.AUDIO_EXTENSIONS and not pc._skip(name, depth + 1) \
                        and not path.is_symlink() and path.is_file():
                    found.append(path)
            if len(found) > pc.MAX_ENTRIES:
                raise LyricsError("Too many tracks in one go; choose fewer albums.")
    return found


def scan(folders: list[Path], top: Path, *, cancel: Optional[threading.Event] = None,
         progress: Progress = lambda _: None) -> list[TrackLyrics]:
    cancel = cancel or threading.Event()
    listings, fetched = Listings(), pc.FetchManifest(top)
    tracks = audio_files(folders, cancel)
    result = []
    for number, path in enumerate(tracks, 1):
        if cancel.is_set():
            break
        if number % 25 == 1:
            progress(f"Checking lyrics {number} of {len(tracks)}")
        result.append(inspect_track(path, top, listings, fetched))
    return result


# ----------------------------------------------------------------------------------------------
# New .lrc files
# ----------------------------------------------------------------------------------------------
def _header(value: str) -> str:
    return " ".join((value or "").replace("[", "(").replace("]", ")").split())


def lrc_bytes(body: str, *, title: str = "", artist: str = "", album: str = "", by: str = "") -> bytes:
    """UTF-8 with a byte-order mark, so the player never guesses the codepage."""
    lines = []
    present = parse_lrc(body).tags
    for key, value in (("ti", title), ("ar", artist), ("al", album), ("by", by)):
        if value and key not in present:
            lines.append(f"[{key}:{_header(value)}]")
    body = body.lstrip(BOM).replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    return (BOM + "\n".join(lines + [body]) + "\n").encode("utf-8")


@dataclass
class Proposal:
    track: TrackLyrics
    source: str                       # "tags" or "LRCLIB"
    data: bytes
    match: str = ""
    lyrics: Lyrics = field(default_factory=Lyrics)

    @property
    def target(self) -> Path:
        return self.track.path.with_suffix(".lrc")


def from_tags(track: TrackLyrics) -> Proposal:
    data = lrc_bytes(track.tag_text, title=track.title, artist=track.artist, album=track.album)
    return Proposal(track, "tags", data, "Timed lyrics from the track's own tags", parse_lrc(track.tag_text))


# ----------------------------------------------------------------------------------------------
# LRCLIB
# ----------------------------------------------------------------------------------------------
def _close(record: dict, track: TrackLyrics) -> bool:
    try:
        return abs(float(record.get("duration") or 0) - track.duration) <= DURATION_SLACK
    except (TypeError, ValueError):
        return False


def _acceptable(record: dict, track: TrackLyrics) -> bool:
    synced = record.get("syncedLyrics")
    return (_close(record, track) and isinstance(synced, str) and bool(synced.strip())
            and similarity(track.title, str(record.get("trackName") or "")) >= 0.85
            and similarity(track.artist, str(record.get("artistName") or "")) >= 0.80)


def _usable(record) -> bool:
    synced = record.get("syncedLyrics") if isinstance(record, dict) else None
    return isinstance(synced, str) and 0 < len(synced.encode("utf-8")) <= MAX_RECORD \
        and len(parse_lrc(synced).lines) >= 2


def look_up(track: TrackLyrics, http=None) -> tuple[str, Optional[dict]]:
    """One of found, instrumental, plain only, not found; with LRCLIB's record when found."""
    http = http or shared_http()
    params = {"track_name": track.title, "artist_name": track.artist, "duration": round(track.duration)}
    if track.album:
        params["album_name"] = track.album
    record = http.json(f"{LRCLIB}/get", params, ttl=600)
    if isinstance(record, dict) and record.get("instrumental"):
        return "instrumental", None
    if isinstance(record, dict) and _usable(record) and _close(record, track):
        return "found", record
    plain = isinstance(record, dict) and bool(record.get("plainLyrics"))
    results = http.json(f"{LRCLIB}/search", {"track_name": track.title, "artist_name": track.artist}, ttl=600)
    results = [r for r in results if isinstance(r, dict)] if isinstance(results, list) else []
    good = [r for r in results if _usable(r) and _acceptable(r, track)]
    if good:
        good.sort(key=lambda r: (-(similarity(track.title, str(r.get("trackName") or ""))
                                   + similarity(track.artist, str(r.get("artistName") or ""))),
                                 abs(float(r.get("duration") or 0) - track.duration)))
        return "found", good[0]
    if plain or any(r.get("plainLyrics") and _acceptable({**r, "syncedLyrics": "x"}, track) for r in results):
        return "plain only", None
    return "not found", None


# A line ending this long before the next starts gets an empty timed line after it, so the
# player doesn't keep showing the last sung line through an instrumental gap (lyric_fetch.py).
GAP_MS = 1500
MAX_WORD_LINES = 4000


def _stamp_ms(ms: int) -> str:
    cs = max(0, int(ms)) // 10
    return f"{cs // 6000:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _yaml_scalar(text: str) -> str:
    """One scalar of the block YAML LRCLIB writes: plain, 'single' ('' escapes) or "double" (JSON escapes)."""
    text = text.strip()
    if text.startswith("'"):
        if len(text) < 2 or not text.endswith("'"):
            raise ValueError("unterminated scalar")
        return text[1:-1].replace("''", "'")
    if text.startswith('"'):
        return json.loads(text)
    if text[:1] in "[{&*!|>%@`":
        raise ValueError("unsupported YAML")
    return text


def _closed(value: str) -> bool:
    """Whether a quoted YAML scalar has its closing quote ('' and \\" are escapes inside)."""
    value = value.strip()
    body = value[1:]
    if value[:1] == "'":
        return (len(body) - len(body.rstrip("'"))) % 2 == 1
    if value[:1] == '"':
        inner = body[:-1]
        return body.endswith('"') and (len(inner) - len(inner.rstrip("\\"))) % 2 == 0
    return True


def word_lines(lyricsfile) -> Optional[list[dict]]:
    """LRCLIB's word timing (``lyricsfile``: block YAML of lines, each with text, start_ms, end_ms and
    words with text and start_ms), read without a YAML library. Anything unexpected gives None, so the
    line timing is used instead."""
    if not isinstance(lyricsfile, str) or not lyricsfile.strip() or len(lyricsfile) > 4 * MAX_RECORD:
        return None
    lines: list[dict] = []
    current: Optional[dict] = None
    word: Optional[dict] = None
    line_dash = word_dash = -1
    in_words, section = False, ""
    pending: Optional[tuple[dict, str, int]] = None     # (owner, text so far, indent of its key)
    try:
        for raw in lyricsfile.replace("\r\n", "\n").split("\n"):
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip(" "))
            text = raw.strip()
            if pending is not None:
                owner, value, level = pending
                if indent > level and (value[:1] in "'\"" and not _closed(value) or
                                       value[:1] not in "'\"" and not text.startswith("- ") and ": " not in text):
                    pending = (owner, value + " " + text, level)
                    continue
                owner["text"] = _yaml_scalar(pending[1])
                pending = None
            if indent == 0 and not (section == "lines" and text.startswith("- ")):
                section = text.split(":", 1)[0]      # a top-level key; LRCLIB's list items sit at column 0
                if section == "lines" and text != "lines:":
                    return None
                continue
            if section != "lines":
                continue
            if text.startswith("- ") and (line_dash < 0 or indent == line_dash):
                current, word, in_words, line_dash = {"words": []}, None, False, indent
                lines.append(current)
                if len(lines) > MAX_WORD_LINES:
                    return None
                text, indent = text[2:], indent + 2
            elif text.startswith("- ") and current is not None and in_words and indent > line_dash:
                word, word_dash = {}, indent
                current["words"].append(word)
                text, indent = text[2:], indent + 2
            if current is None:
                return None
            key, colon, value = text.partition(":")
            if not colon or " " in key.strip():
                return None
            key = key.strip()
            if word is not None and indent == word_dash + 2:
                owner = word
            elif indent == line_dash + 2:
                owner, word = current, None
                if key == "words":
                    in_words = True
                    continue
            else:
                return None
            if key in ("start_ms", "end_ms"):
                owner[key] = int(value)
            elif key == "text":
                if value.strip()[:1] in "'\"" and not _closed(value) or value.strip()[:1] not in "'\"":
                    pending = (owner, value.strip(), indent)
                else:
                    owner["text"] = _yaml_scalar(value)
        if pending is not None:
            pending[0]["text"] = _yaml_scalar(pending[1])
    except (ValueError, json.JSONDecodeError):
        return None
    for line in lines:
        if not isinstance(line.get("start_ms"), int) or any(
                not isinstance(w.get("start_ms"), int) or not isinstance(w.get("text"), str) for w in line["words"]):
            return None
    return lines or None


def word_synced_body(lyricsfile) -> Optional[str]:
    """Word timing as the enhanced LRC PodBox reads: [line time]<word time>word<word time>word."""
    lines = word_lines(lyricsfile)
    if not lines:
        return None
    out = []
    for i, line in enumerate(lines):
        words = line["words"]
        if words:
            text = "".join(f"<{_stamp_ms(w['start_ms'])}>{w['text']}" for w in words)
        else:
            text = str(line.get("text") or "")
        if "\n" in text or "\r" in text:
            return None
        out.append(f"[{_stamp_ms(line['start_ms'])}]{text.rstrip()}")
        end = line.get("end_ms")
        following = lines[i + 1]["start_ms"] if i + 1 < len(lines) else None
        if end is not None and (following is None or following - end >= GAP_MS):
            out.append(f"[{_stamp_ms(end)}]")
    return "\n".join(out)


def from_record(track: TrackLyrics, record: dict) -> Proposal:
    synced = (word_synced_body(record.get("lyricsfile")) if record.get("hasWordSync") else None) \
        or record["syncedLyrics"]
    data = lrc_bytes(synced, title=track.title, artist=track.artist, album=track.album, by="LRCLIB")
    seconds = float(record.get("duration") or 0)
    match = (f"LRCLIB: {record.get('artistName') or '?'} – {record.get('trackName') or '?'}"
             + (f" ({record.get('albumName')})" if record.get("albumName") else "")
             + f", {int(seconds) // 60}:{int(seconds) % 60:02}")
    return Proposal(track, "LRCLIB", data, match, parse_lrc(synced))


class LookupCache:
    """What LRCLIB said it doesn't have, kept privately so a second run asks only about new tracks."""

    def __init__(self, path: Optional[Path]) -> None:
        self.path, self.entries = path, {}
        if path is not None:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("tracks"), dict):
                    self.entries = data["tracks"]
            except (OSError, ValueError):
                pass

    @staticmethod
    def key(track: TrackLyrics) -> str:
        return json.dumps([similarity_key(track.artist), similarity_key(track.title), round(track.duration)])

    def known(self, track: TrackLyrics, now: float) -> Optional[str]:
        entry = self.entries.get(self.key(track))
        if not isinstance(entry, dict):
            return None
        status = entry.get("status")
        if status in ("instrumental", "plain only"):
            return status
        if status == "not found" and now - float(entry.get("time") or 0) < RETRY_AFTER:
            return status
        return None

    def remember(self, track: TrackLyrics, status: str, now: float) -> None:
        if status in ("instrumental", "plain only", "not found"):
            self.entries[self.key(track)] = {"status": status, "time": now}

    def forget(self, track: TrackLyrics) -> None:
        self.entries.pop(self.key(track), None)

    def save(self) -> None:
        if self.path is None:
            return
        if len(self.entries) > MAX_CACHE:
            newest = sorted(self.entries.items(), key=lambda kv: -float(kv[1].get("time") or 0))[:MAX_CACHE]
            self.entries = dict(newest)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump({"version": 1, "tracks": self.entries}, fp)
        os.replace(temporary, self.path)


def similarity_key(value: str) -> str:
    return " ".join(str(value or "").casefold().split())


@dataclass
class LookupResult:
    proposals: list[Proposal] = field(default_factory=list)
    statuses: dict[Path, str] = field(default_factory=dict)
    cancelled: bool = False
    stopped: str = ""


def look_up_all(tracks: list[TrackLyrics], cache: LookupCache, *, retry: bool = False, http=None,
                cancel: Optional[threading.Event] = None, progress: Progress = lambda _: None) -> LookupResult:
    """Ask LRCLIB about each track without shown lyrics, pacing requests; nothing is written."""
    cancel, result, failures = cancel or threading.Event(), LookupResult(), 0
    wanted = [t for t in tracks if t.can_look_up and t.artist and t.title and t.duration > 0]
    now = time.time()
    for number, track in enumerate(wanted, 1):
        if cancel.is_set():
            result.cancelled = True
            break
        known = None if retry else cache.known(track, now)
        if known:
            result.statuses[track.path] = known + " (asked before)"
            continue
        progress(f"Asking LRCLIB {number} of {len(wanted)}: {track.title}")
        try:
            status, record = look_up(track, http)
            failures = 0
        except SourceError as exc:
            result.statuses[track.path] = f"error: LRCLIB {exc}"
            failures += 1
            if failures >= MAX_FAILURES:
                result.stopped = f"Stopped after {failures} failed lookups in a row; LRCLIB looks unavailable."
                break
            continue
        if status == "found" and record is not None:
            cache.forget(track)
            result.proposals.append(from_record(track, record))
        cache.remember(track, status, now)
        result.statuses[track.path] = status
    cache.save()
    return result


# ----------------------------------------------------------------------------------------------
# Saving
# ----------------------------------------------------------------------------------------------
@dataclass
class SaveResult:
    saved: list[Path] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    cancelled: bool = False


def _player_root(path: Path) -> Optional[Path]:
    for parent in path.parents:
        if (parent / ".rockbox").is_dir():
            return parent
    return None


def save(proposals: list[Proposal], top: Path, *, cancel: Optional[threading.Event] = None,
         progress: Progress = lambda _: None) -> SaveResult:
    """Write each reviewed .lrc as a new file; skip any track that changed or gained lyrics since."""
    cancel, result, listings = cancel or threading.Event(), SaveResult(), Listings()
    for proposal in proposals:
        if cancel.is_set():
            result.cancelled = True
            break
        track, target = proposal.track, proposal.target
        try:
            if pc._stamp(track.path) != track.stamp:
                result.skipped.append(f"{track.path.name}: changed since it was checked")
                continue
        except OSError:
            result.skipped.append(f"{track.path.name}: no longer there")
            continue
        listings.forget(target.parent)
        if counts(find_lyrics(track.path, track.title, top, listings), track.path, top):
            result.skipped.append(f"{track.path.name}: has lyrics now")
            continue
        device = _player_root(target)
        if device is not None and not pc._host_path_ok(device, "/" + target.relative_to(device).as_posix()):
            result.skipped.append(f"{target.name}: the path is too long for the player")
            continue
        progress(f"Saving {target.name}")
        try:
            pc.write_new_file(target, proposal.data, device)
        except (OSError, pc.ContentError) as exc:
            result.skipped.append(f"{target.name}: {exc}")
            continue
        listings.forget(target.parent)
        result.saved.append(target)
    return result
