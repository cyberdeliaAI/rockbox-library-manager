"""Wikipedia text for notes through MusicBrainz and Wikidata, with a fake HTTP client; real Tk batch window."""
import threading
import unittest
from unittest.mock import patch

import test_album_dialog as album_tests
from rockbox_manager import notes, wiki_notes
from rockbox_manager.sources import SourceError
from test_player_content import tagged
from test_podbox_tools import make_player

GROUP = "8588c5a5-b491-37a4-8d51-2227346a072e"
ARTIST = "8c1b6d2e-0000-4000-8000-000000000001"
INTRO = "Aja is the sixth studio album by Steely Dan.\n\nIt was recorded in 1977."


class FakeHttp:
    def __init__(self, busy=0, fail=False):
        self.calls, self.busy, self.fail = [], busy, fail

    def json(self, url, params=None, headers=None, ttl=0):
        self.calls.append(url)
        if self.fail:
            raise SourceError("could not be reached (ConnectionError)")
        if self.busy:
            self.busy -= 1
            raise SourceError("is busy; try again in a minute")
        params = params or {}
        if url.endswith("/release-group"):
            if "Nothing" in params["query"]:
                return {"release-groups": []}
            return {"release-groups": [
                {"id": "3e9b985b-1c77-4264-a1a3-18e4575e0d43", "title": "Aja", "primary-type": "Single",
                 "artist-credit": [{"name": "Steely Dan"}]},
                {"id": GROUP, "title": "Aja", "primary-type": "Album", "artist-credit": [{"name": "Steely Dan"}]},
                {"id": "d6cff3bd-df4e-4309-969c-bf45068f1625", "title": "Aja vs the Scam", "primary-type": "Album",
                 "artist-credit": [{"name": "Steely Dan"}]}]}
        if url.endswith("/artist"):
            return {"artists": [{"id": ARTIST, "name": "Steely Dan", "score": 100},
                                {"id": "x", "name": "Steely Dawn", "score": 90}]}
        if url.endswith(f"/release-group/{GROUP}"):
            return {"relations": [{"type": "allmusic", "url": {"resource": "https://allmusic.com/x"}},
                                  {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/Q411814"}}]}
        if url.endswith(f"/artist/{ARTIST}"):
            return {"relations": [{"type": "wikipedia", "url": {"resource": "https://en.wikipedia.org/wiki/Steely_Dan"}}]}
        if "wikidata.org" in url:
            return {"entities": {"Q411814": {"sitelinks": {"enwiki": {"title": "Aja (album)"}}}}}
        if "wikipedia.org" in url:
            text = INTRO if params["titles"] == "Aja (album)" else "Steely Dan is an American rock band."
            return {"query": {"pages": [{"title": params["titles"], "extract": text}]}}
        raise AssertionError(url)


class WikiNotesTests(unittest.TestCase):
    def test_album_and_artist_follow_musicbrainz_links_to_the_article(self):
        http = FakeHttp()
        found = wiki_notes.look_up("album", "Steely Dan", "Aja", http=http)
        self.assertEqual((found.status, found.title, found.name), ("found", "Aja (album)", "Steely Dan - Aja"))
        self.assertIn(f"/release-group/{GROUP}", " ".join(http.calls), "the album, not the single or live album")
        page = wiki_notes.page_text(found)
        self.assertTrue(page.startswith("Aja is the sixth studio album by Steely Dan.\n\nIt was recorded in 1977."))
        self.assertTrue(page.rstrip().endswith('*Adapted from Wikipedia, "Aja (album)", '
                                               'https://en.wikipedia.org/wiki/Aja_(album), CC BY-SA 4.0.*'))
        self.assertEqual(notes.check_text(page, found.name), [])
        person = wiki_notes.look_up("person", "Steely Dan", http=FakeHttp())
        self.assertEqual((person.status, person.title), ("found", "Steely Dan"))
        self.assertEqual(wiki_notes.look_up("album", "Nobody", "Nothing", http=FakeHttp()).status, "not found")
        twins = FakeHttp()
        twins.json = lambda url, params=None, **kw: {"artists": [
            {"id": ARTIST, "name": "Nirvana", "score": 100}, {"id": GROUP, "name": "Nirvana", "score": 100}]}
        ambiguous = wiki_notes.look_up("person", "Nirvana", http=twins)
        self.assertEqual(ambiguous.status, "not found")
        self.assertIn("Several artists", ambiguous.note)

    def test_long_articles_are_cut_at_a_paragraph(self):
        found = wiki_notes.WikiText("album", "A - B", "found", "B", "", "\n".join(["word " * 500] * 6), "en")
        page = wiki_notes.page_text(found)
        self.assertIn("The article goes on on Wikipedia.", page)
        self.assertLess(len(page), wiki_notes.MAX_TEXT + 3000)

    def test_batch_retries_once_when_busy_and_stops_when_unavailable(self):
        wanted = [wiki_notes.Wanted("album", "Steely Dan", "Aja")]
        with patch.object(wiki_notes, "BUSY_WAIT", 0):
            result = wiki_notes.look_up_all(wanted, http=FakeHttp(busy=1))
        self.assertEqual(result.found[0].status, "found")
        failing = wiki_notes.look_up_all(wanted * 5, http=FakeHttp(fail=True))
        self.assertEqual(len(failing.found), 3)
        self.assertIn("unavailable", failing.stopped)
        cancel = threading.Event()
        cancel.set()
        self.assertTrue(wiki_notes.look_up_all(wanted, http=FakeHttp(), cancel=cancel).cancelled)


class WikiNotesDialogTests(unittest.TestCase):
    setUp_app = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def setUp(self):
        self.setUp_app()
        self.device, _ = make_player(self.base)
        tagged(self.device / "Music/Steely Dan/Aja/01.flac", artist="Steely Dan", albumartist="Steely Dan",
               album="Aja", title="Black Cow")
        page = self.device / "Notes/People/Artist.md"
        page.parent.mkdir(parents=True)
        page.write_text("Mine\n")
        self.app.music_root_var.set(str(self.device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)

    def cleanup(self):
        dialog = getattr(self.app, "_wiki_notes_dialog", None)
        if dialog is not None:
            self.wait(lambda: not dialog.running)
            if dialog.alive():
                dialog.win.destroy()
        album_tests.AlbumDialogTests.cleanup(self)

    def test_lists_missing_pages_looks_up_and_saves_new_pages(self):
        self.app.open_wiki_notes()
        dialog = self.app._wiki_notes_dialog
        self.wait(lambda: not dialog.running)
        names = [dialog.tree.set(i, "name") for i in dialog.tree.get_children()]
        self.assertEqual(sorted(names), ["Artist - Album", "Steely Dan", "Steely Dan - Aja"],
                         "Artist has a page already")
        original = wiki_notes.look_up

        def fake(kind, artist, album="", **kwargs):
            return original(kind, artist, album, http=FakeHttp())

        with patch.object(wiki_notes, "look_up", side_effect=fake):
            dialog.lookup_btn.invoke()
            self.wait(lambda: not dialog.running)
        self.assertEqual(dialog.tree.set("album:Steely Dan - Aja", "save"), "☑")
        dialog.tree.selection_set("album:Steely Dan - Aja")
        self.root.update()
        self.assertIn("Adapted from Wikipedia", dialog.preview.get("1.0", "end"))
        dialog.chosen.discard("person:Steely Dan")
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno", return_value=True):
            dialog.save_btn.invoke()
            self.wait(lambda: not dialog.running)
        page = self.device / "Notes/Albums/Steely Dan - Aja.md"
        self.assertTrue(page.read_text().startswith("Aja is the sixth studio album"))
        self.assertFalse((self.device / "Notes/People/Steely Dan.md").exists())
        self.assertNotIn("album:Steely Dan - Aja", dialog.tree.get_children())
        self.assertIn("Saved 1 page(s)", dialog.status.cget("text"))
        self.assertFalse(self.app.operation_lock.locked())
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
