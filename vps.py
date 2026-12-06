"""Read-only Search Console collection for a Linux VPS."""
import argparse
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

from core import Store, clean_row, export_csv, keyword, now
from jobs import finish, reserve
from providers import Google, google_authorize

VPS_KEYWORD_LIMIT = 1000
VERSION = json.loads(Path(__file__).with_name("version.json").read_text(encoding="utf-8"))["version"]


def read_sites(path):
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, list) or not records:
        raise ValueError("サイト設定を配列で指定してください。")
    sites, properties = {}, set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("サイト設定にはオブジェクトを指定してください。")
        site_id, prop = row.get("id"), row.get("property")
        if not isinstance(site_id, str) or not re.fullmatch("[a-z0-9][a-z0-9-]{0,39}", site_id):
            raise ValueError("サイトIDは半角英小文字、数字、ハイフンを使用してください。")
        if not isinstance(prop, str) or not re.fullmatch(r"(?:sc-domain:[A-Za-z0-9.-]+|https?://[^/\s?#@]+/[^\s?#]*)", prop):
            raise ValueError(f"{site_id}: Search Consoleのプロパティを確認してください。")
        if site_id in sites or prop in properties:
            raise ValueError("サイトIDまたはプロパティが重複しています。")
        for key in ("keywords", "oauth"):
            if not isinstance(row.get(key), str) or not row[key]:
                raise ValueError(f"{site_id}: {key} ファイルを指定してください。")
        sites[site_id] = {**row, "keywords": path.parent / row["keywords"], "oauth": path.parent / row["oauth"]}
        properties.add(prop)
    return sites


def site_store(root, site):
    store = Store(root / site["id"])
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT value FROM settings WHERE key='vps_property'").fetchone()
        if previous and previous[0] != site["property"]:
            raise ValueError("既存のサイトIDは別プロパティに変更できません。新しいIDを使ってください。")
        db.execute("INSERT OR IGNORE INTO settings VALUES ('vps_property', ?)", (site["property"],))
    return store


def read_credentials(path):
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ValueError("VPSのOAuthファイルは所有者だけが読める権限 (0600) にしてください。")
    credentials = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(credentials, dict) or not all(
        isinstance(credentials.get(key), str) and credentials[key] for key in ("id", "secret", "refresh")
    ):
        raise ValueError("VPS用のOAuthファイルを確認してください。")
    return credentials


def site_queries(site):
    unique = {}
    for line in site["keywords"].read_text(encoding="utf-8-sig").splitlines():
        query = line.strip()
        if query:
            unique.setdefault(keyword(query), query)
    if not 1 <= len(unique) <= VPS_KEYWORD_LIMIT or any(len(query) > 500 for query in unique.values()):
        raise ValueError(f"検索語は1～{VPS_KEYWORD_LIMIT:,}語、1語500文字以内で指定してください。")
    return unique


def today_rows(site, current):
    queries = site_queries(site)
    start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    provider = Google(read_credentials(site["oauth"]), site["property"])
    totals = {}
    for term, row in provider.hourly(list(queries.values()), start, current):
        rank_total, impressions, clicks = totals.get(term, (0, 0, 0))
        totals[term] = (rank_total + row["position"] * row["impressions"],
                        impressions + row["impressions"], clicks + row["clicks"])
    return [clean_row(dict(day=current.date().isoformat(), query=queries[term], engine="Google",
                           kind="平均速報（日本時間）", device="全端末", position=rank / impressions,
                           impressions=impressions, clicks=clicks))
            for term, (rank, impressions, clicks) in sorted(totals.items()) if impressions]


def preview_today(site):
    current = now()
    rows = today_rows(site, current)
    print(f"{site['id']} | {current.date()}（日本時間） | 平均掲載順位・速報")
    if not rows:
        print("当日分は未取得です。")
        return
    print("検索語\t平均掲載順位\t表示回数")
    for row in rows:
        print(f"{row['query']}\t{row['position']:.2f}\t{row['impressions']:,.0f}")


def publish_snapshot(store, site, output):
    current = now()
    rows = [dict(row) for row in store.history(engine="Google", days=90) if row["kind"] == "平均"]
    rows.extend(today_rows(site, current))
    snapshot = dict(schema=1, property=site["property"], generated_at=current.isoformat(), rows=rows)
    output = Path(output)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(snapshot, stream, ensure_ascii=False, allow_nan=False)
        temporary.chmod(0o640)
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(rows)


def collect_site(root, site, manual_days=None):
    store = site_store(root, site)
    unique = site_queries(site)
    signature = json.dumps(sorted(unique.values()), ensure_ascii=False)
    # Google documents Search Analytics dates in Pacific time.
    current = now()
    today = current.astimezone(ZoneInfo("America/Los_Angeles")).date()
    last = store.setting("vps_last_success")
    job = f"vps-google:{current.date()}:{manual_days or 'scheduled'}"
    if not reserve(store, job, retry=True):
        return "同日の処理は完了済み、または実行中です。"
    try:
        days = manual_days
        if days is None:
            if not last or signature != store.setting("vps_query_set"):
                days = 35
            else:
                days = min(90, max(7, (today - date.fromisoformat(last)).days + 3))
        provider = Google(read_credentials(site["oauth"]), site["property"])
        rows = provider.collect(list(unique.values()), today - timedelta(days=days - 1), today)
        count = store.add_rows(rows, refresh=True)
        matched = len({keyword(row["query"]) for row in rows})
        message = f"{days}日分、{len(unique):,}語を照会、{matched:,}語に実績（{count:,}行）"
        if manual_days is None or days >= 35:
            store.save({"vps_last_success": today.isoformat(), "vps_query_set": signature})
        finish(store, job, "done", message)
        store.log("VPS計測", message)
        return message
    except Exception as exc:
        finish(store, job, "failed", type(exc).__name__)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--config", type=Path, default=Path("sites.json"))
    parser.add_argument("--data-dir", type=Path, default=Path("vps-data"))
    commands = parser.add_subparsers(dest="command", required=True)
    auth = commands.add_parser("authorize", help="ブラウザーで承認してVPS用OAuthファイルを作る")
    auth.add_argument("client_json", type=Path)
    auth.add_argument("output", type=Path)
    run = commands.add_parser("collect")
    run.add_argument("--site")
    run.add_argument("--days", type=int, choices=range(1, 91), metavar="1..90")
    preview = commands.add_parser("today", help="当日の速報を確認する（履歴DBへ保存しない）")
    preview.add_argument("site")
    snapshot = commands.add_parser("snapshot")
    snapshot.add_argument("site")
    snapshot.add_argument("output", type=Path)
    export = commands.add_parser("export")
    export.add_argument("site")
    export.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "authorize":
        creds = google_authorize(args.client_json)
        with os.fdopen(os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w",
                       encoding="utf-8") as stream:
            json.dump(creds, stream)
        return 0
    sites = read_sites(args.config)
    if args.command == "today":
        if args.site not in sites:
            parser.error("指定されたサイトIDがありません。")
        preview_today(sites[args.site])
        return 0
    if args.command == "snapshot":
        if args.site not in sites:
            parser.error("指定されたサイトIDがありません。")
        site = sites[args.site]
        print(f"同期データ {publish_snapshot(site_store(args.data_dir, site), site, args.output):,}行")
        return 0
    if args.command == "export":
        if args.site not in sites:
            parser.error("指定されたサイトIDがありません。")
        store = site_store(args.data_dir, sites[args.site])
        if args.output.exists():
            parser.error("新しい出力ファイル名を指定してください。")
        export_csv(args.output, store.history(engine="Google"))
        return 0
    if args.site and args.site not in sites:
        parser.error("指定されたサイトIDがありません。")
    if args.days and not args.site:
        parser.error("期間指定には --site を指定してください。")
    failed = False
    for site_id in ([args.site] if args.site else sites):
        try:
            print(f"{site_id}: {collect_site(args.data_dir, sites[site_id], args.days)}", flush=True)
        except Exception as exc:
            failed = True
            # Avoid echoing file paths or token data from unexpected exceptions.
            message = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else type(exc).__name__
            print(f"{site_id}: {message}", file=sys.stderr, flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

