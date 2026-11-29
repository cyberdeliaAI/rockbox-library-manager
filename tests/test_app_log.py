"""Private rotating diagnostics log, credential masking and last-resort exception hooks."""
import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import app_log
import test_album_dialog as album_tests


class AppLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rlm-log-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.addCleanup(app_log.shutdown)
        hooks = sys.excepthook, threading.excepthook
        self.addCleanup(lambda: (setattr(sys, "excepthook", hooks[0]), setattr(threading, "excepthook", hooks[1])))

    def read(self):
        for handler in app_log.logger.handlers:
            handler.flush()
        return (app_log.log_directory(self.base) / app_log.LOG_FILENAME).read_text(encoding="utf-8")

    def test_private_idempotent_log_masks_credentials_and_rotates(self):
        path = app_log.setup(self.base)
        self.assertEqual(app_log.setup(self.base), path)
        self.assertEqual(len(app_log.logger.handlers), 1)
        app_log.info("api_key=abc123 token: 'tok-9' Authorization: Bearer sekret password=hunter2 artist=Björk")
        text = self.read()
        for secret in ("abc123", "tok-9", "sekret", "hunter2"):
            self.assertNotIn(secret, text)
        self.assertIn("artist=Björk", text)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        for _ in range(app_log.MAX_BYTES // 400 + 10):
            app_log.info("x" * 400)
        rotated = path.with_name(app_log.LOG_FILENAME + ".1")
        self.assertTrue(rotated.is_file())
        self.assertLessEqual(path.stat().st_size, app_log.MAX_BYTES)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(rotated.stat().st_mode), 0o600)

    def test_symlinked_log_location_is_refused(self):
        if os.name == "nt":
            self.skipTest("Symlinks need extra privileges on Windows")
        target = self.base / "elsewhere"
        target.mkdir()
        (self.base / "logs").symlink_to(target, target_is_directory=True)
        with self.assertRaises(OSError):
            app_log.setup(self.base)

    def test_uncaught_main_and_worker_exceptions_are_logged_and_reported(self):
        app_log.setup(self.base)
        seen = []
        with patch.object(sys, "excepthook", lambda *args: None), \
                patch.object(threading, "excepthook", lambda args: None):
            app_log.install_hooks(seen.append)
            try:
                raise ValueError("main failure password=hunter2")
            except ValueError:
                sys.excepthook(*sys.exc_info())
            worker = threading.Thread(target=lambda: 1 / 0, name="worker-x")
            worker.start()
            worker.join()
        text = self.read()
        self.assertIn("Traceback", text)
        self.assertIn("ZeroDivisionError", text)
        self.assertIn("worker-x", text)
        self.assertNotIn("hunter2", text)
        self.assertEqual(len(seen), 2)
        self.assertTrue(seen[0].startswith("ValueError: main failure"))
        self.assertNotIn("hunter2", seen[0])


class AppLogDialogTests(unittest.TestCase):
    setUp = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait
    cleanup = album_tests.AlbumDialogTests.cleanup

    def test_callback_errors_are_logged_once_with_a_dialog_then_as_toasts(self):
        app_log.setup(self.base / "Config")
        self.addCleanup(app_log.shutdown)
        with patch("rockbox_manager.gui.messagebox.askyesno", return_value=True) as ask, \
                patch("rockbox_manager.gui.open_in_file_manager") as opened, \
                patch.object(self.app.toast, "show") as toast:
            for _ in range(2):
                try:
                    raise RuntimeError("callback broke")
                except RuntimeError:
                    self.app.report_callback_exception(*sys.exc_info())
            ask.assert_called_once()
            opened.assert_called_once_with(app_log.log_directory(self.base / "Config"))
            toast.assert_called_once()
        for handler in app_log.logger.handlers:
            handler.flush()
        text = (app_log.log_directory(self.base / "Config") / app_log.LOG_FILENAME).read_text(encoding="utf-8")
        self.assertEqual(text.count("RuntimeError: callback broke"), 4)  # traceback + activity line, twice
        self.assertTrue(self.app.open_log_btn.winfo_exists())


if __name__ == "__main__":
    unittest.main()
