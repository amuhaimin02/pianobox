"""Tests for the BlueZ main.conf identity editor used by the installer."""

import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "deploy" / "bluetooth_config.py"
SPEC = importlib.util.spec_from_file_location("pianobox_bluetooth_config", SCRIPT)
bluetooth_config = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bluetooth_config)


class BluetoothConfigTest(unittest.TestCase):
    def test_adds_identity_to_commented_defaults(self):
        text = """\
[General]
#Name = BlueZ
#Class = 0x000100

[Policy]
AutoEnable = true
"""
        updated = bluetooth_config.configure(text)
        self.assertIn("[General]\nName = PianoBox Audio\nClass = 0x200414\n"
                      "JustWorksRepairing = confirm\n", updated)
        self.assertIn("#Name = BlueZ\n#Class = 0x000100", updated)
        self.assertIn("[Policy]\nAutoEnable = true", updated)

    def test_replaces_existing_active_values(self):
        text = """\
[General]
Name = Something else
DiscoverableTimeout = 120
Class = 0x000100
"""
        updated = bluetooth_config.configure(text)
        self.assertIn("Name = PianoBox Audio", updated)
        self.assertIn("Class = 0x200414", updated)
        self.assertIn("JustWorksRepairing = confirm", updated)
        self.assertNotIn("Name = Something else", updated)
        self.assertNotIn("Class = 0x000100", updated)
        self.assertIn("DiscoverableTimeout = 120", updated)

    def test_creates_general_section(self):
        updated = bluetooth_config.configure("[Policy]\nAutoEnable = true\n")
        self.assertTrue(updated.startswith(
            "[General]\nName = PianoBox Audio\nClass = 0x200414\nJustWorksRepairing = confirm\n"))
        self.assertIn("[Policy]\nAutoEnable = true", updated)

    def test_is_idempotent(self):
        once = bluetooth_config.configure("[General]\n#Class = 0x000100\n")
        twice = bluetooth_config.configure(once)
        self.assertEqual(once, twice)

    def test_removes_only_the_pianobox_identity(self):
        text = """\
[General]
Name = PianoBox Audio
Class = 0x200414
JustWorksRepairing = confirm
DiscoverableTimeout = 120

[Policy]
AutoEnable = true
"""
        updated = bluetooth_config.unconfigure(text)
        self.assertEqual(updated, """\
[General]
DiscoverableTimeout = 120

[Policy]
AutoEnable = true
""")

    def test_remove_keeps_a_custom_adapter_name(self):
        text = "[General]\nName = My Box\nClass = 0x200414\n"
        updated = bluetooth_config.unconfigure(text)
        self.assertEqual(updated, "[General]\nName = My Box\n")

    def test_remove_is_idempotent_and_ignores_missing_sections(self):
        text = "[General]\nName = PianoBox Audio\nClass = 0x200414\n"
        once = bluetooth_config.unconfigure(text)
        self.assertEqual(bluetooth_config.unconfigure(once), once)
        other = "[Policy]\nAutoEnable = true\n"
        self.assertEqual(bluetooth_config.unconfigure(other), other)

    def test_cli_preserves_unrelated_content_and_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "main.conf"
            path.write_text("[General]\n#Name = BlueZ\n\n[Policy]\nAutoEnable = true\n")
            os.chmod(path, 0o640)
            subprocess.run([sys.executable, str(SCRIPT), str(path)], check=True)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            contents = path.read_text()
            self.assertIn("Name = PianoBox Audio", contents)
            self.assertIn("Class = 0x200414", contents)
            self.assertIn("[Policy]\nAutoEnable = true", contents)
            subprocess.run([sys.executable, str(SCRIPT), str(path)], check=True)
            self.assertEqual(path.read_text(), contents)

    def test_cli_remove_preserves_unrelated_content_and_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "main.conf"
            path.write_text(
                "[General]\nName = PianoBox Audio\nClass = 0x200414\n"
                "DiscoverableTimeout = 120\n\n[Policy]\nAutoEnable = true\n")
            os.chmod(path, 0o640)
            subprocess.run([sys.executable, str(SCRIPT), "--remove", str(path)],
                           check=True)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
            contents = path.read_text()
            self.assertNotIn("Name = PianoBox Audio", contents)
            self.assertNotIn("Class = 0x200414", contents)
            self.assertIn("DiscoverableTimeout = 120", contents)
            self.assertIn("[Policy]\nAutoEnable = true", contents)


if __name__ == "__main__":
    unittest.main()
