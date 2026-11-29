# SPDX-License-Identifier: GPL-2.0-only
"""Read playlists from this computer and the player; write PodBox ``.m3u8`` playlists.

PodBox keeps saved playlists in ``/Playlists`` (rbpaths.h, PLAYLIST_CATALOG_DEFAULT_DIR
with HOME_DIR "/"). Its reader (apps-ipod/playlist/playlist.c, format_track_path)
treats lines starting with ``#`` as comments, keeps UNIX absolute paths, maps a
Windows drive to the playlist's volume, converts backslashes, and resolves
relative paths against the playlist's folder. ``.m3u8`` (or a UTF-8 BOM) means
UTF-8. Playlists written here use absolute ``/Music/…`` paths and ``#EXTINF``.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional
from urllib.parse import unquote, urlparse

PLAYLIST_EXTENSIONS = frozenset({".m3u", ".m3u8"})
PLAYLIST_DIR = "/Playlists"
MAX_PLAYLIST_BYTES = 4 * 1024 * 1024
MAX_ENTRIES = 20_000


class PlaylistError(ValueError):
    pass


@dataclass
class LocalPlaylist:
    name: str
    path: Path
    tracks: list[Path] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass
class PlayerPlaylist:
    relative: str
    entries: list[str] = field(default_factory=list)    # player-relative paths, "/Music/…"
    missing: list[str] = field(default_factory=list)
    error: str = ""


def is_playlist(path) -> bool:
    return Path(path).suffix.casefold() in PLAYLIST_EXTENSIONS


def _read_text(path: Path) -> str:
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise PlaylistError(f"{path.name} is not a regular playlist file.")
    with path.open("rb") as fp:
        data = fp.read(MAX_PLAYLIST_BYTES + 1)
    if len(data) > MAX_PLAYLIST_BYTES:
        raise PlaylistError(f"{path.name} is larger than 4 MiB.")
    if data.startswith(b"\xef\xbb\xbf") or path.suffix.casefold() == ".m3u8":
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # Legacy .m3u from Windows players


def _lines(text: str) -> list[str]:
    out = []
    for raw in text.splitlines():
        line = raw.strip().rstrip("\t ")
        if line and not line.startswith("#"):
            out.append(line)
            if len(out) > MAX_ENTRIES:
                raise PlaylistError(f"A playlist may hold at most {MAX_ENTRIES} entries.")
    return out


def read_local(path: Path, audio_extensions=None) -> LocalPlaylist:
    """Resolve a playlist on this computer to existing local audio files, in order."""
    from .player_content import AUDIO_EXTENSIONS
    audio_extensions = audio_extensions or AUDIO_EXTENSIONS
    path = Path(path).absolute()
    result = LocalPlaylist(path.stem, path)
    for line in _lines(_read_text(path)):
        entry = line
        if entry.casefold().startswith("file:"):
            parsed = urlparse(entry)
            entry = unquote(parsed.path)
            host = unquote(parsed.netloc)
            if re.match(r"^/[A-Za-z]:/", entry):
                entry = entry[1:]  # file:///C:/Music/…
            elif re.fullmatch(r"[A-Za-z]:", host):
                entry = host + entry  # file://C:/Music/… (a common malformed form)
            elif host and host.casefold() != "localhost":
                entry = "\\\\" + host + entry.replace("/", "\\")  # file://server/share/… is a network path
        elif re.match(r"^[a-z][a-z0-9+.-]*://", entry, re.I):
            result.missing.append(line)  # Streams and other URLs cannot be copied.
            continue
        if re.match(r"^[A-Za-z]:[\\/]", entry) or entry.startswith("\\\\"):
            candidate = Path(PureWindowsPath(entry)) if os.name == "nt" else None
        else:
            entry = entry.replace("\\", "/")
            candidate = Path(entry) if entry.startswith("/") else path.parent / entry
        if candidate is None:
            result.missing.append(line)  # A Windows path read on another system
            continue
        candidate = Path(os.path.normpath(candidate))
        if candidate.is_file() and not candidate.is_symlink() and candidate.suffix.casefold() in audio_extensions:
            result.tracks.append(candidate)
        else:
            result.missing.append(line)
    return result


def player_entry(device: Path, playlist_relative: str, line: str) -> Optional[str]:
    """A playlist line as a player-relative path, the way PodBox resolves it; None if unusable."""
    entry = line.replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", entry):
        entry = entry[2:]           # A drive letter means the playlist's own volume
    elif re.match(r"^[A-Za-z]:", entry):
        entry = entry[2:]           # "C:foo" is relative; the letter is ignored
    if entry.startswith("/<HDD0>/"):
        entry = entry[len("/<HDD0>"):]
    if not entry.startswith("/"):
        entry = str(PurePosixPath(playlist_relative).parent / entry)
    parts = []
    for part in PurePosixPath(entry).parts[1:]:
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in (".", ""):
            parts.append(part)
    return "/" + "/".join(parts) if parts else None


def read_player(device: Path, relative: str) -> PlayerPlaylist:
    """Read a playlist on the player and report entries that do not exist there."""
    from .player_content import _existing
    device = Path(device)
    result = PlayerPlaylist(relative)
    try:
        lines = _lines(_read_text(device.joinpath(*PurePosixPath(relative).parts[1:])))
    except (PlaylistError, OSError) as exc:
        result.error = str(exc)
        return result
    for line in lines:
        entry = player_entry(device, relative, line)
        if entry is None or _existing(device, entry) is None:
            result.missing.append(line)
        else:
            result.entries.append(entry)
    return result


def list_player_playlists(device: Path) -> list[PlayerPlaylist]:
    from .player_content import _existing
    folder = _existing(Path(device), PLAYLIST_DIR)
    if folder is None or not folder.is_dir() or folder.is_symlink():
        return []
    found = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if is_playlist(path) and path.is_file() and not path.is_symlink() and not path.name.startswith("."):
            found.append(read_player(device, f"{PLAYLIST_DIR}/{path.name}"))
    return found


def render(entries: list[tuple[str, int, str]]) -> bytes:
    """An ``.m3u8`` for PodBox: ``(player path, seconds, "Artist - Title")`` per track."""
    lines = ["#EXTM3U"]
    for relative, seconds, label in entries:
        if not relative.startswith("/") or "\n" in relative or "\r" in relative:
            raise PlaylistError(f"Unsupported player path in playlist: {relative!r}")
        label = " ".join(str(label).split())
        lines.append(f"#EXTINF:{int(seconds) if seconds and seconds > 0 else -1},{label}")
        lines.append(relative)
    return ("\n".join(lines) + "\n").encode("utf-8")


def track_label(path: Path) -> tuple[int, str]:
    """Seconds and "Artist - Title" for #EXTINF, from tags when readable."""
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(str(path), easy=True)
    except Exception:
        audio = None
    if audio is None:
        return -1, path.stem
    seconds = int(getattr(getattr(audio, "info", None), "length", 0) or 0)
    artist = (audio.get("artist") or audio.get("albumartist") or [""])[0]
    title = (audio.get("title") or [path.stem])[0]
    return seconds, f"{artist} - {title}" if artist else title
