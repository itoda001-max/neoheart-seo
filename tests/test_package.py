"""Shipped Windows text files must survive the Japanese system code page (CP932)."""
import unittest

from support import ROOT

BOM = b"\xef\xbb\xbf"


class ShippedTextTest(unittest.TestCase):
    def files(self, pattern):
        found = [*ROOT.glob(pattern), *(ROOT / "packaging").glob(pattern)]
        self.assertTrue(found, pattern)
        return found

    def test_japanese_scripts_and_texts_are_marked_as_utf8(self):
        for path in self.files("*.ps1") + self.files("*.txt"):
            data = path.read_bytes()
            with self.subTest(path.name):
                self.assertTrue(data.isascii() or data.startswith(BOM))

    def test_batch_files_are_ascii(self):
        for path in self.files("*.cmd"):
            with self.subTest(path.name):
                self.assertTrue(path.read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
