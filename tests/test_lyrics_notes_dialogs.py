"""Real Tk lyrics and liner-notes windows against a temporary library and player; LRCLIB is never contacted."""
import unittest
from unittest.mock import patch

from mutagen.flac import FLAC

import test_album_dialog as album_tests
from rockbox_manager.album_dialog import AlbumDialog
from test_lyrics import TIMED, record
from test_podbox_tools import make_player


class LyricsNotesDialogTests(unittest.TestCase):
    setUp_app = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def setUp(self):
        self.setUp_app()
        audio = FLAC(self.album / "01.flac")
        audio["LYRICS"] = [TIMED]
        audio.save()

    def cleanup(self):
        for name in ("_lyrics_dialog", "_notes_editor", "_new_page_dialog", "_album_dialog"):
            dialog = getattr(self.app, name, None)
            if dialog is not None:
                if hasattr(dialog, "running"):
                    self.wait(lambda: not dialog.running)
                if dialog.alive():
                    dialog.win.destroy()
        album_tests.AlbumDialogTests.cleanup(self)

    def test_lyrics_review_lookup_and_save_from_album_details(self):
        self.dialog = AlbumDialog(self.app, self.album, "Artist", "Album")
        self.wait(lambda: not self.dialog.running)
        self.dialog.lyrics_btn.invoke()
        lyrics = self.app._lyrics_dialog
        self.wait(lambda: not lyrics.running)
        self.assertIn("3 track(s) · 0 with lyrics PodBox shows · 1 ready to save · 1 selected",
                      lyrics.summary.cget("text"))
        self.assertTrue(lyrics.lookup_btn.instate(["!disabled"]))

        def found(track, http=None):
            return ("found", record(trackName=track.title, artistName=track.artist, duration=track.duration))

        with patch("rockbox_manager.lyrics.look_up", side_effect=found) as look_up:
            lyrics.lookup_btn.invoke()
            self.wait(lambda: not lyrics.running)
        self.assertEqual(look_up.call_count, 1, "the untitled track is not asked about")
        self.assertIn("2 ready to save · 2 selected", lyrics.summary.cget("text"))
        album = self.album.resolve()
        first = str(album / "01.flac")
        lyrics.tree.selection_set(first)
        self.root.update()
        self.assertIn("Timed lyrics from the track's own tags", lyrics.preview.get("1.0", "end"))
        lyrics.toggle(str(album / "02.flac"))
        self.assertIn("1 selected", lyrics.summary.cget("text"))
        with patch("rockbox_manager.lyrics_dialog.messagebox.askyesno", return_value=True):
            lyrics.save_btn.invoke()
            self.wait(lambda: not lyrics.running)
        self.wait(lambda: not lyrics.running)
        self.assertTrue((self.album / "01.lrc").is_file())
        self.assertFalse((self.album / "02.lrc").exists())
        self.assertIn("Saved 1 lyrics file(s).", lyrics.status.cget("text"))
        self.assertIn("1 with lyrics PodBox shows", lyrics.summary.cget("text"))
        self.assertFalse(self.app.operation_lock.locked())
        self.assertEqual(self.errors, [])

    def test_gallery_buttons_open_lyrics_for_an_artist_and_notes_for_an_album(self):
        artist = next(i for i in self.app.db.physical_items("artist") if i.artist == "Artist")
        self.app.select_item(artist.id)
        self.root.update()
        self.assertFalse(self.app.liner_notes_btn.winfo_ismapped())
        self.app.lyrics_btn.invoke()
        lyrics = self.app._lyrics_dialog
        self.assertEqual(lyrics.folders, [(self.music / "Artist").resolve()])
        self.assertEqual(lyrics.top, self.music.resolve())
        self.wait(lambda: not lyrics.running)
        lyrics.close()
        album = next(i for i in self.app.db.physical_items("album") if i.album == "Album")
        self.app.select_item(album.id)
        self.root.update()
        self.assertTrue(self.app.liner_notes_btn.winfo_ismapped())
        self.app.liner_notes_btn.invoke()
        self.assertEqual(self.app._notes_editor.name, "Artist - Album")
        self.assertEqual(self.errors, [])

    def test_album_notes_beside_the_music_with_track_sections_and_backed_up_edits(self):
        self.dialog = AlbumDialog(self.app, self.album, "Artist", "Album")
        self.wait(lambda: not self.dialog.running)
        self.dialog.notes_btn.invoke()
        editor = self.app._notes_editor
        self.assertEqual(editor.target, self.album.resolve() / "notes.md")
        editor.insert_sections()
        self.wait(lambda: not editor.running)
        text = editor.text.get("1.0", "end")
        self.assertIn("## 1. Björk", text)
        self.assertIn("## 3. 03", text)
        editor.text.insert("1.0", "Recorded in one night.\n")
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno", return_value=True):
            editor.save_btn.invoke()
            self.wait(lambda: not editor.running)
        self.assertTrue((self.album / "notes.md").read_text().startswith("Recorded in one night."))
        self.assertIn("Saved.", editor.status.cget("text"))
        editor.text.insert("end", "Reissued later.\n")
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno", return_value=True):
            editor.save_btn.invoke()
            self.wait(lambda: not editor.running)
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno") as asked:
            editor.save_btn.invoke()
        asked.assert_not_called()
        self.assertEqual(editor.status.cget("text"), "No changes to save.")
        self.assertFalse(editor.dirty())
        backups = list((self.base / "Config/notes-backups").glob("*/notes.md"))
        self.assertEqual(len(backups), 1)
        self.assertNotIn("Reissued", backups[0].read_text())
        self.assertIn("Reissued later.", (self.album / "notes.md").read_text())
        (self.album / "notes.md").write_text("Changed elsewhere\n")
        editor.text.insert("end", "x")
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno", return_value=True):
            editor.save_btn.invoke()
            self.wait(lambda: not editor.running)
        self.assertIn("changed after it was opened", editor.status.cget("text"))
        self.assertEqual((self.album / "notes.md").read_text(), "Changed elsewhere\n")
        self.assertEqual(self.errors, [])

    def test_player_notes_tab_new_edit_and_remove(self):
        device, _ = make_player(self.base)
        (device / ".rockbox/config.cfg").write_text("liner notes: on\n")
        self.app.music_root_var.set(str(device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)
        self.app.player_tabs.set("notes", notify=True)
        self.wait(lambda: not self.app._player_content_loading)
        self.assertIn("0 page(s)", self.app.notes_note.cget("text"))
        self.assertIn("Liner notes are on", self.app.notes_note.cget("text"))
        self.app.new_notes_page()
        new = self.app._new_page_dialog
        new.name.set("Artist - Album")
        self.root.update()
        self.assertIn("/Notes/Albums/Artist - Album.md", new.where.cget("text"))
        new.open()
        editor = self.app._notes_editor
        editor.insert_sections()
        self.wait(lambda: not editor.running)
        self.assertIn("## 2. Track 2", editor.text.get("1.0", "end"), "found the album on the player")
        with patch("rockbox_manager.notes_dialog.messagebox.askyesno", return_value=True):
            editor.save_btn.invoke()
            self.wait(lambda: not editor.running)
        self.wait(lambda: not self.app._player_content_loading)
        self.wait(lambda: "/Notes/Albums/Artist - Album.md" in self.app.notes_tree.get_children())
        self.assertEqual(self.app.notes_tree.set("/Notes/Albums/Artist - Album.md", "status"), "Used by the player")
        editor.win.destroy()
        self.app.notes_tree.selection_set("/Notes/Albums/Artist - Album.md")
        self.app.edit_selected_notes()
        self.assertIn("## 1. Track 1", self.app._notes_editor.text.get("1.0", "end"))
        self.app._notes_editor.win.destroy()
        with patch("rockbox_manager.gui.messagebox.askyesno", return_value=True):
            self.app.remove_selected_content("notes")
            self.wait(lambda: not self.app.operation_lock.locked())
        self.wait(lambda: not self.app._player_content_loading)
        self.assertFalse((device / "Notes/Albums/Artist - Album.md").exists())
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
