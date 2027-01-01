"""Real Tk add, list, remove and catalogue flows against a temporary player."""
import json
import threading
import tkinter as tk
import unittest
from tkinter import ttk
from unittest.mock import patch

from rockbox_manager import player_content as pc
from rockbox_manager import sync
import test_album_dialog as album_tests
from test_ebooks import EPUB2, EPUB2_FILES, write_epub
from test_pbg import RED, GREEN, BACK, build, hand_packed_logo, logo_chunk, palettes
from test_player_content import tagged
from test_podbox_tools import make_player


class ContentDialogTests(unittest.TestCase):
    setUp_app = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def setUp(self):
        self.setUp_app()
        self.device, _ = make_player(self.base)
        self.app.music_root_var.set(str(self.device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)
        local = self.base / "Local"
        tagged(local / "Album/01.flac", artist="Band", albumartist="Band", album="Record", title="One")
        self.game = local / "cave.pbg"
        self.game.write_bytes(build((b"PALS", palettes(BACK, RED, GREEN)), (b"LOGO", logo_chunk(hand_packed_logo()))))
        self.book = write_epub(local / "dune.epub", EPUB2, EPUB2_FILES)
        self.album = local / "Album"

    def cleanup(self):
        for name in ("_add_content_dialog", "_game_catalog", "_people_dialog", "_sync_dialog"):
            dialog = getattr(self.app, name, None)
            if dialog is not None:
                self.wait(lambda: not dialog.running)
                if dialog.alive():
                    dialog.win.destroy()
        album_tests.AlbumDialogTests.cleanup(self)

    def test_review_copy_list_remove_and_back_up_saves(self):
        self.app.open_add_content([self.album, self.game, self.book])
        dialog = self.app._add_content_dialog
        self.wait(lambda: not dialog.running)
        self.assertEqual(len(dialog.tree.get_children()), 3)
        self.assertIn("1 album · 1 game · 1 e-book", dialog.summary.cget("text"))
        self.assertTrue(dialog.copy_btn.instate(["!disabled"]))
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=True):
            dialog.copy_btn.invoke()
            self.assertTrue(self.app.operation_lock.locked() or not dialog.running)
            self.wait(lambda: not dialog.running)
        self.assertIn("Copied 3 files", dialog.summary.cget("text"))
        self.assertTrue((self.device / "Music/Band/Record/01.flac").is_file())
        self.assertFalse(self.app.operation_lock.locked())
        self.app.player_tabs.set("games", notify=True)
        self.wait(lambda: not self.app._player_content_loading)
        self.assertEqual(self.app.games_tree.get_children(), ("/Games/Cave Run.pbg",))
        self.assertTrue(self.app.games_tree.item("/Games/Cave Run.pbg", "image"))
        self.assertEqual(self.app.books_tree.get_children(), ("/Books/Frank Herbert/Dune.epub",))
        saves = self.device / ".rockbox/games/saves"
        saves.mkdir(parents=True)
        (saves / "3f9a0c1d2e4b5a67.sav").write_bytes(b"PBGS")
        self.app.games_tree.selection_set("/Games/Cave Run.pbg")
        with patch("rockbox_manager.gui.messagebox.showinfo") as info, \
                patch("rockbox_manager.gui.open_in_file_manager"):
            self.app.backup_selected_saves()
            self.wait(lambda: not self.app.operation_lock.locked())
            self.root.update()
            info.assert_called_once()
        self.app.books_tree.selection_set("/Books/Frank Herbert/Dune.epub")
        with patch("rockbox_manager.gui.messagebox.askyesno", return_value=True):
            self.app.remove_selected_content("books")
            self.wait(lambda: not self.app.operation_lock.locked())
        self.wait(lambda: not self.app._player_content_loading)
        self.assertFalse((self.device / "Books/Frank Herbert/Dune.epub").exists())
        self.assertEqual(self.app.books_tree.get_children(), ())

    def test_lists_from_another_player_are_discarded_and_never_used_for_removal(self):
        self.app.player_tabs.set("books", notify=True)
        self.wait(lambda: not self.app._player_content_loading)
        other, _ = make_player(self.base / "Other")
        stale = pc.ContentIndex(other, [], [pc.BookEntry("/Books/A/B.epub", 1)], [])
        (self.device / "Books/A").mkdir(parents=True)
        (self.device / "Books/A/B.epub").write_bytes(b"keep me")
        self.app._show_player_content((stale, {}))
        self.wait(lambda: not self.app._player_content_loading)
        self.assertNotEqual(self.app.player_content.device, other)
        self.app.player_content = stale
        if not self.app.books_tree.exists("/Books/A/B.epub"):
            self.app.books_tree.insert("", "end", iid="/Books/A/B.epub", values=("B",) * 6)
        self.app.books_tree.selection_set("/Books/A/B.epub")
        with patch("rockbox_manager.gui.messagebox.askyesno", return_value=True) as ask:
            self.app.remove_selected_content("books")
        ask.assert_not_called()
        self.assertEqual((self.device / "Books/A/B.epub").read_bytes(), b"keep me")

    def test_people_pictures_lists_missing_people_and_fetches_after_confirmation(self):
        tagged(self.device / "Music/X/1.flac", artist="Band", albumartist="Band", title="Song (feat. Ann Vey)")
        self.app.open_people_pictures()
        dialog = self.app._people_dialog
        self.wait(lambda: not dialog.running)
        self.assertEqual([dialog.tree.set(i, "name") for i in dialog.tree.get_children()], ["Ann Vey"])
        self.assertTrue(dialog.fetch_btn.instate(["!disabled"]))
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=True), \
                patch("rockbox_manager.people_art.fetch_pictures", return_value={"Ann Vey": "Saved from Deezer."}) as fetch:
            dialog.fetch_btn.invoke()
            self.wait(lambda: not dialog.running)
            self.wait(lambda: not dialog.running)
        self.assertEqual(fetch.call_args.args[1], ["Ann Vey"])
        self.assertFalse(self.app.operation_lock.locked())

    def test_sync_selects_reviews_and_copies_and_lists_the_synced_playlist(self):
        library = self.base / "Library"
        tagged(library / "Band/Record/01.flac", artist="Band", albumartist="Band", album="Record", title="One")
        tagged(library / "Band/Live/01.flac", artist="Band", albumartist="Band", album="Live", title="Live one")
        (library / "Mix.m3u8").write_text("Band/Live/01.flac\n", encoding="utf-8")
        self.app.config["sync_source"] = str(library)
        self.app.open_sync()
        dialog = self.app._sync_dialog
        self.wait(lambda: not dialog.running)
        self.assertEqual(dialog.music_tree.get_children(), ("artist:Band",))
        self.assertFalse(dialog.sync_btn.instate(["!disabled"]))
        dialog.toggle(dialog.music_tree, "album:Band/Record")
        dialog.toggle(dialog.playlist_tree, "playlist:Mix.m3u8")
        self.assertTrue(dialog.music_tree.item("album:Band/Record", "text").startswith(dialog.ON))
        self.assertTrue(dialog.music_tree.item("artist:Band", "text").startswith("◩"))
        dialog.review_btn.invoke()
        self.assertTrue(dialog.library_entry.instate(["disabled"]))
        self.assertTrue(all(option.instate(["disabled"]) for option in dialog.options))
        self.wait(lambda: not dialog.running)
        players = {dialog.changes.set(i, "player") for i in dialog.changes.get_children()}
        self.assertEqual(players, {"/Music/Band/Record/01.flac", "/Music/Band/Live/01.flac", "/Playlists/Mix.m3u8"})
        self.assertIn("3 to add", dialog.summary.cget("text"))
        dialog.library_entry.insert("end", "-different")
        self.assertIsNone(dialog.plan)
        self.assertTrue(dialog.sync_btn.instate(["disabled"]))
        self.assertFalse(dialog.changes.get_children())
        dialog.library_var.set(str(library))
        dialog.load_btn.invoke()
        self.wait(lambda: not dialog.running)
        dialog.review_btn.invoke()
        self.wait(lambda: not dialog.running)
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=True):
            dialog.sync_btn.invoke()
            self.wait(lambda: not dialog.running)
        self.assertIn("Synced: 3 added", dialog.summary.cget("text"))
        self.assertTrue((self.device / "Playlists/Mix.m3u8").is_file())
        self.assertFalse(self.app.operation_lock.locked())
        self.app.player_tabs.set("playlists", notify=True)
        self.wait(lambda: not self.app._player_content_loading)
        self.wait(lambda: not self.app._player_content_loading)
        row = self.app.playlists_tree.item("/Playlists/Mix.m3u8", "values")
        self.assertEqual((str(row[1]), str(row[2])), ("1", "0"))
        self.assertIn("kept up to date by Sync", row[3])

    def test_sync_pages_all_removals_and_exports_the_full_review_even_when_filtered(self):
        cancel = threading.Event()
        cancel.set()
        sync.apply_sync(sync.plan_sync(self.device, self.music, sync.Selection()), cancel=cancel)
        self.app.open_sync()
        dialog = self.app._sync_dialog
        self.wait(lambda: not dialog.running)
        self.assertIn("Last completed sync: never", dialog.history.get())
        self.assertIn("Last attempt: cancelled", dialog.history.get())
        actions = [sync.Action("remove", f"/Music/{i:05d}/track.flac", size=10) for i in range(5001)]
        actions.append(sync.Action("add", "/Music/Added.flac", size=12))
        plan = sync.SyncPlan(self.device, self.music, sync.Selection(remove_unselected=True),
                             actions, 10**9, {"files": {}}, [])
        dialog.reviewed(plan)
        dialog.win.geometry("860x600")
        self.root.update()
        self.assertTrue(dialog.summary.winfo_ismapped())
        self.assertTrue(dialog.status.winfo_ismapped())
        self.assertTrue(dialog.changes.winfo_ismapped())
        self.assertIn("5,002", dialog.page_label.cget("text"))
        self.assertEqual(len(dialog.changes.get_children()), dialog.PAGE_SIZE)
        dialog.filter_btn.invoke()
        self.assertTrue(dialog.removals_only.get())
        self.assertFalse(dialog.remove_var.get(), "the display filter does not switch on deletion")
        self.assertIn("5,001", dialog.page_label.cget("text"))
        for _ in range(5000 // dialog.PAGE_SIZE):
            dialog.next_btn.invoke()
        self.assertTrue(dialog.next_btn.instate(["disabled"]))
        last, = dialog.changes.get_children()
        dialog.changes.selection_set(last)
        self.root.update()
        self.assertEqual(dialog.detail.get(), "/Music/05000/track.flac")
        self.assertIn("5001 to remove", dialog.summary.cget("text"))
        path = self.base / "review.json"
        with patch("rockbox_manager.content_dialog.filedialog.asksaveasfilename", return_value=str(path)):
            dialog.export_btn.invoke()
            self.wait(lambda: not dialog.running)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data["actions"]), 5002)
        self.assertEqual(data["actions"][-1]["kind"], "add")
        self.assertEqual(data["actions"][-2]["player"], dialog.detail.get())
        with patch("rockbox_manager.content_dialog.messagebox.askyesno", return_value=False) as confirm:
            dialog.sync_btn.invoke()
        self.assertIn("5001 file(s)", confirm.call_args.args[1])
        self.assertIn("1 to add", confirm.call_args.args[1])
        dialog.previous_btn.invoke()
        self.assertTrue(dialog.next_btn.instate(["!disabled"]))
        dialog.library_var.set(str(self.base / "Other"))
        self.assertFalse(dialog.removals_only.get())
        self.assertTrue(dialog.export_btn.instate(["disabled"]))
        self.assertTrue(dialog.next_btn.instate(["disabled"]))

    def test_repeated_playlist_review_can_be_closed_without_defaulting_to_a_choice(self):
        library = self.album.parent
        mix = library / "Mix.m3u8"
        mix.write_text("Album/01.flac\nAlbum/01.flac\n", encoding="utf-8")
        sync.apply_sync(sync.plan_sync(self.device, library, sync.Selection(playlists={mix.name})))
        player = self.device / "Playlists/Mix.m3u8"
        player.write_text("/Music/Band/Record/01.flac\n", encoding="utf-8")
        mix.write_text("Album/01.flac\n" * 3, encoding="utf-8")
        self.app.open_sync()
        dialog = self.app._sync_dialog
        self.wait(lambda: not dialog.running)
        dialog.review_btn.invoke()
        self.wait(lambda: not dialog.running)
        self.assertTrue(dialog.sync_btn.instate(["disabled"]))
        self.assertTrue(dialog.choice_btn.winfo_ismapped())
        dialog.choice_btn.invoke()
        self.root.update()
        dialog.win.grab_current().destroy()
        self.assertTrue(dialog.sync_btn.instate(["disabled"]))
        dialog.choice_btn.invoke()
        self.root.update()
        window = dialog.win.grab_current()
        tabs, = [w for w in window.winfo_children() if isinstance(w, ttk.Notebook)]
        self.assertEqual([tabs.tab(i, "text") for i in range(3)], ["Merged (2)", "Player (1)", "Computer (3)"])
        tab = tabs.nametowidget(tabs.select())
        preview, = [w for frame in tab.winfo_children() for w in frame.winfo_children() if isinstance(w, tk.Text)]
        self.assertEqual(preview.get("1.0", "end").count("/Music/Band/Record/01.flac"), 2)
        button, = [w for w in tab.winfo_children() if isinstance(w, ttk.Button)]
        button.invoke()
        self.assertTrue(dialog.sync_btn.instate(["!disabled"]))
        self.assertFalse(dialog.plan.of("choose"))
        self.assertTrue(dialog.plan.of("merge"))
        self.assertEqual(player.read_text(encoding="utf-8").count("01.flac"), 1)

    def test_catalogue_downloads_are_reviewed_before_copying(self):
        asset = {"name": "cave.pbg", "size": self.game.stat().st_size, "sha256": "0" * 64}
        with patch.object(pc, "game_catalog", return_value=("v1.4", [asset])), \
                patch.object(pc, "download_game", return_value=self.game) as download:
            self.app.open_game_catalog()
            catalog = self.app._game_catalog
            self.wait(lambda: not catalog.running)
            self.assertEqual(len(catalog.tree.get_children()), 1)
            catalog.tree.selection_set("0")
            catalog.download_btn.invoke()
            self.wait(lambda: not catalog.running)
        download.assert_called_once()
        dialog = self.app._add_content_dialog
        self.wait(lambda: not dialog.running)
        self.assertEqual(len(dialog.tree.get_children()), 1)
        self.assertFalse(list(self.device.rglob("*.pbg")), "nothing is copied before review")


if __name__ == "__main__":
    unittest.main()
