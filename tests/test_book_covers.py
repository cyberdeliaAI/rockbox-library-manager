"""Covers for e-books, audiobooks and podcasts on a temporary player; sources faked, real Tk window."""
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import test_album_dialog as album_tests
from rockbox_manager import book_covers as bc
from rockbox_manager import player_content as pc
from test_ebooks import EPUB2, EPUB2_FILES, package, write_epub
from test_player_content import tagged
from test_podbox_tools import make_player

NO_COVER = package('<dc:title>Mort</dc:title><dc:creator>Terry Pratchett</dc:creator>'
                   '<dc:identifier opf:scheme="ISBN">978-0-552-13106-3</dc:identifier>',
                   '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>', '<itemref idref="ch1"/>')


def jpeg(width, height, colour="red"):
    out = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(out, "JPEG")
    return out.getvalue()


class FakeHttp:
    """Apple, Open Library and Audnexus replies from a table."""

    def __init__(self):
        self.calls = []

    def json(self, url, params=None, headers=None, ttl=0):
        params = params or {}
        self.calls.append((url, dict(params)))
        if "itunes.apple.com" in url and params.get("media") == "audiobook":
            return {"results": [
                {"collectionName": "Guards! Guards!", "artistName": "Terry Pratchett",
                 "artworkUrl100": "https://is1.mzstatic.com/a/100x100bb.jpg"},
                {"collectionName": "Something Else", "artistName": "Nobody", "artworkUrl600": "https://x/600.jpg"}]}
        if "itunes.apple.com" in url:
            return {"results": [{"collectionName": "Radio Show", "artistName": "Host",
                                 "artworkUrl600": "https://is1.mzstatic.com/p/600x600bb.jpg",
                                 "feedUrl": "https://feeds.example/show.xml"}]}
        if url.endswith("/search.json"):
            if "isbn" in params:
                return {"docs": [{"title": "Mort", "author_name": ["Terry Pratchett"], "author_key": ["OL25712A"],
                                  "cover_i": 111}]}
            return {"docs": [{"title": "Mort", "author_name": ["Terry Pratchett"], "author_key": ["OL25712A"],
                              "cover_i": 222}, {"title": "Unrelated", "author_name": ["X"], "cover_i": 333}]}
        if url.endswith("/search/authors.json"):
            return {"docs": [{"name": "Terry Pratchett", "key": "OL25712A"}]}
        return None


IMAGES = {
    "https://is1.mzstatic.com/a/1200x1200bb.jpg": (1200, 1200),
    "https://covers.openlibrary.org/b/id/111-L.jpg?default=false": (300, 480),
    "https://covers.openlibrary.org/b/id/222-L.jpg?default=false": (500, 800),
    "https://covers.openlibrary.org/a/olid/OL25712A-L.jpg?default=false": (400, 500),
    "https://is1.mzstatic.com/p/1200x1200bb.jpg": (150, 150),        # too small: refused
}


def fake_download(session, candidate):
    if candidate.url not in IMAGES:
        raise bc.CoverError("404")
    image = Image.new("RGB", IMAGES[candidate.url], "blue")
    if min(image.size) < bc.MIN_SIDE:
        raise bc.CoverError("too small")
    return image


class BookCoverTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-covers-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, _ = make_player(self.base)
        books = self.device / "Books/Terry Pratchett"
        books.mkdir(parents=True)
        write_epub(books / "Mort.epub", NO_COVER)
        write_epub(self.device / "Books/Dune.epub", EPUB2, EPUB2_FILES)
        for number in (1, 2):
            tagged(self.device / f"Audiobooks/Guards/0{number}.flac",
                   artist="Terry Pratchett", albumartist="Terry Pratchett", album="Guards! Guards!",
                   genre="Audiobook", title=f"Part {number}")
        tagged(self.device / "Podcasts/Show/ep1.flac", artist="Host", album="Radio Show", genre="Podcast", title="1")
        tagged(self.device / "Audiobooks/Small Gods/01.flac", artist="Terry Pratchett", album="Small Gods",
               genre="Audiobook", title="Part 1")
        Image.new("RGB", (300, 300)).save(self.device / "Audiobooks/Small Gods/folder.jpg")

    def works(self):
        return {(w.kind, w.label): w for w in bc.scan_works(self.device)}

    def test_identifiers_and_genres_follow_fetch_pb(self):
        self.assertEqual(bc.find_isbn("ISBN 978-0-552-13106-3"), "9780552131063")
        self.assertEqual(bc.find_isbn("0-552-13106-6 or 0552131067"), "0552131067")
        self.assertEqual(bc.find_isbn("9780552131061"), "", "a wrong check digit")
        self.assertEqual(bc.find_asin("Dune [B002V1OF70]"), "B002V1OF70")
        self.assertEqual([bc.kind_of_genre(g) for g in ("Podcast", "Audiobooks", "Spoken Word", "Books", "Rock")],
                         [bc.PODCAST, bc.AUDIOBOOK, bc.AUDIOBOOK, bc.AUDIOBOOK, ""])
        self.assertEqual(bc.plain_book_title("Guards! Guards! (Discworld #8) [Unabridged]"), "Guards! Guards!")

    def test_works_and_the_pictures_the_player_already_shows(self):
        works = self.works()
        self.assertEqual(works[(bc.EBOOK, "Terry Pratchett - Mort")].isbn, "9780552131063")
        self.assertEqual(works[(bc.EBOOK, "Terry Pratchett - Mort")].status, "")
        self.assertEqual(works[(bc.EBOOK, "Frank Herbert - Dune")].status, "the e-book has a cover inside it")
        self.assertEqual(works[(bc.AUDIOBOOK, "Terry Pratchett - Small Gods")].status,
                         "an image beside it: folder.jpg")
        self.assertEqual(works[(bc.AUDIOBOOK, "Terry Pratchett - Guards! Guards!")].status, "")
        self.assertEqual(works[(bc.PODCAST, "Radio Show")].status, "")
        self.assertEqual(works[(bc.AUTHOR, "Terry Pratchett")].status, "")
        self.assertNotIn((bc.AUTHOR, "Host"), works, "a podcast's host gets no author picture")
        covers = self.device / "Artwork/Covers"
        covers.mkdir(parents=True)
        Image.new("RGB", (10, 10)).save(covers / "terry pratchett - MORT.jpg")
        (self.device / "Podcasts/Show/ep1.jpg").write_bytes(jpeg(10, 10))
        people = self.device / "Artwork/People"
        people.mkdir()
        Image.new("RGB", (10, 10)).save(people / "Pratchett, Terry.jpg")
        works = self.works()
        self.assertEqual(works[(bc.EBOOK, "Terry Pratchett - Mort")].status, "/Artwork/Covers has one")
        self.assertEqual(works[(bc.PODCAST, "Radio Show")].status, "an image beside it: ep1.jpg")
        self.assertEqual(works[(bc.AUTHOR, "Terry Pratchett")].status, "/Artwork/People has one")

    def test_the_players_own_rules_for_folders_discs_and_authors(self):
        from mutagen.flac import FLAC
        mort = self.device / "Books/Terry Pratchett/Mort.epub"
        alone = self.device / "Books/Mort Alone"
        alone.mkdir()
        mort.rename(alone / "Mort.epub")
        Image.new("RGB", (300, 300)).save(alone / "cover.jpg")
        host = self.device / "Podcasts/Host"
        tagged(host / "ep2.flac", artist="Host", album="Host Talks", genre="Podcast", title="2")
        Image.new("RGB", (300, 300)).save(host / "folder.jpg")
        for disc in ("CD1", "CD2"):
            tagged(self.device / f"Audiobooks/Eric/{disc}/01.flac", artist="Terry Pratchett", album="Eric",
                   genre="Audiobook", title=disc)
        Image.new("RGB", (300, 300)).save(self.device / "Audiobooks/Eric/cover.jpg")
        shared = self.device / "Audiobooks/Shared"
        for title in ("Jingo", "Thud"):
            for number in (1, 2):
                tagged(shared / f"{title} {number}.flac", artist="Terry Pratchett", album=title, genre="Audiobook",
                       title=str(number))
        Image.new("RGB", (300, 300)).save(shared / "Jingo 1.jpg")      # named after a track of a two-track book
        Image.new("RGB", (300, 300)).save(shared / "folder.jpg")       # shared by two books: neither's cover
        narrated = tagged(self.device / "Audiobooks/Feet/01.flac", artist="Stephen Briggs", album="Feet of Clay",
                          genre="Audiobook", title="1")
        audio = FLAC(narrated)
        audio["ALBUM ARTIST"] = ["Terry Pratchett"]
        audio.save()
        works = self.works()
        self.assertEqual(works[(bc.EBOOK, "Terry Pratchett - Mort")].status, "an image beside it: cover.jpg")
        self.assertEqual(works[(bc.PODCAST, "Host Talks")].status, "an image beside it: folder.jpg",
                         "a podcast takes its folder's image even in a folder named after its host")
        self.assertEqual(works[(bc.AUDIOBOOK, "Terry Pratchett - Eric")].status, "an image beside it: cover.jpg")
        self.assertEqual(works[(bc.AUDIOBOOK, "Terry Pratchett - Jingo")].status, "")
        self.assertEqual(works[(bc.AUDIOBOOK, "Terry Pratchett - Thud")].status, "")
        self.assertIn((bc.AUDIOBOOK, "Terry Pratchett - Feet of Clay"), works, "the ALBUM ARTIST alias names it")
        self.assertNotIn((bc.AUTHOR, "Stephen Briggs"), works)
        (self.device / "Books/Terry Pratchett").mkdir(exist_ok=True)
        Image.new("RGB", (300, 300)).save(self.device / "Books/Terry Pratchett/folder.jpg")
        write_epub(self.device / "Books/Terry Pratchett/Hogfather.epub", NO_COVER.replace("Mort", "Hogfather"))
        self.assertTrue(self.works()[(bc.AUTHOR, "Terry Pratchett")].status.startswith("the folder Terry Pratchett"))

    def test_network_failures_are_errors_and_huge_images_are_refused(self):
        import requests
        work = bc.Work(bc.EBOOK, "Terry Pratchett", "Mort", [self.device / "Books/Mort.epub"])
        offline = FakeHttp()
        offline.json = lambda *a, **k: (_ for _ in ()).throw(bc.SourceError("could not be reached"))
        cache = bc.MissCache(self.base / "misses.json")
        found = bc.look_up_all([work], size=600, cache=cache, http=offline)
        self.assertEqual(found[0].status, "error")
        self.assertNotIn(work.key, bc.MissCache(self.base / "misses.json").entries, "asked again next time")

        def unreachable(session, candidate):
            raise requests.ConnectionError("down")

        with patch.object(bc, "_download", side_effect=unreachable):
            self.assertEqual(bc.look_up(work, size=600, http=FakeHttp()).status, "error")
        big = io.BytesIO()
        Image.new("RGB", (400, 600)).save(big, "PNG")
        with patch("rockbox_manager.artwork_engine.download_image_bytes", return_value=big.getvalue()), \
                patch.object(bc, "MAX_PIXELS", 1000):
            with self.assertRaisesRegex(bc.CoverError, "too large"):
                bc._download(None, bc.Candidate("Apple", "", "", "https://x", 1.0))
        broken = bc.MissCache(None)
        broken.entries = {work.key: {"time": "soon"}}
        self.assertFalse(broken.known(work, 0))

    def test_lookups_use_close_matches_and_the_largest_image(self):
        works = self.works()
        with patch.object(bc, "_download", side_effect=fake_download), \
                patch.object(bc, "_feed_image", return_value=None):
            found = {f.work.label: f for f in bc.look_up_all(list(works.values()), size=600, http=FakeHttp())}
        mort = found["Terry Pratchett - Mort"]
        self.assertEqual((mort.status, mort.candidate.url, mort.size),
                         ("found", "https://covers.openlibrary.org/b/id/222-L.jpg?default=false", (500, 800)))
        guards = found["Terry Pratchett - Guards! Guards!"]
        self.assertEqual((guards.candidate.source, guards.size), ("Apple", (1200, 1200)))
        with Image.open(io.BytesIO(guards.data)) as image:
            self.assertEqual((image.size, image.format, bool(image.info.get("progressive"))), ((600, 600), "JPEG", False))
        with Image.open(io.BytesIO(mort.data)) as image:
            self.assertEqual(image.size, (500, 800), "smaller covers are never enlarged, and kept whole")
        self.assertEqual(found["Radio Show"].status, "not found")
        self.assertEqual(found["Terry Pratchett"].candidate.source, "Open Library")
        self.assertNotIn("Frank Herbert - Dune", found, "the player already shows its cover")

    def test_misses_are_remembered_and_saving_never_replaces(self):
        works = [w for w in self.works().values() if not w.status]
        cache = bc.MissCache(self.base / "Local/misses.json")
        with patch.object(bc, "_download", side_effect=fake_download), \
                patch.object(bc, "_feed_image", return_value=None):
            found = bc.look_up_all(works, size=600, cache=cache, http=FakeHttp())
            http = FakeHttp()
            again = bc.look_up_all(works, size=600, cache=bc.MissCache(self.base / "Local/misses.json"), http=http)
        show = next(f for f in again if f.work.kind == bc.PODCAST)
        self.assertIn("Not found before", show.note)
        self.assertFalse(any("media" in p and p["media"] == "podcast" for _, p in http.calls))
        covers = self.device / "Artwork/Covers"
        covers.mkdir(parents=True)
        (covers / "TERRY PRATCHETT - GUARDS! GUARDS!.JPG").write_bytes(jpeg(10, 10))   # appeared after the review
        result = bc.save(self.device, found)
        self.assertEqual(sorted(result.saved), ["/Artwork/Covers/Terry Pratchett - Mort.jpg",
                                                "/Artwork/People/Terry Pratchett.jpg"])
        self.assertEqual(result.skipped, ["Terry Pratchett - Guards! Guards!: the player has a picture now"])
        self.assertEqual((covers / "TERRY PRATCHETT - GUARDS! GUARDS!.JPG").read_bytes(), jpeg(10, 10))
        self.assertFalse(pc.interrupted(self.device))
        again = bc.save(self.device, found)
        self.assertEqual(again.saved, [])
        self.assertEqual(len(again.skipped), 3)


class BookCoversDialogTests(unittest.TestCase):
    setUp_app = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def setUp(self):
        self.setUp_app()
        self.device, _ = make_player(self.base)
        (self.device / "Books").mkdir()
        write_epub(self.device / "Books/Mort.epub", NO_COVER)
        self.app.music_root_var.set(str(self.device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)

    def cleanup(self):
        dialog = getattr(self.app, "_book_covers_dialog", None)
        if dialog is not None:
            self.wait(lambda: not dialog.running)
            if dialog.alive():
                dialog.win.destroy()
        album_tests.AlbumDialogTests.cleanup(self)

    def test_look_up_review_and_save(self):
        self.app.open_book_covers()
        dialog = self.app._book_covers_dialog
        self.wait(lambda: not dialog.running)
        dialog.win.update()
        self.assertGreater(dialog.tree.winfo_width(), 200, "the preview must not push the list off screen")
        self.assertTrue(dialog.status.winfo_ismapped())
        rows = {dialog.tree.set(i, "name"): i for i in dialog.tree.get_children()}
        self.assertEqual(sorted(rows), ["Terry Pratchett", "Terry Pratchett - Mort"])

        def found(work, *, size, **kwargs):
            candidate = bc.Candidate("Open Library", work.author, work.title, "https://x", 1.0)
            return bc.Found(work, "found", candidate, bc.cover_jpeg(Image.new("RGB", (400, 600)), size), (400, 600))

        with patch.object(bc, "look_up", side_effect=found):
            dialog.lookup_btn.invoke()
            self.wait(lambda: not dialog.running)
        key = rows["Terry Pratchett - Mort"]
        self.assertEqual(dialog.tree.set(key, "save"), "☑")
        dialog.tree.selection_set(key)
        self.root.update()
        self.assertTrue(str(dialog.preview.cget("image")))
        dialog.chosen.discard(rows["Terry Pratchett"])
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=True):
            dialog.save_btn.invoke()
            self.wait(lambda: not dialog.running)
        self.wait(lambda: not dialog.running)
        self.assertTrue((self.device / "Artwork/Covers/Terry Pratchett - Mort.jpg").is_file())
        self.assertFalse((self.device / "Artwork/People/Terry Pratchett.jpg").exists())
        self.assertIn("Saved 1 picture(s)", dialog.status.cget("text"))
        self.assertFalse(self.app.operation_lock.locked())
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
