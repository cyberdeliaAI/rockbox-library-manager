"""PodBox people-picture names, needs and verified writes; no network."""
import hashlib
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from rockbox_manager import people_art as pa
from test_player_content import tagged
from test_podbox_tools import make_player


class NameKeyTests(unittest.TestCase):
    def test_podbox_matching_rules(self):
        same = [("N*E*R*D", "N.E.R.D"), ("AC/DC", "ACDC"), ("Björk", "Bjork"), ("The Beatles", "Beatles"),
                ("Beatles, The", "The Beatles"), ("Simon & Garfunkel", "Simon and Garfunkel"),
                ("Ærøskøbing", "aeroskobing"), ("Straße", "strasse"), ("Ｂｅｃｋ", "beck")]
        for a, b in same:
            with self.subTest(a=a, b=b):
                self.assertTrue(pa.keys(a) & pa.keys(b))
        self.assertEqual(pa.alt_key("Pratchett, Terry"), pa.name_key("Terry Pratchett"))
        self.assertEqual(pa.alt_key("A, B, C"), "")
        self.assertEqual(pa.name_key("!!!"), "!!!")
        self.assertEqual(pa.name_key("宇多田ヒカル"), "宇多田ヒカル")
        self.assertNotEqual(pa.name_key("Theo"), pa.name_key("o"))


class PeopleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, _ = make_player(self.base)
        music = self.device / "Music"
        tagged(music / "A/1.flac", artist="Madonna; Charli XCX", albumartist="Madonna; Charli XCX", title="Party")
        tagged(music / "A/2.flac", artist="Madonna", albumartist="Madonna; Charli XCX",
               title="Song (feat. Earth, Wind & Fire)")
        tagged(music / "B/1.flac", artist="Earth, Wind & Fire", albumartist="Earth, Wind & Fire", title="September")
        tagged(music / "B/2.flac", artist="Kites f/ Ann Vey", albumartist="Kites", title="Other")
        people = self.device / "Artwork/People"
        people.mkdir(parents=True)
        Image.new("RGB", (10, 10)).save(people / "MADONNA.jpg")

    def test_needed_people_and_existing_pictures(self):
        found = {p.name: p for p in pa.people_needed(self.device)}
        self.assertEqual(sorted(found), ["Ann Vey", "Charli XCX", "Earth, Wind & Fire", "Madonna"])
        self.assertEqual(found["Madonna"].picture, "/Artwork/People/MADONNA.jpg")
        self.assertEqual(found["Earth, Wind & Fire"].reasons["guest"], 1, "known library artist kept whole")
        self.assertIn("shared album artist", found["Charli XCX"].why)
        self.assertEqual(found["Madonna"].source, "")
        picture = self.device / "Artwork/People/MADONNA.jpg"
        fetch = self.device / ".rockbox/fetch"
        fetch.mkdir(parents=True)
        (fetch / "fetch-manifest.json").write_text(json.dumps({"version": 1, "files": {
            "Artwork/People/MADONNA.jpg": {"tool": "art_fetch", "sha1": hashlib.sha1(picture.read_bytes()).hexdigest()}}}))
        self.assertEqual({p.name: p.source for p in pa.people_needed(self.device)}["Madonna"], "fetch_pb")

    def test_fetch_writes_square_jpeg_once_and_never_overwrites(self):
        args = Namespace(max_size=300)
        candidate = Namespace(source="Deezer")

        def save(candidates, output, args, session, limiter):
            Image.new("RGB", (400, 300), "red").save(output, "JPEG")
            return candidate, ""

        with patch("rockbox_manager.artwork_engine.artist_candidates", return_value=[candidate]), \
                patch("rockbox_manager.artwork_engine._save_best_candidate", side_effect=save), \
                patch("rockbox_manager.artwork_engine.RateLimiter"):
            results = pa.fetch_pictures(self.device, ["Charli XCX", "Madonna"], self.base / "work", args=args,
                                        creds=None)
        self.assertEqual(results["Charli XCX"], "Saved from Deezer.")
        self.assertIn("already", results["Madonna"])
        self.assertTrue((self.device / "Artwork/People/Charli XCX.jpg").is_file())
        self.assertEqual(list((self.device / "Artwork/People").glob(".rlm-*")), [])
        with Image.open(self.device / "Artwork/People/MADONNA.jpg") as kept:
            self.assertEqual(kept.size, (10, 10))


if __name__ == "__main__":
    unittest.main()
