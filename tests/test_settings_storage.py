"""Settings are versioned, written atomically and never silently discarded."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rockbox_manager import gui


class SettingsStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        patcher = patch.object(gui, "local_app_dir", return_value=self.base)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.base / gui.GUI_CONFIG_FILENAME

    def test_old_settings_gain_a_version_and_keep_every_key(self):
        self.path.write_text(json.dumps({"music_root": "/Music", "future_key": [1]}), encoding="utf-8")
        data = gui.load_gui_config()
        self.assertEqual(data, {"music_root": "/Music", "future_key": [1], "config_version": 1})
        self.path.write_text(json.dumps({"config_version": 7}), encoding="utf-8")
        self.assertEqual(gui.load_gui_config()["config_version"], 7)

    def test_atomic_save_leaves_no_temporary_file(self):
        gui.save_gui_config({"music_root": "/Müsic"})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")),
                         {"music_root": "/Müsic", "config_version": 1})
        self.assertEqual([p.name for p in self.base.iterdir()], [gui.GUI_CONFIG_FILENAME])
        with patch.object(gui.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            gui.save_gui_config({"music_root": "/Other"})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["music_root"], "/Müsic")
        self.assertEqual([p.name for p in self.base.iterdir()], [gui.GUI_CONFIG_FILENAME])

    def test_unreadable_settings_are_kept_for_recovery(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(gui.load_gui_config(), {})
        kept = [p for p in self.base.iterdir() if p.name.startswith(gui.GUI_CONFIG_FILENAME + ".unreadable-")]
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_text(encoding="utf-8"), "{not json")
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
