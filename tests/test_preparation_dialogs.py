"""Real Tk controls, worker coordination, reviewed exports and guest suggestions."""
import threading
import unittest
from unittest.mock import patch

from mutagen.flac import FLAC

from rockbox_manager import podbox_tools as pb
from rockbox_manager.album_dialog import AlbumDialog
import test_album_dialog as album_tests
from test_podbox_tools import make_player


class PreparationDialogTests(unittest.TestCase):
    setUp = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait

    def cleanup(self):
        if self.dialog is not None:
            self.wait(lambda: not self.dialog.running)
        album_tests.AlbumDialogTests.cleanup(self)

    def test_podbox_button_background_preview_review_and_apply(self):
        self.app.open_podbox_tools()
        self.dialog = self.app._podbox_dialog
        self.assertIn("disabled", self.dialog.apply_btn.state())
        device, work = self.base / "Player", self.base / "Preview"
        work.mkdir()
        self.dialog.device_var.set(str(device))
        plan = pb.PodBoxPlan(device, "update", work, {}, {"database/new.tcd": {"size": 1}}, {}, {}, 0,
                             "1 tracks: 1 new, 0 changed, 0 gone.", ["database/new.tcd"])
        threads = []
        def preview(*args, **kwargs):
            threads.append(threading.get_ident())
            return plan
        with patch.object(pb, "preview", side_effect=preview):
            self.dialog.preview_btn.invoke()
            self.wait(lambda: not self.dialog.running)
        self.assertNotEqual(threads[0], threading.get_ident())
        self.assertNotIn("disabled", self.dialog.apply_btn.state())
        self.assertIn("Add: database/new.tcd", self.dialog.text.get("1.0", "end"))
        with patch.object(pb, "inspect_player", return_value="Fixture player"), \
                patch("rockbox_manager.podbox_dialog.messagebox.showinfo") as info:
            self.dialog.inspect_btn.invoke()
            self.wait(lambda: not self.dialog.running)
            info.assert_called_once()
        self.assertIs(self.dialog.plan, plan)
        self.assertTrue(self.dialog.apply_btn.instate(["!disabled"]))
        self.assertIn("Add: database/new.tcd", self.dialog.text.get("1.0", "end"))
        with patch("rockbox_manager.podbox_dialog.messagebox.askyesno", return_value=True), \
                patch.object(pb, "apply", return_value=self.base / "Verified backup") as apply:
            self.dialog.apply_btn.invoke()
            self.wait(lambda: not self.dialog.running)
            apply.assert_called_once_with(plan, self.dialog.backups)
        self.assertIsNone(self.dialog.plan)
        self.assertFalse(self.app.operation_lock.locked())

    def test_preview_cancellation_blocks_close_until_worker_finishes(self):
        self.app.open_podbox_tools()
        self.dialog = self.app._podbox_dialog
        self.dialog.device_var.set(str(self.base / "Player"))
        entered = threading.Event()
        def preview(*args, cancel, **kwargs):
            entered.set()
            cancel.wait(3)
            raise pb.PodBoxError("Preview cancelled; player unchanged.")
        with patch.object(pb, "preview", side_effect=preview), \
                patch("rockbox_manager.podbox_dialog.messagebox.showinfo") as info:
            self.dialog.preview_btn.invoke()
            self.assertTrue(entered.wait(2))
            self.dialog.close()
            info.assert_called_once()
            self.assertTrue(self.dialog.alive())
            self.dialog.cancel_btn.invoke()
            self.wait(lambda: not self.dialog.running)
        self.assertIn("cancelled", self.dialog.text.get("1.0", "end"))
        self.assertFalse(self.app.operation_lock.locked())

    def test_sidebar_inspection_reports_selected_player_without_starting_a_preview(self):
        device, _ = make_player(self.base)
        self.app.music_root_var.set(str(device / "Music"))
        before = pb.manifest(device)
        self.app.nav_player.command()
        self.assertEqual(self.app.view, "player")
        self.assertTrue(self.app.nav_player.active)
        self.root.update()
        self.assertEqual(len({button.winfo_width() for button in self.app.player_buttons}), 1)
        actions = {str(button.cget("text")): button for button in self.app.player_buttons}
        actions["PodBox preparation…"].invoke()
        self.dialog = self.app._podbox_dialog
        self.assertEqual(self.dialog.device_var.get(), str(device.resolve()))
        with patch.object(pb, "preview", side_effect=AssertionError("Inspection must not start an engine")):
            self.dialog.inspect_btn.invoke()
            self.assertTrue(all(button.instate(["disabled"]) for button in actions.values()))
            self.wait(lambda: not self.dialog.running)
        self.assertTrue(all(button.instate(["!disabled"]) for button in actions.values()))
        report = self.dialog.text.get("1.0", "end")
        self.assertIn("iPod Video", report)
        self.assertIn("library layout: 5", report)
        self.assertIn("PodBox database master: Absent", report)
        self.assertTrue(self.dialog.apply_btn.instate(["disabled"]))
        self.assertEqual(before, pb.manifest(device))
        self.dialog.device_var.set("")
        self.dialog.inspect_btn.invoke()
        self.assertNotIn("iPod Video", self.dialog.text.get("1.0", "end"))
        self.assertIn("Choose the player root", self.dialog.status.cget("text"))

    def test_player_hub_shows_detected_player_storage_backups_and_warnings(self):
        device, _ = make_player(self.base)
        user = device / ".rockbox/library/user"
        user.mkdir(parents=True, exist_ok=True)
        (user / "player_name.txt").write_text("Wilf's iPod\n", encoding="utf-8")
        (self.base / "Config/podbox-library-backups/20261128-101500-0123abcd").mkdir(parents=True)
        self.app.music_root_var.set(str(device / "Music"))
        self.app.set_view("player")
        self.wait(lambda: not self.app._player_refreshing)
        self.assertIn("Wilf's iPod", self.app.player_summary.cget("text"))
        self.assertIn("iPod Video", self.app.player_summary.cget("text"))
        self.assertIn("free of", self.app.player_capacity_label.cget("text"))
        details = self.app.player_details.cget("text")
        self.assertIn("2026-11-28 10:15", details)
        self.assertIn("supported by PodBox preparation", details)
        self.assertFalse(self.app.player_warning.winfo_manager())
        (device / ".rockbox" / pb.JOURNAL).touch()
        self.app.refresh_player()
        self.wait(lambda: not self.app._player_refreshing)
        self.assertIn("interrupted installation", self.app.player_warning.cget("text"))
        self.app.music_root_var.set("")
        self.app.refresh_player()
        self.wait(lambda: not self.app._player_refreshing)
        self.assertEqual(self.app.player_summary.cget("text"), "No music folder selected")

    def test_settings_hold_settings_and_menus_reach_every_tool(self):
        def texts(widget):
            for child in widget.winfo_children():
                try:
                    yield str(child.cget("text"))
                except Exception:
                    pass
                yield from texts(child)
        settings = set(texts(self.app.settings_view))
        for launcher in ("Rockbox preparation tools…", "EQ Refit…", "Listening history and statistics…",
                         "Check audio integrity…", "Scan and prepare…", "Rockbox database…"):
            self.assertNotIn(launcher, settings)
        self.assertIn("Open log folder", settings)
        labels = {self.app.player_menu.entrycget(i, "label") for i in range(self.app.player_menu.index("end") + 1)
                  if self.app.player_menu.type(i) == "command"}
        self.assertTrue({"PodBox preparation…", "Rockbox database…", "Prepare media…", "EQ Refit…",
                         "Listening history…", "Audio integrity…"} <= labels)
        self.app.show_shortcuts()
        shortcuts = set(texts(self.app._shortcuts_window))
        self.assertIn("Scan the library", shortcuts)
        self.app._shortcuts_window.destroy()
        self.assertNotIn("first_run_done", self.app.config)
        self.app.show_welcome()
        get_started = [w for w in self.app._welcome_window.winfo_children()
                       if w.winfo_class() == "TButton" and w.cget("text") == "Get started"]
        get_started[0].invoke()
        self.assertTrue(self.app.config["first_run_done"])
        self.assertFalse(self.app._welcome_window.winfo_exists())

    def test_eq_real_fit_plot_export_and_busy_retry(self):
        self.app.open_eq_refit()
        self.dialog = self.app._eq_dialog
        preset = self.base / "eq.cfg"
        original = "# note\neq precut: 80\neq low shelf filter: 60, 7, 50\neq peak filter 1: 250, 10, 20\neq high shelf filter: 14000, 7, -40\n"
        preset.write_text(original)
        self.dialog.path.set(str(preset))
        self.dialog.bands.set("2")
        self.dialog.tolerance.set("2.0")
        self.app.operation_lock.acquire()
        self.dialog.preview_btn.invoke()
        self.assertFalse(self.dialog.running)
        self.assertIn("Another operation", self.dialog.status.cget("text"))
        self.app.operation_lock.release()
        self.dialog.preview_btn.invoke()
        self.wait(lambda: not self.dialog.running)
        self.assertLess(self.dialog.plan.after, self.dialog.plan.before)
        self.assertTrue(self.dialog.canvas.find_all())
        destination = self.base / "refit.cfg"
        with patch("rockbox_manager.eq_dialog.filedialog.asksaveasfilename", return_value=str(destination)):
            self.dialog.export_btn.invoke()
        self.assertTrue(destination.is_file())
        self.assertEqual(preset.read_text(), original)
        self.dialog.tolerance.set("0.5")
        self.assertIsNone(self.dialog.plan)
        self.assertIn("disabled", self.dialog.export_btn.state())

    def test_guest_filter_and_notes_are_readonly(self):
        path = self.album / "01.flac"
        audio = FLAC(path)
        audio["title"] = ["Song (feat. Guest One)"]
        audio.save()
        before = path.read_bytes()
        self.dialog = AlbumDialog(self.app, self.album, "Artist", "Album")
        self.wait(lambda: not self.dialog.running)
        self.dialog.filter_var.set("Guest credits")
        children = self.dialog.tree.get_children()
        self.assertEqual(len(children), 1)
        self.dialog.tree.selection_set(children[0])
        self.root.update()
        self.assertIn("Suggested guest credits: Guest One", self.dialog.notes.get("1.0", "end"))
        self.assertIn("No tags are changed", self.dialog.notes.get("1.0", "end"))
        self.assertEqual(path.read_bytes(), before)
