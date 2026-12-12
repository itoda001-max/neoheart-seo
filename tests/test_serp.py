import unittest
from unittest import mock

import support  # noqa: F401
import serp
from core import now


def envelope(engine, items, query="パソコン修理", fetched=None, mkt="ja-JP"):
    fetched = fetched or now().isoformat()
    if engine == "bing":
        data = {"query": query, "mkt": mkt, "results": items}
        api = "bing"
    else:
        data = {"query": query, "organic_results": items}
        api = "yahoo-japan-search"
    return {"ok": True, "data": data, "meta": {"api": api, "fetched_at": fetched}}


def results(urls):
    return [{"position": i + 1, "url": url} for i, url in enumerate(urls)]


class TargetTest(unittest.TestCase):
    def test_domain_and_prefix_properties(self):
        self.assertTrue(serp.target_matches("sc-domain:neoheart.jp", "https://www.neoheart.jp/a"))
        self.assertFalse(serp.target_matches("sc-domain:neoheart.jp", "https://notneoheart.jp/"))
        self.assertTrue(serp.target_matches("https://neoheart.jp/", "https://neoheart.jp/x"))
        self.assertFalse(serp.target_matches("https://neoheart.jp/", "http://neoheart.jp/x"))
        self.assertTrue(serp.target_matches("https://neoheart.jp/blog/", "https://neoheart.jp/blog/a"))
        self.assertFalse(serp.target_matches("https://neoheart.jp/blog/", "https://neoheart.jp/blogger"))


class SearchTest(unittest.TestCase):
    def run_search(self, engine, items, **kwargs):
        with mock.patch.object(serp, "request_json", return_value=envelope(engine, items, **kwargs)):
            return serp.search(engine, "パソコン修理", "sc-domain:neoheart.jp", "key")

    def test_found_rank(self):
        urls = ["https://a.jp/"] * 3 + ["https://neoheart.jp/x"] + ["https://b.jp/"] * 6
        row = self.run_search("bing", results(urls))
        self.assertEqual((row["position"], row["status"], row["engine"]), (4, "取得", "Bing"))

    def test_not_in_top10_vs_incomplete(self):
        self.assertEqual(self.run_search("yahoo-japan", results(["https://a.jp/"] * 10))["status"],
                         "10位以内に未掲載")
        self.assertEqual(self.run_search("yahoo-japan", results(["https://a.jp/"] * 7))["status"],
                         "取得範囲不足")

    def test_tolerates_entries_without_url(self):
        items = results(["https://a.jp/"] * 10)
        items[2] = {"position": 3}
        items[4]["url"] = None
        self.assertEqual(self.run_search("bing", items)["status"], "10位以内に未掲載")

    def test_rejects_mismatched_response(self):
        for kwargs in (dict(query="別"), dict(mkt="en-US"), dict(fetched="2020-01-01T00:00:00+00:00")):
            with self.subTest(kwargs), self.assertRaises(ValueError):
                self.run_search("bing", results(["https://a.jp/"] * 10), **kwargs)


if __name__ == "__main__":
    unittest.main()
