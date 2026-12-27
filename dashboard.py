"""URL-scoped GRC overview and site-wide search performance."""
from datetime import date, timedelta
import math
import re
import tkinter as tk
from tkinter import ttk

from core import ACTIVE_LIMIT, LIMIT_NOTICE_AT, keyword, now
from grc_history import ENGINE_NAMES
from grc_store import describe_rank, history_points
from rank_view import COLORS, GRID, MUTED, SURFACE, daily_ranks
from vps_sync import stale_notice

DAYS = 35
WARNING = "#A63D12"


class Dashboard:
    def __init__(self, desktop):
        self.desktop = desktop
        self.store = desktop.store
        self.pane = desktop.page("ダッシュボード")
        self.rows, self.catalog, self.daily = [], [], {}
        self.chart_end = None
        self.notice = ttk.Label(self.pane, foreground=WARNING, wraplength=900)
        self.stats = stats = ttk.Frame(self.pane)
        stats.pack(fill="x")
        self.cards = []
        self.notes = []
        for index, label in enumerate(("Google 平均順位", "Bing 平均順位", "Google クリック", "有効キーワード")):
            stats.columnconfigure(index, weight=1, uniform="stats")
            card = ttk.Frame(stats, style="Card.TFrame", padding=(13, 8))
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 8 if index < 3 else 0))
            ttk.Label(card, text=label, style="CardMuted.TLabel").pack(anchor="w")
            value = ttk.Label(card, text="—", style="KPI.TLabel")
            value.pack(anchor="w")
            self.cards.append(value)
            note = ttk.Label(card, style="CardMuted.TLabel")
            note.pack(anchor="w")
            self.notes.append(note)

        chart_card = ttk.Frame(self.pane, style="Card.TFrame", padding=(13, 9))
        chart_card.pack(fill="x", pady=(12, 0))
        self.title = ttk.Label(chart_card, text="順位推移", style="CardTitle.TLabel")
        self.title.pack(anchor="w")
        controls = ttk.Frame(chart_card, style="Toolbar.TFrame")
        controls.pack(fill="x", pady=(4, 0))
        for engine, color in reversed(list(zip(ENGINE_NAMES, COLORS))):
            ttk.Label(controls, text="● " + engine, foreground=color, background=SURFACE).pack(side="right", padx=(9, 0))
        ttk.Button(controls, text="Googleの取得実績を見る", command=desktop.open_google_results).pack(
            side="right", padx=(10, 0))
        self.period = ttk.Label(controls, style="CardMuted.TLabel")
        self.period.pack(side="left")
        self.canvas = tk.Canvas(chart_card, height=184, bg=SURFACE, highlightthickness=0)
        self.canvas.pack(fill="x", pady=(4, 0))
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.open = ttk.Button(chart_card, text="詳細・前年比較", command=self.open_history)
        self.open.pack(anchor="e")

        table_card = ttk.Frame(self.pane, style="Card.TFrame", padding=(12, 8))
        table_card.pack(fill="both", expand=True, pady=(12, 0))
        ttk.Label(table_card, text="登録URLのキーワード  /  GRC最終記録", style="CardTitle.TLabel").pack(anchor="w")
        self.table = desktop.tree(table_card, ("query", "google", "bing", "yahoo", "active"),
                                  ("検索語", "Google", "Bing", "Yahoo! JAPAN", "有効"),
                                  (222, 83, 76, 116, 61), 4)
        self.table.bind("<<TreeviewSelect>>", self.select_chart)
        self.table.bind("<Double-1>", lambda _: self.open_history())
        self.displayed = {}

    def reload(self, rows, catalog):
        self.rows, self.catalog = rows, catalog
        configured = self.store.setting("url", "https://neoheart.jp/")
        urls = [configured, *sorted({row["url"] for row in (*rows, *catalog)} - {configured, ""})]
        self.desktop.url_box["values"] = urls
        if self.desktop.url.get() not in urls:
            archive_urls = {row["url"] for row in catalog}
            self.desktop.url.set(configured if configured in archive_urls or not catalog else catalog[0]["url"])
        today = now().date()
        first = today - timedelta(days=DAYS - 1)
        with self.store.connect() as db:
            totals = {row["engine"]: row for row in db.execute(
                """SELECT engine, SUM(position * impressions) /
                       NULLIF(SUM(CASE WHEN position IS NOT NULL THEN impressions END), 0) AS average,
                       SUM(clicks) AS clicks
                   FROM metrics WHERE day BETWEEN ? AND ? AND kind='平均' AND status='取得'
                       AND engine IN ('Google', 'Bing') AND url='' AND region=''
                   GROUP BY engine""", (first.isoformat(), today.isoformat()))}
        for index, engine in enumerate(("Google", "Bing")):
            row = totals.get(engine)
            value = row["average"] if row is not None else None
            self.cards[index]["text"] = f"{value:.1f}" if value is not None else "—"
        clicks = totals["Google"]["clicks"] if "Google" in totals else None
        self.cards[2]["text"] = f"{clicks:,.0f}" if clicks is not None else "—"
        for note in self.notes[:3]:
            note["text"] = "サイト全体・直近35日"
        enabled = len({row["norm"] for row in rows if row["enabled"]})
        self.cards[3]["text"] = f"{enabled} / {ACTIVE_LIMIT}"
        near_limit = enabled >= LIMIT_NOTICE_AT
        self.notes[3].configure(text=f"上限まで残り{ACTIVE_LIMIT - enabled}語" if near_limit else "全URL・検索語の重複除く",
                                foreground=WARNING if near_limit else MUTED)
        self.show_notice(stale_notice(self.store, now()))
        self.refresh()

    def show_notice(self, text):
        self.notice["text"] = text
        if text:
            self.notice.pack(fill="x", pady=(0, 10), before=self.stats)
        else:
            self.notice.pack_forget()

    def refresh(self):
        url = self.desktop.url.get()
        active = {row["norm"] for row in self.rows if row["url"] == url and row["enabled"]}
        preferred = [keyword(term) for term in re.split(r"[、,，\n]", self.store.setting("preferred", "パソコン修理、データ復旧"))
                     if term.strip()]
        candidates = []
        previous = self.table.selection()
        self.table.delete(*self.table.get_children())
        self.displayed = {}
        archived = set()
        with self.store.connect() as db:
            for row in self.catalog:
                if row["url"] != url:
                    continue
                iid = str(row["id"])
                self.displayed[iid] = row
                archived.add(row["search_key"])
                points = db.execute(
                    """SELECT google, yahoo, bing FROM grc_points
                       WHERE series_id=? ORDER BY observed_at DESC LIMIT 1""", (row["id"],)).fetchone()
                if points and any(rank > 0 for rank in points):
                    rank_count = sum(rank > 0 for rank in points)
                    priority = preferred.index(row["search_key"]) if row["search_key"] in preferred else len(preferred)
                    candidates.append((priority, -rank_count, len(candidates), iid))
                ranks = tuple(describe_rank(points[index]) for index in (0, 2, 1)) if points else ("—",) * 3
                self.table.insert("", "end", iid=iid, values=(
                    row["query"], *ranks, "有効" if row["search_key"] in active else "停止"))
        for row in self.rows:
            if row["url"] == url and row["norm"] not in archived:
                self.table.insert("", "end", iid=f'keyword:{row["rowid"]}', values=(
                    row["query"], "—", "—", "—", "有効" if row["enabled"] else "停止"))
        choices = self.table.get_children()
        if choices:
            iid = previous[0] if previous and previous[0] in choices else (
                min(candidates)[-1] if candidates else choices[0])
            self.table.selection_set(iid)
            self.table.see(iid)
        self.select_chart()

    def select_chart(self, _event=None):
        selection = self.table.selection()
        row = self.displayed.get(selection[0]) if selection else None
        self.daily = daily_ranks(history_points(self.store, row["id"], DAYS)) if row else {}
        self.chart_end = max(self.daily, default=None)
        self.title["text"] = "GRC 定点順位" + ("  ·  " + row["query"][:70] if row else "")
        if self.chart_end is None:
            self.period["text"] = "取込済みのGRC履歴がありません"
            self.open.state(["disabled"])
        else:
            self.period["text"] = (f"{date.fromordinal(self.chart_end - DAYS + 1):%Y/%m/%d} 〜 "
                                   f"{date.fromordinal(self.chart_end):%Y/%m/%d}")
            self.open.state(["!disabled"])
        self.draw()

    def open_history(self):
        selection = self.table.selection()
        row = self.displayed.get(selection[0]) if selection else None
        if row:
            view = self.desktop.rank_view
            view.search.set("")
            iid = str(row["id"])
            if view.list.exists(iid):
                view.list.selection_set(iid)
                view.list.see(iid)
                view.select()
                self.desktop.show_page(view.pane)

    def draw(self):
        c = self.canvas
        c.delete("all")
        width, height = c.winfo_width(), c.winfo_height()
        if width < 150:
            return
        if self.chart_end is None:
            c.create_text(width / 2, height / 2, text="GRC取込から順位履歴を追加できます。", fill=MUTED)
            return
        first = self.chart_end - DAYS + 1
        left, right, top, bottom = 42, width - 16, 11, height - 40
        measured = [rank for row in self.daily.values() for rank in row if rank is not None and rank > 0]
        step = max(1, math.ceil((max(measured, default=1) - 1) / 4))
        if not measured:
            c.create_text(width / 2, (top + bottom) / 2, text="この期間の記録は圏外または欠測です", fill=MUTED)
        for i in range(5):
            y = top + (bottom - top) * i / 4
            c.create_line(left, y, right, y, fill=GRID)
            c.create_text(left - 8, y, text=str(1 + step * i), anchor="e", fill=MUTED)
        for i in range(5):
            x = left + (right - left) * i / 4
            day = date.fromordinal(first + round((DAYS - 1) * i / 4))
            c.create_line(x, top, x, bottom, fill=GRID)
            c.create_text(x, height - 9, text=f"{day:%m/%d}", anchor="e" if i == 4 else "center", fill=MUTED)
        band = bottom + 10
        c.create_rectangle(left, band - 5, right, band + 5, fill="#EAF0F6", outline="")
        c.create_text(left - 8, band, text="圏外", anchor="e", fill=MUTED)
        for index, color in enumerate(COLORS):
            last = None
            for day in range(first, self.chart_end + 1):
                rank = self.daily.get(day, (None,) * len(COLORS))[index]
                x = left + (right - left) * (day - first) / (DAYS - 1)
                if rank is None or rank == -1:
                    if rank == -1:
                        y = band + (index - 1) * 3
                        c.create_oval(x - 1, y - 1, x + 1, y + 1, fill=color, outline="")
                    last = None
                    continue
                y = top + (bottom - top) * (rank - 1) / (step * 4)
                if last:
                    c.create_line(*last, x, y, fill=color, width=2)
                c.create_oval(x - 1.8, y - 1.8, x + 1.8, y + 1.8, fill=color, outline="")
                last = x, y

