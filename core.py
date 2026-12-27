"""Local persistence and execution model shared by the UI and scheduled worker."""
import csv
import math
import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

ACTIVE_LIMIT = 1000
LIMIT_NOTICE_AT = 900
JST = timezone(timedelta(hours=9))
ROOT = Path(os.environ.get("NEOHEART_SEO_DATA", Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "NeoHeartSEO"))
FIELDS = ("day", "query", "engine", "kind", "device", "url", "region", "position",
          "impressions", "clicks", "status")


def now():
    return datetime.now(JST)


def keyword(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def site_url(value):
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username
            or url.password or any(c.isspace() for c in value)):
        raise ValueError("有効な http / https URL を入力してください。")
    return value


def clean_row(record):
    row = dict(zip(FIELDS, (str(record.get(key) if record.get(key) is not None else "").strip() for key in FIELDS)))
    row["day"] = date.fromisoformat(row["day"]).isoformat()
    if not row["query"] or len(row["query"]) > 500:
        raise ValueError("検索語が未指定または長すぎます。")
    row["engine"] = row["engine"] or "不明"
    row["kind"] = row["kind"] or "定点"
    row["device"] = row["device"] or "不明"
    row["status"] = row["status"] or "取得"
    if row["url"]:
        site_url(row["url"])
    for key in ("position", "impressions", "clicks"):
        if row[key] == "":
            row[key] = None
            continue
        number = float(row[key])
        if not math.isfinite(number) or number < 0 or (key == "position" and number < 1):
            raise ValueError("順位・表示回数・クリック数の値が不正です。")
        row[key] = number
    if row["status"] != "取得" and row["position"] is not None:
        raise ValueError("取得できなかった行には順位を入力できません。")
    return row


class Store:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "seo.sqlite3"
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS keywords(
                    site TEXT NOT NULL, url TEXT NOT NULL, query TEXT NOT NULL, norm TEXT NOT NULL,
                    group_name TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(site,url,norm)
                );
                CREATE TABLE IF NOT EXISTS metrics(
                    day TEXT NOT NULL, query TEXT NOT NULL, engine TEXT NOT NULL, kind TEXT NOT NULL,
                    device TEXT NOT NULL, url TEXT NOT NULL, region TEXT NOT NULL,
                    position REAL, impressions INTEGER, clicks INTEGER, status TEXT NOT NULL,
                    UNIQUE(day,query,engine,kind,device,url,region)
                );
                CREATE INDEX IF NOT EXISTS metrics_query ON metrics(query,day);
                CREATE TABLE IF NOT EXISTS activity(
                    time TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs(
                    id TEXT PRIMARY KEY, state TEXT NOT NULL, time TEXT NOT NULL, detail TEXT NOT NULL
                );
            """)
            from grc_store import initialize
            initialize(db)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def setting(self, key, default=""):
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def save(self, values):
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", values.items())

    def log(self, action, detail):
        with self.connect() as db:
            db.execute("INSERT INTO activity VALUES (?,?,?)", (now().isoformat(), action, detail))

    def add_keywords(self, entries, enabled=True):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            added = 0
            for site, url, query, group in entries:
                if not keyword(query) or len(query) > 500:
                    raise ValueError("検索語を確認してください。")
                added += db.execute(
                    "INSERT OR IGNORE INTO keywords(site,url,query,norm,group_name,enabled) VALUES(?,?,?,?,?,?)",
                    (site, site_url(url), query, keyword(query), group, int(enabled))
                ).rowcount
            self.check_enabled_limit(db)
            return added

    @staticmethod
    def check_enabled_limit(db):
        count = db.execute("SELECT count(DISTINCT norm) FROM keywords WHERE enabled=1").fetchone()[0]
        if count > ACTIVE_LIMIT:
            raise ValueError(f"Windows基本版の有効検索語は{ACTIVE_LIMIT}語までです。")

    def keywords(self):
        with self.connect() as db:
            return db.execute("SELECT rowid,* FROM keywords ORDER BY site, query").fetchall()

    def toggle(self, rowids):
        with self.connect() as db:
            db.executemany("UPDATE keywords SET enabled=1-enabled WHERE rowid=?", ((rid,) for rid in rowids))
            self.check_enabled_limit(db)

    def enable_keywords(self, rowids):
        with self.connect() as db:
            db.executemany("UPDATE keywords SET enabled=1 WHERE rowid=?", ((rid,) for rid in rowids))
            self.check_enabled_limit(db)

    def enable_grc_keywords(self):
        with self.connect() as db:
            db.execute("""UPDATE keywords SET enabled=1 WHERE enabled=0 AND EXISTS (
                          SELECT 1 FROM grc_series AS grc WHERE grc.search_key=keywords.norm
                          AND grc.url=keywords.url AND grc.site=keywords.site)""")
            self.check_enabled_limit(db)
            return db.execute("SELECT count(DISTINCT norm) FROM keywords WHERE enabled=1").fetchone()[0]

    def edit_keyword(self, rowid, site, url, query, group):
        if not keyword(query) or len(query) > 500:
            raise ValueError("検索語を確認してください。")
        with self.connect() as db:
            try:
                db.execute("UPDATE keywords SET site=?, url=?, query=?, norm=?, group_name=? WHERE rowid=?",
                           (site, site_url(url), query, keyword(query), group, rowid))
            except sqlite3.IntegrityError:
                raise ValueError("同じサイト・対象URLに既に登録されている検索語です。") from None
            self.check_enabled_limit(db)

    def add_rows(self, entries, refresh=False, *, snapshot_time=None):
        statement = "INSERT OR IGNORE INTO metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)"
        if refresh:
            statement = """INSERT INTO metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(day,query,engine,kind,device,url,region) DO UPDATE SET
                position=excluded.position, impressions=excluded.impressions,
                clicks=excluded.clicks,status=excluded.status"""
        with self.connect() as db:
            if snapshot_time is not None:
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute("SELECT value FROM settings WHERE key='vps_snapshot_generated_at'").fetchone()
                if previous and snapshot_time <= datetime.fromisoformat(previous[0]):
                    return None
            before = db.total_changes
            db.executemany(statement, (tuple(row[k] for k in FIELDS) for row in entries))
            count = db.total_changes - before
            if snapshot_time is not None:
                db.execute("INSERT OR REPLACE INTO settings VALUES ('vps_snapshot_generated_at', ?)",
                           (snapshot_time.isoformat(),))
            return count

    def history(self, query="", engine="", days=0, device="", url="", limit=0, since=""):
        where, args = [], []
        if since:
            where.append("day>=?")
            args.append(since)
        for field, value in (("query", query), ("engine", engine), ("device", device), ("url", url)):
            if value:
                where.append(field + "=?")
                args.append(value)
        if days:
            where.append("day>=?")
            args.append((now().date() - timedelta(days=days-1)).isoformat())
        sql = "SELECT * FROM metrics"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY day DESC,query,engine,kind,device,url"
        if limit:
            sql += " LIMIT ?"
            args.append(limit)
        with self.connect() as db:
            return db.execute(sql, args).fetchall()

    def latest_manual(self, queries=None, before=""):
        """Latest hand-checked fixed-point rank per (normalized query, engine)."""
        sql = """SELECT m.* FROM metrics AS m WHERE m.kind='手動定点' AND m.day = (
                     SELECT max(day) FROM metrics AS n WHERE n.kind='手動定点'
                     AND n.query=m.query AND n.engine=m.engine AND (?='' OR n.day<=?))"""
        wanted = {keyword(query) for query in queries} if queries is not None else None
        latest = {}
        with self.connect() as db:
            for row in db.execute(sql + " ORDER BY m.day, m.rowid", (before, before)):
                key = (keyword(row["query"]), row["engine"])
                if wanted is None or key[0] in wanted:
                    latest[key] = row
        return latest

    def backup(self, target):
        target = Path(target)
        if target.exists():
            raise ValueError("バックアップ先には新しいファイル名を指定してください。")
        dest = sqlite3.connect(target)
        try:
            with self.connect() as db:
                db.backup(dest)
        finally:
            dest.close()

    def restore(self, source):
        source = Path(source).resolve()
        if source == self.path.resolve():
            raise ValueError("現在開いているDBは復元元に指定できません。")
        db = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
        try:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("バックアップの整合性を確認できません。")
            expected = {"settings", "keywords", "metrics", "activity", "jobs"}
            actual = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not expected.issubset(actual):
                raise ValueError("NeoHeart SEOのバックアップではありません。")
            with self.connect() as dest:
                db.backup(dest)
            from grc_store import initialize
            with self.connect() as db:
                initialize(db)
            self.save({"schedule_enabled": "0", "mail_enabled": "0"})
        finally:
            db.close()


def csv_preview(path):
    try:
        content = Path(path).read_text(encoding="utf-8-sig")
    except UnicodeError:
        content = Path(path).read_text(encoding="cp932")
    import io
    reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
    aliases = {
        "date": "day", "日付": "day", "検索語": "query", "検索キーワード": "query",
        "キーワード": "query", "順位": "position", "URL": "url", "検索エンジン": "engine",
        "表示回数": "impressions", "クリック数": "clicks", "端末": "device"
    }
    if not {"day", "query"} <= {aliases.get(k, k) for k in (reader.fieldnames or [])}:
        raise ValueError("CSVに日付（day）と検索語（query）の列が必要です。")
    rows, errors = [], []
    for row in reader:
        try:
            value = {aliases.get(k, k): v for k, v in row.items()}
            if value.get("day"):
                d = value["day"].replace("/", "-").split(" ")[0]
                value["day"] = datetime.strptime(d, "%Y-%m-%d").date().isoformat()
            rows.append(clean_row(value))
        except (ValueError, TypeError):
            errors.append(reader.line_num)
    return rows, errors


def export_csv(path, rows):
    def safe(value):
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(FIELDS)
        writer.writerows([safe(row[k]) for k in FIELDS] for row in rows)

