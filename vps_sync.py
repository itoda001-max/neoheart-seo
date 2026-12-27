"""Read an authenticated, site-scoped VPS snapshot over OpenSSH."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import subprocess

from core import JST, clean_row, now

MAX_SNAPSHOT = 192 * 1024 * 1024
KINDS = ("平均", "平均速報（日本時間）")
# The VPS publishes three times a day, so two silent days mean that collection stopped.
STALE_AFTER = timedelta(days=2)


def config_file(store):
    return store.root / "vps-sync.json"


def stale_notice(store, current):
    """Describe a VPS that no longer publishes new data, or return an empty string."""
    generated = store.setting("vps_snapshot_generated_at")
    if not generated or not config_file(store).is_file():
        return ""
    generated = datetime.fromisoformat(generated)
    age = current - generated
    if age < STALE_AFTER:
        return ""
    return (f"VPSの順位データが{generated.astimezone(JST):%m/%d %H:%M}から更新されていません（{age.days}日経過）。"
            "VPSへの接続、収集の停止、Google認証の期限切れを確認してください。")


def synchronize(store, config_path):
    settings, payload = request_vps(config_path)
    message = import_snapshot(store, payload, settings["property"])
    notice = stale_notice(store, now())
    return f"{message}\n{notice}" if notice else message


def read_bing_priority(config_path):
    result = json.loads(request_vps(config_path, "bing-priority-read")[1])
    words, candidates = result.get("keywords"), result.get("candidates")
    if (not isinstance(words, list) or len(words) != 30 or not isinstance(candidates, list)
            or not all(isinstance(term, str) and term in candidates for term in words)
            or not isinstance(result.get("revision"), str)):
        raise ValueError("VPSでBing週次の優先キーワード設定を利用できません。")
    return result


def write_bing_priority(config_path, revision, keywords):
    payload = json.dumps(dict(revision=revision, keywords=keywords), ensure_ascii=False).encode("utf-8")
    return json.loads(request_vps(config_path, "bing-priority-write", payload)[1])


def request_vps(config_path, operation=None, payload=None):
    config_path = Path(config_path).resolve()
    settings = json.loads(config_path.read_text(encoding="utf-8-sig"))
    host = settings["host"]
    user = settings["user"]
    port = int(settings.get("port", 22))
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host)
            or not re.fullmatch(r"[a-z_][a-z0-9_-]*", user) or not 1 <= port <= 65535):
        raise ValueError("VPS接続先の設定を確認してください。")
    key = (config_path.parent / settings["identity"]).resolve()
    hosts = (config_path.parent / settings["known_hosts"]).resolve()
    if not key.is_file() or not hosts.is_file():
        raise ValueError("VPS同期用のSSH鍵またはホスト鍵設定がありません。")
    executable = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH" / "ssh.exe"
    command = [
        str(executable), "-F", "NUL", "-T", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o",
        "StrictHostKeyChecking=yes", "-o", f'UserKnownHostsFile="{hosts.as_posix()}"', "-o",
        "GlobalKnownHostsFile=NUL", "-o", "ConnectTimeout=8", "-p", str(port), "-i", str(key),
        f"{user}@{host}",
    ]
    if operation:
        command.append(operation)
    try:
        result = subprocess.run(command, input=payload, capture_output=True, timeout=25,
                                creationflags=subprocess.CREATE_NO_WINDOW, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("VPSに接続できません。Windows OpenSSHと接続設定を確認してください。") from exc
    if result.returncode != 0:
        raise ValueError("VPS同期に失敗しました。SSH接続・公開鍵・接続許可を確認してください。")
    if len(result.stdout) > MAX_SNAPSHOT:
        raise ValueError("VPS同期データが上限を超えています。")
    return settings, result.stdout


def import_snapshot(store, incoming, expected_property):
    snapshot = json.loads(incoming)
    if snapshot["schema"] != 1 or snapshot["property"] != expected_property:
        raise ValueError("VPSのデータ形式またはプロパティが設定と一致しません。")
    configured = store.setting("google_property") or expected_property
    if configured != expected_property:
        raise ValueError("Windows版のGoogleプロパティを同期対象と一致させてください。")
    generation = datetime.fromisoformat(snapshot["generated_at"])
    if generation.tzinfo is None:
        raise ValueError("VPS同期データの生成時刻を確認できません。")
    rows = [clean_row(row) for row in snapshot["rows"]]
    for row in rows:
        google = row["engine"] == "Google" and row["kind"] in KINDS and not row["region"]
        serp = (row["engine"] in ("Bing", "Yahoo! JAPAN") and row["kind"] == "定点"
                and row["region"] == "日本" and row["status"] in ("取得", "10位以内に未掲載", "取得範囲不足", "取得失敗"))
        if row["url"] or not (google or serp):
            raise ValueError("VPS同期データに対象外の行が含まれています。")
    count = store.add_rows(rows, refresh=True, snapshot_time=generation)
    if count is None:
        return "VPS同期済み。最新データを表示しています。"
    latest = max((row["day"] for row in rows if row["kind"] == KINDS[0]), default="なし")
    fresh = sum(row["kind"] == KINDS[1] for row in rows)
    return f"VPS同期済み {count:,}行 ／ 確定最新日 {latest} ／ 速報 {fresh:,}語"

