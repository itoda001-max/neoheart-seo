"""Official search data adapters and local Windows credential storage."""
import base64
import ctypes
import hashlib
import http.client
import ipaddress
import json
import re
import secrets
import socket
import ssl
import webbrowser
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

from core import clean_row, keyword, now

TOKEN = "https://oauth2.googleapis.com/token"


class Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, protect):
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, output = Blob(len(data), buffer), Blob()
    crypt = ctypes.windll.crypt32
    operation = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ValueError("Windows資格情報を読み書きできません。")
    try:
        return ctypes.string_at(output.data, output.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(output.data, ctypes.c_void_p))


def secret_save(store, name, value):
    path = store.root / (name + ".dpapi")
    if value:
        temporary = path.with_suffix(".pending")
        temporary.write_bytes(dpapi(json.dumps(value).encode(), True))
        temporary.replace(path)
    else:
        path.unlink(missing_ok=True)


def secret_read(store, name):
    path = store.root / (name + ".dpapi")
    return json.loads(dpapi(path.read_bytes(), False)) if path.exists() else None


def request_json(url, body=None, headers=None, form=False):
    headers = dict(headers or {})
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        body = (urlencode(body) if form else json.dumps(body)).encode()
    try:
        with urlopen(Request(url, body, headers), timeout=25) as response:
            return json.loads(response.read(24 * 1024 * 1024))
    except HTTPError as exc:
        raise ValueError("取得元がHTTP %dを返しました。権限・利用枠・接続設定を確認してください。" % exc.code) from None
    except (URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
        raise ValueError("取得元との通信または応答形式に問題があります。") from None


def google_authorize(client_path):
    client = json.loads(Path(client_path).read_text(encoding="utf-8-sig")).get("installed")
    if not client or not client.get("client_id") or not client.get("client_secret"):
        raise ValueError("Googleのデスクトップアプリ用OAuth JSONを指定してください。")
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    received = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlsplit(self.path)
            args = parse_qs(parsed.query)
            if parsed.path != "/" or args.get("state") != [state]:
                self.send_error(400)
                return
            received.update(args)
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("操作を受け付けました。アプリ画面に戻ってください。".encode())

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        import time
        redirect = "http://127.0.0.1:%s/" % server.server_port
        params = {"client_id": client["client_id"], "redirect_uri": redirect,
                  "response_type": "code", "scope": "https://www.googleapis.com/auth/webmasters.readonly",
                  "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                  "access_type": "offline", "prompt": "consent"}
        webbrowser.open("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params))
        server.timeout = 1
        deadline = time.monotonic() + 180
        while not received and time.monotonic() < deadline:
            server.handle_request()
    if not received.get("code"):
        raise ValueError("Googleの認証が取り消されたか、時間切れになりました。")
    tokens = request_json(TOKEN, {
        "code": received["code"][0], "client_id": client["client_id"], "client_secret": client["client_secret"],
        "redirect_uri": redirect, "code_verifier": verifier, "grant_type": "authorization_code",
    }, form=True)
    if not tokens.get("refresh_token"):
        raise ValueError("定期取得に必要なOAuth更新トークンを受け取れませんでした。")
    return {"id": client["client_id"], "secret": client["client_secret"], "refresh": tokens["refresh_token"]}


def google_query_filters(queries):
    """Bound each RE2 expression, including original spellings from the archive."""
    variants = sorted({value for query in queries for value in (query, keyword(query)) if value})
    batch, size = [], 0
    for variant in variants:
        escaped = re.escape(variant).replace(r"\ ", r"\s+")
        length = len(escaped.encode("utf-8")) + 1
        if batch and (len(batch) >= 40 or size + length > 3000):
            yield "(?i)^(?:" + "|".join(batch) + ")$"
            batch, size = [], 0
        batch.append(escaped)
        size += length
    if batch:
        yield "(?i)^(?:" + "|".join(batch) + ")$"


class Google:
    name = "Google"

    def __init__(self, creds, property_name):
        self.creds, self.property = creds, property_name

    def collect(self, queries, start, end):
        results = []
        for (day, query, device), row in self.query_rows(queries, start, end).items():
            results.append(clean_row(dict(day=day, query=query, device=device, url="",
                engine=self.name, kind="平均", position=row["position"],
                impressions=row["impressions"], clicks=row["clicks"])))
        return results

    def hourly(self, queries, start, end):
        pacific = ZoneInfo("America/Los_Angeles")
        rows = self.query_rows(queries, start.astimezone(pacific).date(), end.astimezone(pacific).date(), hourly=True)
        for (hour, query, _), row in rows.items():
            observed = datetime.fromisoformat(hour)
            if start <= observed <= end:
                yield keyword(query), row

    def query_rows(self, queries, start, end, *, hourly=False):
        token = request_json(TOKEN, {"grant_type": "refresh_token", "client_id": self.creds["id"],
                                     "client_secret": self.creds["secret"],
                                     "refresh_token": self.creds["refresh"]}, form=True)["access_token"]
        endpoint = "https://www.googleapis.com/webmasters/v3/sites/" + quote(self.property, safe="") + "/searchAnalytics/query"
        wanted = {keyword(q) for q in queries}
        results = {}
        for expression in google_query_filters(queries):
            offset = 0
            while True:
                body = {"startDate": start.isoformat(), "endDate": end.isoformat(), "type": "web",
                        "dimensions": ["hour" if hourly else "date", "query", "device"], "rowLimit": 25000,
                        "startRow": offset, "dataState": "hourly_all" if hourly else "final",
                        "dimensionFilterGroups": [{"filters": [{"dimension": "query",
                            "operator": "includingRegex", "expression": expression}]}]}
                rows = request_json(endpoint, body, {"Authorization": "Bearer " + token}).get("rows", [])
                for row in rows:
                    if keyword(row["keys"][1]) in wanted:
                        results[tuple(row["keys"])] = row
                if len(rows) < 25000:
                    break
                offset += 25000
        return results


class Bing:
    name = "Bing"

    def __init__(self, api_key, property_name):
        self.api_key, self.property = api_key, property_name

    def collect(self, queries, start, end):
        endpoint = "https://ssl.bing.com/webmaster/api.svc/json/GetQueryStats?" + urlencode(
            {"siteUrl": self.property, "apikey": self.api_key})
        rows = request_json(endpoint).get("d")
        if not isinstance(rows, list):
            raise ValueError("Bing検索実績の応答形式を確認できません。")
        wanted = {keyword(q) for q in queries}
        output = []
        for row in rows:
            if keyword(row["Query"]) not in wanted:
                continue
            value = row["Date"]
            legacy = re.fullmatch(r"/Date\((-?\d+)([+-]\d{4})?\)/", value)
            if legacy:
                offset = legacy[2]
                zone = timezone(timedelta(minutes=(int(offset[1:3])*60 + int(offset[3:5]))
                                          * (1 if offset[0] == "+" else -1))) if offset else timezone.utc
                day = datetime.fromtimestamp(int(legacy[1])/1000, zone).date()
            else:
                day = datetime.fromisoformat(value.replace("Z", "+00:00")).date()
            if start <= day <= end:
                # Bing reports 0 or -1 when a day has no ranked impression.
                position = row.get("AvgImpressionPosition")
                if not isinstance(position, (int, float)) or position < 1:
                    position = ""
                output.append(clean_row(dict(day=day.isoformat(), query=row["Query"],
                    engine="Bing", kind="平均", device="全端末", position=position,
                    impressions=row.get("Impressions", 0), clicks=row.get("Clicks", 0))))
        return output


class PageHead(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active, self.parts = "", {"title": [], "h1": [], "h2": []}

    def handle_starttag(self, tag, attrs):
        if tag in self.parts:
            self.active = tag

    def handle_endtag(self, tag):
        if tag == self.active:
            self.active = ""

    def handle_data(self, data):
        if self.active and data.strip():
            self.parts[self.active].append(" ".join(data.split())[:150])


def read_public_page(url, path):
    host = url.hostname
    if not host or url.port not in (None, 443) or url.username or url.password or url.scheme != "https":
        raise ValueError("調査できるのは公開HTTPSページです。")
    host = host.encode("idna").decode()
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("公開ネットワークのURLを入力してください。")
    address = addresses[0][4][0]
    connection = http.client.HTTPSConnection(host, timeout=12, context=ssl.create_default_context())
    connection._create_connection = lambda _address, timeout, source: socket.create_connection(
        (address, 443), timeout, source)
    try:
        connection.request("GET", path, headers={"User-Agent": "NeoHeartSEO", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        return response.status, response.read(768 * 1024).decode(
            response.headers.get_content_charset() or "utf-8", errors="replace")
    finally:
        connection.close()


def suggestions(url, preferred, region):
    parsed = urlsplit(url)
    status, robots_text = read_public_page(parsed, "/robots.txt")
    robot = RobotFileParser()
    if status == 200:
        robot.parse(robots_text.splitlines())
        if not robot.can_fetch("NeoHeartSEO", url):
            raise ValueError("robots.txtで調査が許可されていません。")
    elif status not in (404, 410):
        raise ValueError("サイトのrobots.txtを確認できません。正規URLを入力してください。")
    from urllib.parse import urlunsplit
    path = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    status, html = read_public_page(parsed, path)
    if status != 200:
        raise ValueError("サイトがHTTP %sを返しました。転送後の公開URLを入力してください。" % status)
    parser = PageHead()
    parser.feed(html)
    result = []
    for term in preferred:
        result.append((term, "入力した優先語", url))
        if region:
            result.append((region + " " + term, "対応地域と優先語", url))
    for tag in ("h1", "h2", "title"):
        for part in parser.parts[tag][:15]:
            for text in re.split(r"[｜|｜／]", part):
                text = text.strip()
                if 2 <= len(text) <= 60:
                    result.append((text, tag + " の公開見出し", url))
    unique = {}
    for row in result:
        unique.setdefault(keyword(row[0]), row)
    return list(unique.values())[:50]

