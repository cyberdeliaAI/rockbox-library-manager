"""Release publication verifies attached downloads before a draft becomes public."""
import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish_release as pr  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class FakeGitHub:
    """Minimal `gh` stand-in that records commands and serves one release."""

    def __init__(self, folder, *, draft=True, corrupt=None, digest=True):
        self.folder, self.corrupt, self.digest = folder, corrupt, digest
        self.release = {"tag_name": "v9.9.9", "draft": draft, "prerelease": False, "assets": []}
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        if args[0] == "api":
            return json.dumps([[{"tag_name": "v0.0.1", "assets": []}, self.release]])
        if args[:2] == ["release", "upload"]:
            for path in map(Path, args[3:-3]):
                data = path.read_bytes()
                if path.name == self.corrupt:
                    data += b"x"
                asset = {"name": path.name, "size": len(data), "state": "uploaded"}
                if self.digest:
                    asset["digest"] = "sha256:" + hashlib.sha256(data).hexdigest()
                self.release["assets"] = [a for a in self.release["assets"] if a["name"] != path.name] + [asset]
            return ""
        if args[:2] == ["release", "edit"]:
            self.release["draft"] = False
            return ""
        raise AssertionError(args)


class ReleasePublishingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        (self.folder / "app-macos-arm64.zip").write_bytes(b"zip")
        (self.folder / "app-macos-arm64.zip.sha256").write_text("abc  app-macos-arm64.zip\n")

    def test_draft_is_published_only_after_every_download_is_verified(self):
        fake = FakeGitHub(self.folder)
        release = pr.publish("o/r", "v9.9.9", self.folder, publish_draft=True, run=fake)
        self.assertFalse(release["draft"])
        self.assertEqual([c[:2] for c in fake.calls if c[0] == "release"], [["release", "upload"], ["release", "edit"]])
        self.assertIn("--clobber", fake.calls[1])

    def test_mismatched_or_unverifiable_downloads_keep_the_draft_private(self):
        for kwargs, message in (({"corrupt": "app-macos-arm64.zip"}, "incomplete"), ({"digest": False}, "no digest")):
            fake = FakeGitHub(self.folder, **kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(pr.PublishError, message):
                pr.publish("o/r", "v9.9.9", self.folder, publish_draft=True, run=fake)
            self.assertTrue(fake.release["draft"])
            self.assertNotIn(["release", "edit"], [c[:2] for c in fake.calls])

    def test_public_release_retry_reuploads_and_verifies_but_cannot_be_republished(self):
        fake = FakeGitHub(self.folder, draft=False)
        self.assertFalse(pr.publish("o/r", "v9.9.9", self.folder, run=fake)["draft"])
        with self.assertRaisesRegex(pr.PublishError, "already public"):
            pr.publish("o/r", "v9.9.9", self.folder, publish_draft=True, run=FakeGitHub(self.folder, draft=False))
        empty = self.folder / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(pr.PublishError, "No release downloads"):
            pr.publish("o/r", "v9.9.9", empty, run=fake)

    def test_workflow_actions_are_pinned_to_full_commit_shas(self):
        for workflow in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for number, line in enumerate(workflow.read_text().splitlines(), 1):
                match = re.search(r"\buses:\s*(\S+)", line)
                if match and not match[1].startswith("./"):
                    with self.subTest(workflow=workflow.name, line=number):
                        self.assertRegex(match[1], r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


if __name__ == "__main__":
    unittest.main()
