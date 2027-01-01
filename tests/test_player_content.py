"""Reviewed additions of albums, games and e-books to a temporary player; backed-up removals."""
import hashlib
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mutagen.flac import FLAC

from rockbox_manager import player_content as pc
from test_ebooks import EPUB2, EPUB2_FILES, write_epub
from test_pbg import build, header
from test_podbox_tools import make_player

FIXTURE = Path(__file__).parent / "fixtures/silence.flac"


def tagged(path, **tags):
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE, path)
    audio = FLAC(path)
    for key, value in tags.items():
        audio[key] = [value]
    audio.save()
    return path


class PlayerContentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-content-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.device, _ = make_player(self.base)
        self.backups = self.base / "Backups"
        self.local = self.base / "Local"
        album = self.local / "Some Folder"
        for number, title in ((1, "One"), (2, "Two")):
            tagged(album / f"0{number} {title}.flac", artist="Ärtist", albumartist="Ärtist", album="Album: Live?",
                   title=title, genre="Rock", tracknumber=str(number))
        (album / "folder.jpg").write_bytes(b"jpeg")
        (album / ".DS_Store").write_bytes(b"junk")
        self.album = album
        self.game = self.local / "cave.pbg"
        self.game.write_bytes(build())
        self.book = write_epub(self.local / "dune.epub", EPUB2, EPUB2_FILES)

    def plan(self, *paths):
        return pc.plan_add(self.device, list(paths or (self.album, self.game, self.book)))

    def test_review_places_content_in_podbox_folders_with_fat_safe_names(self):
        plan = self.plan()
        kinds = {item.kind: item for item in plan.items}
        self.assertEqual(sorted(kinds), ["album", "book", "game"])
        self.assertEqual(kinds["album"].destinations, [
            "/Music/Ärtist/Album_ Live_/01 One.flac", "/Music/Ärtist/Album_ Live_/02 Two.flac",
            "/Music/Ärtist/Album_ Live_/folder.jpg"])
        self.assertEqual(kinds["game"].destinations, ["/Games/Cave Run.pbg"])
        self.assertEqual(kinds["book"].destinations, ["/Books/Frank Herbert/Dune.epub"])
        self.assertTrue(plan.fits)
        self.assertIn("1 album · 1 game · 1 e-book", plan.summary())

    def test_copy_verifies_leaves_no_partials_and_a_second_review_finds_nothing_new(self):
        result = pc.apply_add(self.plan(), self.backups)
        self.assertFalse(result.cancelled)
        self.assertEqual(len(result.copied), 5)
        target = self.device / "Music/Ärtist/Album_ Live_/01 One.flac"
        self.assertEqual(target.read_bytes(), (self.album / "01 One.flac").read_bytes())
        self.assertEqual(list(self.device.rglob(".rlm-*")), [])
        self.assertFalse(pc.interrupted(self.device))
        again = self.plan()
        self.assertEqual(again.size, 0)
        self.assertTrue(all(item.skipped and not item.sources for item in again.items))
        index = pc.scan_content(self.device)
        self.assertEqual([g.name for g in index.games], ["Cave Run"])
        self.assertEqual([b.book.title for b in index.books], ["Dune"])

    def test_different_files_are_never_overwritten_but_a_same_id_game_is_updated_with_a_backup(self):
        (self.device / "Books/Frank Herbert").mkdir(parents=True)
        # FAT ignores case: DUNE.epub on the player is the same name as Dune.epub.
        (self.device / "Books/Frank Herbert/DUNE.epub").write_bytes(b"someone else's file")
        (self.device / "Games").mkdir()
        old = self.device / "Games/My Copy.pbg"
        old.write_bytes(build(meta_entries=((1, "Cave Run"), (3, "1.0"))))
        plan = self.plan()
        book = next(item for item in plan.items if item.kind == "book")
        self.assertIn("nothing is overwritten", book.problems[0])
        game = next(item for item in plan.items if item.kind == "game")
        self.assertEqual((game.replaces, game.destinations), ("/Games/My Copy.pbg", ["/Games/My Copy.pbg"]))
        result = pc.apply_add(plan, self.backups)
        self.assertEqual(result.replaced, ["/Games/My Copy.pbg"])
        self.assertEqual(old.read_bytes(), self.game.read_bytes())
        self.assertEqual((result.backup / "Games/My Copy.pbg").read_bytes()[:4], b"PBG1")
        self.assertEqual((self.device / "Books/Frank Herbert/DUNE.epub").read_bytes(), b"someone else's file")

    def test_journal_does_not_reuse_an_existing_temporary_file(self):
        other = self.device / ".rockbox" / (pc.JOURNAL + ".tmp")
        other.write_bytes(b"another write")
        pc._write_journal(self.device, {"schema": 1, "partials": []})
        self.assertTrue(pc.interrupted(self.device))
        self.assertEqual(other.read_bytes(), b"another write")
        pc.recover_add(self.device)
        self.assertEqual(list(other.parent.glob(".rlm-*.tmp")), [])

    def test_player_path_rejects_a_link_to_another_player_folder(self):
        try:
            (self.device / "Books").symlink_to(self.device / "Music", target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaisesRegex(pc.ContentError, "link"):
            pc._player_path(self.device, "/Books/Book.epub")

    def test_duplicate_sources_and_disc_folders_never_collide_during_the_copy(self):
        (self.device / "Games").mkdir()
        original = build(meta_entries=((1, "Cave Run"), (3, "1.0")))
        (self.device / "Games/Cave Run.pbg").write_bytes(original)
        copy = self.local / "cave (1).pbg"
        copy.write_bytes(self.game.read_bytes())
        other = self.local / "cave v1.3.pbg"
        other.write_bytes(build(meta_entries=((1, "Cave Run"), (3, "1.3"))))
        plan = self.plan(self.game, copy, other)
        self.assertEqual([bool(item.sources) for item in plan.items], [True, False, False])
        self.assertIn("also used by", plan.items[2].problems[0])
        result = pc.apply_add(plan, self.backups)
        self.assertEqual((result.backup / "Games/Cave Run.pbg").read_bytes(), original, "the original is kept")
        album = self.local / "Double"
        for disc in ("CD1", "CD2"):
            tagged(album / disc / "01.flac", artist="Band", albumartist="Band", album="Double", title=disc)
            (album / disc / "folder.jpg").write_bytes(b"same cover")
        plan = self.plan(album)
        self.assertTrue(all(item.ready for item in plan.items))
        self.assertEqual(sorted(d for item in plan.items for d in item.destinations), [
            "/Music/Band/Double/CD1/01.flac", "/Music/Band/Double/CD1/folder.jpg",
            "/Music/Band/Double/CD2/01.flac", "/Music/Band/Double/CD2/folder.jpg"])
        self.assertEqual(len(pc.apply_add(plan, self.backups).copied), 4)
        loose = self.local / "Loose"
        tagged(loose / "a.flac", artist="X", albumartist="X", album="Y", title="1")
        tagged(loose / "sub" / "a.flac", artist="X", albumartist="X", album="Y", title="2")
        plan = self.plan(loose)
        self.assertEqual(sum(not item.ready for item in plan.items), 1, "different bytes, same player path")

    def test_builtin_ids_incompatible_carts_and_drm_books_are_blocked(self):
        builtin = self.device / ".rockbox/games"
        builtin.mkdir(parents=True)
        (builtin / "spike.pbg").write_bytes(build())
        newer = self.local / "newer.pbg"
        newer.write_bytes(build(pbg1=header(api=2, cart_id=bytes(8))))
        plan = self.plan(self.game, newer)
        self.assertIn("built-in", plan.items[0].problems[0])
        self.assertIn("newer PodBox", plan.items[1].problems[0])
        self.assertEqual(plan.size, 0)
        with patch.object(pc.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10, 9, 1)):
            plan = self.plan(self.album)
        self.assertFalse(plan.fits)
        with self.assertRaisesRegex(pc.ContentError, "does not fit"):
            pc.apply_add(plan, self.backups)

    def test_cancel_changed_sources_and_interrupted_copies(self):
        plan = self.plan(self.album)
        cancel = threading.Event()
        cancel.set()
        result = pc.apply_add(plan, self.backups, cancel=cancel)
        self.assertTrue(result.cancelled)
        self.assertFalse((self.device / "Music/Ärtist").exists(), "empty folders are removed")
        (self.album / "01 One.flac").write_bytes(b"changed")
        with self.assertRaisesRegex(pc.ContentError, "changed after review"):
            pc.apply_add(plan, self.backups)
        partial = self.device / "Music/.rlm-0123.part"
        partial.write_bytes(b"half")
        (self.device / ".rockbox" / pc.JOURNAL).write_text(json.dumps({"partials": ["/Music/.rlm-0123.part",
                                                                                   "/../../escape"]}))
        with self.assertRaisesRegex(pc.ContentError, "interrupted"):
            pc.apply_add(self.plan(self.game), self.backups)
        self.assertEqual(pc.recover_add(self.device), 2)
        self.assertFalse(partial.exists())
        self.assertFalse(pc.interrupted(self.device))

    def test_listing_follows_podbox_skip_rules_and_flags_shared_save_ids(self):
        for relative in ("Games/a.pbg", "Other/b.pbg", ".hidden/c.pbg", "Artwork/d.pbg", "Music/._e.pbg"):
            path = self.device / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(build())
        (self.device / "Games/broken.pbg").write_bytes(b"nope")
        index = pc.scan_content(self.device)
        self.assertEqual(sorted(g.relative for g in index.games),
                         ["/Games/a.pbg", "/Games/broken.pbg", "/Other/b.pbg"])
        self.assertTrue(any("share save id" in w for w in index.warnings))
        broken = next(g for g in index.games if g.relative.endswith("broken.pbg"))
        self.assertTrue(broken.error)

    def test_removal_and_save_backups_are_verified_and_limited_to_content(self):
        pc.apply_add(self.plan(self.game, self.book), self.backups)
        backup = pc.remove_content(self.device, ["/Games/Cave Run.pbg", "/Books/Frank Herbert/Dune.epub"],
                                   self.backups)
        self.assertFalse((self.device / "Games/Cave Run.pbg").exists())
        self.assertEqual((backup / "Games/Cave Run.pbg").read_bytes(), self.game.read_bytes())
        for relative in ("/.rockbox/games/spike.pbg", "/Music/Ärtist/x.flac", "/../outside.epub"):
            with self.subTest(relative=relative), self.assertRaises(pc.ContentError):
                pc.remove_content(self.device, [relative], self.backups)
        with self.assertRaisesRegex(pc.ContentError, "local"):
            pc.remove_content(self.device, [], self.device / "backups")
        games = self.device / ".rockbox/games"
        cart_id = "3f9a0c1d2e4b5a67"
        for relative in (f"saves/{cart_id}.sav", f"saves/{cart_id}.sus", f"scores/{cart_id}.sco",
                         f"options/{cart_id}.opt", f"data/{cart_id}/level.json", "saves/ffffffffffffffff.sav"):
            (games / relative).parent.mkdir(parents=True, exist_ok=True)
            (games / relative).write_text(relative)
        saved, count = pc.backup_game_saves(self.device, [cart_id], self.backups)
        self.assertEqual(count, 4)
        self.assertFalse((saved / f".rockbox/games/saves/{cart_id}.sus").exists())
        self.assertTrue((saved / f".rockbox/games/data/{cart_id}/level.json").exists())

    def test_playlists_bring_their_tracks_and_land_in_playlists(self):
        other = tagged(self.local / "Other/b.flac", artist="Other", albumartist="Other", album="B", title="Bee")
        mix = self.local / "Road Trip.m3u"
        mix.write_text(f"Some Folder/02 Two.flac\n{other}\nmissing.flac\n", encoding="utf-8")
        plan = self.plan(mix)
        kinds = sorted(item.kind for item in plan.items)
        self.assertEqual(kinds, ["album", "album", "playlist"])
        playlist = next(item for item in plan.items if item.kind == "playlist")
        self.assertEqual(playlist.destinations, ["/Playlists/Road Trip.m3u8"])
        self.assertIn("1 entries were not found", playlist.notes[0])
        pc.apply_add(plan, self.backups)
        text = (self.device / "Playlists/Road Trip.m3u8").read_text(encoding="utf-8")
        self.assertEqual([line for line in text.splitlines() if not line.startswith("#")],
                         ["/Music/Ärtist/Album_ Live_/02 Two.flac", "/Music/Other/B/b.flac"])
        self.assertIn("#EXTINF:", text)
        self.assertFalse((self.device / "Music/Ärtist/Album_ Live_/01 One.flac").exists(), "only listed tracks")

    def test_fat_names(self):
        self.assertEqual(pc.fat_name('AC/DC: "Live" *?', "x"), "AC_DC_ _Live_ __")
        self.assertEqual(pc.fat_name("...", "Fallback"), "Fallback")
        self.assertEqual(pc.fat_name(".hidden", "x"), "_hidden")
        self.assertEqual(pc.fat_name("CON", "x"), "_CON")
        self.assertEqual(pc.fat_name("Trailing. ", "x"), "Trailing")


class Reply:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, size):
        yield self.body

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Session:
    def __init__(self, *replies):
        self.replies, self.urls, self.trust_env = list(replies), [], True

    def get(self, url, **kwargs):
        self.urls.append(url)
        return self.replies.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class GameCatalogTests(unittest.TestCase):
    def test_catalog_keeps_verifiable_carts_and_downloads_are_digest_checked(self):
        cart = build()
        digest = hashlib.sha256(cart).hexdigest()
        release = {"tag_name": "v1.4", "assets": [
            {"name": "cave.pbg", "size": len(cart), "digest": f"sha256:{digest}",
             "browser_download_url": "https://evil.example/cave.pbg"},
            {"name": "cave.html", "size": 10, "digest": f"sha256:{digest}"},
            {"name": "../x.pbg", "size": 10, "digest": f"sha256:{digest}"},
            {"name": "nodigest.pbg", "size": 10}]}
        session = Session(Reply(body=json.dumps(release).encode()))
        tag, games = pc.game_catalog(session_factory=lambda: session)
        self.assertEqual((tag, [g["name"] for g in games]), ("v1.4", ["cave.pbg"]))
        self.assertFalse(session.trust_env)
        with tempfile.TemporaryDirectory() as folder:
            download = Session(Reply(302, headers={"Location": "https://release-assets.githubusercontent.com/c"}),
                               Reply(body=cart))
            path = pc.download_game(tag, games[0], Path(folder), session_factory=lambda: download)
            self.assertEqual(path.read_bytes(), cart)
            self.assertEqual(download.urls[0], pc.GAMES_DOWNLOAD + "v1.4/cave.pbg")
            bad = Session(Reply(body=cart[:-1] + b"x"))
            with self.assertRaises(pc.self_update.UpdateError):
                pc.download_game(tag, {**games[0], "name": "other.pbg"}, Path(folder), session_factory=lambda: bad)
            self.assertEqual([p.name for p in Path(folder).iterdir()], ["cave.pbg"])

    def test_catalogue_network_and_format_errors_are_friendly(self):
        class Failing(Session):
            def get(self, url, **kwargs):
                raise pc.requests.ConnectTimeout("api.github.com timed out")
        for session in (Failing(), Session(Reply(body=b"not json")), Session(Reply(404))):
            with self.subTest(session=session), self.assertRaisesRegex(pc.ContentError, "catalogue"):
                pc.game_catalog(session_factory=lambda: session)


if __name__ == "__main__":
    unittest.main()
