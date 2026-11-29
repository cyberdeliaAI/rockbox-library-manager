"""known_artists.txt on a temporary player: reading like PodBox, split credits, reviewed saving, real Tk."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_album_dialog as album_tests
from rockbox_manager import people_art
from rockbox_manager import player_content as pc
from test_player_content import tagged
from test_podbox_tools import make_player


class KnownArtistsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-known-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, _ = make_player(self.base)
        self.backups = self.base / "Backups"
        tagged(self.device / "Music/Band/Record/01.flac", artist="Band", albumartist="Band", album="Record",
               title="Shine (feat. Earth, Wind & Fire)")
        tagged(self.device / "Music/Band/Record/02.flac", artist="Band feat. Earth, Wind & Fire", albumartist="Band",
               album="Record", title="Glow")
        tagged(self.device / "Music/Band/Record/03.flac", artist="Band", albumartist="Band", album="Record",
               title="Duet (feat. Ann & Artist)")

    def test_names_are_read_like_the_player_reads_them(self):
        self.assertEqual(people_art.known_names("﻿# notes\n\nEarth, Wind & Fire\r\n  Blood, Sweat & Tears \n#x\n"),
                         ["Earth, Wind & Fire", "Blood, Sweat & Tears"])
        self.assertEqual(people_art.read_known_artists(self.device), ("", None))
        path = people_art.known_artists_path(self.device)
        path.write_bytes("Bj\xf6rk\n".encode("latin-1"))
        with self.assertRaisesRegex(pc.ContentError, "UTF-8"):
            people_art.read_known_artists(self.device)

    def test_split_credits_suggest_names_and_known_ones_stay_whole(self):
        tracks = people_art.player_tracks(self.device)
        credits = people_art.split_credits(tracks)
        by_text = {c.text: c for c in credits}
        self.assertEqual(by_text["Earth, Wind & Fire"].parts, ["Earth", "Wind", "Fire"])
        self.assertEqual(by_text["Earth, Wind & Fire"].tracks, 2)
        self.assertIn("Ann & Artist", by_text, "Artist has albums, but Ann & Artist is still two names")
        self.assertNotIn("Earth, Wind & Fire", {c.text for c in people_art.split_credits(tracks, ["Earth, Wind & Fire"])})
        compilation = [("Earth, Wind & Fire", "Various Artists", "September"),
                       ("Band", "Band", "Shine (feat. Earth, Wind & Fire)")]
        self.assertEqual([c.text for c in people_art.split_credits(compilation)], ["Earth, Wind & Fire"],
                         "PodBox knows album artists, not every track artist")

    def test_saving_creates_then_replaces_with_a_backup_and_refuses_stale_edits(self):
        self.assertIsNone(people_art.save_known_artists(self.device, "# mine\nEarth, Wind & Fire", None, self.backups))
        text, stamp = people_art.read_known_artists(self.device)
        self.assertEqual(text, "# mine\nEarth, Wind & Fire\n")
        with self.assertRaisesRegex(pc.ContentError, "exists"):
            people_art.save_known_artists(self.device, "x", None, self.backups)
        backup = people_art.save_known_artists(self.device, text + "Blood, Sweat & Tears\n", stamp, self.backups)
        self.assertEqual((backup / "known_artists.txt").read_text(), text)
        with self.assertRaisesRegex(pc.ContentError, "changed after it was opened"):
            people_art.save_known_artists(self.device, "stale", stamp, self.backups)
        self.assertEqual(people_art._known_artists(self.device), ["Earth, Wind & Fire", "Blood, Sweat & Tears"])
        self.assertEqual(sorted(p.name for p in people_art.known_artists_path(self.device).parent.iterdir()
                                if p.name.startswith(".rlm-")), [])


class KnownArtistsDialogTests(unittest.TestCase):
    setUp_app = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def setUp(self):
        self.setUp_app()
        self.device, _ = make_player(self.base)
        tagged(self.device / "Music/Band/Record/01.flac", artist="Band", albumartist="Band", album="Record",
               title="Shine (feat. Earth, Wind & Fire)")
        self.app.music_root_var.set(str(self.device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)

    def cleanup(self):
        dialog = getattr(self.app, "_known_artists_dialog", None)
        if dialog is not None:
            self.wait(lambda: not dialog.running)
            if dialog.alive():
                dialog.win.destroy()
        album_tests.AlbumDialogTests.cleanup(self)

    def test_find_add_and_save(self):
        self.app.open_known_artists()
        dialog = self.app._known_artists_dialog
        self.assertIn("no known_artists.txt yet", dialog.status.cget("text"))
        dialog.find_btn.invoke()
        self.wait(lambda: not dialog.running)
        rows = {dialog.tree.set(i, "credit"): i for i in dialog.tree.get_children()}
        self.assertIn("Earth, Wind & Fire", rows)
        dialog.tree.selection_set(rows["Earth, Wind & Fire"])
        dialog.add_btn.invoke()
        self.assertIn("Earth, Wind & Fire", dialog.text.get("1.0", "end"))
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=True) as asked:
            dialog.save_btn.invoke()
            self.wait(lambda: not dialog.running)
        self.assertIn("+ Earth, Wind & Fire", asked.call_args[0][1])
        self.assertIn("Earth, Wind & Fire", people_art.known_artists_path(self.device).read_text())
        self.assertIn("Saved.", dialog.status.cget("text"))
        self.assertFalse(self.app.operation_lock.locked())
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
