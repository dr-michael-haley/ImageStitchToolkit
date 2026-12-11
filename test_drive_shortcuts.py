"""Check drive configuration and both workstation picker paths."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pick_inputs import DEFAULT_DRIVE_CONFIG, DriveConfigError, choose, drive_shortcuts, facility_drives


class DriveShortcutTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        defaults = root / "storage-drives.json"
        defaults.write_bytes(DEFAULT_DRIVE_CONFIG.read_bytes())
        self.local_config = root / "storage-drives.local.json"
        self.enterContext(patch("pick_inputs.DEFAULT_DRIVE_CONFIG", defaults))

    def test_empty_config_and_restoring_defaults(self):
        self.local_config.write_text("[]", encoding="utf-8")
        self.assertEqual(drive_shortcuts(), {})
        self.local_config.unlink()
        self.assertEqual(list(drive_shortcuts()), ["X:", "H:", "W:"])

    def test_invalid_config_reports_the_file_and_problem(self):
        for contents, problem in [
            ("[", "Expecting"),
            ("{}", "JSON list"),
            ('[{"letter":"R:/images","name":"Data"}]', "drive letter"),
            ('[{"letter":"A","name":" "}]', "display name"),
            ('[{"letter":"A","name":"Slides","type":"other"}]', "type"),
            ('[{"letter":"R:","name":"A"},{"letter":"r","name":"B"}]', "repeats drive R:"),
        ]:
            with self.subTest(contents=contents):
                self.local_config.write_text(contents, encoding="utf-8")
                with self.assertRaisesRegex(
                    DriveConfigError, r"storage-drives\.local\.json.*" + problem
                ):
                    drive_shortcuts()

    @unittest.skipUnless(sys.platform == "win32", "Windows desktop dialogs")
    def test_custom_shortcuts_reach_browser_and_native_pickers(self):
        entries = [
            {"letter": " d ", "name": "Données", "type": "local"},
            {"letter": "s:", "name": "Slides"},
            {"letter": "N:", "name": "Offline"},
        ]
        self.local_config.write_text(
            json.dumps(entries, ensure_ascii=False), encoding="utf-8-sig"
        )
        mapping_codes = {"S:": 0, "N:": 1201}
        with (
            patch(
                "ctypes.windll.mpr.WNetGetConnectionW",
                side_effect=lambda letter, *_: mapping_codes[letter],
            ),
            patch("pick_inputs.os.path.isdir", return_value=True) as is_dir,
            patch("pick_inputs.dialog_result", return_value=[]) as dialog,
        ):
            drives = facility_drives()
            self.assertEqual([d["name"] for d in drives], ["Données", "Slides", "Offline"])
            self.assertEqual([d["status"] for d in drives], ["available", "mapped", "disconnected"])
            is_dir.assert_called_once_with("D:\\")
            for mode in ("files", "scanner", "tree", "output"):
                choose(mode, "C:/")
                self.assertEqual(dialog.call_args.kwargs["env"]["IAT_PICK_DRIVES"], "D:\\;S:\\")
            is_dir.return_value = False
            self.assertEqual(facility_drives()[0]["status"], "unavailable")
            self.local_config.write_text("{", encoding="utf-8")
            choose("tree", "C:/")
            self.assertEqual(dialog.call_args.kwargs["env"]["IAT_PICK_DRIVES"], "")
