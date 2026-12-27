"""Local collection, reports and job orchestration. UI-independent."""
from datetime import date, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path
import smtplib
import ssl
import subprocess
import sys

from core import keyword, now
from providers import Bing, Google, secret_read
from vps_sync import config_file, stale_notice, synchronize

TASK_KEY = "NeoHeart SEO - Windows"


def windows_schedule(enable, data_dir=None):
    if not getattr(sys, "frozen", False):
        raise ValueError("予約登録には配布版の実行ファイルを使用してください。")
    import hashlib
    from core import ROOT
    task = TASK_KEY
    launch = [sys.executable, "--scheduled"]
    if data_dir is not None and Path(data_dir).resolve() != ROOT.resolve():
        absolute = str(Path(data_dir).resolve())
        task += " - " + hashlib.sha256(absolute.casefold().encode()).hexdigest()[:10]
        launch.extend(("--data-dir", absolute))
    if enable:
        command = ["/Create", "/F", "/TN", task, "/SC", "MINUTE", "/MO", "30",
                   "/TR", subprocess.list2cmdline(launch), "/IT"]
    else:
        command = ["/Delete", "/TN", task, "/F"]
    result = subprocess.run(["schtasks.exe", *command], capture_output=True, timeout=20,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode and enable:
        raise ValueError("Windowsの予約タスクを登録できません。実行ユーザーの権限を確認してください。")


def adapters(store):
    properties = [("google", "google_property", Google), ("bing", "bing_property", Bing)]
    for name, setting, provider in properties:
        credentials = secret_read(store, name)
        property_name = store.setting(setting)
        if credentials and property_name:
            yield provider(credentials, property_name)


def collect(store, days=35, planned=None):
    queries = sorted({r["query"] for r in store.keywords() if r["enabled"]})
    requested = len({keyword(query) for query in queries})
    if not queries:
        raise ValueError("有効なキーワードを登録してください。")
    sources = list(adapters(store))
    if not sources:
        raise ValueError("設定でGoogleまたはBingを接続してください。")
    end = now().date()
    messages = []
    for provider in sources:
        job = "%s:%s" % (planned, provider.name) if planned else None
        if job and not reserve(store, job, retry=True):
            continue
        try:
            rows = provider.collect(queries, end-timedelta(days=days-1), end)
            count = store.add_rows(rows, refresh=True)
            matched = len({keyword(row["query"]) for row in rows})
            message = f"{provider.name} {matched:,}/{requested:,}語に実績あり（{count:,}行を保存）"
            if job:
                finish(store, job, "done", message)
            store.log("計測", message)
        except Exception as exc:
            message = provider.name + " 取得失敗 " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            if job:
                finish(store, job, "failed", message)
            store.log("取得失敗", message)
        messages.append(message)
    return "\n".join(messages) or "本日の予定は処理済みです。"


def reserve(store, key, retry):
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT state,time FROM jobs WHERE id=?", (key,)).fetchone()
        if old:
            from datetime import datetime
            if old["state"] == "done" or not retry:
                return False
            if old["state"] == "running" and now()-datetime.fromisoformat(old["time"]) < timedelta(minutes=30):
                return False
        db.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)", (key, "running", now().isoformat(), ""))
        return True


def finish(store, key, state, message):
    with store.connect() as db:
        db.execute("UPDATE jobs SET state=?, time=?, detail=? WHERE id=?",
                   (state, now().isoformat(), message, key))


ALERT_DROP = 5
ALERT_LINES = 10
ALERT_MIN_IMPRESSIONS = 10


def rank_alerts(store, rows, current, prior):
    """Large drops: hand-checked fixed points first, then Google averages with enough impressions."""
    alerts = []
    now_ranks = store.latest_manual(before=current[1].isoformat())
    old_ranks = store.latest_manual(before=prior[1].isoformat())
    for key, row in sorted(now_ranks.items()):
        old = old_ranks.get(key)
        if old is None or row["day"] < current[0].isoformat() or old["day"] < prior[0].isoformat():
            continue
        if old["position"] is None:
            continue
        if row["position"] is None:
            alerts.append(f"手動定点 {row['engine']}「{row['query']}」 {old['position']:.0f}位 → 未掲載")
        elif row["position"] - old["position"] >= ALERT_DROP:
            alerts.append(f"手動定点 {row['engine']}「{row['query']}」 {old['position']:.0f}位 → {row['position']:.0f}位")

    def averages(begin, finish):
        totals = {}
        for r in rows:
            if (r["engine"] == "Google" and r["position"] is not None and r["impressions"]
                    and begin.isoformat() <= r["day"] <= finish.isoformat()):
                key = keyword(r["query"])
                weight, impressions, label = totals.get(key, (0, 0, r["query"]))
                totals[key] = (weight + r["position"] * r["impressions"], impressions + r["impressions"], label)
        return {key: (weight / impressions, impressions, label)
                for key, (weight, impressions, label) in totals.items() if impressions >= ALERT_MIN_IMPRESSIONS}

    latest, earlier = averages(*current), averages(*prior)
    drops = sorted(((value[0] - earlier[key][0], key) for key, value in latest.items()
                    if key in earlier and value[0] - earlier[key][0] >= ALERT_DROP), reverse=True)
    for delta, key in drops:
        alerts.append(f"Google実績「{latest[key][2]}」 平均 {earlier[key][0]:.1f} → {latest[key][0]:.1f}"
                      f"（表示 {latest[key][1]:,.0f}回）")
    return alerts[:ALERT_LINES]


def period(store, day, cycle):
    if cycle == "monthly":
        end = day.replace(day=1)-timedelta(days=1)
        start = end.replace(day=1)
        prior_end = start-timedelta(days=1)
        prior_start = prior_end.replace(day=1)
    else:
        anchor = day-timedelta(days=day.weekday())
        end, start = anchor-timedelta(days=1), anchor-timedelta(days=7)
        prior_end, prior_start = start-timedelta(days=1), start-timedelta(days=7)
    rows = [r for r in store.history(since=prior_start.isoformat()) if r["kind"] == "平均" and r["day"] <= end.isoformat()]
    summary = []
    for engine in ("Google", "Bing"):
        def totals(begin, finish):
            values = [r for r in rows if r["engine"] == engine and begin.isoformat() <= r["day"] <= finish.isoformat()]
            impressions = sum(r["impressions"] or 0 for r in values)
            clicks = sum(r["clicks"] or 0 for r in values)
            ranked = [r for r in values if r["position"] is not None and r["impressions"]]
            weight = sum(r["impressions"] for r in ranked)
            rank = sum(r["position"] * r["impressions"] for r in ranked) / weight if weight else None
            return impressions, clicks, rank, len(values)
        latest, prior = totals(start, end), totals(prior_start, prior_end)
        if not latest[3]:
            summary.append(f"{engine}　データなし")
        else:
            rank = f"{latest[2]:.1f}" if latest[2] is not None else "—"
            delta = f"、前期間比 {latest[1]-prior[1]:+.0f}クリック" if prior[3] else ""
            summary.append(f"{engine}　表示 {latest[0]:,.0f}、クリック {latest[1]:,.0f}、平均掲載順位 {rank}{delta}")
    alerts = rank_alerts(store, rows, (start, end), (prior_start, prior_end))
    if alerts:
        summary.append("")
        summary.append(f"順位の下落（{ALERT_DROP}位以上・最大{ALERT_LINES}件）")
        summary.extend(alerts)
    notice = stale_notice(store, now())
    if notice:
        summary[:0] = ["【注意】" + notice, ""]
    report = "NeoHeart SEO 検索レポート\n" + f"{start} 〜 {end}\n\n" + "\n".join(summary)
    return f"{cycle}:{start}", report


def send_report(store, scheduled=False):
    config = secret_read(store, "smtp")
    if not config:
        raise ValueError("SMTP設定と配信先が必要です。")
    cycle = store.setting("mail_cycle", "weekly")
    key, report = period(store, now().date(), cycle)
    if scheduled:
        key += ":" + config["to"].lower()
        if not reserve(store, key, retry=False):
            return "処理済み、または配信結果の確認が必要です。"
    message = EmailMessage()
    message["To"], message["From"] = config["to"], config["from"]
    message["Subject"] = "NeoHeart SEO レポート" if scheduled else "NeoHeart SEO 試験配信"
    message.set_content(report)
    message.add_alternative("<html><body><pre>" + escape(report) + "</pre></body></html>", subtype="html")
    try:
        port = int(config["port"])
        context = ssl.create_default_context()
        connection = (smtplib.SMTP_SSL(config["host"], port, context=context, timeout=25) if port == 465
                      else smtplib.SMTP(config["host"], port, timeout=25))
        with connection as client:
            if port != 465:
                client.starttls(context=context)
            if config.get("user"):
                client.login(config["user"], config["password"])
            refused = client.send_message(message)
            if refused:
                raise ValueError("SMTPサーバーが一部の宛先を受け付けませんでした。")
    except Exception as exc:
        if scheduled:
            finish(store, key, "review", "送信結果を確認してください。")
        store.log("配信失敗", type(exc).__name__)
        raise ValueError("SMTP送信を完了できませんでした。配信履歴とメール設定を確認してください。") from None
    if scheduled:
        finish(store, key, "done", "SMTP受付済み")
    store.log("配信", "SMTP受付済み")
    return "SMTPサーバーがメールを受け付けました。"


def scheduled_sync(store, planned):
    """Import the VPS snapshot once a day; a failure is retried in the next cycle."""
    job = f"{planned}:vps-sync"
    if not reserve(store, job, retry=True):
        return
    try:
        message = synchronize(store, config_file(store))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        finish(store, job, "failed", message)
        store.log("VPS同期失敗", message)
    else:
        finish(store, job, "done", message)
        store.log("VPS同期", message.replace("\n", " ／ "))


def scheduled_cycle(store):
    if store.setting("schedule_enabled") != "1":
        return
    current = now()
    if current.strftime("%H:%M") < store.setting("schedule_time", "09:00"):
        return
    planned = current.date().isoformat()
    uses_vps = config_file(store).is_file()
    if uses_vps:
        scheduled_sync(store, planned)
    try:
        collect(store, planned=planned)
    except ValueError as exc:
        # Missing keywords or sources must not block the daily backup and report.
        # A PC that reads from the VPS needs no source of its own.
        if not uses_vps and reserve(store, f"{planned}:collect-skipped", retry=False):
            finish(store, f"{planned}:collect-skipped", "done", str(exc))
            store.log("予約計測スキップ", str(exc))
    backup_dir = store.root / "backups"
    backup_dir.mkdir(exist_ok=True)
    backup_file = backup_dir / (planned + ".sqlite3")
    if not backup_file.exists():
        store.backup(backup_file)
        for old in sorted(backup_dir.glob("????-??-??.sqlite3"), reverse=True)[30:]:
            old.unlink()
    if store.setting("mail_enabled") == "1":
        cycle = store.setting("mail_cycle", "weekly")
        due = current.weekday() >= 2 if cycle == "weekly" else current.day >= 4
        if due:
            send_report(store, scheduled=True)

