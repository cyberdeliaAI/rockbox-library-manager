"""Verified update downloads, Mac staging checks and the explicit install flow; no network."""
import hashlib
import json
import plistlib
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import self_update as su
from rockbox_manager import updates
import test_album_dialog as album_tests

PAYLOAD = b"verified update bytes" * 1000
NAME = "rockbox-library-manager-v2.0.0-macos-arm64.zip"
ASSET = {"name": NAME, "size": len(PAYLOAD), "sha256": hashlib.sha256(PAYLOAD).hexdigest()}


class Response:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code, self.body, self.headers = status, body, headers or {}

    def iter_content(self, size):
        for i in range(0, len(self.body), 4096):
            yield self.body[i:i + 4096]

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Session:
    def __init__(self, responses):
        self.responses, self.urls, self.trust_env = list(responses), [], True

    def get(self, url, **kwargs):
        assert kwargs["allow_redirects"] is False and kwargs["stream"] is True
        self.urls.append(url)
        return self.responses.pop(0)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)

    def fetch(self, *responses, asset=ASSET, cancel=None):
        session = Session(responses)
        path = su.download("2.0.0", asset, self.folder, cancel=cancel, session_factory=lambda: session)
        return path, session

    def test_fixed_url_github_redirect_and_digest_are_required(self):
        path, session = self.fetch(
            Response(302, headers={"Location": "https://release-assets.githubusercontent.com/x?sig=1"}),
            Response(200, PAYLOAD, {"Content-Length": str(len(PAYLOAD))}))
        self.assertEqual(path.read_bytes(), PAYLOAD)
        self.assertEqual(session.urls[0], updates.RELEASE_DOWNLOAD + "2.0.0/" + NAME)
        self.assertFalse(session.trust_env)
        self.assertEqual([p.name for p in self.folder.iterdir()], [NAME])

    def test_untrusted_or_mismatched_downloads_are_never_kept(self):
        cancelled = threading.Event()
        cancelled.set()
        cases = [
            ((Response(302, headers={"Location": "https://evil.example/x.zip"}),), {}, "outside GitHub"),
            ((Response(302, headers={"Location": "http://objects.githubusercontent.com/x"}),), {}, "outside GitHub"),
            ((Response(200, PAYLOAD[:-1] + b"!"),), {}, "SHA-256"),
            ((Response(200, PAYLOAD + b"more"),), {}, "larger"),
            ((Response(200, PAYLOAD, {"Content-Length": "5"}),), {}, "size"),
            ((Response(404),), {}, "HTTP 404"),
            ((Response(200, PAYLOAD),), {"cancel": cancelled}, "cancelled"),
            ((), {"asset": {**ASSET, "sha256": "x"}}, "verifiable"),
        ]
        for responses, kwargs, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(su.UpdateError, message):
                self.fetch(*responses, **kwargs)
            self.assertEqual(list(self.folder.iterdir()), [])


class MacStagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.current = self.base / "Applications" / su.APP_BUNDLE
        self.current.mkdir(parents=True)
        self.teams = {"current": "ABCDE12345", "new": "ABCDE12345"}
        self.failing, self.version = set(), "2.0.0"

    def run_tool(self, args, **kwargs):
        tool = args[0]
        if tool == "ditto":
            app = Path(args[-1]) / su.APP_BUNDLE
            (app / "Contents").mkdir(parents=True)
            with (app / "Contents/Info.plist").open("wb") as fp:
                plistlib.dump({"CFBundleShortVersionString": self.version}, fp)
        if tool == "codesign" and "--display" in args:
            team = self.teams["current" if Path(args[-1]) == self.current else "new"]
            detail = ("Authority=Developer ID Application: Example (X)\nTeamIdentifier=" + team + "\n") if team else ""
            return subprocess.CompletedProcess(args, 0, "", detail)
        return subprocess.CompletedProcess(args, 1 if tool in self.failing else 0, "", "")

    def stage(self):
        return su.stage_macos(self.base / "u.zip", self.base / "stage", "2.0.0", self.current, run=self.run_tool)

    def test_same_team_gatekeeper_and_version_are_required(self):
        self.assertEqual(self.stage(), self.base / "stage" / su.APP_BUNDLE)
        for change, message in ((lambda: self.teams.update(new="ZZZZZ99999"), "same Developer ID"),
                                (lambda: self.teams.update(current=None), "not signed"),
                                (lambda: self.failing.add("spctl"), "Gatekeeper"),
                                (lambda: setattr(self, "version", "1.9.9"), "reports version"),
                                (lambda: self.failing.add("ditto"), "extracted")):
            self.setUp()
            change()
            with self.subTest(message=message), self.assertRaisesRegex(su.UpdateError, message):
                self.stage()

    def test_swap_script_quotes_paths_waits_and_rolls_back(self):
        current = Path("/Applications/It's \"odd\".app")
        script = su.swap_script(current, Path("/tmp/stage dir/new.app"), 4242)
        self.assertIn("kill -0 4242", script)
        self.assertIn(shlex.quote(str(current)), script)
        self.assertIn("else mv", script)
        if sys.platform != "win32":
            completed = subprocess.run(["/bin/sh", "-n"], input=script, text=True)
            self.assertEqual(completed.returncode, 0)

    def test_homebrew_upgrade_must_install_the_released_version(self):
        def brew(installed):
            def run(args, **kwargs):
                out = json.dumps({"casks": [{"installed": installed}]}) if "info" in args else ""
                return subprocess.CompletedProcess(args, 0, out, "")
            return run
        with patch.object(su, "brew_executable", return_value="/opt/homebrew/bin/brew"):
            su.homebrew_upgrade("2.0.0", run=brew("2.0.0"))
            with self.assertRaisesRegex(su.UpdateError, "did not install 2.0.0"):
                su.homebrew_upgrade("2.0.0", run=brew("1.6.0"))
        with patch.object(su, "brew_executable", return_value=None), self.assertRaisesRegex(su.UpdateError, "not found"):
            su.homebrew_upgrade("2.0.0")

    def test_routes(self):
        self.assertEqual(su.install_route(), "source")
        with patch.object(su.sys, "frozen", True, create=True), patch.object(su.sys, "platform", "win32"):
            self.assertEqual(su.install_route(), "manual")
        with patch.object(su.sys, "frozen", True, create=True), patch.object(su.sys, "platform", "darwin"), \
                patch.object(su, "running_app_bundle", return_value=self.current):
            with patch.object(su, "homebrew_cask_dir", return_value=None):
                self.assertEqual(su.install_route(), "macos-app")
            with patch.object(su, "homebrew_cask_dir", return_value=self.base):
                self.assertEqual(su.install_route(), "homebrew")


class UpdateDialogTests(unittest.TestCase):
    setUp = album_tests.AlbumDialogTests.setUp
    wait = album_tests.AlbumDialogTests.wait
    cleanup = album_tests.AlbumDialogTests.cleanup

    def test_notes_and_a_manual_verified_download_are_offered_only_when_ready(self):
        result = {"current": "1.0.0", "latest": "2.0.0", "available": True, "notes": "Fixed things.\n- More",
                  "name": "Rockbox Library Manager 2.0.0", "published_at": "2026-11-28T10:00:00Z", "asset": ASSET,
                  "checked_at": 0, "error": ""}
        with patch("rockbox_manager.self_update.install_route", return_value="manual"):
            self.app._show_update_result({**result, "asset": None})
            self.assertFalse(self.app.update_install_btn.winfo_manager())
            self.app._show_update_result(result)
        self.assertTrue(self.app.update_install_btn.winfo_manager())
        self.assertTrue(self.app.update_notes_btn.instate(["!disabled"]))
        self.app.update_notes_btn.invoke()
        notes = self.app._release_notes_window
        self.assertIn("2026-11-28", " ".join(str(w.cget("text")) for w in notes.winfo_children()
                                               if w.winfo_class() == "Label"))
        notes.destroy()
        saved = self.base / "Downloads" / NAME
        with patch("rockbox_manager.self_update.install_route", return_value="manual"), \
                patch("rockbox_manager.gui.messagebox.askyesno", return_value=True), \
                patch("rockbox_manager.self_update.download", return_value=saved) as download, \
                patch("rockbox_manager.gui.open_in_file_manager") as opened:
            self.app.update_install_btn.invoke()
            self.wait(lambda: not self.app._update_install_running)
        download.assert_called_once()
        opened.assert_called_once_with(saved.parent)
        self.assertIn("Verified download saved", self.app.update_status.cget("text"))


if __name__ == "__main__":
    unittest.main()
