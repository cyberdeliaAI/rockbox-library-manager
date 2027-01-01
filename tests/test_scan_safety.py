"""Incomplete scans must preserve the previous index, root, and scan metadata."""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import library


class ScanSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-scan-safety-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.root = self.base / "Music"
        self.album = self.root / "Artist" / "Album"
        self.album.mkdir(parents=True)
        (self.album / "01.flac").write_bytes(b"directory scanner does not parse audio")
        self.db = library.LibraryDB(self.base / "index.sqlite3")
        self.addCleanup(self.db.conn.close)
        self.scan()

    def scan(self, root=None, cancel=None, progress=None):
        return library.FastLibraryScanner(self.db, root or self.root, "folder.jpg",
                                          progress or (lambda *_: None), cancel).scan()

    def snapshot(self):
        return ([tuple(r) for r in self.db.conn.execute("SELECT * FROM items ORDER BY id")],
                [tuple(r) for r in self.db.conn.execute("SELECT * FROM meta ORDER BY key")])

    def test_disc_only_and_mixed_albums_keep_one_physical_row_and_prior_artist_choices(self):
        self.db.set_artist_aliases(["Band"], "Artist")
        self.db.set_artist_auto_merge(["Artist!"], False)
        for folder in ("Band/Live/CD1", "Band/Live/CD2", "Artist!/Set/dIsC 02", "Artist/Album/Disk-1",
                       "Ignored/Other/Extras", "Ignored/Other/CD3/Bonus", "Ignored/Other/CD1 bonus"):
            path = self.root / folder
            path.mkdir(parents=True)
            (path / "01.FLAC").write_bytes(b"no tags")
        (self.root / "Band/Live/folder.jpg").write_bytes(b"art")
        result = self.scan()
        self.assertEqual((result["artists"], result["albums"], result["errors"]), (3, 3, 0))
        albums = {a.relative_path: a.artwork_exists for a in self.db.physical_items("album")}
        self.assertEqual(albums, {"Artist/Album": False, "Band/Live": True, "Artist!/Set": False})
        self.assertEqual(self.db.artist_name_map(), {"Artist": "Artist", "Band": "Artist", "Artist!": "Artist!"})
        self.assertEqual(self.db.auto_merge_disabled(), {"Artist!"})

    def test_disc_links_are_not_scanned(self):
        album = self.root / "Other" / "Album"
        album.mkdir(parents=True)
        try:
            (album / "CD1").symlink_to(self.album, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Directory links unavailable: {exc}")
        self.assertEqual(self.scan()["albums"], 1)

    def test_disc_read_error_and_cancel_leave_previous_index_intact(self):
        before = self.snapshot()
        disc = self.root / "Band/Live/CD1"
        disc.mkdir(parents=True)
        (disc / "01.flac").touch()
        real = library.os.scandir
        for outcome in ("errors", "cancelled"):
            cancel = threading.Event()

            def scandir(path):
                if Path(path) == disc:
                    if outcome == "errors":
                        raise PermissionError("disc unreadable")
                    cancel.set()
                return real(path)

            with patch.object(library.os, "scandir", side_effect=scandir):
                result = self.scan(cancel=cancel)
            self.assertEqual(result[outcome], 1)
            self.assertEqual(self.snapshot(), before)

    def test_read_errors_at_root_artist_or_album_preserve_the_entire_index(self):
        real = library.os.scandir
        for unreadable in (self.root, self.album.parent, self.album):
            with self.subTest(path=unreadable):
                before = self.snapshot()
                def scandir(path):
                    if Path(path) == unreadable:
                        raise PermissionError("simulated device read error")
                    return real(path)
                with patch.object(library.os, "scandir", side_effect=scandir):
                    result = self.scan()
                self.assertEqual(result["errors"], 1)
                self.assertEqual(result["incomplete"], 1)
                self.assertEqual(self.snapshot(), before)

    def test_partial_new_root_does_not_mix_rows_or_replace_the_indexed_root(self):
        other = self.base / "OtherMusic"
        for artist in ("A readable", "Z unreadable"):
            album = other / artist / "Album"
            album.mkdir(parents=True)
            (album / "01.flac").write_bytes(b"temporary fixture")
        real = library.os.scandir
        before = self.snapshot()
        def scandir(path):
            if Path(path) == other / "Z unreadable":
                raise OSError("simulated disconnect")
            return real(path)
        with patch.object(library.os, "scandir", side_effect=scandir):
            result = self.scan(other)
        self.assertEqual(result["artists"], 1)
        self.assertEqual(result["incomplete"], 1)
        self.assertEqual(self.snapshot(), before)

    def test_cancellation_in_the_last_artist_preserves_the_previous_index(self):
        cancel = threading.Event()
        before = self.snapshot()
        result = self.scan(cancel=cancel, progress=lambda *_: cancel.set())
        self.assertEqual(result["cancelled"], 1)
        self.assertEqual(self.snapshot(), before)

    def test_successful_empty_scan_still_removes_deleted_folders(self):
        shutil.rmtree(self.album.parent)
        result = self.scan()
        self.assertEqual(result["errors"], 0)
        self.assertFalse(result["cancelled"])
        self.assertEqual(self.db.physical_items(), [])

    def test_health_results_belong_to_the_successfully_indexed_root(self):
        self.db.replace_health_issues([{"issue_type": "missing_tags", "relative_path": "Artist/Album"}],
                                      1, coverage="1 of 1 tracks read")
        other = self.base / "Other"
        self.assertTrue(self.scan(other)["incomplete"])
        self.scan()
        self.assertEqual(len(self.db.health_issues()), 1)
        self.assertTrue(self.db.get_meta("last_health_scan"))
        other.mkdir()
        self.scan(other)
        self.assertFalse(self.db.health_issues())
        self.assertFalse(self.db.get_meta("last_health_scan"))
        self.assertFalse(self.db.get_meta("health_coverage"))

    def test_database_error_rolls_back_the_whole_scan(self):
        other = self.base / "OtherMusic" / "Other" / "Album"
        other.mkdir(parents=True)
        (other / "01.flac").write_bytes(b"temporary fixture")
        before = self.snapshot()
        real = self.db._upsert_item
        count = 0
        def upsert(**kwargs):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError("simulated index write error")
            return real(**kwargs)
        with patch.object(self.db, "_upsert_item", side_effect=upsert), \
                self.assertRaisesRegex(RuntimeError, "index write error"):
            self.scan(other.parent.parent)
        self.assertEqual(self.snapshot(), before)

    def test_successful_scans_prune_when_the_clock_does_not_advance(self):
        with patch.object(library.time, "time_ns", return_value=123):
            self.scan()
            shutil.rmtree(self.album.parent)
            result = self.scan()
        self.assertEqual(result["errors"], 0)
        self.assertEqual(self.db.physical_items(), [])


if __name__ == "__main__":
    unittest.main()
