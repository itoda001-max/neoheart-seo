import hashlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

import support  # noqa: F401
import updater

FEED = "https://neoheart.jp/neoheart-seo/updates/release.json"


class Response(io.BytesIO):
    def read1(self, size=-1):
        return self.read(size)


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.exe = self.folder / "NeoHeartSEO.exe"
        self.exe.write_bytes(b"old")

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def serve(self, manifest, binary=b"new"):
        def fetch(url):
            if url.endswith("release.json"):
                return Response(json.dumps(manifest).encode())
            return Response(binary)
        return mock.patch.object(updater, "fetch_release", fetch)

    def manifest(self, version="0.4.10", binary=b"new"):
        return {"version": version, "git_commit": "a" * 40,
                "executable_sha256": hashlib.sha256(binary).hexdigest().upper()}

    def test_feed_and_version_validation(self):
        for bad in ("http://neoheart.jp/release.json", "https://neoheart.jp/x.json",
                    "https://u:p@neoheart.jp/release.json", FEED + "?x=1"):
            with self.subTest(bad), self.assertRaises(ValueError):
                updater.validate_feed(bad)
        self.assertGreater(updater.version_tuple("0.4.10"), updater.version_tuple("0.4.9"))
        with self.assertRaises(ValueError):
            updater.version_tuple("0.4.9-beta")

    def test_stages_verified_newer_release(self):
        with self.serve(self.manifest()):
            version, staged, checksum = updater.stage_update(FEED, "0.4.9", self.exe)
        self.assertEqual((version, staged.read_bytes()), ("0.4.10", b"new"))

    def test_ignores_same_or_older(self):
        for version in ("0.4.9", "0.3.3"):
            with self.subTest(version), self.serve(self.manifest(version)):
                self.assertIsNone(updater.stage_update(FEED, "0.4.9", self.exe))

    def test_rejects_hash_mismatch_and_cleans_up(self):
        with self.serve(self.manifest(), binary=b"tampered"), self.assertRaises(ValueError):
            updater.stage_update(FEED, "0.4.9", self.exe)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["NeoHeartSEO.exe"])

    def test_missing_feed_is_not_an_error(self):
        def missing(url):
            raise HTTPError(url, 404, "nf", {}, None)
        with mock.patch.object(updater, "fetch_release", missing):
            self.assertIsNone(updater.stage_update(FEED, "0.4.9", self.exe))


if __name__ == "__main__":
    unittest.main()
