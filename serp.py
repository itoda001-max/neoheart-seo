"""Site-scoped organic rankings from the ReefAPI search results API."""
from datetime import datetime
from urllib.parse import urlsplit

from core import JST, clean_row, keyword, now
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENGINES = {"bing": "Bing", "yahoo-japan": "Yahoo! JAPAN"}
CREDITS = {"bing": 1, "yahoo-japan": 2}
API_ROOT = "https://api.reefapi.com"
DEPTH = 10
KIND = "定点"
REGION = "日本"
DEVICES = {"bing": "DESKTOP", "yahoo-japan": "不明"}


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


def request_json(path, api_key, body=None):
    headers = {"x-api-key": api_key}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    try:
        request = Request(API_ROOT + path, data, headers)
        with build_opener(NoRedirect()).open(request, timeout=15) as response:
            return json.loads(response.read(2 * 1024 * 1024))
    except HTTPError as exc:
        raise ValueError(f"HTTP {exc.code}") from None
    except (URLError, TimeoutError) as exc:
        raise ValueError("提供元との通信に失敗しました。") from exc


def available_credits(api_key):
    envelope = request_json("/account/v1/credits", api_key)
    if envelope.get("ok") is not True:
        raise ValueError("ReefAPIの残高を確認できません。")
    return int(envelope["data"]["remaining"])


def search(engine, query, target, api_key):
    if engine == "bing":
        path = "/bing/v1/search"
        body = {"q": query, "mkt": "ja-JP", "count": DEPTH}
        source, field = "bing", "results"
    else:
        path = "/yahoo-japan-search/v1/search"
        body = {"query": query, "page": 1}
        source, field = "yahoo-japan-search", "organic_results"
    envelope = request_json(path, api_key, body)
    if envelope.get("ok") is not True:
        raise ValueError("提供元が検索結果を返しませんでした。")
    payload, meta = envelope["data"], envelope["meta"]
    if (meta.get("api") != source or keyword(payload.get("query", "")) != keyword(query)
            or (engine == "bing" and payload.get("mkt") != "ja-JP")):
        raise ValueError("応答の検索エンジン・地域または検索語が一致しません。")
    stamp = datetime.fromisoformat(meta["fetched_at"])
    if stamp.tzinfo is None or stamp.astimezone(JST).date() != now().date():
        raise ValueError("当日の計測日時を確認できません。")
    items = [row for row in payload.get(field) or () if isinstance(row, dict)]
    positions = {row.get("position") for row in items
                 if type(row.get("position")) is int and 1 <= row["position"] <= DEPTH}
    rank = min((row["position"] for row in items if row.get("position") in positions
                and isinstance(row.get("url"), str) and target_matches(target, row["url"])), default=None)
    if rank is not None:
        status = "取得"
    elif positions == set(range(1, DEPTH + 1)):
        status = "10位以内に未掲載"
    else:
        status = "取得範囲不足"
    return clean_row(dict(day=stamp.astimezone(JST).date().isoformat(), query=query,
                          engine=ENGINES[engine], kind=KIND, device=DEVICES[engine], region=REGION,
                          position=rank, status=status))
