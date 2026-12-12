import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for folder in (ROOT, ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
os.environ.setdefault("NEOHEART_SEO_DATA", tempfile.mkdtemp(prefix="neoheart-default-"))

from core import Store  # noqa: E402


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="neoheart-test-"))
        self.store = Store(self.folder / "data")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)
