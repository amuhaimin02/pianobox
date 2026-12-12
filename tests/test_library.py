"""Checks for the SFZ reference validation used during library imports."""

import tempfile
import unittest
from pathlib import Path

from runtime import library


class LibraryValidationTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "tone.wav").write_bytes(b"")

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def assert_rejected(self, content, message, **files):
        for name, data in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        entry = self.write("entry.sfz", content)
        with self.assertRaisesRegex(ValueError, message):
            library.validate(self.root, entry)

    def test_comment_markers_inside_includes_are_paths(self):
        self.assert_rejected('#include "//etc/passwd"\n<region> sample=tone.wav key=60',
                             "points outside the archive")
        self.assert_rejected('#include "part//../../../etc/passwd"\n<region> sample=tone.wav key=60',
                             "points outside the archive")

    def test_variables_use_the_shortest_defined_name(self):
        self.assert_rejected(
            "#define $a /etc/passw\n"
            "#define $ad tone.wav\n"
            "<region> sample=$ad key=60",
            "points outside the archive")

    def test_default_path_only_applies_inside_control(self):
        self.assert_rejected(
            "<global> default_path=media/sub\n"
            "<region> sample=../../outside.wav key=60",
            "points outside the archive",
            **{"outside.wav": b""})
        self.assert_rejected(
            "<region> default_path=media/sub sample=../../outside.wav key=60",
            "points outside the archive",
            **{"outside.wav": b""})
        self.assert_rejected(
            "<control> default_path=media/sub\n"
            "<global> sample=../../outside.wav\n"
            "<control>\n"
            "<region> key=60",
            "points outside the archive",
            **{"outside.wav": b""})

    def test_define_value_putback_is_parsed(self):
        self.assert_rejected(
            "<region> sample=tone.wav key=60\n"
            "<region> #define $a anything sample=../../outside.wav key=62",
            "points outside the archive")

    def test_included_support_file_is_not_listed_separately(self):
        self.write("kit/includes/part.sfz", "<region> sample=../tone.wav key=60")
        self.write("kit/main.sfz", '#include "includes/part.sfz"\n')
        self.write("orphan.sfz", "<region> sample=nope.wav key=60")
        entries = library.discover(self.root, lambda: None)
        self.assertEqual([entry["path"] for entry in entries],
                         ["kit/main.sfz", "orphan.sfz"])
        self.assertIsNone(entries[0]["error"])
        self.assertIn("missing 1 sample file", entries[1]["error"])

    def test_included_file_that_stands_alone_is_still_listed(self):
        self.write("part.sfz", "<region> sample=tone.wav key=60")
        self.write("main.sfz", '#include "part.sfz"\n')
        entries = library.discover(self.root, lambda: None)
        self.assertEqual({entry["path"] for entry in entries}, {"main.sfz", "part.sfz"})
        self.assertTrue(all(entry["error"] is None for entry in entries))

    def test_control_default_path_and_includes_are_supported(self):
        (self.root / "media").mkdir()
        (self.root / "media/tone.wav").write_bytes(b"")
        self.write("part/region.sfz", "<region> sample=tone.wav key=60")
        entry = self.write(
            "entry.sfz",
            '<control> default_path=media/\n'
            '#include "part//region.sfz"\n')
        library.validate(self.root, entry)


if __name__ == "__main__":
    unittest.main()
