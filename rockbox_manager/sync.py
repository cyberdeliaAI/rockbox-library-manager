# SPDX-License-Identifier: GPL-2.0-only
"""Reviewed one-way sync from a music library on this computer to a PodBox player.

A manifest in ``/.rockbox`` records every file this application copied (with the
source it came from and the player file's size and time after copying) and the
remembered selection. Planning compares the selection with the manifest and the
player and lists additions, updates, removals and files that are kept:

* Files this application did not copy are never changed or removed.
* A copied file is updated only when its source changed and the player copy is
  unchanged; when both changed, the player copy is kept.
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
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Callable, Optional

from . import player_content as pc
from . import playlists

MANIFEST = "rockbox-library-manager-sync.json"
SYNC_LOG = "rockbox-library-manager-sync.log"
SCHEMA = 1
GUARD_MIN, GUARD_FRACTION = 10, 0.5
Progress = Callable[[str], None]


class SyncError(RuntimeError):
    pass


@dataclass
class Selection:
    everything: bool = False
    albums: set[str] = field(default_factory=set)      # library-relative POSIX folder paths
    playlists: set[str] = field(default_factory=set)   # library-relative POSIX playlist files
    remove_unselected: bool = False

    def to_json(self) -> dict:
        return {"everything": self.everything, "albums": sorted(self.albums), "playlists": sorted(self.playlists),
                "remove_unselected": self.remove_unselected}

    @classmethod
    def from_json(cls, data) -> "Selection":
        data = data if isinstance(data, dict) else {}
        strings = lambda key: {v for v in data.get(key, []) if isinstance(v, str)}  # noqa: E731
        return cls(bool(data.get("everything")), strings("albums"), strings("playlists"),
                   bool(data.get("remove_unselected")))


# ----------------------------------------------------------------------------------------------
# Library and manifest
# ----------------------------------------------------------------------------------------------
def library_contents(source: Path, cancel: Optional[threading.Event] = None) -> tuple[list[str], list[str]]:
    """Album folders (folders holding audio) and playlist files, relative to the library."""
    source, cancel = Path(source), cancel or threading.Event()
    albums, found_playlists = [], []
    for root, dirs, files in os.walk(source):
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
    return Path(device) / ".rockbox"


def load_manifest(device: Path) -> dict:
    """The manifest plus any completed steps an interrupted sync appended to the log."""
    path = _rb(device) / MANIFEST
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
    log = _rb(device) / SYNC_LOG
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
            existing = pc._existing(Path(device), path)
            if existing is not None and existing.is_file() and pc._sha256(existing) == intent["record"].get("sha256"):
                stat = existing.stat()
                data["files"][path] = {**intent["record"], "player_size": stat.st_size,
                                       "player_mtime_ns": stat.st_mtime_ns}
    return data


def _write_json_atomic(path: Path, data: dict) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(temporary, path)


def _append_log(device: Path, step: dict) -> None:
    with (_rb(device) / SYNC_LOG).open("a", encoding="utf-8") as fp:
        # Start on a fresh line, so an earlier line cut off by an interruption cannot swallow this one.
        fp.write("\n" + json.dumps(step, ensure_ascii=False, separators=(",", ":")) + "\n")
        fp.flush()
        os.fsync(fp.fileno())


# ----------------------------------------------------------------------------------------------
# Planning
# ----------------------------------------------------------------------------------------------
@dataclass
class Action:
    kind: str                 # add | update | remove | keep | present | conflict | kept
    player: str               # player-relative path
    source: Optional[Path] = None
    size: int = 0
    note: str = ""
    payload: Optional[bytes] = None   # generated playlist content
    record_kind: str = "track"
    stamp: Optional[tuple[int, int]] = None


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

    def of(self, *kinds: str) -> list[Action]:
        return [a for a in self.actions if a.kind in kinds]

    @property
    def needed(self) -> int:
        old = self.manifest.get("files", {})
        grow = sum(a.size for a in self.of("add")) + sum(max(0, a.size - old.get(a.player, {}).get("player_size", 0))
                                                         for a in self.of("update"))
        return grow - sum(a.size for a in self.of("remove"))

    @property
    def fits(self) -> bool:
        return self.needed + pc.FREE_MARGIN <= self.free

    @property
    def changes(self) -> bool:
        return bool(self.of("add", "update", "remove"))

    def summary(self) -> str:
        from .common import format_bytes
        parts = []
        for kind, word in (("add", "to add"), ("update", "to update"), ("remove", "to remove")):
            actions = self.of(kind)
            if actions:
                parts.append(f"{len(actions)} {word} ({format_bytes(sum(a.size for a in actions))})")
        kept = self.of("conflict", "kept")
        text = " · ".join(parts or ["Up to date"])
        text += f" · {'fits' if self.fits else 'does not fit'} ({format_bytes(self.free)} free)"
        return text + (f" · {len(kept)} kept on the player" if kept else "")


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
             progress: Progress) -> tuple[dict[str, tuple[str, Path, str]], list[tuple[str, Path, list[Path]]]]:
    """Wanted player files (key -> player path, source, kind) and the selected playlists' tracks."""
    albums, available_playlists = library_contents(source, cancel)
    chosen = albums if selection.everything else [a for a in albums if a in selection.albums]
    missing = (set(selection.albums) - set(albums)) if not selection.everything else set()
    if missing:
        warnings.append(f"{len(missing)} selected album folder(s) are no longer in the library.")
    wanted: dict[str, tuple[str, Path, str]] = {}

    def want(player: str, path: Path, kind: str) -> bool:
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
    specs: list[tuple[str, Path, list[Path]]] = []
    root = source.resolve()
    for relative in sorted(selection.playlists):
        if relative not in available_playlists:
            warnings.append(f"Playlist {relative} is no longer in the library.")
            continue
        try:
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
        specs.append((f"{playlists.PLAYLIST_DIR}/{name}", source / relative, [t.resolve() for t in inside]))
    return wanted, specs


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


def _compare(device: Path, player: str, path: Path, payload: Optional[bytes], kind: str,
             owned: dict, refresh: dict) -> Action:
    if not pc._host_path_ok(device, player):
        return Action("conflict", player, path, note="The player path is too long for FAT.")
    data_size = len(payload) if payload is not None else path.stat().st_size
    if data_size > pc.FAT_MAX_FILE:
        return Action("conflict", player, path, note="Larger than FAT32's 4 GiB file limit.")
    stamp = (path.stat().st_size, path.stat().st_mtime_ns)
    action = Action("add", player, path, data_size, payload=payload, record_kind=kind, stamp=stamp)
    existing = pc._existing(device, player)
    owner, record = owned.get(pc.name_key(player), (None, None))
    if existing is None:
        action.note = "Missing on the player; copied again." if record else ""
    elif record:
        same_player = _unchanged(existing, record, refresh, owner)
        if payload is not None:
            changed = hashlib.sha256(payload).hexdigest() != record.get("sha256")
        else:
            changed = stamp != (record.get("size"), record.get("mtime_ns"))
        action.player = owner  # The spelling already recorded and on the player
        if not changed:
            action.kind, action.note = "keep", "" if same_player else "Changed on the player; kept."
        elif same_player:
            action.kind = "update"
        else:
            action.kind, action.note = "conflict", "Changed on the player and on this computer; the player copy is kept."
    else:
        digest = hashlib.sha256(payload).hexdigest() if payload is not None else pc._sha256(path)
        same = existing.stat().st_size == data_size and pc._sha256(existing) == digest
        action.kind = "present" if same else "conflict"
        action.note = "Already on the player (not copied by this app)." if same else \
            "A different file that this app did not copy is there; it is kept."
    return action


def plan_sync(device: Path, source: Path, selection: Selection, *, cancel: Optional[threading.Event] = None,
              progress: Progress = lambda _: None) -> SyncPlan:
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
    wanted, specs = _desired(source, selection, cache, warnings, cancel, progress)
    owned = {pc.name_key(path): (path, record) for path, record in manifest["files"].items()
             if isinstance(record, dict)}
    refresh: dict = {}
    actions: list[Action] = []
    progress("Comparing with the player…")
    for key, (player, path, kind) in sorted(wanted.items()):
        if cancel.is_set():
            raise SyncError("Review cancelled.")
        actions.append(_compare(device, player, path, None, kind, owned, refresh))
    # A playlist lists only tracks that will be (or are) this library's file on the player: never a
    # different file this app did not copy. A copy of ours kept after a conflict still plays.
    usable = {pc.name_key(a.player): a for a in actions if a.kind in ("add", "update", "keep", "present")
              or (a.kind == "conflict" and pc.name_key(a.player) in owned and pc._existing(device, a.player))}
    by_source = {wanted[k][1].resolve(): a.player for k, a in usable.items() if k in wanted}
    for player, playlist_path, tracks in specs:
        entries = [(by_source[t], *playlists.track_label(t)) for t in tracks if t in by_source]
        if pc.name_key(player) in {pc.name_key(a.player) for a in actions}:
            warnings.append(f"{player} is also an album file; the playlist is left out.")
            continue
        actions.append(_compare(device, player, playlist_path, playlists.render(entries), "playlist", owned, refresh))
    wanted_keys = {pc.name_key(a.player) for a in actions}
    lost = sum(1 for _, r in owned.values() if not (source / r.get("source", "\0")).exists())
    guard = len(owned) >= GUARD_MIN and lost > GUARD_FRACTION * len(owned)
    if guard:
        warnings.append(f"{lost} of {len(owned)} copied files are missing from the library folder; it may be "
                        "unavailable or a different folder. Nothing will be removed.")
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
        elif not (source / record.get("source", "\0")).exists():
            actions.append(Action("kept", player, note="Its source is gone from this computer; kept on the player."))
        elif guard:
            actions.append(Action("kept", player, note="Kept: the library looks unavailable."))
        else:
            actions.append(Action("remove", player, size=existing.stat().st_size, note="No longer selected."))
    free = shutil.disk_usage(device).free
    return SyncPlan(device, source, selection, actions, free, manifest, warnings, refresh)


# ----------------------------------------------------------------------------------------------
# Applying
# ----------------------------------------------------------------------------------------------
@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    removed: int = 0
    cancelled: bool = False


def _write_payload(payload: bytes, partial: Path) -> str:
    with partial.open("xb") as fp:
        fp.write(payload)
        fp.flush()
        os.fsync(fp.fileno())
    digest = hashlib.sha256(payload).hexdigest()
    if pc._sha256(partial) != digest:
        raise SyncError(f"{partial.name} could not be verified.")
    return digest


def apply_sync(plan: SyncPlan, *, cancel: Optional[threading.Event] = None,
               progress: Progress = lambda _: None) -> SyncResult:
    device, cancel = plan.device, cancel or threading.Event()
    if pc.interrupted(device):
        raise SyncError("An interrupted copy needs cleaning up first (Clean up interrupted copy).")
    if not plan.fits:
        raise SyncError("The reviewed changes do not fit on the player.")
    if load_manifest(device)["files"] != plan.manifest["files"]:
        raise SyncError("The player changed after the review. Review again.")
    manifest, result = plan.manifest, SyncResult()
    for player, (size, mtime) in plan.refresh.items():
        if player in manifest["files"]:
            manifest["files"][player].update(player_size=size, player_mtime_ns=mtime)
    journal = {"schema": 1, "started": time.time(), "partials": []}
    pc._write_journal(device, journal)
    try:
        for action in plan.of("forget"):
            manifest["files"].pop(action.player, None)
        for action in plan.of("remove"):
            if cancel.is_set():
                result.cancelled = True
                return result
            target = pc._player_path(device, action.player)
            record = manifest["files"].get(action.player, {})
            stat = target.stat()
            if (stat.st_size, stat.st_mtime_ns) != (record.get("player_size"), record.get("player_mtime_ns")):
                continue  # Changed after the review; keep it.
            if not (plan.source / record.get("source", "\0")).exists():
                continue  # The source disappeared after the review; this may now be the only copy.
            progress(f"Removing {PurePosixPath(action.player).name}")
            target.unlink()
            _append_log(device, {"op": "del", "path": action.player})
            manifest["files"].pop(action.player, None)
            result.removed += 1
            _remove_empty_parents(device, target.parent)
        tracks = [a for a in plan.of("update", "add") if a.record_kind != "playlist"]
        lists = [a for a in plan.of("update", "add") if a.record_kind == "playlist"]
        for action in tracks + lists:  # Playlists last, so they never point at tracks not yet copied.
            if cancel.is_set():
                result.cancelled = True
                return result
            target = pc._player_path(device, action.player)
            if action.payload is None and (action.source.stat().st_size, action.source.stat().st_mtime_ns) != action.stamp:
                raise SyncError(f"{action.source.name} changed after the review. Review again.")
            if action.kind == "add" and pc._existing(device, action.player) is not None:
                raise SyncError(f"{action.player} appeared on the player after the review; nothing was overwritten.")
            if action.kind == "update":
                record = manifest["files"].get(action.player, {})
                stat = target.stat()
                if (stat.st_size, stat.st_mtime_ns) != (record.get("player_size"), record.get("player_mtime_ns")):
                    continue
            for parent in reversed([p for p in target.parents if device in p.parents]):
                if not parent.exists():
                    parent.mkdir()
            partial = target.parent / f".rlm-{uuid.uuid4().hex[:8]}.part"
            journal["partials"].append(pc._relative(device, partial))
            pc._write_journal(device, journal)
            progress(f"{'Updating' if action.kind == 'update' else 'Copying'} {PurePosixPath(action.player).name}")
            digest = _write_payload(action.payload, partial) if action.payload is not None else \
                pc._copy_verified(action.source, partial)
            intent = {"kind": action.record_kind, "sha256": digest, "size": action.stamp[0],
                      "mtime_ns": action.stamp[1], "source": action.source.resolve().relative_to(plan.source).as_posix(),
                      "copied": int(time.time())}
            _append_log(device, {"op": "intent", "path": action.player, "record": intent})
            if action.kind == "update":
                os.replace(partial, target)
                result.updated += 1
            else:
                if target.exists() or pc._existing(device, action.player) is not None:
                    raise SyncError(f"{action.player} appeared on the player during the sync; nothing was overwritten.")
                os.rename(partial, target)
                result.added += 1
            stat = target.stat()
            record = {**intent, "player_size": stat.st_size, "player_mtime_ns": stat.st_mtime_ns}
            _append_log(device, {"op": "set", "path": action.player, "record": record})
            manifest["files"][action.player] = record
            journal["partials"].remove(pc._relative(device, partial))
            pc._write_journal(device, journal)
        return result
    finally:
        pc._cleanup_partials(device, journal["partials"])
        pc._journal_path(device).unlink(missing_ok=True)
        manifest.update(source=str(plan.source), selection=plan.selection.to_json(), last_sync=int(time.time()))
        _write_json_atomic(_rb(device) / MANIFEST, manifest)
        (_rb(device) / SYNC_LOG).unlink(missing_ok=True)


def _remove_empty_parents(device: Path, folder: Path) -> None:
    stops = {device, device / "Music", device / "Playlists"}
    while folder not in stops and device in folder.parents:
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def remembered(device: Path) -> tuple[Optional[str], Selection, Optional[int]]:
    """The library folder, selection and last sync time stored on this player."""
    try:
        manifest = load_manifest(device)
    except SyncError:
        return None, Selection(), None
    return manifest.get("source"), Selection.from_json(manifest.get("selection")), manifest.get("last_sync")
