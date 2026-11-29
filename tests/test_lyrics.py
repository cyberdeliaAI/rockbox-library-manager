"""Timed lyrics found the way PodBox finds them, LRCLIB matching (no network) and safe new .lrc files."""
import hashlib
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mutagen.flac import FLAC
from mutagen.id3 import ID3, SYLT, TIT2, TPE1, Encoding

from rockbox_manager import lyrics
from rockbox_manager import player_content as pc
from rockbox_manager.sources import SourceError
from test_player_content import tagged
from test_podbox_tools import make_player

TIMED = "[ti:Song]\n[00:01.00]First line\n[00:04.50]Second line\n"


def mp3_with_sylt(path, lines=(("Hello", 1000), ("World", 2000))):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((b"\xff\xfb\x90\x64" + b"\x00" * 413) * 40)   # about a second of silent MPEG frames
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Song"))
    tags.add(TPE1(encoding=3, text="Band"))
    tags.add(SYLT(encoding=Encoding.UTF8, lang="eng", format=2, type=1, text=list(lines)))
    tags.save(path)
    return path


class FakeHttp:
    """LRCLIB's two endpoints, answered from a table; counts requests."""

    def __init__(self, get=None, search=None, fail=False):
        self.get, self.search, self.fail, self.calls = get, search or [], fail, []

    def json(self, url, params=None, headers=None, ttl=0):
        self.calls.append((url.rsplit("/", 1)[-1], dict(params or {})))
        if self.fail:
            raise SourceError("could not be reached (ConnectionError)")
        return self.get if url.endswith("/get") else self.search


def record(**fields):
    return {"trackName": "Song", "artistName": "Band", "albumName": "Record", "duration": 1.0,
            "instrumental": False, "plainLyrics": "First line", "syncedLyrics": TIMED.split("\n", 1)[1], **fields}


class LyricsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-lyrics-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.music = self.base / "Music"
        self.album = self.music / "Band/Record"
        self.track = tagged(self.album / "01 Song.flac", artist="Band", albumartist="Band", album="Record",
                            title="Song: Live?", genre="Rock")

    def test_parse_reads_times_words_and_id_tags_like_the_player(self):
        parsed = lyrics.parse_lrc("﻿[ti:X]\n[ar: Y ]\n[00:01.50]Hello\n[00:03.00][00:10.00]<00:03.00>Wo"
                                  "<00:03.50>rld\n[1:02.345]End\nno time here\n[12:ab]junk")
        self.assertEqual(parsed.lines, [(1500, "Hello"), (3000, "World"), (10000, "World"), (62340, "End")])
        self.assertEqual(parsed.tags, {"ti": "X", "ar": "Y"})
        self.assertTrue(parsed.word_timed)
        self.assertFalse(lyrics.is_timed("Just words\nwith no times"))

    def test_search_order_names_case_and_parent_folders_stop_at_the_top(self):
        listings = lyrics.Listings()
        title_file = self.music / "Band" / "Song_ Live_.lrc8"     # named after the title, one folder up
        title_file.write_text(TIMED)
        self.assertEqual(lyrics.find_lyrics(self.track, "Song: Live?", self.music, listings), title_file)
        above = lyrics.inspect_track(self.track, self.music, lyrics.Listings())
        self.assertEqual((above.state, above.can_look_up), ("above", True), "Add/Sync copy only the album folder")
        (self.music / "01 Song.lrc").write_text(TIMED)              # further up: the nearer one wins
        beside = self.album / "01 SONG.LRC8"
        beside.write_text(TIMED)
        listings = lyrics.Listings()
        self.assertEqual(lyrics.find_lyrics(self.track, "Song: Live?", self.music, listings), beside)
        lrc = self.album / "01 song.lrc"                             # .lrc before .lrc8, any case
        lrc.write_text(TIMED)
        self.assertEqual(lyrics.find_lyrics(self.track, "", self.music, lyrics.Listings()), lrc)
        for path in (lrc, beside, title_file, self.music / "01 Song.lrc"):
            path.unlink()
        (self.base / "01 Song.lrc").write_text(TIMED)               # above the top: not the player's
        self.assertIsNone(lyrics.find_lyrics(self.track, "", self.music, lyrics.Listings()))

    def test_file_checks_explain_what_the_lyrics_screen_skips(self):
        cases = {
            "utf16.lrc": ("﻿" + TIMED).encode("utf-16-le"),
            "plain.lrc": "Just words\n".encode(),
            "nobom.lrc": "[00:01.00]Björk\n[00:02.00]Ok\n".encode(),
            "bom.lrc": ("﻿[00:01.00]Björk\n[00:02.00]Ok\n").encode(),
            "eight.lrc8": "[00:01.00]Björk\n[00:02.00]Ok\n".encode(),
            "words.snc": b"Just words\n",
            "timed.snc": b"\xa2\xe200000100\xa2\xd0\nHello\n",
        }
        checks = {}
        for name, data in cases.items():
            path = self.album / name
            path.write_bytes(b"\xff\xfe" + data[2:] if name == "utf16.lrc" else data)
            checks[name] = lyrics.check_file(path)
        self.assertIn("UTF-16", checks["utf16.lrc"].problem)
        self.assertIn("no timed lines", checks["plain.lrc"].problem)
        self.assertIn("byte-order mark", checks["nobom.lrc"].note)
        self.assertEqual((checks["bom.lrc"].problem, checks["bom.lrc"].note), ("", ""))
        self.assertEqual((checks["eight.lrc8"].problem, checks["eight.lrc8"].note), ("", ""))
        self.assertIn("time markers", checks["words.snc"].problem)
        self.assertEqual(checks["timed.snc"].problem, "")

    def test_track_states_from_files_tags_sylt_and_genres(self):
        listings = lyrics.Listings()
        self.assertEqual(lyrics.inspect_track(self.track, self.music, listings).state, "none")
        audio = FLAC(self.track)
        audio["LYRICS"] = [TIMED]
        audio.save()
        item = lyrics.inspect_track(self.track, self.music, lyrics.Listings())
        self.assertEqual(item.state, "tags-timed")
        data = lyrics.from_tags(item).data
        self.assertTrue(data.startswith("﻿".encode()))
        self.assertEqual(data.decode("utf-8-sig").splitlines()[:3], ["[ar:Band]", "[al:Record]", "[ti:Song]"])
        audio["LYRICS"] = ["Only plain words"]
        audio.save()
        self.assertEqual(lyrics.inspect_track(self.track, self.music, lyrics.Listings()).state, "tags-plain")
        book = tagged(self.album / "02 Chapter.flac", artist="Reader", title="Chapter", genre="Audiobook")
        self.assertEqual(lyrics.inspect_track(book, self.music, listings).state, "spoken")
        mp3 = mp3_with_sylt(self.album / "03 Song.mp3")
        self.assertEqual(lyrics.inspect_track(mp3, self.music, listings).state, "sylt")
        empty = mp3_with_sylt(self.album / "04 Empty.mp3", lines=[])
        self.assertEqual(lyrics.inspect_track(empty, self.music, listings).state, "none")
        (self.album / "01 Song.lrc").write_bytes(b"\xff\xfe" + "[00:01.00]x".encode("utf-16-le"))
        broken = lyrics.inspect_track(self.track, self.music, lyrics.Listings())
        self.assertEqual((broken.state, broken.can_look_up), ("broken", False))
        self.assertEqual([t.path.name for t in lyrics.scan([self.album], self.music)],
                         ["01 Song.flac", "02 Chapter.flac", "03 Song.mp3", "04 Empty.mp3"])

    def track_item(self, duration=1.0):
        item = lyrics.inspect_track(self.track, self.music, lyrics.Listings())
        item.title, item.duration = "Song", duration
        return item

    def test_lookup_prefers_the_exact_record_then_a_close_search_result(self):
        item = self.track_item()
        status, found = lyrics.look_up(item, FakeHttp(get=record()))
        self.assertEqual((status, found["trackName"]), ("found", "Song"))
        self.assertEqual(lyrics.look_up(item, FakeHttp(get=record(instrumental=True)))[0], "instrumental")
        far = record(duration=200.0)
        http = FakeHttp(get=None, search=[far, record(artistName="Someone Else"), record(trackName="Song (Live)",
                                                                                         duration=2.5)])
        status, found = lyrics.look_up(item, http)
        self.assertEqual((status, found["duration"]), ("found", 2.5))
        self.assertEqual([c[0] for c in http.calls], ["get", "search"])
        self.assertEqual(lyrics.look_up(item, FakeHttp(get=record(syncedLyrics=None)))[0], "plain only")
        self.assertEqual(lyrics.look_up(item, FakeHttp(get=None, search=[far]))[0], "not found")
        self.assertEqual(lyrics.look_up(item, FakeHttp(get=record(syncedLyrics="[00:01.00]only one")))[0],
                         "plain only")

    def test_word_timing_from_lrclib_is_kept_and_odd_yaml_falls_back(self):
        lyricsfile = (
            "version: '1.0'\nmetadata:\n  title: Song\n  duration_ms: 1000\nlines:\n"
            "- text: Here we go again\n  start_ms: 1000\n  end_ms: 2500\n  words:\n"
            "  - text: 'Here '\n    start_ms: 1000\n  - text: \"we \"\n    start_ms: 1200\n"
            "  - text: 'go '\n    start_ms: 1400\n  - text: again\n    start_ms: 1600\n"
            "- text: It's a long line that a YAML writer wrapped\n    onto a second line\n  start_ms: 6000\n"
            "  end_ms: 7000\n  words:\n  - text: 'It''s '\n    start_ms: 6000\n"
            "  - text: a long line that a YAML writer wrapped onto a second line\n    start_ms: 6100\n")
        lines = lyrics.word_lines(lyricsfile)
        self.assertEqual([w["text"] for w in lines[0]["words"]], ["Here ", "we ", "go ", "again"])
        self.assertEqual(lines[1]["text"], "It's a long line that a YAML writer wrapped onto a second line")
        body = lyrics.word_synced_body(lyricsfile)
        self.assertEqual(body.splitlines()[:2], ["[00:01.00]<00:01.00>Here <00:01.20>we <00:01.40>go <00:01.60>again",
                                                 "[00:02.50]"])
        self.assertTrue(lyrics.parse_lrc(body).word_timed)
        item = self.track_item()
        proposal = lyrics.from_record(item, record(hasWordSync=True, lyricsfile=lyricsfile))
        self.assertIn("<00:01.20>we ", proposal.data.decode("utf-8-sig"))
        for broken in ("lines: [flow, style]\n", "lines:\n- text: x\n  start_ms: soon\n",
                       "lines:\n- text: x\n  words:\n  - text: 'unterminated\n", "", None):
            with self.subTest(broken=broken):
                self.assertIsNone(lyrics.word_lines(broken))
        plain = lyrics.from_record(item, record(hasWordSync=True, lyricsfile="lines: [flow]\n"))
        self.assertEqual(lyrics.parse_lrc(plain.data.decode("utf-8-sig")).lines, [(1000, "First line"),
                                                                                  (4500, "Second line")])

    def test_misses_are_remembered_privately_and_failures_stop_the_run(self):
        cache_path = self.base / "Local/lookups.json"
        cache = lyrics.LookupCache(cache_path)
        item = self.track_item()
        http = FakeHttp(get=None, search=[])
        self.assertEqual(lyrics.look_up_all([item], cache, http=http).statuses[item.path], "not found")
        self.assertEqual(json.loads(cache_path.read_text())["version"], 1)
        if os.name != "nt":
            self.assertEqual(cache_path.stat().st_mode & 0o777, 0o600)
        again = lyrics.look_up_all([item], lyrics.LookupCache(cache_path), http=http)
        self.assertEqual((again.statuses[item.path], len(http.calls)), ("not found (asked before)", 2))
        found = lyrics.look_up_all([item], lyrics.LookupCache(cache_path), retry=True, http=FakeHttp(get=record()))
        self.assertEqual([p.source for p in found.proposals], ["LRCLIB"])
        self.assertNotIn(lyrics.LookupCache.key(item), lyrics.LookupCache(cache_path).entries)
        tracks = []
        for number in range(7):
            copy = lyrics.TrackLyrics(self.album / f"{number}.flac", f"T{number}", "Band", "", 10.0)
            tracks.append(copy)
        failing = FakeHttp(fail=True)
        stopped = lyrics.look_up_all(tracks, lyrics.LookupCache(None), http=failing)
        self.assertIn("unavailable", stopped.stopped)
        self.assertEqual(len(failing.calls), lyrics.MAX_FAILURES)
        cancel = threading.Event()
        cancel.set()
        self.assertTrue(lyrics.look_up_all(tracks, lyrics.LookupCache(None), http=failing, cancel=cancel).cancelled)

    def test_saving_creates_new_files_only_and_rechecks_each_track(self):
        item = self.track_item()
        proposal = lyrics.from_record(item, record())
        self.assertEqual(proposal.target, self.album / "01 Song.lrc")
        self.assertIn("LRCLIB: Band – Song (Record), 0:01", proposal.match)
        result = lyrics.save([proposal], self.music)
        self.assertEqual(result.saved, [self.album / "01 Song.lrc"])
        text = (self.album / "01 Song.lrc").read_bytes().decode("utf-8-sig")
        self.assertIn("[by:LRCLIB]", text)
        self.assertEqual(lyrics.parse_lrc(text).lines, [(1000, "First line"), (4500, "Second line")])
        self.assertEqual(lyrics.save([proposal], self.music).skipped, ["01 Song.flac: has lyrics now"])
        (self.album / "01 Song.lrc").unlink()
        (self.album / "01 song.LRC8").write_text(TIMED)               # appeared after the review
        self.assertEqual(lyrics.save([proposal], self.music).skipped, ["01 Song.flac: has lyrics now"])
        (self.album / "01 song.LRC8").unlink()
        audio = FLAC(self.track)
        audio["comment"] = ["changed"]
        audio.save()
        stat = self.track.stat()  # Windows file times can stay in the same tick, and padding keeps the size
        os.utime(self.track, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        self.assertEqual(lyrics.save([proposal], self.music).skipped, ["01 Song.flac: changed since it was checked"])
        self.assertEqual(sorted(p.name for p in self.album.iterdir()), ["01 Song.flac"])

    def test_lyrics_saved_by_fetch_pb_are_recognised_on_a_player_and_a_music_folder(self):
        def manifest(folder, root, path, tool="lyric_fetch"):
            folder.mkdir(parents=True, exist_ok=True)
            relative = path.relative_to(root).as_posix().upper()      # fetch_pb's own spelling; FAT ignores case
            (folder / "fetch-manifest.json").write_text(json.dumps({"version": 1, "files": {relative: {
                "tool": tool, "sha1": hashlib.sha1(path.read_bytes()).hexdigest()}}}))

        lrc = self.album / "01 Song.lrc"
        lrc.write_text(TIMED)
        manifest(self.music, self.music, lrc)
        item = lyrics.scan([self.album], self.music)[0]
        self.assertEqual((item.state, item.source), ("file", "fetch_pb"))
        lrc.write_text(TIMED + "[00:09.00]mine\n")
        self.assertEqual(lyrics.scan([self.album], self.music)[0].source, "fetch_pb (edited)")
        manifest(self.music, self.music, lrc, tool="art_fetch")
        self.assertEqual(lyrics.scan([self.album], self.music)[0].source, "")
        device, album = make_player(self.base)
        on_player = album / "01.lrc"
        on_player.write_text(TIMED)
        manifest(device / ".rockbox/fetch", device, on_player)
        found = [t for t in lyrics.scan([device / "Music"], device) if t.file is not None]
        self.assertEqual([(t.path.name, t.source) for t in found], [("01.flac", "fetch_pb")])

    def test_writes_on_a_player_are_journaled_and_never_overwrite(self):
        device, album = make_player(self.base)
        target = album / "01.lrc"
        seen = []
        original = pc._rename_new

        def watch(partial, final):
            seen.append((pc.interrupted(device), partial.name.startswith(".rlm-"), partial.read_bytes()))
            original(partial, final)

        with patch.object(pc, "_rename_new", side_effect=watch):
            pc.write_new_file(target, b"\xef\xbb\xbfdata", device)
        self.assertEqual(seen, [(True, True, b"\xef\xbb\xbfdata")], "journaled and verified before the rename")
        self.assertEqual(target.read_bytes(), b"\xef\xbb\xbfdata")
        self.assertFalse(pc.interrupted(device))
        with self.assertRaisesRegex(pc.ContentError, "exists"):
            pc.write_new_file(album / "01.LRC", b"other", device)
        pc._write_journal(device, {"schema": 1, "partials": []})
        with self.assertRaisesRegex(pc.ContentError, "interrupted"):
            pc.write_new_file(album / "02.lrc", b"x", device)
        self.assertEqual(pc.recover_add(device), 0)
        self.assertEqual(sorted(p.name for p in album.iterdir() if p.name.startswith(".rlm-")), [])


if __name__ == "__main__":
    unittest.main()
