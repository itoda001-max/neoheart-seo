"""History persistence shared by the desktop import and archive reports."""
import csv
from datetime import datetime, timedelta

from core import JST, keyword, now
from grc_history import ENGINE_NAMES

SCHEMA = """
CREATE TABLE IF NOT EXISTS grc_imports(
    digest TEXT PRIMARY KEY, main_digest TEXT NOT NULL, imported_at TEXT NOT NULL,
    version TEXT NOT NULL, file_name TEXT NOT NULL, point_count INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS grc_imports_main ON grc_imports(main_digest);
CREATE TABLE IF NOT EXISTS grc_series(
    id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, site TEXT NOT NULL,
    url TEXT NOT NULL, query TEXT NOT NULL, search_key TEXT NOT NULL,
    UNIQUE(item_id, site, url, query)
);
CREATE INDEX IF NOT EXISTS grc_series_search ON grc_series(search_key);
CREATE TABLE IF NOT EXISTS grc_points(
    series_id INTEGER NOT NULL REFERENCES grc_series(id), observed_at INTEGER NOT NULL,
    google INTEGER NOT NULL, yahoo INTEGER NOT NULL, bing INTEGER NOT NULL,
    PRIMARY KEY(series_id, observed_at, google, yahoo, bing)
) WITHOUT ROWID;
"""


def initialize(db):
    db.executescript(SCHEMA)


def import_archives(store, previews):
    """Commit keywords, points and provenance together, or roll back all of them."""
    added_keywords = added_points = duplicates = 0
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        for preview in previews:
            if db.execute("SELECT 1 FROM grc_imports WHERE main_digest=?",
                          (preview.main_digest,)).fetchone():
                duplicates += 1
                if db.execute("SELECT 1 FROM grc_imports WHERE digest=?", (preview.digest,)).fetchone():
                    continue
            else:
                before = db.total_changes
                db.executemany(
                    """INSERT OR IGNORE INTO keywords
                       (site,url,query,norm,group_name,enabled) VALUES (?,?,?,?,?,0)""",
                    ((site, url, query, keyword(query), group) for site, url, query, group in preview.items),
                )
                added_keywords += db.total_changes - before
                for series in preview.series:
                    dimensions = (series.item_id, series.site, series.url, series.query)
                    db.execute("INSERT OR IGNORE INTO grc_series(item_id,site,url,query,search_key) VALUES (?,?,?,?,?)",
                               (*dimensions, keyword(series.query)))
                    series_id = db.execute(
                        "SELECT id FROM grc_series WHERE item_id=? AND site=? AND url=? AND query=?", dimensions
                    ).fetchone()[0]
                    before = db.total_changes
                    db.executemany("INSERT OR IGNORE INTO grc_points VALUES (?,?,?,?,?)",
                                   ((series_id, *point) for point in series.points))
                    added_points += db.total_changes - before
            db.execute("INSERT INTO grc_imports VALUES (?,?,?,?,?,?)",
                       (preview.digest, preview.main_digest, now().isoformat(), preview.version,
                        preview.file_name, preview.point_count))
        db.execute("INSERT INTO activity VALUES (?,?,?)", (
            now().isoformat(), "GRC順位履歴",
            f"検索語候補 {added_keywords:,}件 / 履歴 {added_points:,}件 / 同一主データ {duplicates}件",
        ))
    return added_keywords, added_points, duplicates


def history_catalog(store):
    with store.connect() as db:
        return list(db.execute("SELECT id,item_id,site,url,query,search_key FROM grc_series ORDER BY url COLLATE NOCASE, url, search_key, item_id"))


def history_overview(store):
    with store.connect() as db:
        counts = db.execute(
            """SELECT count(*) AS series, count(DISTINCT search_key) AS keywords
               FROM grc_series"""
        ).fetchone()
        dates = db.execute(
            """SELECT min(first) AS first, max(last) AS last, sum(n) AS points
               FROM (SELECT min(observed_at) first,max(observed_at) last,count(*) n
                     FROM grc_points GROUP BY series_id)"""
        ).fetchone()
        files = db.execute("SELECT file_name FROM grc_imports ORDER BY imported_at, file_name").fetchall()
    return dict(series=counts["series"], keywords=counts["keywords"], first=dates["first"],
                last=dates["last"], points=dates["points"] or 0, files=[row[0] for row in files])


def history_points(store, series_id, days=0):
    with store.connect() as db:
        tail = db.execute("SELECT max(observed_at) FROM grc_points WHERE series_id=?", (series_id,)).fetchone()[0]
        if tail is None:
            return []
        if days:
            first_date = datetime.fromtimestamp(tail, JST).date() - timedelta(days=days-1)
            first = int(datetime.combine(first_date, datetime.min.time(), JST).timestamp())
        else:
            first = 0
        return [tuple(row) for row in db.execute(
            """SELECT observed_at,google,yahoo,bing FROM grc_points
               WHERE series_id=? AND observed_at>=? ORDER BY observed_at,google,yahoo,bing""", (series_id, first))]


def date_at(stamp, with_time=False):
    return datetime.fromtimestamp(stamp, JST).strftime("%Y-%m-%d %H:%M:%S" if with_time else "%Y-%m-%d")


def describe_rank(value):
    if value > 0:
        return str(value)
    return "圏外" if value == -1 else "欠測"


def export_history(path, series, points):
    def safe(value):
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")) else value
    with open(path, "w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(("計測日時（日本時間）", "検索語", "サイト", "登録URL", "GRC項目ID",
                         *ENGINE_NAMES, *(engine + " 記録値" for engine in ENGINE_NAMES)))
        for stamp, *values in points:
            writer.writerow((date_at(stamp, True), safe(series["query"]), safe(series["site"]), safe(series["url"]),
                             series["item_id"], *(describe_rank(value) for value in values), *values))

