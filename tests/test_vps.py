import json
import os
import unittest
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from support import StoreCase
import serp
import vps
from core import clean_row, now


try:
    ZoneInfo("America/Los_Angeles")
    HAS_ZONES = True
except ZoneInfoNotFoundError:  # Windows without the tzdata package
    HAS_ZONES = False


class VpsCase(StoreCase):
    def setUp(self):
        super().setUp()
        (self.folder / "kw.txt").write_text("パソコン修理\nﾊﾟｿｺﾝ修理\n\nデータ復旧\n", encoding="utf-8")
        oauth = self.folder / "oauth.json"
        oauth.write_text(json.dumps({"id": "i", "secret": "s", "refresh": "r"}), encoding="utf-8")
        os.chmod(oauth, 0o600)
        config = [{"id": "neoheart", "property": "sc-domain:neoheart.jp", "keywords": "kw.txt", "oauth": "oauth.json"}]
        self.config = self.folder / "sites.json"
        self.config.write_text(json.dumps(config), encoding="utf-8")
        self.sites = vps.read_sites(self.config)
        self.site = self.sites["neoheart"]
        self.root = self.folder / "vps"


class SitesTest(VpsCase):
    def test_validation(self):
        bad = [
            [{"id": "Bad ID", "property": "sc-domain:a.jp", "keywords": "k", "oauth": "o"}],
            [{"id": "a", "property": "ftp://a.jp/", "keywords": "k", "oauth": "o"}],
            [{"id": "a", "property": "sc-domain:a.jp", "keywords": "k", "oauth": "o"},
             {"id": "b", "property": "sc-domain:a.jp", "keywords": "k", "oauth": "o"}],
            [],
        ]
        for records in bad:
            self.config.write_text(json.dumps(records), encoding="utf-8")
            with self.subTest(records), self.assertRaises(ValueError):
                vps.read_sites(self.config)

    def test_queries_are_deduplicated(self):
        self.assertEqual(list(vps.site_queries(self.site).values()), ["パソコン修理", "データ復旧"])

    def test_site_id_cannot_switch_property(self):
        vps.site_store(self.root, self.site)
        with self.assertRaises(ValueError):
            vps.site_store(self.root, dict(self.site, property="sc-domain:other.jp"))

    @unittest.skipUnless(os.name == "posix", "VPS file permissions apply to Linux")
    def test_oauth_permissions_checked(self):
        os.chmod(self.site["oauth"], 0o644)
        with self.assertRaises(ValueError):
            vps.read_credentials(self.site["oauth"])


class FakeGoogle:
    calls = []

    def __init__(self, creds, prop):
        pass

    def collect(self, queries, start, end):
        FakeGoogle.calls.append((start, end))
        return [clean_row(dict(day=end.isoformat(), query=queries[0], engine="Google", kind="平均",
                               device="MOBILE", position=2, impressions=5, clicks=1))]


@unittest.skipUnless(HAS_ZONES, "Time zone data is not available")
class CollectTest(VpsCase):
    def test_collect_once_per_day_and_snapshot(self):
        FakeGoogle.calls = []
        with mock.patch.object(vps, "Google", FakeGoogle):
            first = vps.collect_site(self.root, self.site)
            second = vps.collect_site(self.root, self.site)
        self.assertIn("35日分", first)
        self.assertIn("完了済み", second)
        self.assertEqual(len(FakeGoogle.calls), 1)
        store = vps.site_store(self.root, self.site)
        output = self.folder / "snap.json"
        with mock.patch.object(vps, "today_rows", return_value=[]):
            count = vps.publish_snapshot(store, self.site, output)
        data = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual((count, data["schema"], data["property"]), (1, 1, "sc-domain:neoheart.jp"))
        if os.name == "posix":
            self.assertEqual(oct(output.stat().st_mode & 0o777), "0o640")

    def test_serp_respects_budget_and_skips_measured(self):
        key = self.folder / "reef.key"
        key.write_text("secret\n", encoding="utf-8")
        os.chmod(key, 0o600)
        calls = []

        def fake_search(engine, query, target, api_key):
            calls.append((engine, query))
            return clean_row(dict(day=now().date().isoformat(), query=query, engine=serp.ENGINES[engine],
                                  kind="定点", device=serp.DEVICES[engine], region="日本", position=3))

        with mock.patch.object(serp, "available_credits", return_value=1000), \
                mock.patch.object(serp, "search", fake_search):
            self.assertEqual(vps.collect_serp(self.root, self.site, 10, key, ["bing"], 1), 0)
            self.assertEqual(len(calls), 1)
            vps.collect_serp(self.root, self.site, 10, key, ["bing"], 10)
        self.assertEqual(len(calls), 2)  # the first query is not charged twice
        self.assertEqual(vps.collect_serp(self.root, self.site, None, None), 0)  # estimate only

    def test_serp_stops_on_payment_errors(self):
        key = self.folder / "reef.key"
        key.write_text("secret", encoding="utf-8")
        os.chmod(key, 0o600)
        with mock.patch.object(serp, "available_credits", return_value=1000), \
                mock.patch.object(serp, "search", side_effect=ValueError("HTTP 402")):
            self.assertEqual(vps.collect_serp(self.root, self.site, 10, key, None, 10), 1)
        rows = vps.site_store(self.root, self.site).history()
        self.assertEqual([r["status"] for r in rows], ["取得失敗"])


if __name__ == "__main__":
    unittest.main()
