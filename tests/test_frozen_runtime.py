"""Frozen builds: external programs keep their system library search paths on Linux, and a
double-clicked Windows command-line executable hands over to the windowed application."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import frozen_runtime as runtime
from rockbox_manager import launcher

ROOT = Path(__file__).resolve().parents[1]


class FrozenRuntimeTests(unittest.TestCase):
    def test_source_runs_leave_subprocess_environment_inheritance_unchanged(self):
        with patch.object(runtime.sys, "frozen", False, create=True), \
                patch.object(runtime.sys, "platform", "linux"):
            self.assertIsNone(runtime.external_environment())

    def test_frozen_linux_restores_user_library_path_without_changing_parent(self):
        values = {"LD_LIBRARY_PATH": "/bundle:/user/libs", "LD_LIBRARY_PATH_ORIG": "/user/libs", "PATH": "/bin"}
        with patch.dict(os.environ, values, clear=True), patch.object(runtime.sys, "frozen", True, create=True), \
                patch.object(runtime.sys, "platform", "linux"):
            env = runtime.external_environment()
            self.assertEqual(env["LD_LIBRARY_PATH"], "/user/libs")
            self.assertEqual(env["PATH"], "/bin")
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle:/user/libs")

    def test_frozen_linux_without_original_path_uses_system_libraries(self):
        with patch.dict(os.environ, {"LD_LIBRARY_PATH": "/bundle"}, clear=True), \
                patch.object(runtime.sys, "frozen", True, create=True), patch.object(runtime.sys, "platform", "linux"):
            self.assertNotIn("LD_LIBRARY_PATH", runtime.external_environment())
            self.assertEqual(os.environ["LD_LIBRARY_PATH"], "/bundle")


class WindowedHandoverTests(unittest.TestCase):
    """The Windows command-line executable opens the application without keeping a console window."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="rlm-handover-")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cli = self.folder / "rockbox-library-manager.exe"
        self.app = self.folder / runtime.WINDOWED_APP
        for path in (self.cli, self.app):
            path.write_bytes(b"MZ")
        self.started = []

    def popen(self, command, **kwargs):
        self.started.append((command, kwargs))

    def hand_over(self, consoles=1, executable=None, frozen=True, platform="win32", popen=None):
        with patch.object(runtime.sys, "frozen", frozen, create=True), patch.object(runtime.sys, "platform", platform):
            return runtime.open_windowed_app(str(executable or self.cli), lambda: consoles, popen or self.popen)

    def test_double_click_starts_the_windowed_application_as_a_separate_program(self):
        with patch.dict(os.environ, {"PATH": "C:\\Windows"}, clear=True):
            self.assertTrue(self.hand_over(consoles=1))
            self.assertNotIn("PYINSTALLER_RESET_ENVIRONMENT", os.environ)
        (command, kwargs), = self.started
        self.assertEqual(command, [str(self.app)])
        self.assertEqual(kwargs["cwd"], str(self.folder))
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertEqual(kwargs["env"]["PATH"], "C:\\Windows")
        for stream in ("stdin", "stdout", "stderr"):
            self.assertIs(kwargs[stream], subprocess.DEVNULL)
        self.assertEqual(kwargs["creationflags"], getattr(subprocess, "DETACHED_PROCESS", 0)
                         | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))

    def test_terminals_source_runs_and_other_systems_keep_the_command_line(self):
        self.assertFalse(self.hand_over(consoles=2), "started from Command Prompt or PowerShell")
        self.assertFalse(self.hand_over(consoles=0), "no console, or Windows gave no answer")
        self.assertFalse(self.hand_over(frozen=False), "a source run")
        self.assertFalse(self.hand_over(platform="darwin"))
        self.assertFalse(self.hand_over(executable=self.app), "the windowed application itself")
        self.app.unlink()
        self.assertFalse(self.hand_over(), "an incomplete folder opens the application here")
        self.assertEqual(self.started, [])

    def test_a_failed_start_opens_the_application_here(self):
        def refuse(command, **kwargs):
            raise OSError("blocked")
        self.assertFalse(self.hand_over(popen=refuse))

    def test_launcher_ends_after_the_hand_over_and_only_without_arguments(self):
        from rockbox_manager import gui
        with patch.object(runtime, "open_windowed_app", return_value=True) as hand_over, \
                patch.object(gui, "main", return_value=7) as app:
            self.assertEqual(launcher.main([]), 0)
            app.assert_not_called()
            self.assertEqual(launcher.main(["gui"]), 7, "an explicit gui command opens the application here")
            with patch("builtins.print"):
                self.assertEqual(launcher.main(["--version"]), 0)
        hand_over.assert_called_once_with()
        with patch.object(runtime, "open_windowed_app", return_value=False), \
                patch.object(gui, "main", return_value=0) as app:
            self.assertEqual(launcher.main([]), 0)
            app.assert_called_once_with()

    def test_console_count_is_zero_without_a_windows_console(self):
        if sys.platform != "win32":
            self.assertEqual(runtime.console_process_count(), 0)

    @unittest.skipUnless(sys.platform == "win32", "Windows consoles")
    @unittest.skipIf(sys.prefix != sys.base_prefix, "a virtual environment's python.exe starts a second process")
    def test_a_console_of_its_own_has_one_process_on_windows(self):
        hidden = subprocess.STARTUPINFO()
        hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        hidden.wShowWindow = 0  # SW_HIDE
        code = "from rockbox_manager import frozen_runtime as r; print(r.console_process_count())"
        completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                                   timeout=60, creationflags=subprocess.CREATE_NEW_CONSOLE, startupinfo=hidden)
        self.assertEqual((completed.returncode, completed.stdout.strip()), (0, "1"), completed.stderr)
