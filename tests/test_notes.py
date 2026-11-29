"""PodBox liner-notes pages on a temporary player: naming, which page wins, checks and safe saving."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from rockbox_manager import notes
from rockbox_manager import player_content as pc
from test_player_content import tagged
from test_podbox_tools import make_player


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-notes-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, self.album = make_player(self.base)
        self.backups = self.base / "Backups"

    def page(self, relative, text="Words\n"):
        path = self.device.joinpath(*Path(relative.lstrip("/")).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def index(self):
        return notes.read_pages(self.device, pc.scan_content(self.device).notes)

    def test_page_files_are_named_like_the_player_names_them(self):
        self.assertTrue(pc.is_notes_page("/Notes/Studios/London/Abbey Road.md"))
        self.assertTrue(pc.is_notes_page("/Music/Artist/Album/NOTES.txt"))
        self.assertFalse(pc.is_notes_page("/Music/Artist/Album/readme.md"))
        self.assertFalse(pc.is_notes_page("/Notes/.hidden.md"))
        self.assertFalse(pc.is_notes_page("/notes.md"))
        self.assertEqual(notes.page_name("/Notes/Albums/Steely Dan - Aja.md"), ("album", "Steely Dan - Aja", "Albums"))
        self.assertEqual(notes.page_name("/Notes/People/Steve Gadd.md"), ("person", "Steve Gadd", "People"))
        self.assertEqual(notes.page_name("/Notes/Studios/London/Abbey Road.md"), ("other", "Abbey Road", "Studios"))
        self.assertEqual(notes.page_name("/Music/Steely Dan/Aja/notes.md"),
                         ("album", "Steely Dan - Aja", "beside the music"))
        self.assertEqual(notes.page_name("/Music/Steely Dan/bio.md"), ("person", "Steely Dan", "beside the music"))
        self.assertEqual(notes.work_key("The Beatles", "Abbey Road"), notes.work_key("Beatles", "abbey road!"))

    def test_the_player_uses_notes_over_beside_and_md_over_txt(self):
        self.page("/Notes/Albums/Artist - Album.txt")
        self.page("/Notes/Albums/artist - album.md")
        self.page("/Music/Artist/Album/notes.md")
        self.page("/Notes/People/Gadd, Steve.md")
        self.page("/Music/Artist/bio.md")
        self.page("/Notes/Studios/Electric Lady.md", "x" * (notes.READ_LIMIT + 1))
        (self.device / ".rockbox/config.cfg").write_text("volume: -20\nliner notes: off\n")
        index = self.index()
        by_path = {p.relative: p for p in index.pages}
        self.assertTrue(by_path["/Notes/Albums/artist - album.md"].used)
        self.assertFalse(by_path["/Notes/Albums/Artist - Album.txt"].used)
        self.assertIn("/Notes/Albums/artist - album.md is used instead", by_path["/Music/Artist/Album/notes.md"].note)
        self.assertTrue(by_path["/Music/Artist/bio.md"].used, "a different person")
        self.assertIn("32 KB", by_path["/Notes/Studios/Electric Lady.md"].note)
        self.assertIs(index.enabled, False)
        self.assertIn(notes.ENABLE_HINT, index.warnings[0])
        self.assertEqual(index.for_album("The Artist", "ALBUM").relative, "/Notes/Albums/artist - album.md")
        self.assertEqual(index.for_album("Someone Else", "Album").relative, "/Notes/Albums/artist - album.md",
                         "the player falls back to the title alone")
        self.assertEqual(index.for_person("Steve Gadd").relative, "/Notes/People/Gadd, Steve.md")
        self.assertIsNone(index.for_person("Someone"))
        (self.device / ".rockbox/config.cfg").write_text("liner notes: on\n")
        self.assertIs(notes.liner_notes_enabled(self.device), True)

    def test_qualified_names_match_one_way_like_the_player(self):
        self.page("/Notes/People/John Williams.md")
        self.page("/Music/John Williams (composer)/bio.md")
        self.page("/Notes/People/Michael McDonald (producer).md")
        index = self.index()
        by_path = {p.relative: p for p in index.pages}
        self.assertTrue(by_path["/Music/John Williams (composer)/bio.md"].used)
        self.assertEqual(index.for_person("John Williams (composer)").relative,
                         "/Music/John Williams (composer)/bio.md")
        self.assertEqual(index.for_person("Michael McDonald").relative,
                         "/Notes/People/Michael McDonald (producer).md", "a page's bare name is found")
        self.assertEqual(index.for_person("Williams, John").relative, "/Notes/People/John Williams.md")

    def test_pages_written_by_fetch_pb_are_recognised_until_edited(self):
        path = self.page("/Notes/People/Artist.md", "From Wikipedia\n")
        manifest = self.device / ".rockbox/fetch/fetch-manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"version": 1, "files": {"Notes/People/Artist.md": {
            "tool": "notes_fetch", "sha1": hashlib.sha1(path.read_bytes()).hexdigest()}}}))
        self.assertEqual(self.index().pages[0].source, "fetch_pb")
        path.write_text("Mine now\n")
        self.assertEqual(self.index().pages[0].source, "fetch_pb (edited)")

    def test_new_page_paths_templates_and_checks(self):
        self.assertEqual(notes.new_page_path("album", "AC/DC -  Back in Black"), "/Notes/Albums/AC_DC - Back in Black.md")
        self.assertEqual(notes.new_page_path("person", "Steve Gadd"), "/Notes/People/Steve Gadd.md")
        self.assertEqual(notes.new_page_path("other", "Abbey Road", "Studios"), "/Notes/Studios/Abbey Road.md")
        for kind, name, folder, message in (("album", "Aja", "", "Artist - Album"), ("person", "   ", "", "a name"),
                                            ("other", "X", "People", "other than")):
            with self.subTest(message=message), self.assertRaisesRegex(notes.NotesError, message):
                notes.new_page_path(kind, name, folder)
        template = notes.album_template([(1, 2, "Aja"), (1, 1, "Black Cow"), (2, 1, "Peg")])
        self.assertLess(template.index("# Disc 1"), template.index("## 1. Black Cow"))
        self.assertLess(template.index("## 2. Aja"), template.index("# Disc 2"))
        self.assertNotIn("# Disc", notes.album_template([(1, 1, "One")]))
        checks = notes.check_text("# Aja\n{{tracks}} {{lyrics}} [Steve Gadd] [web](https://x)\n", "Steely Dan - Aja")
        self.assertEqual(checks, ["PodBox doesn't know these pieces: {{lyrics}}"])
        self.assertIn("repeats", notes.check_text("# Aja\n", "Aja")[0])
        self.assertIn("512", " ".join(notes.check_text("[Name] " * 513)))

    def test_saving_creates_folders_refuses_overwrites_and_backs_up_edits(self):
        relative = notes.new_page_path("album", "Artist - Album")
        target = self.device / relative.lstrip("/")
        notes.save_new(target, "Recorded live.\r\n\r\n## 1. Track 1", self.device)
        self.assertEqual(target.read_bytes(), b"Recorded live.\n\n## 1. Track 1\n")
        self.assertFalse(pc.interrupted(self.device))
        with self.assertRaisesRegex(pc.ContentError, "exists"):
            notes.save_new(self.device / "Notes/Albums/ARTIST - ALBUM.md", "other", self.device)
        failed = self.device / "Notes/New Folder/x.md"
        self.page("/Notes/New Folder/X.MD")
        with self.assertRaises(pc.ContentError):
            notes.save_new(failed, "x", self.device)
        text, stamp = notes.read_page(target)
        self.assertEqual(text, "Recorded live.\n\n## 1. Track 1\n")
        backup = notes.save_existing(target, text + "More.\n", stamp, self.backups, self.device)
        self.assertEqual((backup / "Artist - Album.md").read_text(), text)
        self.assertTrue(target.read_text().endswith("More.\n"))
        with self.assertRaisesRegex(pc.ContentError, "changed after it was opened"):
            notes.save_existing(target, "stale", stamp, self.backups, self.device)
        with self.assertRaisesRegex(pc.ContentError, "outside the player"):
            notes.save_existing(target, "x", pc._stamp(target), self.device / "Backups", self.device)
        latin = self.page("/Notes/People/Latin.txt")
        latin.write_bytes("Bj\xf6rk".encode("latin-1"))
        with self.assertRaisesRegex(notes.NotesError, "UTF-8"):
            notes.read_page(latin)
        self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["Artist - Album.md"])
        gone = self.base / "Local/Renamed/notes.md"
        with self.assertRaisesRegex(notes.NotesError, "no longer there"):
            notes.save_new(gone, "x")
        self.assertFalse((self.base / "Local").exists(), "a missing album folder is not recreated")
        deep = self.device / "Notes/Studios/London/Abbey Road.md"
        notes.save_new(deep, "x", self.device)
        self.assertTrue(deep.is_file())

    def test_notes_pages_can_be_removed_into_a_backup_but_other_text_cannot(self):
        page = self.page("/Notes/People/Artist.md")
        other = self.page("/Music/Artist/readme.txt")
        with self.assertRaisesRegex(pc.ContentError, "notes pages"):
            pc.remove_content(self.device, ["/Music/Artist/readme.txt"], self.backups)
        backup = pc.remove_content(self.device, ["/Notes/People/Artist.md"], self.backups)
        self.assertFalse(page.exists())
        self.assertTrue(other.exists())
        self.assertEqual((backup / "Notes/People/Artist.md").read_text(), "Words\n")

    def test_lyrics_travel_with_playlist_tracks(self):
        local = self.base / "Local/Album"
        for number in (1, 2):
            tagged(local / f"0{number}.flac", artist="Band", albumartist="Band", album="Record", title=str(number))
            (local / f"0{number}.lrc").write_text("[00:01.00]x\n[00:02.00]y\n")
        (local / "notes.md").write_text("Notes\n")
        whole = pc._album(local)
        self.assertEqual(sorted(Path(d).name for d in whole.destinations),
                         ["01.flac", "01.lrc", "02.flac", "02.lrc", "notes.md"])
        (local / "2.lrc").write_text("[00:01.00]by title\n[00:02.00]y\n")
        one = pc._album(local, [local / "01.flac"])
        self.assertEqual(sorted(Path(d).name for d in one.destinations), ["01.flac", "01.lrc"])
        two = pc._album(local, [local / "02.flac"])
        self.assertEqual(sorted(Path(d).name for d in two.destinations), ["02.flac", "02.lrc", "2.lrc"])
        theirs = self.device / "Music/Band/Record"
        theirs.mkdir(parents=True)
        (theirs / "01.LRC").write_text("fetched on the player\n")
        plan = pc.plan_add(self.device, [local / "01.flac"])
        item = plan.items[0]
        self.assertEqual(item.problems, [])
        self.assertEqual([Path(d).name for d in item.destinations], ["01.flac"])
        self.assertTrue(any("other lyrics" in note for note in item.notes))


if __name__ == "__main__":
    unittest.main()
