"""Site-scoped organic rankings from Apinoa's search results API."""
from datetime import datetime
from urllib.parse import urlencode, urlsplit

from core import JST, clean_row, keyword, now
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENGINES = {"bing": "Bing", "yahoo-japan": "Yahoo! JAPAN"}
DEPTH = 10
KIND = "定点"
REGION = "日本"
DEVICE = "不明"


def target_matches(target, result):
    result_url = urlsplit(result)
    host = result_url.hostname or ""
    if target.startswith("sc-domain:"):
        domain = target.removeprefix("sc-domain:").lower()
        return host == domain or host.endswith("." + domain)
    prefix = urlsplit(target)
    if prefix.hostname != host or prefix.scheme != result_url.scheme or prefix.port != result_url.port:
        return False
    path = prefix.path.rstrip("/")
    return result_url.path == path or result_url.path.startswith(path + "/") or not path


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(url, headers):
    try:
        with build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=15) as response:
            return json.loads(response.read(2 * 1024 * 1024))
    except HTTPError as exc:
        raise ValueError(f"HTTP {exc.code}") from None
    except (URLError, TimeoutError) as exc:
        raise ValueError("提供元との通信に失敗しました。") from exc


def search(engine, query, target, api_key):
    url = "https://gateway.apinoa.com/v1/" + engine + "/search?" + urlencode(
        {"q": query, "country": "JP", "type": "web", "limit": DEPTH})
    envelope = request_json(url, headers={"x-api-key": api_key})
    if envelope.get("success") is not True:
        raise ValueError("提供元が検索結果を返しませんでした。")
    payload = envelope["data"]
    if payload.get("engine") != engine or keyword(payload.get("query", "")) != keyword(query):
        raise ValueError("応答の検索エンジンまたは検索語が一致しません。")
    if payload.get("country") not in (None, "JP") or payload.get("type") != "web":
        raise ValueError("日本のウェブ検索結果を確認できません。")
    stamp = datetime.fromisoformat(payload["fetchedAt"])
    if stamp.tzinfo is None or stamp.astimezone(JST).date() != now().date():
        raise ValueError("当日の計測日時を確認できません。")
    outcome = payload["outcome"]
    if outcome not in ("results", "noResults"):
        raise ValueError("有効な検索結果を確認できません。")
    items = [item for item in payload["items"] if item["type"] == "organic"]
    positions = {item["position"] for item in items if type(item["position"]) is int and 1 <= item["position"] <= DEPTH}
    matched = [item["position"] for item in items if item["position"] in positions
               and target_matches(target, item["url"])]
    rank = min(matched, default=None)
    if rank is not None:
        status = "取得"
    elif outcome == "noResults" or positions == set(range(1, DEPTH + 1)):
        status = "10位以内に未掲載"
    else:
        status = "取得範囲不足"
    return clean_row(dict(day=stamp.astimezone(JST).date().isoformat(), query=query,
                          engine=ENGINES[engine], kind=KIND, device=DEVICE, region=REGION,
                          position=rank, status=status))

