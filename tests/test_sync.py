import json
import unittest
from datetime import datetime, timedelta, timezone

from support import StoreCase
from vps_sync import config_file, import_snapshot, stale_notice

PROPERTY = "sc-domain:neoheart.jp"


def snapshot(rows, generated, prop=PROPERTY):
    return json.dumps(dict(schema=1, property=prop, generated_at=generated.isoformat(), rows=rows),
                      ensure_ascii=False).encode()


GOOGLE = dict(day="2026-12-01", query="パソコン修理", engine="Google", kind="平均", device="MOBILE",
              url="", region="", position=4.25, impressions=20, clicks=2, status="取得")
FRESH = dict(GOOGLE, day="2026-12-12", kind="平均速報（日本時間）", device="全端末", position=1, impressions=1, clicks=0)
BING = dict(day="2026-12-05", query="パソコン修理", engine="Bing", kind="定点", device="DESKTOP",
            url="", region="日本", position=None, impressions=None, clicks=None, status="10位以内に未掲載")


class SnapshotTest(StoreCase):
    now = datetime(2026, 12, 12, 9, tzinfo=timezone(timedelta(hours=9)))

    def test_import_and_resync_without_duplicates(self):
        message = import_snapshot(self.store, snapshot([GOOGLE, FRESH, BING], self.now), PROPERTY)
        self.assertIn("3行", message)
        self.assertIn("確定最新日 2026-12-01", message)
        again = import_snapshot(self.store, snapshot([GOOGLE, FRESH, BING], self.now), PROPERTY)
        self.assertIn("同期済み", again)
        later = self.now + timedelta(hours=4)
        import_snapshot(self.store, snapshot([dict(GOOGLE, position=3), FRESH, BING], later), PROPERTY)
        rows = self.store.history()
        self.assertEqual(len(rows), 3)
        self.assertEqual(next(r for r in rows if r["kind"] == "平均")["position"], 3)

    def test_notice_when_the_vps_stops_publishing(self):
        self.assertEqual(stale_notice(self.store, self.now), "")  # never synchronized
        import_snapshot(self.store, snapshot([GOOGLE], self.now), PROPERTY)
        week_later = self.now + timedelta(days=7)
        self.assertEqual(stale_notice(self.store, week_later), "")  # VPS sync is not in use
        config_file(self.store).write_text("{}", encoding="utf-8")
        self.assertEqual(stale_notice(self.store, self.now + timedelta(hours=47)), "")
        notice = stale_notice(self.store, week_later)
        self.assertIn("12/12 09:00", notice)
        self.assertIn("7日経過", notice)

    def test_fresh_and_final_are_kept_apart(self):
        import_snapshot(self.store, snapshot([GOOGLE, FRESH], self.now), PROPERTY)
        kinds = sorted(r["kind"] for r in self.store.history(engine="Google"))
        self.assertEqual(kinds, ["平均", "平均速報（日本時間）"])

    def test_rejects_wrong_property_or_rows_and_keeps_history(self):
        import_snapshot(self.store, snapshot([GOOGLE], self.now), PROPERTY)
        later = self.now + timedelta(hours=1)
        bad_cases = [
            (snapshot([GOOGLE], later, "sc-domain:other.jp"), PROPERTY),
            (snapshot([dict(GOOGLE, url="https://neoheart.jp/")], later), PROPERTY),
            (snapshot([dict(BING, kind="手動定点")], later), PROPERTY),
            (snapshot([dict(GOOGLE, position=0)], later), PROPERTY),
        ]
        for payload, prop in bad_cases:
            with self.subTest(payload=payload[:60]), self.assertRaises(ValueError):
                import_snapshot(self.store, payload, prop)
        self.assertEqual(len(self.store.history()), 1)

    def test_rejects_naive_time_and_mismatched_setting(self):
        naive = json.dumps(dict(schema=1, property=PROPERTY, generated_at="2026-12-12T09:00:00", rows=[]))
        with self.assertRaises(ValueError):
            import_snapshot(self.store, naive, PROPERTY)
        self.store.save({"google_property": "https://neoheart.jp/"})
        with self.assertRaises(ValueError):
            import_snapshot(self.store, snapshot([GOOGLE], self.now), PROPERTY)


if __name__ == "__main__":
    unittest.main()
