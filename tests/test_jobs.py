import unittest
from datetime import date, datetime
from unittest import mock

from support import StoreCase
import core
import jobs
import providers
from core import JST, clean_row


def at(year, month, day, hour=10):
    moment = datetime(year, month, day, hour, tzinfo=JST)
    return mock.patch.multiple(core, now=lambda: moment), mock.patch.object(jobs, "now", lambda: moment)


def metric(day, clicks, engine="Google", position=5.0, impressions=100):
    return clean_row(dict(day=day, query="修理", engine=engine, kind="平均", device="MOBILE",
                          position=position, impressions=impressions, clicks=clicks))


class PeriodTest(StoreCase):
    def test_monthly_report_compares_full_previous_month(self):
        self.store.add_rows([metric("2026-01-05", 10), metric("2026-02-05", 30)])
        patches = at(2026, 3, 31)
        with patches[0], patches[1]:
            key, report = jobs.period(self.store, date(2026, 3, 31), "monthly")
        self.assertEqual(key, "monthly:2026-02-01")
        self.assertIn("クリック 30", report)
        self.assertIn("前期間比 +20クリック", report)

    def test_weekly_report_window(self):
        self.store.add_rows([metric("2026-12-07", 4), metric("2026-12-13", 6), metric("2026-12-03", 1),
                             metric("2026-12-14", 99)])
        patches = at(2026, 12, 16)
        with patches[0], patches[1]:
            key, report = jobs.period(self.store, date(2026, 12, 16), "weekly")
        self.assertEqual(key, "weekly:2026-12-07")
        self.assertIn("クリック 10", report)
        self.assertIn("前期間比 +9クリック", report)
        self.assertIn("Bing　データなし", report)

    def test_report_ignores_fixed_point_ranks(self):
        self.store.add_rows([metric("2026-12-08", 5),
                             clean_row(dict(day="2026-12-08", query="修理", engine="Google", kind="手動定点",
                                            device="PC", position=1))])
        patches = at(2026, 12, 16)
        with patches[0], patches[1]:
            _, report = jobs.period(self.store, date(2026, 12, 16), "weekly")
        self.assertIn("平均掲載順位 5.0", report)


class ReserveTest(StoreCase):
    def test_done_jobs_are_not_repeated(self):
        self.assertTrue(jobs.reserve(self.store, "k", retry=True))
        self.assertFalse(jobs.reserve(self.store, "k", retry=True))  # still running
        jobs.finish(self.store, "k", "failed", "x")
        self.assertTrue(jobs.reserve(self.store, "k", retry=True))
        jobs.finish(self.store, "k", "done", "x")
        self.assertFalse(jobs.reserve(self.store, "k", retry=True))
        self.assertTrue(jobs.reserve(self.store, "mail", retry=False))
        jobs.finish(self.store, "mail", "review", "x")
        self.assertFalse(jobs.reserve(self.store, "mail", retry=False))


class BingTest(unittest.TestCase):
    def test_rows_without_position_do_not_abort_collection(self):
        payload = {"d": [
            {"Query": "修理", "Date": "/Date(1796544000000-0800)/", "AvgImpressionPosition": -1,
             "Impressions": 0, "Clicks": 0},
            {"Query": "修理", "Date": "2026-12-07T00:00:00Z", "AvgImpressionPosition": 2.5,
             "Impressions": 4, "Clicks": 1},
            {"Query": "対象外", "Date": "2026-12-07T00:00:00Z", "AvgImpressionPosition": 1,
             "Impressions": 4, "Clicks": 1},
        ]}
        with mock.patch.object(providers, "request_json", return_value=payload):
            rows = providers.Bing("key", "https://neoheart.jp/").collect(["修理"], date(2026, 12, 1),
                                                                         date(2026, 12, 10))
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[0]["position"])
        self.assertEqual(rows[1]["position"], 2.5)


class GoogleFilterTest(unittest.TestCase):
    def test_filters_are_bounded_and_cover_variants(self):
        queries = [f"検索語 {i}" for i in range(95)] + ["Ｃ＋＋ 入門"]
        expressions = list(providers.google_query_filters(queries))
        self.assertTrue(all(len(e.encode()) < 4096 for e in expressions))
        joined = "".join(expressions)
        self.assertIn(r"c\+\+\s+入門", joined)
        self.assertIn(r"検索語\s+94", joined)


class ScheduledCycleTest(StoreCase):
    def test_backup_runs_even_without_sources(self):
        self.store.save({"schedule_enabled": "1", "schedule_time": "09:00"})
        patches = at(2026, 12, 12, 10)
        with patches[0], patches[1]:
            jobs.scheduled_cycle(self.store)
            jobs.scheduled_cycle(self.store)
        self.assertTrue((self.store.root / "backups" / "2026-12-12.sqlite3").exists())
        with self.store.connect() as db:
            failures = db.execute("SELECT count(*) FROM activity WHERE action='予約計測スキップ'").fetchone()[0]
        self.assertEqual(failures, 1)

    def test_nothing_before_start_time(self):
        self.store.save({"schedule_enabled": "1", "schedule_time": "11:30"})
        patches = at(2026, 12, 12, 10)
        with patches[0], patches[1]:
            jobs.scheduled_cycle(self.store)
        self.assertFalse((self.store.root / "backups").exists())


if __name__ == "__main__":
    unittest.main()
