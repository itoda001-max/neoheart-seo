import csv
import unittest

from support import StoreCase
import grc
import grc_fixture as fx
from grc_store import export_history, history_catalog, history_overview, history_points, import_archives


class InspectTest(StoreCase):
    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return path

    def test_reads_normal_history_and_skips_special_items(self):
        preview = grc.inspect(self.write("a.dat", fx.sample_dat()))
        self.assertEqual(preview.version, "5.68")
        self.assertEqual([s.item_id for s in preview.series], [101, 102, 104])
        self.assertEqual(preview.skipped_types, 1)
        self.assertEqual(preview.point_count, 5)
        self.assertEqual(preview.series[0].points[1], (fx.BASE + fx.DAY, 2, -1, 8))

    def test_rejects_corrupt_or_unsupported_files(self):
        cases = {
            "checksum": fx.sample_dat(corrupt=True),
            "not grc": b"PK\x03\x04" + bytes(80),
            "truncated": fx.sample_dat()[:-12],
            "format": fx.pack(fx.main_file(b"\x18\x03GRC" + bytes(60))),
        }
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                grc.inspect(self.write(name + ".dat", data))

    def test_rejects_duplicate_item_ids(self):
        items = fx.sample_items()
        payload = fx.catalog([items[0], items[0]], declared=2)
        with self.assertRaises(ValueError):
            grc.inspect(self.write("dup.dat", fx.pack(fx.main_file(payload))))


class ImportTest(StoreCase):
    def previews(self, *datas):
        paths = []
        for index, data in enumerate(datas):
            path = self.folder / f"{index}.dat"
            path.write_bytes(data)
            paths.append(path)
        return grc.inspect_many(paths)

    def test_import_is_idempotent_across_archives(self):
        first = self.previews(fx.sample_dat())
        self.assertEqual(import_archives(self.store, first), (4, 5, 0))
        self.assertEqual(import_archives(self.store, first), (0, 0, 1))
        # Same main data inside a different outer pack (e.g. a backup DAT).
        other = self.previews(fx.sample_dat(label="backup"))
        self.assertEqual(import_archives(self.store, other), (0, 0, 1))
        self.assertEqual(history_overview(self.store)["points"], 5)
        self.assertEqual(sum(1 for r in self.store.keywords() if r["enabled"]), 0)

    def test_overlapping_newer_archive_adds_only_new_points(self):
        import_archives(self.store, self.previews(fx.sample_dat()))
        items = fx.sample_items()
        items[0] = fx.normal_item(101, "ネオハート", "https://neoheart.jp/", "パソコン修理",
                                  [(fx.BASE, 3, 5, 7), (fx.BASE + 3 * fx.DAY, 1, 1, 1)])
        newer = fx.pack(fx.main_file(fx.catalog(items)))
        keywords, points, duplicates = import_archives(self.store, self.previews(newer))
        self.assertEqual((keywords, points, duplicates), (0, 1, 0))
        self.assertEqual(history_overview(self.store)["points"], 6)

    def test_same_query_on_two_urls_stays_separate(self):
        import_archives(self.store, self.previews(fx.sample_dat()))
        catalog = history_catalog(self.store)
        urls = sorted(r["url"] for r in catalog if r["query"] == "パソコン修理")
        self.assertEqual(urls, ["https://neoheart.jp/", "https://neoheart.jp/data/"])
        self.assertEqual(self.store.enable_grc_keywords(), 2)  # distinct search terms
        self.assertEqual(sum(r["enabled"] for r in self.store.keywords()), 3)

    def test_history_points_window_and_csv(self):
        import_archives(self.store, self.previews(fx.sample_dat()))
        series = next(r for r in history_catalog(self.store) if r["item_id"] == 101)
        self.assertEqual(len(history_points(self.store, series["id"])), 3)
        self.assertEqual(len(history_points(self.store, series["id"], days=1)), 1)
        path = self.folder / "h.csv"
        export_history(path, series, history_points(self.store, series["id"]))
        with open(path, encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[2][5:8], ["2", "圏外", "8"])
        self.assertEqual(rows[3][7], "欠測")


if __name__ == "__main__":
    unittest.main()
