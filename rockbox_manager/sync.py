# SPDX-License-Identifier: GPL-2.0-only
"""Reviewed one-way sync from a music library on this computer to a PodBox player.

A manifest in ``/.rockbox`` records every file this application copied (with the
source it came from and the player file's size and time after copying) and the
remembered selection. Planning compares the selection with the manifest and the
player and lists additions, updates, removals and files that are kept:

* Files this application did not copy are never changed or removed.
* A copied file is updated only when its source changed and the player copy is
  unchanged; when both changed, the player copy is kept. A playlist changed on
  both sides can be merged after a verified local backup of the player's
  version. Ambiguous repeated paths require a choice before any sync writes.
* Optionally, hi-res FLAC (more than 16 bits or 44.1 kHz, stereo or mono) is
  converted to 16-bit / 44.1 kHz on the way, with FFmpeg and media preparation's
  verified conversion; the library's files are never changed.
* Removing is optional and only removes unchanged copies whose source still
  exists on this computer (deselected). A source deleted on this computer keeps
  its player copy. When the library looks unavailable, nothing is removed.

Copies go through hidden verified ``.part`` files with the shared recovery
journal; each completed file is appended to a sync log so an interrupted sync
resumes without losing track of what it copied.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from . import player_content as pc
from . import playlists
from .media_tools import linked

MANIFEST = "rockbox-library-manager-sync.json"
SYNC_LOG = "rockbox-library-manager-sync.log"
SCHEMA = 1
GUARD_FRACTION = 0.5
Progress = Callable[[str], None]
PlaylistSpec = tuple[str, Path, list[Path], tuple[int, int]]
PlaylistRow = tuple[str, int, str]


class SyncError(RuntimeError):
    pass


@dataclass
class Selection:
    everything: bool = False
    albums: set[str] = field(default_factory=set)      # library-relative POSIX folder paths
    playlists: set[str] = field(default_factory=set)   # library-relative POSIX playlist files
    remove_unselected: bool = False
    convert_hires: bool = False

    def to_json(self) -> dict:
        return {"everything": self.everything, "albums": sorted(self.albums), "playlists": sorted(self.playlists),
                "remove_unselected": self.remove_unselected, "convert_hires": self.convert_hires}

    @classmethod
    def from_json(cls, data) -> "Selection":
        data = data if isinstance(data, dict) else {}

        def strings(key):
            values = data.get(key, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise SyncError("Invalid saved sync selection.")
            return set(values)

        return cls(data.get("everything") is True, strings("albums"), strings("playlists"),
                   data.get("remove_unselected") is True, data.get("convert_hires") is True)


# ----------------------------------------------------------------------------------------------
# Library and manifest
# ----------------------------------------------------------------------------------------------
def library_contents(source: Path, cancel: Optional[threading.Event] = None) -> tuple[list[str], list[str]]:
    """Album folders (folders holding audio) and playlist files, relative to the library."""
    source, cancel = Path(source), cancel or threading.Event()
    albums, found_playlists = [], []

    def failed(exc: OSError) -> None:
        raise SyncError(f"Could not read the complete library: {exc}. Check the folder and try again.") from exc

    for root, dirs, files in os.walk(source, onerror=failed):
        if cancel.is_set():
            raise SyncError("Reading the library was cancelled.")
        dirs[:] = sorted((d for d in dirs if not pc._skip(d, 1) and not (Path(root) / d).is_symlink()), key=str.casefold)
        relative = Path(root).relative_to(source).as_posix()
        if any(Path(f).suffix.casefold() in pc.AUDIO_EXTENSIONS for f in files if not pc._skip(f, 1)):
            albums.append("" if relative == "." else relative)
        for name in files:
            if playlists.is_playlist(name) and not pc._skip(name, 1) and not (Path(root) / name).is_symlink():
                found_playlists.append(name if relative == "." else f"{relative}/{name}")
    return sorted(albums, key=str.casefold), sorted(found_playlists, key=str.casefold)


def _rb(device: Path) -> Path:
    folder = Path(device) / ".rockbox"
    if linked(folder):
        raise SyncError("Choose a player with a real .rockbox folder.")
    return folder


def _check_destination(player: str) -> None:
    """Only Sync's two content trees can be named by the player-side cache or log."""
    path = PurePosixPath(player)
    if (not player.startswith(("/Music/", "/Playlists/")) or str(path) != player
            or ".." in path.parts or "\\" in player or ":" in player or "\0" in player):
        raise SyncError("The sync data contains an invalid player path. Nothing was changed.")


def load_manifest(device: Path) -> dict:
    """The manifest plus any completed steps an interrupted sync appended to the log."""
    folder = _rb(device)
    path, log = folder / MANIFEST, folder / SYNC_LOG
    if linked(path) or linked(log):
        raise SyncError("The sync manifest and log must not be links.")
    data = {"schema": SCHEMA, "player_id": uuid.uuid4().hex, "files": {}, "albums": {}}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict) or loaded.get("schema") != SCHEMA or not isinstance(loaded.get("files"), dict):
                raise ValueError("unsupported manifest")
            data.update(loaded)
        except (OSError, ValueError) as exc:
            raise SyncError(f"The sync manifest on the player ({MANIFEST} in .rockbox) cannot be read: {exc}. "
                            "Nothing was changed.") from exc
    if log.exists():
        intents: dict[str, dict] = {}
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                step = json.loads(line) if line.strip() else None
            except ValueError:
                step = None  # A line cut off by the interruption
            if not isinstance(step, dict) or not isinstance(step.get("path"), str):
                continue
            if step.get("op") == "intent" and isinstance(step.get("record"), dict):
                intents[step["path"]] = step
            elif step.get("op") == "set" and isinstance(step.get("record"), dict):
                data["files"][step["path"]] = step["record"]
                intents.pop(step["path"], None)
            elif step.get("op") == "del":
                data["files"].pop(step["path"], None)
                intents.pop(step["path"], None)
        for path, intent in intents.items():
            # Interrupted between renaming the verified copy into place and recording it:
            # adopt the file only when it is exactly the bytes this sync wrote.
            _check_destination(path)
            existing = pc._existing(Path(device), path)
            if existing is not None and existing.is_file() and pc._sha256(existing) == intent["record"].get("sha256"):
                stat = existing.stat()
                data["files"][path] = {**intent["record"], "player_size": stat.st_size,
                                       "player_mtime_ns": stat.st_mtime_ns}
    for player in data["files"]:
        _check_destination(player)
    return data


def _append_log(device: Path, step: dict) -> None:
    log = _rb(device) / SYNC_LOG
    if linked(log):
        raise SyncError("The sync log must not be a link.")
    with log.open("a", encoding="utf-8") as fp:
        # Start on a fresh line, so an earlier line cut off by an interruption cannot swallow this one.
        fp.write("\n" + json.dumps(step, ensure_ascii=False, separators=(",", ":")) + "\n")
        fp.flush()
        os.fsync(fp.fileno())


# ----------------------------------------------------------------------------------------------
# Planning
# ----------------------------------------------------------------------------------------------
@dataclass
class PlaylistChoice:
    player: list[str]
    computer: list[PlaylistRow]
    merged: list[PlaylistRow]
    selected: str = ""


@dataclass
class Action:
    kind: str                 # add | update | merge | choose | remove | keep | rebase | present | conflict | kept | forget
    player: str               # player-relative path
    source: Optional[Path] = None
    size: int = 0
    note: str = ""
    payload: Optional[bytes] = None   # generated playlist content
    record_kind: str = "track"
    stamp: Optional[tuple[int, int]] = None
    rows: Optional[list[PlaylistRow]] = None  # playlist paths, durations and labels to write
    source_entries: Optional[list[str]] = None   # the same playlist's list on this computer: the next merge's base
    source_sha256: Optional[str] = None           # that list as rendered, to see whether it changed
    player_stamp: Optional[tuple[int, int]] = None   # a merged playlist's player copy as reviewed
    convert: bool = False                         # hi-res FLAC converted on the way
    player_sha256: Optional[str] = None            # reviewed playlist when it differs from the manifest
    choice: Optional[PlaylistChoice] = None

    @property
    def entries(self) -> Optional[list[str]]:
        return [row[0] for row in self.rows] if self.rows is not None else None


@dataclass
class SyncPlan:
    device: Path
    source: Path
    selection: Selection
    actions: list[Action]
    free: int
    manifest: dict
    warnings: list[str]
    refresh: dict = field(default_factory=dict)   # player path -> (size, mtime_ns) re-verified by hash
    ffmpeg: str = ""                              # the FFmpeg executable, when tracks are converted

    def of(self, *kinds: str) -> list[Action]:
        return [a for a in self.actions if a.kind in kinds]

    def copies(self) -> list[Action]:
        """Tracks and companions first, generated playlists last."""
        actions = self.of("update", "add", "merge")
        return sorted(actions, key=lambda a: a.record_kind == "playlist")

    def choose_playlist(self, action: Action, version: str) -> None:
        """Resolve one pending decision using only the versions captured during review."""
        choice = action.choice
        if (not choice or action.kind != "choose" or version not in ("merged", "player", "computer")
                or not any(a is action for a in self.actions)):
            raise SyncError("Choose a version of a playlist awaiting review.")
        rows = choice.merged if version == "merged" else choice.computer
        if version == "player" or [pc.name_key(r[0]) for r in rows] == [pc.name_key(p) for p in choice.player]:
            action.kind = "rebase"
            action.note = "Keep the player playlist unchanged and record this computer's list for later syncs."
            retained = choice.player
        else:
            action.payload = playlists.render(rows)
            action.kind, action.rows, action.size = "merge", rows, len(action.payload)
            label = "merged list" if version == "merged" else "computer's list"
            action.note = f"Use the {label} after backing up the player's playlist."
            retained = [row[0] for row in rows]
        choice.selected = version
        _retain_tracks({pc.name_key(a.player): a for a in self.of("remove")}, action.player, retained)

    @property
    def needed(self) -> int:
        # A replacement is staged in full beside the old file before it can reclaim space.
        old = self.manifest.get("files", {})
        used = peak = -sum(a.size for a in self.of("remove"))
        for action in self.copies():
            used += action.size
            peak = max(peak, used)
            if action.kind == "update":
                used -= old[action.player]["player_size"]
            elif action.kind == "merge":
                used -= action.player_stamp[0]
        return peak

    @property
    def fits(self) -> bool:
        return self.needed + pc.FREE_MARGIN <= self.free

    @property
    def changes(self) -> bool:
        return bool(self.of("add", "update", "merge", "remove", "rebase"))

    def summary(self) -> str:
        from .common import format_bytes
        parts = []
        for kind, word in (("add", "to add"), ("update", "to update"), ("merge", "to merge"), ("remove", "to remove")):
            actions = self.of(kind)
            if actions:
                parts.append(f"{len(actions)} {word} ({format_bytes(sum(a.size for a in actions))})")
        if self.of("rebase"):
            parts.append(f"{len(self.of('rebase'))} playlist(s) to record")
        pending = self.of("choose")
        if pending:
            parts.append(f"{len(pending)} playlist(s) need a choice")
        kept = self.of("conflict", "kept")
        text = " · ".join(parts or ["Up to date"])
        if not pending:
            text += f" · {'fits' if self.fits else 'does not fit'} ({format_bytes(self.free)} free)"
        return text + (f" · {len(kept)} kept on the player" if kept else "")


def export_plan(plan: SyncPlan, destination: Path) -> None:
    """Write the full reviewed plan, independent of filters. Never overwrite an existing file."""
    destination = Path(destination)
    if destination.resolve().is_relative_to(plan.device):
        raise SyncError("Save the review on this computer, outside the player.")

    def serialize(action: Action) -> dict:
        # Only review data belongs in the export, not the player's manifest or album cache.
        item = {"kind": action.kind, "player": action.player, "size": action.size, "note": action.note,
                "source": str(action.source) if action.source else None, "convert": action.convert}
        if action.payload is not None and action.kind in ("add", "update", "merge"):
            item["playlist"] = action.payload.decode("utf-8")
        if action.source_entries is not None:
            item["computer_entries"] = action.source_entries
        if action.choice:
            item["choice"] = action.choice.selected or None
            item["player_entries"] = action.choice.player
            item["merged_entries"] = [r[0] for r in action.choice.merged]
        return item

    data = {"library": str(plan.source), "device": str(plan.device), "selection": plan.selection.to_json(),
            "summary": plan.summary(), "free": plan.free, "warnings": plan.warnings, "actions": plan.actions}
    try:
        fp = open(destination, "x", encoding="utf-8", opener=lambda path, flags: os.open(path, flags, 0o600))
    except FileExistsError:
        raise SyncError("Choose a new file name for the review. The existing file was kept.") from None
    try:
        with fp:
            json.dump(data, fp, ensure_ascii=False, indent=2, default=serialize)
            fp.write("\n")
    except Exception:
        destination.unlink(missing_ok=True)
        raise


def _signature(files: list[Path]) -> str:
    digest = hashlib.sha1()
    for path in files:
        stat = path.stat()
        digest.update(f"{path.name}\0{stat.st_size}\0{stat.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


def _title_stems(tracks) -> set[str]:
    """Lyrics may be named after a track's title; read the titles of a playlist's tracks."""
    from .tags import read_values
    stems = set()
    for track in tracks:
        try:
            title = (read_values(track, ("title",)).get("title") or [""])[0]
        except Exception:  # unreadable tags: only the file name can name its lyrics
            continue
        if title:
            stems.add(pc.name_key(pc.lyrics_title_name(title)))
    return stems


def _album_files(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and not pc._skip(p.name, 1)
                  and p.suffix.casefold() in pc.AUDIO_EXTENSIONS | pc.COMPANION_EXTENSIONS)


def _album_targets(folder: Path, relative: str, cache: dict, subset: Optional[list[Path]] = None
                   ) -> list[tuple[Path, str]]:
    """Source file -> player path for a library folder, reusing cached tag decisions."""
    files = subset if subset is not None else _album_files(folder)
    if not files:
        return []
    if subset is not None:
        # Only some tracks of this folder (from a playlist): decide from their tags, without caching.
        item = pc._album(folder, subset)
        target = str(PurePosixPath(item.destinations[0]).parent) if item.destinations else None
    else:
        signature = _signature(files)
        cached = cache.get(relative) if isinstance(cache.get(relative), dict) else {}
        target = cached.get("target") if cached.get("signature") == signature else None
        if target is None:
            item = pc._album(folder)
            if not item.destinations:
                return []
            target = str(PurePosixPath(item.destinations[0]).parent)
            cache[relative] = {"signature": signature, "target": target}
    if target is None:
        return []
    return [(path, f"{target}/{pc.fat_name(path.stem, 'Track')}{path.suffix}") for path in files]


def _desired(source: Path, selection: Selection, cache: dict, warnings: list[str], cancel: threading.Event,
             progress: Progress) -> tuple[dict[str, tuple[str, Path, str]], list[PlaylistSpec], bool]:
    """Wanted player files (key -> player path, source, kind) and the selected playlists' tracks."""
    albums, available_playlists = library_contents(source, cancel)
    chosen = albums if selection.everything else [a for a in albums if a in selection.albums]
    missing = (set(selection.albums) - set(albums)) if not selection.everything else set()
    if missing:
        warnings.append(f"{len(missing)} selected album folder(s) are no longer in the library.")
    wanted: dict[str, tuple[str, Path, str]] = {}

    def want(player: str, path: Path, kind: str) -> bool:
        _check_destination(player)
        key = pc.name_key(player)
        if key in wanted and wanted[key][1] != path:
            warnings.append(f"Two library files would both become {player}; the first one is used.")
            return False
        wanted.setdefault(key, (player, path, kind))
        return True

    for index, relative in enumerate(chosen):
        if cancel.is_set():
            raise SyncError("Review cancelled.")
        if index % 10 == 0:
            progress(f"Checking albums: {index} of {len(chosen)}")
        for path, player in _album_targets(source / relative, relative, cache):
            want(player, path, "track" if path.suffix.casefold() in pc.AUDIO_EXTENSIONS else "companion")
    specs: list[PlaylistSpec] = []
    root = source.resolve()
    for relative in sorted(selection.playlists):
        if relative not in available_playlists:
            warnings.append(f"Playlist {relative} is no longer in the library.")
            continue
        try:
            stamp = pc._stamp(source / relative)
            playlist = playlists.read_local(source / relative)
        except (playlists.PlaylistError, OSError) as exc:
            warnings.append(f"Playlist {relative} cannot be read ({exc}); it is left out.")
            continue
        inside = [t for t in playlist.tracks if t.resolve().is_relative_to(root)]
        if len(inside) < len(playlist.tracks) or playlist.missing:
            warnings.append(f"{playlist.name}: {len(playlist.tracks) - len(inside) + len(playlist.missing)} entries "
                            "are missing or outside the library and are left out.")
        by_folder: dict[Path, set[Path]] = {}
        for track in inside:
            by_folder.setdefault(track.resolve().parent, set()).add(track.resolve())
        for folder, tracks in by_folder.items():
            # The whole folder decides where its tracks go (album artist, disc folders), as for a selected album.
            stems = {pc.name_key(t.stem) for t in tracks} | _title_stems(tracks)
            for path, player in _album_targets(folder, folder.relative_to(root).as_posix(), cache):
                if path.resolve() in tracks:
                    want(player, path, "track")
                elif path.suffix.casefold() in pc.LYRICS_EXTENSIONS and pc.name_key(path.stem) in stems:
                    want(player, path, "companion")  # the track's lyrics go with it
        name = pc.fat_name(playlist.name, "Playlist") + ".m3u8"
        specs.append((f"{playlists.PLAYLIST_DIR}/{name}", source / relative, [t.resolve() for t in inside], stamp))
    complete = not missing and len(specs) == len(selection.playlists)
    return wanted, specs, complete


def _unchanged(existing: Path, record: dict, refresh: dict, player: str) -> bool:
    """The player copy is as this app left it. FAT stores local time, so a shifted time
    with the same size is checked against the recorded SHA-256 (and refreshed)."""
    stat = existing.stat()
    if (stat.st_size, stat.st_mtime_ns) == (record.get("player_size"), record.get("player_mtime_ns")):
        return True
    if stat.st_size == record.get("player_size") and pc._sha256(existing) == record.get("sha256"):
        refresh[player] = (stat.st_size, stat.st_mtime_ns)
        return True
    return False


def _occurrences(paths: list[str]) -> dict[tuple[str, int], str]:
    counts = Counter()
    result = {}
    for path in paths:
        key = pc.name_key(path)
        counts[key] += 1
        result[key, counts[key]] = path
    return result


def merge_entries(base: list[str], player: list[str], computer: list[str]) -> list[str]:
    """Match the nth occurrence of each path. Keep computer order and group player additions
    after the nearest surviving predecessor, or at the start if there is none."""
    original, theirs, ours = map(_occurrences, (base, player, computer))
    removed = original.keys() - theirs.keys()
    additions = {}
    anchor = None
    for key, path in theirs.items():
        if key in ours:
            anchor = key
        elif key not in original:
            additions.setdefault(anchor, []).append(path)
    result = additions.get(None, [])
    for key, path in ours.items():
        if key not in removed:
            result.append(path)
            result.extend(additions.get(key, ()))
    return result


def _player_entries(device: Path, existing: Path, action: Action) -> list[str]:
    action.player_stamp = pc._stamp(existing)
    lines = playlists._lines(playlists._read_text(existing))
    action.player_sha256 = pc._sha256(existing)
    if pc._stamp(existing) != action.player_stamp:
        raise SyncError(f"{action.player} changed during review. Review again.")
    return [e for e in (playlists.player_entry(device, action.player, line) for line in lines) if e]


def _retain_tracks(removals: dict[str, Action], playlist: str, entries: list[str]) -> None:
    """Keep copies still used by a selected playlist, even if they only appear on the player."""
    for path in entries:
        removal = removals.get(pc.name_key(path))
        if removal:
            removal.kind, removal.note = "kept", f"Still listed in {playlist}."


def hires(path: Path) -> str:
    """Why a FLAC would be converted ("24-bit / 96 kHz"), or "" if it stays as it is."""
    from . import media_tools
    if path.suffix.casefold() != ".flac":
        return ""
    try:
        info = media_tools.audio_info(path)
    except (media_tools.MediaError, OSError):
        return ""
    if info["channels"] > 2 or not (info["bits"] > 16 or info["rate"] > 44100):
        return ""
    try:
        from mutagen.flac import FLAC
        if any(b.code not in (0, 1, 3, 4, 6) for b in FLAC(path).metadata_blocks):
            return ""  # cuesheet or application data: media preparation refuses these, so copy as is
    except Exception:  # an unreadable FLAC is copied as it is
        return ""
    return f"{info['bits']}-bit / {info['rate'] / 1000:g} kHz"


def _converted_size(path: Path) -> int:
    """An upper bound for the converted file: dither noise barely compresses, so allow for 16-bit PCM
    (plus FLAC framing), the tags and pictures that are copied, and a margin."""
    from . import media_tools
    info = media_tools.audio_info(path)
    samples = info["samples"] * min(44100, info["rate"]) / info["rate"]
    metadata = 0
    try:
        from mutagen.flac import FLAC
        audio = FLAC(path)
        metadata = sum(len(p.data) + 64 for p in audio.pictures) + sum(
            len(str(k)) + len(str(v)) + 8 for k, v in (audio.tags or []))
    except Exception:  # an unreadable FLAC is reported when it is converted
        metadata = path.stat().st_size // 10
    return int(samples * info["channels"] * 2 * 1.02) + metadata + 256 * 1024


def _compare(device: Path, player: str, path: Path, payload: Optional[bytes], kind: str,
             owned: dict, refresh: dict, *, entries: Optional[list] = None, convert: str = "") -> Action:
    if not pc._host_path_ok(device, player):
        return Action("conflict", player, path, note="The player path is too long for FAT.")
    data_size = len(payload) if payload is not None else _converted_size(path) if convert else path.stat().st_size
    if data_size > pc.FAT_MAX_FILE:
        return Action("conflict", player, path, note="Larger than FAT32's 4 GiB file limit.")
    stamp = pc._stamp(path)
    action = Action("add", player, path, data_size, payload=payload, record_kind=kind, stamp=stamp,
                    rows=entries, convert=bool(convert),
                    source_entries=[e[0] for e in entries] if entries is not None else None,
                    source_sha256=hashlib.sha256(payload).hexdigest() if payload is not None else None)
    if convert:
        action.note = f"Converted from {convert} to 16-bit / 44.1 kHz."
    existing = pc._existing(device, player)
    owner, record = owned.get(pc.name_key(player), (None, None))
    if existing is None:
        if record:
            action.note = "Missing on the player; copied again."
    elif record:
        same_player = _unchanged(existing, record, refresh, owner)
        base = record.get("source_entries")
        if payload is not None and isinstance(base, list) and entries is not None:
            # The playlist on this computer at the last sync is the base of a three-way merge, so entries
            # added on the player (also in an earlier merge) are kept and its removals stay removed.
            action.player = owner
            if action.source_sha256 == record.get("source_sha256"):
                action.kind, action.note = "keep", "" if same_player else "Changed on the player; kept."
            else:
                # Short edits to a playlist may fit within the same FAT timestamp tick.
                same_player = same_player and pc._sha256(existing) == record.get("sha256")
                previous = record["entries"] if isinstance(record.get("entries"), list) else base
                _merge(device, action, existing, [str(b) for b in base], entries,
                       [str(e) for e in previous] if same_player else None, record)
            return action
        if payload is not None:
            changed = hashlib.sha256(payload).hexdigest() != record.get("sha256")
        else:
            changed = stamp != (record.get("size"), record.get("mtime_ns")) or \
                bool(record.get("converted")) != bool(convert)
        action.player = owner  # The spelling already recorded and on the player
        if not changed:
            action.kind, action.note = "keep", "" if same_player else "Changed on the player; kept."
        elif same_player:
            action.kind = "update"
            if bool(record.get("converted")) != bool(convert) and stamp == (record.get("size"), record.get("mtime_ns")):
                action.note = action.note or "Copied again as it is, without conversion."
        else:
            action.kind, action.note = "conflict", "Changed on the player and on this computer; the player copy is kept."
    else:
        digest = hashlib.sha256(payload).hexdigest() if payload is not None else pc._sha256(path)
        size = len(payload) if payload is not None else path.stat().st_size   # the source, not a converted size
        same = existing.stat().st_size == size and pc._sha256(existing) == digest
        action.kind = "present" if same else "conflict"
        action.note = "Already on the player (not copied by this app)." if same else \
            "A different file that this app did not copy is there; it is kept."
    return action


def _merge(device: Path, action: Action, existing: Path, base: list[str], entries: list[PlaylistRow],
           unchanged: Optional[list[str]], record: dict) -> None:
    """The playlist changed on this computer: the new list with the player's own additions and removals
    (since ``base``, this computer's list at the last sync). ``unchanged`` is the player's list when its
    copy is as this app wrote it; otherwise the copy is read, and replaced only after a backup."""
    if unchanged is not None:
        theirs = unchanged
    else:
        try:
            theirs = _player_entries(device, existing, action)
        except (playlists.PlaylistError, OSError):
            action.kind, action.note = "conflict", "Changed on the player and on this computer; the player copy is kept."
            return
    computer = [e[0] for e in entries]
    merged = merge_entries(base, theirs, computer)
    labels = {pc.name_key(e[0]): e for e in entries}
    rows = [labels.get(pc.name_key(p), (p, -1, PurePosixPath(p).stem)) for p in merged]
    before, current, proposed = ([pc.name_key(p) for p in paths] for paths in (base, theirs, computer))
    if current != before and current != proposed and any(len(set(seq)) < len(seq) for seq in (before, current, proposed)):
        # Even a previous merge can leave the player different from the last computer list.
        if unchanged is not None:
            action.player_stamp, action.player_sha256 = pc._stamp(existing), record["sha256"]
        action.choice = PlaylistChoice(theirs, entries, rows)
        action.kind, action.payload, action.rows, action.size = "choose", None, None, 0
        action.note = "Repeated tracks. Choose which playlist to keep before syncing."
        return
    action.payload, action.rows = playlists.render(rows), rows
    action.size = len(action.payload)
    same = hashlib.sha256(action.payload).hexdigest() == record.get("sha256") if unchanged is not None else \
        [pc.name_key(e) for e in merged] == current
    if same:
        # Nothing to write; the record still takes this computer's new list as the next base.
        action.kind = "rebase"
        action.note = ("Already up to date on the player; this computer's new list is recorded for later merges."
                       if unchanged is not None else "Changed on the player; it already has this computer's changes, "
                       "which are recorded for later merges.")
        return
    keys, player_keys = Counter(before), Counter(current)
    added = (player_keys - keys).total()
    removed = (keys - player_keys).total()
    if unchanged is not None:
        action.kind = "update"
        action.note = f"Keeps {added} entr{'y' if added == 1 else 'ies'} added on the player." if added else ""
        return
    action.kind = "merge"
    action.note = (f"Changed on the player and on this computer: the player's {added} addition(s) and {removed} "
                   "removal(s) are merged into the new list; its version is backed up first.")


def _source_present(root: Path, record: dict) -> bool:
    relative = record.get("source")
    if not isinstance(relative, str) or not relative or "\0" in relative:
        return False
    path = Path(relative)
    if path.anchor or ".." in path.parts:
        return False
    source = root / path
    return source.is_file() and not linked(source)


def plan_sync(device: Path, source: Path, selection: Selection, *, cancel: Optional[threading.Event] = None,
              progress: Progress = lambda _: None, ffmpeg: str = "") -> SyncPlan:
    device = Path(device).resolve(strict=True)
    cancel = cancel or threading.Event()
    if not (device / ".rockbox").is_dir():
        raise SyncError("Choose a player root containing .rockbox.")
    if not str(source).strip() or not Path(source).is_dir():
        raise SyncError(f"The library folder {source} is not available. Nothing was changed.")
    source = Path(source).resolve()
    if source == device or device in source.parents or source in device.parents:
        raise SyncError("Choose a library on this computer, not on the player.")
    manifest = load_manifest(device)
    cache = manifest.setdefault("albums", {})
    warnings: list[str] = []
    wanted, specs, complete = _desired(source, selection, cache, warnings, cancel, progress)
    owned = {pc.name_key(path): (path, record) for path, record in manifest["files"].items()
             if isinstance(record, dict)}
    refresh: dict = {}
    actions: list[Action] = []
    progress("Comparing with the player…")
    for key, (player, path, kind) in sorted(wanted.items()):
        if cancel.is_set():
            raise SyncError("Review cancelled.")
        convert = hires(path) if selection.convert_hires and kind == "track" else ""
        actions.append(_compare(device, player, path, None, kind, owned, refresh, convert=convert))
    # A playlist lists only tracks that will be (or are) this library's file on the player: never a
    # different file this app did not copy. A copy of ours kept after a conflict still plays.
    usable = {pc.name_key(a.player): a for a in actions if a.kind in ("add", "update", "keep", "present")
              or (a.kind == "conflict" and pc.name_key(a.player) in owned and pc._existing(device, a.player))}
    by_source = {wanted[k][1].resolve(): a.player for k, a in usable.items() if k in wanted}
    wanted_keys = {pc.name_key(a.player) for a in actions}
    for player, playlist_path, tracks, stamp in specs:
        if pc.name_key(player) in wanted_keys:
            warnings.append(f"Another selection already uses {player}; {playlist_path.name} is left out.")
            complete = False
            continue
        wanted_keys.add(pc.name_key(player))
        entries = [(by_source[t], *playlists.track_label(t)) for t in tracks if t in by_source]
        actions.append(_compare(device, player, playlist_path, playlists.render(entries), "playlist", owned, refresh,
                                entries=entries))
        if pc._stamp(playlist_path) != stamp:
            raise SyncError(f"{playlist_path.name} changed during review. Review again.")
    lost = sum(1 for _, r in owned.values() if not _source_present(source, r))
    guard = lost > GUARD_FRACTION * len(owned)
    if guard:
        warnings.append(f"{lost} of {len(owned)} copied files are missing from the library folder; it may be "
                        "unavailable or a different folder. Nothing will be removed.")
    elif not complete and selection.remove_unselected:
        warnings.append("Some selected albums or playlists could not be included. Nothing will be removed.")
    for key, (player, record) in sorted(owned.items()):
        if key in wanted_keys:
            continue
        existing = pc._existing(device, player)
        if existing is None:
            actions.append(Action("forget", player, note="Removed on the player; forgotten."))
        elif not _unchanged(existing, record, refresh, player):
            actions.append(Action("kept", player, note="Changed on the player; kept."))
        elif not selection.remove_unselected:
            actions.append(Action("kept", player, note="No longer selected; kept (removal is off)."))
        elif not _source_present(source, record):
            actions.append(Action("kept", player, note="Its source is gone from this computer; kept on the player."))
        elif guard:
            actions.append(Action("kept", player, note="Kept: the library looks unavailable."))
        elif not complete:
            actions.append(Action("kept", player, note="Kept because the selection is incomplete."))
        else:
            actions.append(Action("remove", player, size=existing.stat().st_size, note="No longer selected."))
    removals = {pc.name_key(a.player): a for a in actions if a.kind == "remove"}
    if removals:
        for action in actions:
            if action.record_kind != "playlist" or action.kind == "choose":
                continue  # pending choices protect their entries when resolved
            if action.kind in ("keep", "conflict"):
                try:
                    entries = _player_entries(device, pc._player_path(device, action.player), action)
                except (OSError, playlists.PlaylistError) as exc:
                    raise SyncError(f"Cannot check {action.player} before removals: {exc}") from exc
            else:
                entries = action.entries or []
            _retain_tracks(removals, action.player, entries)
    if any(a.convert for a in actions if a.kind in ("add", "update")):
        from . import media_tools
        try:
            ffmpeg = media_tools.find_ffmpeg(ffmpeg)
        except media_tools.MediaError as exc:
            raise SyncError(f"{exc} Or turn off converting hi-res FLAC.") from None
    free = shutil.disk_usage(device).free
    return SyncPlan(device, source, selection, actions, free, manifest, warnings, refresh, ffmpeg)


# ----------------------------------------------------------------------------------------------
# Applying
# ----------------------------------------------------------------------------------------------
@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    removed: int = 0
    cancelled: bool = False
    merged: int = 0
    converted: int = 0
    skipped: list[str] = field(default_factory=list)
    backup: Optional[Path] = None          # the player's versions of merged playlists


def _write_payload(payload: bytes, partial: Path) -> str:
    with partial.open("xb") as fp:
        fp.write(payload)
        fp.flush()
        os.fsync(fp.fileno())
    digest = hashlib.sha256(payload).hexdigest()
    if pc._sha256(partial) != digest:
        raise SyncError(f"{partial.name} could not be verified.")
    return digest


def _convert(action: Action, ffmpeg: str, work: Path, cancel: threading.Event) -> Path:
    """Convert a hi-res FLAC into a local temporary file with media preparation's verified conversion."""
    from . import media_tools
    target = work / f"convert-{uuid.uuid4().hex[:8]}.flac"
    try:
        media_tools.convert_flac(action.source, target, ffmpeg, cancel)
    except media_tools.Cancelled:
        target.unlink(missing_ok=True)
        raise
    except Exception as exc:  # MediaError, or mutagen on damaged metadata
        target.unlink(missing_ok=True)
        raise SyncError(f"{action.source.name} could not be converted and was not copied: {exc}") from None
    return target


def _check_source(action: Action) -> None:
    if action.source.is_symlink() or not action.source.is_file() or pc._stamp(action.source) != action.stamp:
        raise SyncError(f"{action.source.name} changed after the review. Review again.")


def _still_reviewed(target: Path, action: Action, record: dict) -> bool:
    """Only hash files about to be removed or replaced, including changed playlists."""
    stamp = action.player_stamp or (record.get("player_size"), record.get("player_mtime_ns"))
    digest = action.player_sha256 or record.get("sha256")
    return (not target.is_symlink() and target.is_file() and pc._stamp(target) == stamp
            and pc._sha256(target) == digest and pc._stamp(target) == stamp)


def apply_sync(plan: SyncPlan, *, cancel: Optional[threading.Event] = None,
               progress: Progress = lambda _: None, backups: Optional[Path] = None) -> SyncResult:
    device, cancel = plan.device, cancel or threading.Event()
    if plan.of("choose"):
        raise SyncError("Choose a version for each playlist with repeated tracks before syncing.")
    if pc.interrupted(device):
        raise SyncError("An interrupted copy needs cleaning up first (Clean up interrupted copy).")
    if not plan.fits or plan.needed + pc.FREE_MARGIN > shutil.disk_usage(device).free:
        raise SyncError("The reviewed changes do not fit on the player.")
    if load_manifest(device)["files"] != plan.manifest["files"]:
        raise SyncError("The player changed after the review. Review again.")
    # A playlist decides which tracks to keep. Check it before any removals,
    # even when the generated playlist itself did not need rewriting.
    removing = bool(plan.of("remove"))
    for action in plan.actions:
        if action.record_kind == "playlist":
            _check_source(action)
            if action.choice or (removing and action.player_sha256):
                if not _still_reviewed(pc._player_path(device, action.player), action,
                                       plan.manifest["files"].get(action.player, {})):
                    raise SyncError(f"{action.player} changed after review. Review again.")
    manifest, result = plan.manifest, SyncResult()
    for player, (size, mtime) in plan.refresh.items():
        if player in manifest["files"]:
            manifest["files"][player].update(player_size=size, player_mtime_ns=mtime)
    if plan.of("merge") and (backups is None or Path(backups).resolve().is_relative_to(device)):
        raise SyncError("Merging playlists needs a local backup folder outside the player.")
    journal = {"schema": 1, "started": time.time(), "partials": []}
    pc._write_journal(device, journal)
    work = Path(tempfile.mkdtemp(prefix="rlm-sync-"))
    outcome = "failed"
    try:
        if cancel.is_set():
            result.cancelled = True
            return result
        for action in plan.of("forget"):
            manifest["files"].pop(action.player, None)
        for action in plan.of("rebase"):  # The player already has this list: record it as the next base.
            record = manifest["files"].get(action.player)
            if isinstance(record, dict):
                record.update(source_entries=action.source_entries, source_sha256=action.source_sha256)
                _append_log(device, {"op": "set", "path": action.player, "record": record})
        for action in plan.of("remove"):
            if cancel.is_set():
                result.cancelled = True
                return result
            target = pc._player_path(device, action.player)
            record = manifest["files"].get(action.player, {})
            progress(f"Removing {PurePosixPath(action.player).name}")
            if not _still_reviewed(target, action, record):
                result.skipped.append(f"{action.player} changed on the player. Removal skipped.")
                continue
            if not _source_present(plan.source, record):
                result.skipped.append(f"{action.player} no longer has a source. Removal skipped.")
                continue
            target.unlink()
            _append_log(device, {"op": "del", "path": action.player})
            manifest["files"].pop(action.player, None)
            result.removed += 1
            _remove_empty_parents(device, target.parent)
        failed_adds = set()
        for action in plan.copies():
            if cancel.is_set():
                result.cancelled = True
                return result
            target = pc._player_path(device, action.player)
            _check_source(action)
            if failed_adds and action.rows:
                # Omit only failed new tracks. Leave them out of the merge base too,
                # so the next successful sync restores them as computer additions.
                rows = [row for row in action.rows if row[0] not in failed_adds]
                if len(rows) != len(action.rows):
                    action = replace(action, rows=rows, payload=playlists.render(rows), source_sha256=None,
                                     source_entries=[p for p in action.source_entries if p not in failed_adds])
            if action.kind == "add" and pc._existing(device, action.player) is not None:
                raise SyncError(f"{action.player} appeared on the player after the review; nothing was overwritten.")
            if action.kind == "merge":
                if not _still_reviewed(target, action, manifest["files"][action.player]):
                    result.skipped.append(f"{action.player} changed again on the player. Merge skipped.")
                    continue
                result.backup = result.backup or pc._new_backup(Path(backups), "merged-playlists")
                pc._backup_file(device, target, result.backup)
            for parent in reversed([p for p in target.parents if device in p.parents]):
                if not parent.exists():
                    parent.mkdir()
            partial = target.parent / f".rlm-{uuid.uuid4().hex[:8]}.part"
            journal["partials"].append(pc._relative(device, partial))
            pc._write_journal(device, journal)
            progress(f"{'Updating' if action.kind == 'update' else 'Copying'} {PurePosixPath(action.player).name}")
            if action.payload is not None:
                digest = _write_payload(action.payload, partial)
            elif action.convert:
                progress(f"Converting {action.source.name}")
                try:
                    converted = _convert(action, plan.ffmpeg, work, cancel)
                except SyncError as exc:
                    result.skipped.append(str(exc))  # The other files still sync; this one is reported.
                    if action.kind == "add":
                        failed_adds.add(action.player)
                    partial.unlink(missing_ok=True)
                    journal["partials"].remove(pc._relative(device, partial))
                    pc._write_journal(device, journal)
                    continue
                try:
                    digest = pc._copy_verified(converted, partial)
                finally:
                    converted.unlink(missing_ok=True)
            else:
                digest = pc._copy_verified(action.source, partial)
            _check_source(action)
            if (action.kind in ("update", "merge")
                    and not _still_reviewed(target, action, manifest["files"][action.player])):
                result.skipped.append(f"{action.player} changed on the player. Replacement skipped.")
                partial.unlink()
                journal["partials"].remove(pc._relative(device, partial))
                pc._write_journal(device, journal)
                continue
            intent = {"kind": action.record_kind, "sha256": digest, "size": action.stamp[0],
                      "mtime_ns": action.stamp[1], "source": action.source.resolve().relative_to(plan.source).as_posix(),
                      "copied": int(time.time())}
            if action.rows is not None:
                intent["entries"] = action.entries
            if action.source_entries is not None:
                intent["source_entries"] = action.source_entries
                intent["source_sha256"] = action.source_sha256
            if action.convert:
                intent["converted"] = True
            _append_log(device, {"op": "intent", "path": action.player, "record": intent})
            if action.kind in ("update", "merge"):
                os.replace(partial, target)
                if action.kind == "merge":
                    result.merged += 1
                else:
                    result.updated += 1
            else:
                if target.exists() or pc._existing(device, action.player) is not None:
                    raise SyncError(f"{action.player} appeared on the player during the sync; nothing was overwritten.")
                pc._rename_new(partial, target)
                result.added += 1
            if action.convert:
                result.converted += 1
            stat = target.stat()
            record = {**intent, "player_size": stat.st_size, "player_mtime_ns": stat.st_mtime_ns}
            _append_log(device, {"op": "set", "path": action.player, "record": record})
            manifest["files"][action.player] = record
            journal["partials"].remove(pc._relative(device, partial))
            pc._write_journal(device, journal)
        outcome = "partial" if result.skipped else "completed"
        return result
    except Exception as exc:
        from . import media_tools
        if isinstance(exc, media_tools.Cancelled):
            result.cancelled = True
            return result
        raise
    finally:
        shutil.rmtree(work, ignore_errors=True)
        pc._cleanup_partials(device, journal["partials"])
        pc._journal_path(device).unlink(missing_ok=True)
        if result.cancelled:
            outcome = "cancelled"
        now = int(time.time())
        manifest.update(source=str(plan.source), selection=plan.selection.to_json(),
                        last_attempt={"status": outcome, "time": now})
        if outcome == "completed":
            manifest["last_sync"] = now
        pc._write_json_atomic(_rb(device) / MANIFEST, manifest)
        (_rb(device) / SYNC_LOG).unlink(missing_ok=True)


def _remove_empty_parents(device: Path, folder: Path) -> None:
    stops = {device, device / "Music", device / "Playlists"}
    while folder not in stops and device in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def sync_history(manifest: dict) -> tuple[Optional[int], dict]:
    last, attempt = manifest.get("last_sync"), manifest.get("last_attempt")
    if (not isinstance(attempt, dict) or attempt.get("status") not in ("completed", "partial", "cancelled", "failed")
            or type(attempt.get("time")) is not int or not 0 < attempt["time"] <= 4102444800):
        attempt = {}
    return (last if type(last) is int and 0 < last <= 4102444800 else None), attempt


def remembered_state(device: Path) -> tuple[Optional[str], Selection, Optional[int], dict]:
    """Read the saved selection, last completion and latest attempt in a single manifest read."""
    try:
        manifest = load_manifest(device)
        selection = Selection.from_json(manifest.get("selection"))
    except (OSError, SyncError):
        return None, Selection(), None, {}
    source = manifest.get("source")
    if not isinstance(source, str) or "\0" in source:
        source = None
    return source, selection, *sync_history(manifest)


def remembered(device: Path) -> tuple[Optional[str], Selection, Optional[int]]:
    """The library folder, selection and last successful sync time stored on this player."""
    return remembered_state(device)[:3]
