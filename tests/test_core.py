import sqlite3
from datetime import datetime, timedelta, timezone

from support import StoreCase
import unittest

import core
from core import ACTIVE_LIMIT, clean_row, csv_preview, export_csv, keyword


def row(**values):
    base = dict(day="2026-12-01", query="パソコン修理", engine="Google", kind="平均", device="MOBILE",
                position=3.5, impressions=10, clicks=1)
    base.update(values)
    return clean_row(base)


class CleanRowTest(unittest.TestCase):
    def test_normalizes_keyword(self):
        self.assertEqual(keyword("  ﾊﾟｿｺﾝ　修理 "), "パソコン 修理")

    def test_defaults_and_numbers(self):
        value = clean_row(dict(day="2026-12-01", query="a"))
        self.assertEqual((value["engine"], value["kind"], value["device"], value["status"]),
                         ("不明", "定点", "不明", "取得"))
        self.assertIsNone(value["position"])

    def test_rejects_invalid_values(self):
        for bad in (dict(position=0), dict(position=-3), dict(impressions="nan"), dict(day="2026-13-01"),
                    dict(query=""), dict(url="javascript:alert(1)"), dict(status="取得失敗", position=2)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                row(**bad)


class StoreTest(StoreCase):
    def test_same_query_kept_per_url(self):
        added = self.store.add_keywords([("s", "https://a.jp/", "語", ""), ("s", "https://a.jp/x/", "語", ""),
                                         ("s", "https://a.jp/", "語", "")])
        self.assertEqual(added, 2)
        self.assertEqual(len(self.store.keywords()), 2)

    def test_active_limit_rolls_back(self):
        entries = [("s", "https://a.jp/", f"語{i}", "") for i in range(ACTIVE_LIMIT)]
        self.assertEqual(self.store.add_keywords(entries), ACTIVE_LIMIT)
        with self.assertRaises(ValueError):
            self.store.add_keywords([("s", "https://a.jp/", "追加", "")])
        self.assertEqual(len(self.store.keywords()), ACTIVE_LIMIT)

    def test_edit_to_duplicate_has_clear_message(self):
        self.store.add_keywords([("s", "https://a.jp/", "語", ""), ("s", "https://a.jp/", "別", "")])
        rowid = next(r["rowid"] for r in self.store.keywords() if r["query"] == "別")
        with self.assertRaisesRegex(ValueError, "既に登録"):
            self.store.edit_keyword(rowid, "s", "https://a.jp/", "語", "")

    def test_add_rows_refresh_updates_without_duplicates(self):
        self.assertEqual(self.store.add_rows([row()]), 1)
        self.assertEqual(self.store.add_rows([row(position=2)]), 0)
        self.store.add_rows([row(position=2)], refresh=True)
        rows = self.store.history()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["position"], 2)

    def test_snapshot_time_is_monotonic(self):
        first = datetime(2026, 12, 1, 9, tzinfo=timezone.utc)
        self.assertEqual(self.store.add_rows([row()], refresh=True, snapshot_time=first), 1)
        self.assertIsNone(self.store.add_rows([row(position=9)], refresh=True, snapshot_time=first))
        self.assertIsNone(self.store.add_rows([row(position=9)], refresh=True,
                                              snapshot_time=first - timedelta(hours=1)))
        self.assertEqual(self.store.history()[0]["position"], 3.5)

    def test_backup_and_restore_keep_history_and_stop_schedule(self):
        self.store.add_keywords([("s", "https://a.jp/", "語", "")])
        self.store.add_rows([row()])
        self.store.save({"schedule_enabled": "1", "mail_enabled": "1"})
        target = self.folder / "backup.sqlite3"
        self.store.backup(target)
        with self.assertRaises(ValueError):
            self.store.backup(target)
        self.store.add_rows([row(day="2026-12-02")])
        self.store.restore(target)
        self.assertEqual(len(self.store.history()), 1)
        self.assertEqual(self.store.setting("schedule_enabled"), "0")
        self.assertEqual(self.store.setting("mail_enabled"), "0")

    def test_restore_rejects_foreign_database(self):
        other = self.folder / "other.sqlite3"
        db = sqlite3.connect(other)
        db.execute("CREATE TABLE x(a)")
        db.commit()
        db.close()
        with self.assertRaises(ValueError):
            self.store.restore(other)

    def test_existing_v01_database_is_migrated(self):
        folder = self.folder / "old"
        folder.mkdir()
        db = sqlite3.connect(folder / "seo.sqlite3")
        db.executescript("""CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE keywords(site TEXT NOT NULL, url TEXT NOT NULL, query TEXT NOT NULL, norm TEXT NOT NULL,
                group_name TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, UNIQUE(site,url,norm));
            INSERT INTO keywords VALUES ('s','https://a.jp/','語','語','',1);""")
        db.commit()
        db.close()
        store = core.Store(folder)
        self.assertEqual(len(store.keywords()), 1)
        with store.connect() as connection:
            names = {r[0] for r in connection.execute("SELECT name FROM sqlite_master")}
        self.assertTrue({"grc_series", "grc_points", "metrics"} <= names)


class CsvTest(StoreCase):
    def test_roundtrip_and_formula_guard(self):
        self.store.add_rows([row(), row(query="=HYPERLINK(\"x\")", day="2026-12-02")])
        path = self.folder / "out.csv"
        export_csv(path, self.store.history())
        text = path.read_text(encoding="utf-8-sig")
        self.assertIn("'=HYPERLINK", text)
        rows, errors = csv_preview(path)
        self.assertEqual((len(rows), errors), (2, []))

    def test_japanese_headers_and_cp932(self):
        path = self.folder / "in.csv"
        path.write_bytes("日付,検索語,順位,検索エンジン\n2026/1/5,修理,3,Bing\n2026/1/6,,1,Bing\n".encode("cp932"))
        rows, errors = csv_preview(path)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["day"], "2026-01-05")
        self.assertEqual(errors, [3])


if __name__ == "__main__":
    unittest.main()
