"""Playlists and the reviewed one-way sync against a temporary player and library."""
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import playlists as pl
from rockbox_manager import sync
from test_player_content import tagged
from test_podbox_tools import make_player


class PlaylistTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()

    def test_local_playlists_resolve_paths_in_order_and_report_the_rest(self):
        one = tagged(self.base / "Lib/A/01 Ä.flac", artist="A", title="One")
        two = tagged(self.base / "Lib/B/02.flac", artist="B", title="Two")
        mix = self.base / "Lib/Lists/mix.m3u8"
        mix.parent.mkdir()
        mix.write_text("\ufeff#EXTM3U\n#EXTINF:1,A - One\n../A/01 Ä.flac\n"
                       f"{two}\nfile:///{one.as_posix().lstrip('/').replace(' ', '%20')}\n"
                       f"file://{one.as_posix().replace(' ', '%20')}\n"
                       "http://radio.example/stream\nC:\\Music\\x.flac\n..\\B\\missing.flac\n", encoding="utf-8")
        result = pl.read_local(mix)
        self.assertEqual(result.tracks, [one, two, one, one])
        self.assertEqual(len(result.missing), 3)  # the stream, the other Windows path and the missing file
        legacy = self.base / "Lib/old.m3u"
        legacy.write_bytes("A/01 \xc4.flac\n".encode("cp1252"))
        self.assertEqual(pl.read_local(legacy).tracks, [one])

    def test_player_entries_follow_podbox_path_rules_and_render(self):
        device = self.base
        self.assertEqual(pl.player_entry(device, "/Playlists/a.m3u8", "/<HDD0>/Music/x.flac"), "/Music/x.flac")
        self.assertEqual(pl.player_entry(device, "/Playlists/a.m3u8", "C:\\Music\\x.flac"), "/Music/x.flac")
        self.assertEqual(pl.player_entry(device, "/Playlists/a.m3u8", "../Music/./y.flac"), "/Music/y.flac")
        self.assertIsNone(pl.player_entry(device, "/Playlists/a.m3u8", "../../../x.flac"))
        data = pl.render([("/Music/A/01.flac", 61, "A  -\nOne")])
        self.assertEqual(data, b"#EXTM3U\n#EXTINF:61,A - One\n/Music/A/01.flac\n")
        with self.assertRaises(pl.PlaylistError):
            pl.render([("Music/relative.flac", 1, "x")])


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, _ = make_player(self.base)
        self.library = self.base / "Library"
        for number in (1, 2):
            tagged(self.library / f"Band/Record/0{number}.flac", artist="Band", albumartist="Band",
                   album="Record", title=f"T{number}")
        (self.library / "Band/Record/folder.jpg").write_bytes(b"cover")
        tagged(self.library / "Other/Second/01.flac", artist="Other", albumartist="Other", album="Second", title="S1")
        tagged(self.library / "Other/Second/02.flac", artist="Other", albumartist="Other", album="Second", title="S2")
        (self.library / "Mix.m3u8").write_text("Band/Record/02.flac\nOther/Second/01.flac\n../outside.flac\n",
                                               encoding="utf-8")
        self.selection = sync.Selection(albums={"Band/Record"}, playlists={"Mix.m3u8"})

    def plan(self, selection=None):
        return sync.plan_sync(self.device, self.library, selection or self.selection)

    def test_first_sync_copies_selected_albums_playlist_tracks_and_the_playlist(self):
        plan = self.plan()
        added = sorted(a.player for a in plan.of("add"))
        self.assertEqual(added, ["/Music/Band/Record/01.flac", "/Music/Band/Record/02.flac",
                                 "/Music/Band/Record/folder.jpg", "/Music/Other/Second/01.flac",
                                 "/Playlists/Mix.m3u8"])
        self.assertTrue(any("outside the library" in w for w in plan.warnings))
        self.assertIn("5 to add", plan.summary())
        result = sync.apply_sync(plan)
        self.assertEqual((result.added, result.updated, result.removed), (5, 0, 0))
        playlist = (self.device / "Playlists/Mix.m3u8").read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for line in playlist if not line.startswith("#")],
                         ["/Music/Band/Record/02.flac", "/Music/Other/Second/01.flac"])
        self.assertEqual(pl.read_player(self.device, "/Playlists/Mix.m3u8").missing, [])
        manifest = json.loads((self.device / ".rockbox" / sync.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["files"]), 5)
        self.assertEqual(manifest["selection"]["albums"], ["Band/Record"])
        self.assertFalse((self.device / ".rockbox" / sync.SYNC_LOG).exists())
        again = self.plan()
        self.assertFalse(again.changes)
        self.assertEqual(again.summary().split(" · ")[0], "Up to date")
        source, selection, last = sync.remembered(self.device)
        self.assertEqual((Path(source), selection.playlists, bool(last)), (self.library, {"Mix.m3u8"}, True))

    def test_updates_conflicts_and_files_this_app_did_not_copy(self):
        foreign = self.device / "Music/Other/Second/01.flac"
        foreign.parent.mkdir(parents=True)
        foreign.write_bytes(b"someone else's file")
        sync.apply_sync(self.plan())
        self.assertEqual(foreign.read_bytes(), b"someone else's file")
        tagged(self.library / "Band/Record/01.flac", artist="Band", albumartist="Band", album="Record",
               title="Retagged")
        os.utime(self.library / "Band/Record/01.flac", ns=(1, 2_000_000_000_000_000_000))
        changed_on_player = self.device / "Music/Band/Record/02.flac"
        tagged(self.library / "Band/Record/02.flac", artist="Band", albumartist="Band", album="Record",
               title="Both changed")
        changed_on_player.write_bytes(b"edited on the player")
        plan = self.plan()
        kinds = {a.player: a.kind for a in plan.actions}
        self.assertEqual(kinds["/Music/Band/Record/01.flac"], "update")
        self.assertEqual(kinds["/Music/Band/Record/02.flac"], "conflict")
        self.assertEqual(kinds["/Music/Other/Second/01.flac"], "conflict")
        self.assertEqual(kinds["/Playlists/Mix.m3u8"], "update", "a retitled track changes the #EXTINF label")
        self.assertEqual(sync.apply_sync(plan).updated, 2)
        playlist = (self.device / "Playlists/Mix.m3u8").read_text(encoding="utf-8")
        self.assertIn("/Music/Band/Record/02.flac", playlist, "our own copy, kept after a conflict, still plays")
        self.assertNotIn("/Music/Other/Second/01.flac", playlist, "never point at a file this app did not copy")
        self.assertEqual((self.device / "Music/Band/Record/01.flac").read_bytes(),
                         (self.library / "Band/Record/01.flac").read_bytes())
        self.assertEqual(changed_on_player.read_bytes(), b"edited on the player")

    def test_removal_is_optional_and_keeps_copies_without_a_source_or_with_changes(self):
        everything = sync.Selection(albums={"Band/Record", "Other/Second"})
        sync.apply_sync(self.plan(everything))
        nothing = sync.Selection(albums=set())
        self.assertFalse(self.plan(nothing).of("remove"), "removal is off by default")
        shutil.rmtree(self.library / "Other")
        (self.device / "Music/Band/Record/02.flac").write_bytes(b"changed on the player")
        plan = self.plan(sync.Selection(albums=set(), remove_unselected=True))
        removed = sorted(a.player for a in plan.of("remove"))
        self.assertEqual(removed, ["/Music/Band/Record/01.flac", "/Music/Band/Record/folder.jpg"])
        notes = {a.player: a.note for a in plan.of("kept")}
        self.assertIn("source is gone", notes["/Music/Other/Second/01.flac"])
        self.assertIn("Changed on the player", notes["/Music/Band/Record/02.flac"])
        self.assertEqual(sync.apply_sync(plan).removed, 2)
        self.assertFalse((self.device / "Music/Band/Record/01.flac").exists())
        self.assertTrue((self.device / "Music/Other/Second/01.flac").exists())

    def test_an_unavailable_library_never_removes_anything(self):
        for index in range(12):
            tagged(self.library / f"Many/A{index}/01.flac", artist="M", albumartist="M", album=f"A{index}", title="x")
        many = sync.Selection(albums={f"Many/A{i}" for i in range(12)})
        sync.apply_sync(self.plan(many))
        shutil.rmtree(self.library / "Many")
        plan = self.plan(sync.Selection(remove_unselected=True))
        self.assertFalse(plan.of("remove"))
        self.assertTrue(any("Nothing will be removed" in w for w in plan.warnings))
        shutil.rmtree(self.library)
        with self.assertRaisesRegex(sync.SyncError, "not available"):
            self.plan()

    def test_partial_library_and_unreadable_selection_cannot_drive_removals(self):
        sync.apply_sync(self.plan())
        self.selection.remove_unselected = True
        playlist = self.library / "Mix.m3u8"
        playlist.write_bytes(b"#" * (pl.MAX_PLAYLIST_BYTES + 1))
        plan = self.plan()
        self.assertFalse(plan.of("remove"))
        self.assertTrue(any("Nothing will be removed" in w for w in plan.warnings))
        playlist.unlink()
        self.assertFalse(self.plan().of("remove"))
        shutil.rmtree(self.library / "Band")
        self.assertFalse(self.plan(sync.Selection(remove_unselected=True)).of("remove"))
        with patch.object(sync.os, "scandir", side_effect=PermissionError("disconnected")):
            with self.assertRaisesRegex(sync.SyncError, "disconnected"):
                sync.library_contents(self.library)

    def test_changed_playlist_stops_sync_before_any_removals(self):
        sync.apply_sync(self.plan())
        playlist = self.library / "Mix.m3u8"
        playlist.write_text("Band/Record/01.flac\n", encoding="utf-8")
        plan = self.plan(sync.Selection(playlists={"Mix.m3u8"}, remove_unselected=True))
        self.assertTrue(plan.of("remove"))
        self.assertTrue(plan.of("update"))
        before = sync.load_manifest(self.device)
        playlist.write_text("Band/Record/01.flac\nBand/Record/02.flac\n", encoding="utf-8")
        with self.assertRaisesRegex(sync.SyncError, "changed after the review"):
            sync.apply_sync(plan)
        self.assertTrue((self.device / "Music/Band/Record/02.flac").exists())
        self.assertEqual(sync.load_manifest(self.device), before)
        self.assertFalse(sync.pc.interrupted(self.device))

    def test_staged_replacement_needs_room_for_the_entire_new_file(self):
        sync.apply_sync(self.plan())
        (self.library / "Band/Record/folder.jpg").write_bytes(b"new cover")
        plan = self.plan()
        self.assertEqual(plan.needed, len(b"new cover"))
        plan.free = sync.pc.FREE_MARGIN + plan.needed - 1
        self.assertFalse(plan.fits)
        with self.assertRaisesRegex(sync.SyncError, "do not fit"):
            sync.apply_sync(plan)
        self.assertEqual((self.device / "Music/Band/Record/folder.jpg").read_bytes(), b"cover")

    def test_same_size_and_timestamp_player_edits_survive_replacement_and_removal(self):
        sync.apply_sync(self.plan())
        target = self.device / "Music/Band/Record/folder.jpg"
        stamp = target.stat()
        (self.library / "Band/Record/folder.jpg").write_bytes(b"new cover")
        plan = self.plan()
        self.assertEqual(len(plan.of("update")), 1)

        def edit_during_copy(text):
            if text == "Updating folder.jpg":
                target.write_bytes(b"other")
                os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        result = sync.apply_sync(plan, progress=edit_during_copy)
        self.assertEqual((result.updated, len(result.skipped)), (0, 1))
        self.assertEqual(target.read_bytes(), b"other")
        result = sync.apply_sync(self.plan(sync.Selection(remove_unselected=True)))
        self.assertEqual(result.removed, 4)
        self.assertEqual(target.read_bytes(), b"other")
        self.assertFalse(list(target.parent.glob(".rlm-*")))

    def test_source_edit_during_staging_does_not_replace_the_player_copy(self):
        sync.apply_sync(self.plan())
        source = self.library / "Band/Record/folder.jpg"
        source.write_bytes(b"new cover")
        plan = self.plan()
        with self.assertRaisesRegex(sync.SyncError, "changed after the review"):
            sync.apply_sync(plan, progress=lambda _: source.write_bytes(b"different unreviewed cover"))
        target = self.device / "Music/Band/Record/folder.jpg"
        self.assertEqual(target.read_bytes(), b"cover")
        self.assertFalse(list(target.parent.glob(".rlm-*")))

    def test_interrupted_syncs_keep_track_of_completed_copies(self):
        plan = self.plan()
        cancel = threading.Event()
        steps = []

        def progress(text):
            steps.append(text)
            if len(steps) == 2:
                cancel.set()

        result = sync.apply_sync(plan, cancel=cancel, progress=progress)
        self.assertTrue(result.cancelled)
        self.assertIsNone(sync.remembered(self.device)[2])
        self.assertEqual(sync.remembered_state(self.device)[3]["status"], "cancelled")
        self.assertEqual(len(sync.load_manifest(self.device)["files"]), result.added)
        log = self.device / ".rockbox" / sync.SYNC_LOG
        log.write_text(json.dumps({"op": "set", "path": "/Music/x.flac", "record": {"kind": "track"}}) + "\n{cut",
                       encoding="utf-8")
        self.assertIn("/Music/x.flac", sync.load_manifest(self.device)["files"])
        log.unlink()
        rest = self.plan()
        self.assertEqual(len(rest.of("add")) + result.added, 5)
        (self.device / ".rockbox" / sync.MANIFEST).write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(sync.SyncError, "cannot be read"):
            self.plan()

    def test_only_a_completed_sync_changes_the_last_success_time(self):
        with patch.object(sync.time, "time", return_value=12345):
            sync.apply_sync(self.plan())
        selection = sync.Selection(everything=True)
        cancelled = threading.Event()
        cancelled.set()
        self.assertTrue(sync.apply_sync(self.plan(selection), cancel=cancelled).cancelled)
        self.assertEqual(sync.remembered(self.device)[2], 12345)
        with patch.object(sync.pc, "_copy_verified", side_effect=OSError("disk full")), \
                self.assertRaisesRegex(OSError, "disk full"):
            sync.apply_sync(self.plan(selection))
        _, _, last, attempt = sync.remembered_state(self.device)
        self.assertEqual((last, attempt["status"]), (12345, "failed"))
        sync.apply_sync(self.plan(selection))
        _, _, last, attempt = sync.remembered_state(self.device)
        self.assertGreater(last, 12345)
        self.assertEqual(attempt, {"status": "completed", "time": last})

    def test_review_export_uses_only_the_plan_and_never_overwrites_or_writes_to_player(self):
        plan = self.plan()
        path = self.base / "Review.json"
        with self.assertRaisesRegex(sync.SyncError, "outside the player"):
            sync.export_plan(plan, self.device / "Review.json")
        (self.library / "Mix.m3u8").unlink()
        sync.export_plan(plan, path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["selection"], plan.selection.to_json())
        self.assertEqual(data["warnings"], plan.warnings)
        self.assertEqual([a["player"] for a in data["actions"]], [a.player for a in plan.actions])
        self.assertEqual(data["actions"][-1]["playlist"].encode("utf-8"), plan.actions[-1].payload)
        if os.name == "posix":
            self.assertFalse(path.stat().st_mode & 0o077)
        with self.assertRaisesRegex(sync.SyncError, "existing file"):
            sync.export_plan(plan, path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), data)

    def test_invalid_saved_selection_cannot_turn_on_removals(self):
        manifest = self.device / ".rockbox" / sync.MANIFEST
        data = {"schema": 1, "files": {}, "selection": {"remove_unselected": "false"}, "last_sync": "bad"}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(sync.remembered(self.device), (None, sync.Selection(), None))
        data["selection"] = {"remove_unselected": True, "albums": None}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(sync.remembered(self.device), (None, sync.Selection(), None))

    def test_sync_refuses_destinations_outside_its_content_folders(self):
        sync.apply_sync(self.plan())
        manifest = self.device / ".rockbox" / sync.MANIFEST
        data = sync.load_manifest(self.device)
        data["albums"]["Band/Record"]["target"] = "/.rockbox/library"
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(sync.SyncError, "invalid player path"):
            self.plan()
        data["files"]["/Games/Other.pbg"] = {}
        manifest.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(sync.SyncError, "invalid player path"):
            sync.load_manifest(self.device)

    def test_linked_state_files_are_refused(self):
        destination = self.base / "other.log"
        destination.write_bytes(b"untouched")
        try:
            (self.device / ".rockbox" / sync.SYNC_LOG).symlink_to(destination)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaisesRegex(sync.SyncError, "links"):
            self.plan()
        self.assertEqual(destination.read_bytes(), b"untouched")

    def test_playlist_edited_during_review_cannot_supply_a_stale_plan(self):
        real_read = pl.read_local

        def changed(path):
            result = real_read(path)
            path.write_bytes(b"")
            return result

        with patch.object(pl, "read_local", side_effect=changed):
            with self.assertRaisesRegex(sync.SyncError, "during review"):
                self.plan()

    def test_decomposed_unicode_names_on_the_player_are_never_overwritten(self):
        import unicodedata
        tagged(self.library / "Sigur Rós/Ágætis byrjun/01.flac", artist="Sigur Rós", albumartist="Sigur Rós",
               album="Ágætis byrjun", title="Svefn")
        nfd = self.device / unicodedata.normalize("NFD", "Music/Sigur Rós/Ágætis byrjun/01.flac")
        nfd.parent.mkdir(parents=True)
        nfd.write_bytes(b"the user's own copy")
        plan = self.plan(sync.Selection(albums={"Sigur Rós/Ágætis byrjun"}))
        self.assertEqual([a.kind for a in plan.actions if "Sigur" in unicodedata.normalize("NFC", a.player)],
                         ["conflict"])
        sync.apply_sync(plan)
        self.assertEqual(nfd.read_bytes(), b"the user's own copy")

    def test_a_copy_renamed_into_place_before_it_was_recorded_is_adopted_only_if_it_matches(self):
        import hashlib
        target = self.device / "Music/Band/Record/01.flac"
        target.parent.mkdir(parents=True)
        source = self.library / "Band/Record/01.flac"
        target.write_bytes(source.read_bytes())
        intent = {"kind": "track", "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "size": 1,
                  "mtime_ns": 1, "source": "Band/Record/01.flac"}
        log = self.device / ".rockbox" / sync.SYNC_LOG
        log.write_text('{"op": "set", "path": "/Music/cut' + "\n" + json.dumps(
            {"op": "intent", "path": "/Music/Band/Record/01.flac", "record": intent}), encoding="utf-8")
        record = sync.load_manifest(self.device)["files"]["/Music/Band/Record/01.flac"]
        self.assertEqual(record["player_size"], target.stat().st_size)
        target.write_bytes(b"different")
        self.assertNotIn("/Music/Band/Record/01.flac", sync.load_manifest(self.device)["files"])
        sync._append_log(self.device, {"op": "del", "path": "/Music/none"})
        self.assertIn('"op":"del"', log.read_text(encoding="utf-8").splitlines()[-1])

    def test_playlist_tracks_carry_their_lyrics(self):
        second = self.library / "Other/Second"
        (second / "01.lrc").write_text("[00:01.00]a\n[00:02.00]b\n")
        (second / "S2.lrc").write_text("[00:01.00]a\n[00:02.00]b\n")          # the other track's, by title
        (second / "x.lrc").write_text("[00:01.00]a\n[00:02.00]b\n")
        plan = self.plan(sync.Selection(playlists={"Mix.m3u8"}))
        added = sorted(a.player for a in plan.of("add") if a.player.startswith("/Music/Other"))
        self.assertEqual(added, ["/Music/Other/Second/01.flac", "/Music/Other/Second/01.lrc"])
        (self.library / "Mix.m3u8").write_text("Other/Second/02.flac\n", encoding="utf-8")
        plan = self.plan(sync.Selection(playlists={"Mix.m3u8"}))
        added = sorted(a.player for a in plan.of("add") if a.player.startswith("/Music/Other"))
        self.assertEqual(added, ["/Music/Other/Second/02.flac", "/Music/Other/Second/S2.lrc"])

    def test_playlists_need_their_source_to_be_removed_and_keep_disc_folders(self):
        for disc in ("CD1", "CD2"):
            tagged(self.library / f"X/Alb/{disc}/01.flac", artist="X", albumartist="X", album="Alb", title=disc)
        (self.library / "Discs.m3u8").write_text("X/Alb/CD1/01.flac\nX/Alb/CD2/01.flac\n", encoding="utf-8")
        big = self.library / "Huge.m3u8"
        big.write_bytes(b"#" * (4 * 1024 * 1024 + 1))
        plan = self.plan(sync.Selection(playlists={"Discs.m3u8", "Mix.m3u8", "Huge.m3u8"}))
        self.assertTrue(any("Huge.m3u8 cannot be read" in w for w in plan.warnings))
        sync.apply_sync(plan)
        lines = [line for line in (self.device / "Playlists/Discs.m3u8").read_text(encoding="utf-8").splitlines()
                 if not line.startswith("#")]
        self.assertEqual(lines, ["/Music/X/Alb/CD1/01.flac", "/Music/X/Alb/CD2/01.flac"])
        (self.library / "Mix.m3u8").unlink()
        plan = self.plan(sync.Selection(playlists={"Discs.m3u8"}, remove_unselected=True))
        notes = {a.player: a.note for a in plan.of("kept")}
        self.assertIn("source is gone", notes["/Playlists/Mix.m3u8"])

    def test_shifted_fat_times_are_verified_by_hash_and_sources_rechecked_before_removal(self):
        sync.apply_sync(self.plan())
        copy = self.device / "Music/Band/Record/01.flac"
        stat = copy.stat()
        os.utime(copy, ns=(stat.st_atime_ns, stat.st_mtime_ns + 3600 * 10**9))  # A DST change on Windows
        plan = self.plan()
        self.assertFalse(plan.changes)
        self.assertIn("/Music/Band/Record/01.flac", plan.refresh)
        sync.apply_sync(plan)
        self.assertFalse(self.plan().refresh, "the refreshed time is recorded")
        plan = self.plan(sync.Selection(remove_unselected=True))
        self.assertTrue(plan.of("remove"))
        self.assertIn("/Music/Band/Record/01.flac", {a.player for a in plan.of("remove")})
        shutil.rmtree(self.library / "Band")  # The album disappears after the review
        self.assertEqual(sync.apply_sync(plan).removed, 2, "only Other/Second/01.flac and the playlist")
        self.assertTrue(copy.exists())
        self.assertTrue((self.device / "Music/Band/Record/02.flac").exists())

    def test_the_library_must_not_be_the_player(self):
        with self.assertRaisesRegex(sync.SyncError, "not on the player"):
            sync.plan_sync(self.device, self.device / "Music", self.selection)



class MergeAndConvertTests(unittest.TestCase):
    setUp, plan = SyncTests.setUp, SyncTests.plan

    def lines(self, relative="Playlists/Mix.m3u8"):
        return [line for line in (self.device / relative).read_text(encoding="utf-8").splitlines()
                if not line.startswith("#")]

    def test_entries_merge_three_ways(self):
        base = ["/a", "/b", "/c"]
        self.assertEqual(sync.merge_entries(base, ["/a", "/x", "/c"], ["/n", "/a", "/b", "/c"]), ["/n", "/a", "/x", "/c"])
        self.assertEqual(sync.merge_entries(base, ["/y", "/a", "/b", "/c"], ["/a", "/c"]), ["/y", "/a", "/c"])
        self.assertEqual(sync.merge_entries(base, ["/A", "/b"], ["/a", "/b", "/c", "/d"]), ["/a", "/b", "/d"])

    def test_occurrences_preserve_repeated_additions_and_remove_only_one_copy(self):
        self.assertEqual(sync.merge_entries(["A", "A", "B"], ["a", "B"], ["A", "A", "B", "C"]), ["A", "B", "C"])
        self.assertEqual(sync.merge_entries(["A", "B"], ["X", "A", "A", "Y", "Y", "B"], ["B", "A", "C"]),
                         ["X", "B", "A", "A", "Y", "Y", "C"])
        self.assertEqual(sync.merge_entries(["A"], ["A", "A"], ["a", "a", "a"]), ["a", "a", "a"])
        self.assertEqual(sync.merge_entries(["é", "e\u0301"], ["É"], ["é", "é", "B"]), ["é", "B"])

    def repeated_plan(self):
        self.local = self.library / "Mix.m3u8"
        self.player = self.device / "Playlists/Mix.m3u8"
        self.a, self.b, self.c = "Band/Record/01.flac", "Band/Record/02.flac", "Other/Second/01.flac"
        self.local.write_text(f"{self.a}\n{self.a}\n{self.b}\n", encoding="utf-8")
        sync.apply_sync(self.plan())
        self.assertEqual(self.lines(), ["/Music/" + p for p in (self.a, self.a, self.b)])
        self.player.write_bytes(f"#EXTM3U\n/Music/{self.a}\n/Music/{self.b}\n".encode())
        self.local.write_text(f"{self.a}\n{self.a}\n{self.b}\n{self.c}\n", encoding="utf-8")
        return self.plan()

    def test_repeated_merge_requires_explicit_review_and_verified_backup(self):
        plan = self.repeated_plan()
        action, = plan.of("choose")
        before = self.player.read_bytes()
        with self.assertRaisesRegex(sync.SyncError, "Choose"):
            sync.apply_sync(plan, backups=self.base / "Backup")
        self.assertFalse((self.device / "Music" / self.c).exists())
        self.assertFalse(sync.pc.interrupted(self.device))
        plan.choose_playlist(action, "merged")
        expected = ["/Music/" + p for p in (self.a, self.b, self.c)]
        self.assertEqual(action.entries, expected)
        self.assertTrue(plan.fits)
        with self.assertRaisesRegex(sync.SyncError, "backup"):
            sync.apply_sync(plan)
        export = self.base / "review.json"
        sync.export_plan(plan, export)
        data = json.loads(export.read_text(encoding="utf-8"))["actions"][-1]
        self.assertEqual((data["choice"], data["merged_entries"]), ("merged", expected))
        result = sync.apply_sync(plan, backups=self.base / "Backup")
        self.assertEqual((result.backup / "Playlists/Mix.m3u8").read_bytes(), before)
        self.assertEqual(self.lines(), expected)
        self.assertFalse(self.plan().changes)
        self.local.write_text(f"{self.a}\n{self.a}\n{self.b}\n", encoding="utf-8")
        self.assertTrue(self.plan().of("choose"), "a previous merge still differs from the computer base")

    def test_can_keep_player_bytes_without_claiming_them_or_rewriting(self):
        plan = self.repeated_plan()
        before = self.player.read_bytes()
        action, = plan.of("choose")
        plan.choose_playlist(action, "player")
        self.assertEqual(action.kind, "rebase")
        self.assertIsNone(sync.apply_sync(plan).backup)
        self.assertEqual(self.player.read_bytes(), before)
        self.assertFalse(self.plan().changes)
        self.assertNotIn(action.player, [a.player for a in self.plan(sync.Selection(remove_unselected=True)).of("remove")])

    def test_retained_player_entry_is_not_removed_on_this_or_the_next_review(self):
        self.repeated_plan()
        self.local.write_text(f"{self.b}\n{self.c}\n", encoding="utf-8")
        plan = self.plan(sync.Selection(albums={"Other/Second"}, playlists={"Mix.m3u8"}, remove_unselected=True))
        retained = "/Music/" + self.a
        self.assertIn(retained, [a.player for a in plan.of("remove")])
        plan.choose_playlist(plan.of("choose")[0], "player")
        self.assertNotIn(retained, [a.player for a in plan.of("remove")])
        sync.apply_sync(plan)
        next_plan = self.plan(sync.Selection(playlists={"Mix.m3u8"}, remove_unselected=True))
        self.assertNotIn(retained, [a.player for a in next_plan.of("remove")])
        self.assertTrue(next_plan.of("remove"))
        self.player.write_bytes(self.player.read_bytes() + b"#edit\n")
        with self.assertRaisesRegex(sync.SyncError, "changed after"):
            sync.apply_sync(next_plan)

    def test_can_choose_computer_order_and_recheck_the_player_before_copying(self):
        plan = self.repeated_plan()
        plan.choose_playlist(plan.of("choose")[0], "computer")
        self.player.write_bytes(self.player.read_bytes() + b"#another edit\n")
        with self.assertRaisesRegex(sync.SyncError, "changed after"):
            sync.apply_sync(plan, backups=self.base / "Backup")
        self.assertFalse((self.device / "Music" / self.c).exists())
        plan = self.plan()
        plan.choose_playlist(plan.of("choose")[0], "computer")
        result = sync.apply_sync(plan, backups=self.base / "Backup")
        self.assertEqual(result.merged, 1)
        self.assertEqual(self.lines(), ["/Music/" + p for p in (self.a, self.a, self.b, self.c)])
        self.local.write_text(f"{self.c}\n{self.a}\n{self.a}\n", encoding="utf-8")
        plan = self.plan()
        self.assertFalse(plan.of("choose"), "a computer-only edit is unambiguous")
        sync.apply_sync(plan)
        self.assertEqual(self.lines(), ["/Music/" + p for p in (self.c, self.a, self.a)])

    def test_a_playlist_changed_on_both_sides_is_merged_after_a_backup(self):
        sync.apply_sync(self.plan())
        self.assertEqual(self.lines(), ["/Music/Band/Record/02.flac", "/Music/Other/Second/01.flac"])
        record = sync.load_manifest(self.device)["files"]["/Playlists/Mix.m3u8"]
        self.assertEqual(record["entries"], ["/Music/Band/Record/02.flac", "/Music/Other/Second/01.flac"])
        mine = "#EXTM3U\n/Music/Band/Record/02.flac\n/Music/Artist/Album/01.flac\n"   # edited on the player
        (self.device / "Playlists/Mix.m3u8").write_text(mine, encoding="utf-8")
        (self.library / "Mix.m3u8").write_text("Band/Record/01.flac\nBand/Record/02.flac\nOther/Second/01.flac\n",
                                               encoding="utf-8")
        plan = self.plan()
        merge = plan.of("merge")
        self.assertEqual([a.player for a in merge], ["/Playlists/Mix.m3u8"])
        self.assertIn("1 addition(s) and 1 removal(s)", merge[0].note)
        self.assertIn("1 to merge", plan.summary())
        with self.assertRaisesRegex(sync.SyncError, "backup"):
            sync.apply_sync(plan)
        with self.assertRaisesRegex(sync.SyncError, "outside the player"):
            sync.apply_sync(plan, backups=self.device / "Backups")
        backups = self.base / "Backups"
        result = sync.apply_sync(self.plan(), backups=backups)
        self.assertEqual(result.merged, 1)
        self.assertEqual(self.lines(), ["/Music/Band/Record/01.flac", "/Music/Band/Record/02.flac",
                                        "/Music/Artist/Album/01.flac"])
        self.assertEqual((result.backup / "Playlists/Mix.m3u8").read_text(encoding="utf-8"), mine)
        self.assertFalse(self.plan().of("merge", "update", "add"), "merged and up to date")
        (self.library / "Mix.m3u8").write_text("Band/Record/01.flac\nOther/Second/01.flac\n", encoding="utf-8")
        later = self.plan().of("update")
        self.assertEqual([a.player for a in later], ["/Playlists/Mix.m3u8"])
        self.assertIn("Keeps 1 entry added on the player", later[0].note)
        sync.apply_sync(self.plan())
        self.assertEqual(self.lines(), ["/Music/Band/Record/01.flac", "/Music/Artist/Album/01.flac"],
                         "the player's earlier addition and removal survive the next sync")

    def test_hires_flac_is_converted_on_the_way_and_back_when_turned_off(self):
        from rockbox_manager import media_tools
        converted = b"fLaC converted to 16-bit"

        def convert(source, target, executable, cancel):
            self.assertEqual(executable, "/usr/bin/ffmpeg")
            target.write_bytes(converted)

        hires = lambda path: "24-bit / 96 kHz" if path.name == "01.flac" else ""  # noqa: E731
        selection = sync.Selection(albums={"Band/Record"}, convert_hires=True)
        with patch.object(sync, "hires", side_effect=hires), \
                patch.object(media_tools, "find_ffmpeg", return_value="/usr/bin/ffmpeg"), \
                patch.object(media_tools, "convert_flac", side_effect=convert):
            plan = self.plan(selection)
            action = next(a for a in plan.actions if a.player.endswith("/01.flac"))
            self.assertTrue(action.convert)
            self.assertIn("Converted from 24-bit / 96 kHz", action.note)
            result = sync.apply_sync(plan)
            self.assertEqual(result.converted, 1)
            self.assertEqual((self.device / "Music/Band/Record/01.flac").read_bytes(), converted)
            self.assertEqual((self.device / "Music/Band/Record/02.flac").read_bytes(),
                             (self.library / "Band/Record/02.flac").read_bytes())
            record = sync.load_manifest(self.device)["files"]["/Music/Band/Record/01.flac"]
            self.assertTrue(record["converted"])
            self.assertFalse(self.plan(selection).of("update", "add"))
            self.assertTrue(sync.load_manifest(self.device)["selection"]["convert_hires"])
            back = self.plan(sync.Selection(albums={"Band/Record"}))
        self.assertEqual([a.player for a in back.of("update")], ["/Music/Band/Record/01.flac"])
        self.assertIn("without conversion", back.of("update")[0].note)
        with patch.object(sync, "hires", side_effect=hires), \
                patch.object(media_tools, "find_ffmpeg", side_effect=media_tools.MediaError("FFmpeg was not found.")):
            (self.device / "Music/Band/Record/01.flac").unlink()
            with self.assertRaisesRegex(sync.SyncError, "turn off converting"):
                self.plan(selection)

    def test_a_recorded_list_alone_is_applied_so_later_merges_use_it(self):
        sync.apply_sync(self.plan())
        (self.device / "Playlists/Mix.m3u8").write_text("#EXTM3U\n/Music/Band/Record/02.flac\n", encoding="utf-8")
        (self.library / "Mix.m3u8").write_text("Band/Record/01.flac\nBand/Record/02.flac\nOther/Second/01.flac\n",
                                               encoding="utf-8")
        sync.apply_sync(self.plan(), backups=self.base / "Backups")
        self.assertEqual(self.lines(), ["/Music/Band/Record/01.flac", "/Music/Band/Record/02.flac"])
        (self.library / "Mix.m3u8").write_text("Band/Record/01.flac\nBand/Record/02.flac\n", encoding="utf-8")
        plan = self.plan()
        self.assertEqual([a.player for a in plan.of("rebase")], ["/Playlists/Mix.m3u8"])
        self.assertTrue(plan.changes)
        self.assertIn("1 playlist(s) to record", plan.summary())
        sync.apply_sync(plan)
        (self.library / "Mix.m3u8").write_text("Band/Record/01.flac\nBand/Record/02.flac\nOther/Second/01.flac\n",
                                               encoding="utf-8")
        sync.apply_sync(self.plan())
        self.assertEqual(self.lines(), ["/Music/Band/Record/01.flac", "/Music/Band/Record/02.flac",
                                        "/Music/Other/Second/01.flac"], "added back on this computer, so it returns")

    def test_an_emptied_playlist_stays_empty(self):
        self.assertEqual(sync.merge_entries(["/a", "/b"], ["/a"], ["/b"]), [])
        sync.apply_sync(self.plan(sync.Selection(playlists={"Mix.m3u8"})))
        record = sync.load_manifest(self.device)["files"]["/Playlists/Mix.m3u8"]
        self.assertEqual(len(record["entries"]), 2)

    def test_conversion_estimates_an_upper_bound_keeps_identical_copies_and_skips_failures(self):
        from rockbox_manager import media_tools
        path = self.library / "Band/Record/01.flac"
        info = {"bits": 24, "rate": 96000, "channels": 2, "samples": 96000 * 60}
        with patch.object(media_tools, "audio_info", return_value=info):
            self.assertGreaterEqual(sync._converted_size(path), 44100 * 60 * 2 * 2)
        target = self.device / "Music/Band/Record/01.flac"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(path.read_bytes())                           # the same file, not copied by this app
        hires = lambda p: "24-bit / 96 kHz"  # noqa: E731

        def broken(source, target, executable, cancel):
            raise media_tools.MediaError("Converted audio format or duration does not match")

        selection = sync.Selection(albums={"Band/Record"}, playlists={"Mix.m3u8"}, convert_hires=True)
        with patch.object(sync, "hires", side_effect=hires), \
                patch.object(media_tools, "find_ffmpeg", return_value="ffmpeg"), \
                patch.object(media_tools, "convert_flac", side_effect=broken):
            plan = self.plan(selection)
            present = next(a for a in plan.actions if a.player == "/Music/Band/Record/01.flac")
            self.assertEqual(present.kind, "present", "an identical original is recognised with conversion on")
            result = sync.apply_sync(plan)
        self.assertEqual(len(result.skipped), 2, "02.flac and Other/Second/01.flac failed to convert")
        self.assertEqual(sync.remembered_state(self.device)[3]["status"], "partial")
        self.assertIsNone(sync.remembered(self.device)[2])
        self.assertIn("could not be converted and was not copied", result.skipped[0])
        self.assertTrue((self.device / "Playlists/Mix.m3u8").is_file(), "the rest of the sync went on")
        self.assertEqual(self.lines(), [], "failed additions must not leave broken playlist entries")
        self.assertFalse((self.device / "Music/Band/Record/02.flac").exists())
        self.assertFalse(any(p.name.startswith(".rlm-") for p in (self.device / "Music/Band/Record").iterdir()))
        sync.apply_sync(self.plan())
        self.assertEqual(self.lines(), ["/Music/Band/Record/02.flac", "/Music/Other/Second/01.flac"])


if __name__ == "__main__":
    unittest.main()
