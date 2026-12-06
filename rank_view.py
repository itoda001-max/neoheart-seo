"""Interactive GRC archive browser and rank chart."""
from datetime import date, datetime
from itertools import groupby
import math
import tkinter as tk
from tkinter import filedialog, ttk

from core import JST, keyword
from grc_history import ENGINE_NAMES
from grc_store import date_at, describe_rank, export_history, history_catalog, history_overview, history_points

SURFACE, GRID, MUTED, WHITE = "#FFFFFF", "#D8E1EB", "#566980", "#F4F7FF"
COLORS = ("#087D82", "#9B6F11", "#2875BB")
GAP_TEXT = "検索エンジンごとに、その日最後の有効記録を表示。圏外は下段、欠測は空白。"


def daily_ranks(points):
    """Keep each engine's last measured state in JST, ignoring unmeasured slots."""
    days = {}
    for stamp, *values in points:
        ordinal = datetime.fromtimestamp(stamp, JST).date().toordinal()
        daily = days.setdefault(ordinal, [(None, None)] * len(ENGINE_NAMES))
        for slot, rank in enumerate(values):
            previous_stamp, previous_rank = daily[slot]
            if rank == 0 or rank == -2:
                continue
            if previous_stamp is None or stamp > previous_stamp:
                daily[slot] = (stamp, rank)
            elif stamp == previous_stamp and rank != previous_rank:
                daily[slot] = (stamp, None)
    return {day: tuple(rank for _, rank in states) for day, states in days.items()}



def prior_day(ordinal):
    current = date.fromordinal(ordinal)
    try:
        return current.replace(year=current.year - 1).toordinal()
    except ValueError:
        return None  # February 29 has no same-date match in a common year.


class RankView:
    def __init__(self, desktop):
        self.desktop, self.store = desktop, desktop.store
        self.pane = desktop.page("GRC 順位アーカイブ")
        self.catalog = []
        self.items_by_id = {}
        self.selected = None
        self.points = []
        self.previous_days = {}
        self.plot = {}
        self.stats_loaded = False
        self.search = tk.StringVar()
        self.range = tk.StringVar(value="90日")
        self.compare = tk.BooleanVar(value=False)
        self.caption = tk.StringVar(value="取込済みの検索語を選択")
        self.show_engine = [tk.BooleanVar(value=True) for _ in ENGINE_NAMES]

        title = ttk.Frame(self.pane)
        title.pack(fill="x", pady=(0, 12))
        ttk.Label(title, text="GRC 順位アーカイブ", style="ViewTitle.TLabel").pack(side="left")
        right = ttk.Frame(title)
        right.pack(side="right")
        desktop.button(right, "DATを取り込む", desktop.import_dat, True)
        desktop.button(right, "表示中の履歴をCSVへ", self.export)

        self.stats = []
        metrics = ttk.Frame(self.pane)
        metrics.pack(fill="x", pady=(0, 12))
        for column, title_text in enumerate(("記録件数", "検索語", "記録期間・日本時間")):
            metrics.columnconfigure(column, weight=1)
            card = ttk.Frame(metrics, padding=(14, 9), style="Card.TFrame")
            card.grid(row=0, column=column, sticky="nsew", padx=(0, 7 if column < 2 else 0))
            label = ttk.Label(card, text="—", style="Stat.TLabel")
            label.pack(anchor="w")
            ttk.Label(card, text=title_text, style="CardMuted.TLabel").pack(anchor="w")
            self.stats.append(label)

        body = ttk.Panedwindow(self.pane, orient="horizontal")
        body.pack(fill="both", expand=True)
        left, main = ttk.Frame(body, padding=(0, 0, 8, 0)), ttk.Frame(body)
        body.add(left, weight=0)
        body.add(main, weight=4)
        ttk.Label(left, text="登録URL・検索語で検索", style="Muted.TLabel").pack(anchor="w")
        search = ttk.Entry(left, textvariable=self.search, width=31)
        search.pack(fill="x", pady=(4, 2))
        self.search.trace_add("write", lambda *_: self.filter())
        self.list = desktop.tree(left, (), (), (), 14)
        self.list.configure(show="tree headings", selectmode="browse")
        self.list.heading("#0", text="登録URL  /  検索語")
        self.list.column("#0", width=315, minwidth=205, stretch=True)
        self.list.tag_configure("url", foreground=COLORS[0])
        self.list.bind("<<TreeviewSelect>>", self.select)

        bar = ttk.Frame(main)
        bar.pack(fill="x")
        ttk.Label(bar, textvariable=self.caption, style="Section.TLabel", wraplength=490).pack(side="left")
        choice = ttk.Combobox(bar, textvariable=self.range, width=8, values=("28日", "90日", "365日", "全期間"),
                              state="readonly")
        choice.pack(side="right")
        choice.bind("<<ComboboxSelected>>", lambda _: self.load_series())
        self.detail = ttk.Label(main, text="", style="Muted.TLabel", wraplength=650)
        self.detail.pack(anchor="w", pady=(2, 6))

        legend = ttk.Frame(main)
        legend.pack(fill="x", pady=(0, 5))
        ttk.Checkbutton(legend, text="前年同期間", variable=self.compare,
                        command=self.reload_comparison).pack(side="right")
        for index, engine in enumerate(ENGINE_NAMES):
            ttk.Checkbutton(legend, text=engine, style=f"Engine{index}.TCheckbutton",
                            variable=self.show_engine[index], command=self.draw).pack(side="left", padx=(0, 12))
        self.canvas = tk.Canvas(main, height=252, bg=SURFACE, highlightthickness=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _: self.canvas.delete("hover"))
        self.chart_note = ttk.Label(main, text=GAP_TEXT, style="Muted.TLabel")
        self.chart_note.pack(anchor="w", pady=(4, 0))
        self.table = desktop.tree(main, ("stamp", "google", "yahoo", "bing"),
            ("最近の計測日時（日本時間）", *ENGINE_NAMES), (188, 80, 110, 75), 5)

    def refresh(self, focus=False, search_query=None, search_url=None):
        self.catalog = history_catalog(self.store)
        self.items_by_id = {str(row["id"]): row for row in self.catalog}
        if not self.stats_loaded or focus:
            stats = history_overview(self.store)
            self.stats[0]["text"] = f'{stats["points"]:,}'
            self.stats[1]["text"] = f'{stats["keywords"]:,}'
            self.stats[2]["text"] = (date_at(stats["first"]) + "  —  " + date_at(stats["last"])
                                     if stats["first"] is not None else "—")
            self.stats_loaded = True
        if search_query is not None:
            self.search.set(" ".join(filter(None, (search_url, search_query))))
        elif focus:
            self.search.set("")
        self.filter()
        if focus:
            self.desktop.show_page(self.pane)

    def filter(self):
        selected = str(self.selected["id"]) if self.selected else None
        tokens = keyword(self.search.get()).split()
        items = [
            row for row in self.catalog
            if all(token in keyword(f'{row["url"]} {row["site"]} {row["query"]}') for token in tokens)
        ]
        items.sort(key=lambda row: (row["url"].casefold(), row["url"], row["search_key"], row["item_id"]))
        self.list.delete(*self.list.get_children())
        for index, (url, records) in enumerate(groupby(items, key=lambda row: row["url"])):
            group = list(records)
            folder = f"url:{index}"
            self.list.insert("", "end", iid=folder, text=f"{url}  ({len(group)})",
                             open=bool(tokens) or index == 0, tags=("url",))
            for row in group:
                self.list.insert(folder, "end", iid=str(row["id"]), text=row["query"])
        if items:
            first = selected if selected and self.list.exists(selected) else str(items[0]["id"])
            self.list.selection_set(first)
            self.list.see(first)
            self.select()
        else:
            self.selected = None
            self.load_series()

    def select(self, _event=None):
        items = self.list.selection()
        if items and items[0].startswith("url:"):
            self.list.item(items[0], open=True)
            children = self.list.get_children(items[0])
            if children:
                self.list.selection_set(children[0])
                self.list.see(children[0])
            return
        selected = self.items_by_id.get(items[0]) if items else None
        if selected is not None and selected == self.selected and self.points:
            return
        self.selected = selected
        self.load_series()

    def reload_comparison(self):
        if self.compare.get() and self.range.get() == "全期間":
            self.range.set("365日")
        self.load_series()

    def load_series(self):
        days = {"全期間": 0, "365日": 365, "90日": 90, "28日": 28}[self.range.get()]
        if not days and self.compare.get():
            self.compare.set(False)
        self.points = history_points(self.store, self.selected["id"], days) if self.selected else []
        self.previous_days = {}
        if self.compare.get() and self.selected and self.points:
            self.previous_days = daily_ranks(history_points(self.store, self.selected["id"]))
        self.table.delete(*self.table.get_children())
        for stamp, *values in self.points[-160:][::-1]:
            self.table.insert("", "end", values=(date_at(stamp, True), *(describe_rank(value) for value in values)))
        if self.selected:
            self.caption.set(self.selected["url"])
            self.detail["text"] = (f'{self.selected["query"]}  ·  {self.selected["site"]}'
                                   f'  ·  項目 {self.selected["item_id"]}  ·  {len(self.points):,}記録')
        else:
            self.caption.set("検索語を選択")
            self.detail["text"] = "該当する検索語がありません。" if self.search.get() else "引越しDATまたはバックアップDATを取り込めます。"
        self.draw()

    def draw(self):
        canvas = self.canvas
        canvas.delete("all")
        self.plot = {}
        width, height = canvas.winfo_width(), canvas.winfo_height()
        enabled = [flag.get() for flag in self.show_engine]
        if not self.points or width < 260 or not any(enabled):
            canvas.create_text(width/2, height/2, fill=MUTED, text="表示する順位履歴を選択してください。",
                               font=("Yu Gothic UI", 11))
            return
        day_rows = daily_ranks(self.points)
        first, last = min(day_rows), max(day_rows)
        if self.range.get() != "全期間":
            first = last - int(self.range.get()[:-1]) + 1
        previous = {}
        if self.compare.get():
            for ordinal in range(first, last+1):
                reference = prior_day(ordinal)
                if reference in self.previous_days:
                    previous[ordinal] = self.previous_days[reference]
            reference_first, reference_last = prior_day(first), prior_day(last)
            period = (f"{date.fromordinal(reference_first)} 〜 {date.fromordinal(reference_last)}"
                      if reference_first and reference_last else "前年同期間（2月29日は照合なし）")
            self.chart_note["text"] = f"実線  選択期間    破線  {period}" + ("" if previous else "    前年の記録なし")
        else:
            self.chart_note["text"] = GAP_TEXT
        measured = [rank for data in (day_rows, previous) for row in data.values()
                    for rank, show in zip(row, enabled) if rank is not None and show]
        if not measured:
            canvas.create_text(width/2, height/2, fill=MUTED,
                               text="選択条件の計測記録がありません。", font=("Yu Gothic UI", 11))
            return
        left, right, top, bottom = 56, width-22, 20, height-63
        band = bottom + 20
        positives = [rank for rank in measured if rank > 0]
        axis_step = max(1, math.ceil((max(positives, default=1)-1)/4))
        axis_max = axis_step*4 + 1
        span = max(last-first, 1)
        plot_left = (left+right)/2 if last == first else left
        self.plot = {"left": plot_left, "right": right, "first": first, "span": span,
                     "rows": day_rows, "comparison": previous, "single": last == first}
        for tick in range(5):
            y = top + (bottom-top)*tick/4
            canvas.create_line(left, y, right, y, fill=GRID)
            canvas.create_text(left-8, y, text=str(axis_step*tick+1), anchor="e", fill=MUTED)
        canvas.create_rectangle(left, band-8, right, band+8, fill="#E8EEF5", outline="")
        canvas.create_text(left-8, band, text="圏外", anchor="e", fill=MUTED)
        ticks = (2,) if first == last else range(5) if last-first >= 12 else (0, 4)
        for step in ticks:
            x = left + (right-left)*step/4
            ordinal = round(first+(last-first)*step/4)
            canvas.create_line(x, top, x, bottom, fill=GRID)
            canvas.create_text(x, height-15, text=str(date.fromordinal(ordinal)),
                               anchor="w" if step == 0 else "e" if step == 4 else "center", fill=MUTED)
        for data, comparison in ((previous, True), (day_rows, False)):
            sorted_days = sorted(data.items())
            for index, visible in enumerate(enabled):
                if not visible:
                    continue
                prev_day = None
                fragment = []
                for ordinal, values in sorted_days:
                    value = values[index]
                    x = plot_left + (right-left)*(ordinal-first)/span
                    if value is None or value == -1 or (prev_day is not None and ordinal-prev_day > 1):
                        self.segment(fragment, COLORS[index], comparison)
                        fragment = []
                    if value == -1:
                        y = band+(index-1)*4
                        canvas.create_oval(x-1.7, y-1.7, x+1.7, y+1.7,
                                           fill="" if comparison else COLORS[index],
                                           outline=COLORS[index], tags="out-of-range")
                    elif value is not None:
                        y = top + (bottom-top)*(value-1)/(axis_max-1)
                        fragment.extend((x, y))
                    prev_day = ordinal
                self.segment(fragment, COLORS[index], comparison)

    def segment(self, points, color, comparison=False):
        if len(points) > 2:
            style = {"dash": (4, 4), "tags": "prior-series"} if comparison else {"tags": "current-series"}
            self.canvas.create_line(*points, fill=color, width=1.35 if comparison else 2.0, **style)
        elif points:
            x, y = points
            self.canvas.create_oval(x-2, y-2, x+2, y+2, fill="" if comparison else color, outline=color,
                                    tags="prior-series" if comparison else "current-series")

    def hover(self, event):
        self.canvas.delete("hover")
        if not self.plot:
            return
        left, right, first, span, rows = (self.plot[k] for k in ("left", "right", "first", "span", "rows"))
        if self.plot["single"]:
            if abs(event.x-left) > 10:
                return
            ordinal = first
        else:
            if not left <= event.x <= right:
                return
            ordinal = round(first + span*(event.x-left)/(right-left))
        prior = self.plot["comparison"].get(ordinal)
        values = rows.get(ordinal)
        if values is None and prior is None:
            return
        self.canvas.create_line(event.x, 12, event.x, self.canvas.winfo_height()-34,
                                fill=MUTED, dash=(3, 4), tags="hover")
        info = [str(date.fromordinal(ordinal))]
        if self.compare.get() and (reference := prior_day(ordinal)) is not None:
            info.append("前年 " + str(date.fromordinal(reference)))
        def rank_at(record, index):
            value = record[index] if record is not None else None
            return describe_rank(value) if value is not None else "欠測"
        for index, engine in enumerate(ENGINE_NAMES):
            if self.show_engine[index].get():
                current = f"{engine}  {rank_at(values, index)}"
                if self.compare.get():
                    current += f"  /  前年 {rank_at(prior, index)}"
                info.append(current)
        x = min(event.x+12, max(8, self.canvas.winfo_width()-220))
        item = self.canvas.create_text(x, 14, text="\n".join(info), anchor="nw",
                                       fill=WHITE, font=("Yu Gothic UI", 9), tags="hover")
        x1, y1, x2, y2 = self.canvas.bbox(item)
        background = self.canvas.create_rectangle(x1-7, y1-5, x2+7, y2+5, fill="#1B2C49",
                                                  outline=GRID, tags="hover")
        self.canvas.tag_lower(background, item)

    def export(self):
        if self.selected is None or not self.points:
            raise ValueError("履歴のある検索語を選択してください。")
        path = filedialog.asksaveasfilename(parent=self.desktop.root, defaultextension=".csv",
                                             filetypes=[("CSV", "*.csv")])
        if path:
            export_history(path, self.selected, self.points)
            self.desktop.status.set(f"{len(self.points):,}件の順位履歴をCSVに出力しました。")

