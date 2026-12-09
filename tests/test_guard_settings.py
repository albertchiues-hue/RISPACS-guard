"""Settings persistence for the study date overlay."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

if sys.platform != "win32":
    raise unittest.SkipTest("Guard is Windows-only")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ris_bridge"))
from pacs_ris_guard import load_settings, save_settings


class StudyDateSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / "guard_settings.json")

    def test_overlay_is_off_with_no_saved_positions_by_default(self):
        settings = load_settings(self.path)
        self.assertFalse(settings["show_study_dates"])
        self.assertEqual(settings["study_date_positions"], {})

    def test_positions_per_layout_round_trip(self):
        positions = {"6x6": (0.25, 0.0), "12x12": (1.0, 0.75)}
        save_settings({"study_date_positions": positions}, self.path)
        self.assertEqual(load_settings(self.path)["study_date_positions"], positions)

    def test_malformed_positions_are_dropped(self):
        Path(self.path).write_text(json.dumps({"study_date_positions": {
            "6x6": [0.5, 0.5], "bad": [2, 0], "short": [0.5], "text": "x", "4x4": [True, 0]}}), encoding="utf-8")
        self.assertEqual(load_settings(self.path)["study_date_positions"], {"6x6": (0.5, 0.5)})


if __name__ == "__main__":
    unittest.main()
