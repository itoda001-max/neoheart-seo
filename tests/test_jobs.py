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

    def run_with_vps(self, synchronize):
        self.store.save({"schedule_enabled": "1", "schedule_time": "09:00"})
        jobs.config_file(self.store).write_text("{}", encoding="utf-8")
        patches = at(2026, 12, 12, 10)
        with patches[0], patches[1], mock.patch.object(jobs, "synchronize", synchronize):
            jobs.scheduled_cycle(self.store)
            jobs.scheduled_cycle(self.store)
        with self.store.connect() as db:
            return [row[0] for row in db.execute("SELECT action FROM activity ORDER BY rowid")]

    def test_vps_is_synchronized_once_a_day(self):
        synchronize = mock.Mock(return_value="VPS同期済み 1行")
        self.assertEqual(self.run_with_vps(synchronize), ["VPS同期"])
        synchronize.assert_called_once()

    def test_failed_vps_sync_is_retried_and_does_not_block_backup(self):
        synchronize = mock.Mock(side_effect=[ValueError("接続できません"), "VPS同期済み 1行"])
        self.assertEqual(self.run_with_vps(synchronize), ["VPS同期失敗", "VPS同期"])
        self.assertTrue((self.store.root / "backups" / "2026-12-12.sqlite3").exists())

    def test_report_warns_about_stale_vps_data(self):
        self.store.save({"vps_snapshot_generated_at": "2026-12-05T09:00:00+09:00"})
        jobs.config_file(self.store).write_text("{}", encoding="utf-8")
        patches = at(2026, 12, 12, 10)
        with patches[0], patches[1]:
            report = jobs.period(self.store, date(2026, 12, 12), "weekly")[1]
        self.assertIn("【注意】VPSの順位データが12/05 09:00から更新されていません", report)

    def test_nothing_before_start_time(self):
        self.store.save({"schedule_enabled": "1", "schedule_time": "11:30"})
        patches = at(2026, 12, 12, 10)
        with patches[0], patches[1]:
            jobs.scheduled_cycle(self.store)
        self.assertFalse((self.store.root / "backups").exists())


if __name__ == "__main__":
    unittest.main()


def manual(day, query, engine, position):
    return clean_row(dict(day=day, query=query, engine=engine, kind="手動定点", device="PC", position=position,
                          status="取得" if position else "確認範囲に未掲載"))


class AlertTest(StoreCase):
    def report(self):
        patches = at(2026, 12, 16)
        with patches[0], patches[1]:
            return jobs.period(self.store, date(2026, 12, 16), "weekly")[1]

    def test_manual_and_google_drops_are_listed(self):
        self.store.add_rows([
            manual("2026-12-01", "修理", "Bing", 3), manual("2026-12-09", "修理", "Bing", 9),
            manual("2026-12-02", "復旧", "Google", 4), manual("2026-12-10", "復旧", "Google", None),
            manual("2026-12-02", "安定", "Google", 4), manual("2026-12-10", "安定", "Google", 6),
            metric("2026-12-01", 1, position=3, impressions=50), metric("2026-12-08", 1, position=11, impressions=40),
            clean_row(dict(day="2026-12-01", query="少数", engine="Google", kind="平均", device="MOBILE",
                           position=1, impressions=1)),
            clean_row(dict(day="2026-12-08", query="少数", engine="Google", kind="平均", device="MOBILE",
                           position=40, impressions=1)),
        ])
        report = self.report()
        self.assertIn("手動定点 Bing「修理」 3位 → 9位", report)
        self.assertIn("手動定点 Google「復旧」 4位 → 未掲載", report)
        self.assertIn("Google実績「修理」 平均 3.0 → 11.0", report)
        self.assertNotIn("安定", report)
        self.assertNotIn("少数", report)

    def test_no_section_without_drops(self):
        self.store.add_rows([manual("2026-12-09", "修理", "Bing", 2)])
        self.assertNotIn("順位の下落", self.report())

    def test_latest_manual_lookup(self):
        self.store.add_rows([manual("2026-12-01", "ﾊﾟｿｺﾝ修理", "Bing", 3), manual("2026-12-09", "ﾊﾟｿｺﾝ修理", "Bing", 5)])
        latest = self.store.latest_manual(["パソコン修理"])
        self.assertEqual(latest[("パソコン修理", "Bing")]["position"], 5)
        older = self.store.latest_manual(before="2026-12-05")
        self.assertEqual(older[("パソコン修理", "Bing")]["position"], 3)
