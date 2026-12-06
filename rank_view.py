"""Interactive GRC archive browser and rank chart."""
from datetime import date
import math
import tkinter as tk
from tkinter import filedialog, ttk

from core import keyword
from grc_history import ENGINE_NAMES
from grc_store import date_at, describe_rank, export_history, history_catalog, history_overview, history_points

SURFACE, GRID, MUTED, WHITE = "#151E30", "#29374F", "#A3B3CF", "#F4F7FF"
COLORS = ("#56D6CA", "#FF8C9F", "#8EA8FF")
GAP_TEXT = "圏外・欠測は線を切り、計測値がある日だけを表示"


class RankView:
    def __init__(self, desktop):
        self.desktop, self.store = desktop, desktop.store
        self.pane = desktop.page("GRC 順位アーカイブ")
        self.catalog = []
        self.items_by_id = {}
        self.selected = None
        self.points = []
        self.displayed = {}
        self.plot = {}
        self.stats_loaded = False
        self.search = tk.StringVar()
        self.range = tk.StringVar(value="全期間")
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
        ttk.Label(left, text="検索語・サイト・URLで検索", style="Muted.TLabel").pack(anchor="w")
        search = ttk.Entry(left, textvariable=self.search, width=31)
        search.pack(fill="x", pady=(4, 2))
        self.search.trace_add("write", lambda *_: self.filter())
        self.list = desktop.tree(left, ("query", "site"), ("検索語", "サイト"), (195, 98), 14)
        self.list.configure(selectmode="browse")
        self.list.bind("<<TreeviewSelect>>", self.select)

        bar = ttk.Frame(main)
        bar.pack(fill="x")
        ttk.Label(bar, textvariable=self.caption, style="Section.TLabel", wraplength=490).pack(side="left")
        choice = ttk.Combobox(bar, textvariable=self.range, width=8, values=("全期間", "90日", "28日"),
                              state="readonly")
        choice.pack(side="right")
        choice.bind("<<ComboboxSelected>>", lambda _: self.load_series())
        self.detail = ttk.Label(main, text="", style="Muted.TLabel", wraplength=650)
        self.detail.pack(anchor="w", pady=(2, 6))

        legend = ttk.Frame(main)
        legend.pack(fill="x", pady=(0, 5))
        for index, engine in enumerate(ENGINE_NAMES):
            ttk.Checkbutton(legend, text=engine, style=f"Engine{index}.TCheckbutton",
                            variable=self.show_engine[index], command=self.draw).pack(side="left", padx=(0, 12))
        self.canvas = tk.Canvas(main, height=245, bg=SURFACE, highlightthickness=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<Motion>", self.hover)
        self.canvas.bind("<Leave>", lambda _: self.canvas.delete("hover"))
        ttk.Label(main, text=GAP_TEXT, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        self.table = desktop.tree(main, ("stamp", "google", "yahoo", "bing"),
            ("最近の計測日時（日本時間）", *ENGINE_NAMES), (188, 80, 110, 75), 5)

    def refresh(self, focus=False, search_query=None):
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
            self.search.set(search_query)
        elif focus:
            self.search.set("")
        self.filter()
        if focus:
            self.desktop.tabs.select(self.pane)

    def filter(self):
        selected = str(self.selected["id"]) if self.selected else None
        items = []
        token = keyword(self.search.get())
        for row in self.catalog:
            if token in keyword(" ".join((row["query"], row["site"], row["url"]))):
                items.append(row)
        self.list.delete(*self.list.get_children())
        for row in items:
            self.list.insert("", "end", iid=str(row["id"]), values=(row["query"], row["site"]))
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
        selected = self.items_by_id.get(items[0]) if items else None
        if selected is not None and selected == self.selected and self.points:
            return
        self.selected = selected
        self.load_series()

    def load_series(self):
        days = {"全期間": 0, "90日": 90, "28日": 28}[self.range.get()]
        self.points = history_points(self.store, self.selected["id"], days) if self.selected else []
        self.table.delete(*self.table.get_children())
        for stamp, *values in self.points[-160:][::-1]:
            self.table.insert("", "end", values=(date_at(stamp, True), *(describe_rank(value) for value in values)))
        if self.selected:
            self.caption.set(self.selected["query"])
            self.detail["text"] = (f'{self.selected["site"]}  ·  {self.selected["url"]}'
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
        # Preserve raw samples in the table and CSV. Display the last recorded
        # sample of each Japanese calendar day. A missing rank does not bridge two days.
        day_rows = {}
        for stamp, *values in self.points:
            day = date.fromisoformat(date_at(stamp)).toordinal()
            day_rows[day] = values
        first, last = min(day_rows), max(day_rows)
        positives = [rank for row in day_rows.values() for rank, show in zip(row, enabled) if rank > 0 and show]
        if not positives:
            canvas.create_text(width/2, height/2, fill=MUTED,
                               text="この期間にはグラフに表示できる順位がありません。", font=("Yu Gothic UI", 11))
            return
        left, right, top, bottom = 52, width-20, 20, height-36
        axis_step = max(1, math.ceil((max(positives)-1)/4))
        axis_max = axis_step*4 + 1
        span = max(last-first, 1)
        self.plot = {"left": left, "right": right, "first": first, "span": span, "rows": day_rows}
        for tick in range(5):
            y = top + (bottom-top)*tick/4
            canvas.create_line(left, y, right, y, fill=GRID)
            canvas.create_text(left-8, y, text=str(axis_step*tick+1), anchor="e", fill=MUTED)
        for step in range(5):
            x = left + (right-left)*step/4
            ordinal = round(first+(last-first)*step/4)
            if step in (0, 4) or last-first >= 12:
                canvas.create_text(x, height-15, text=str(date.fromordinal(ordinal)),
                                   anchor="w" if step == 0 else "e" if step == 4 else "center", fill=MUTED)
        for index, visible in enumerate(enabled):
            if not visible:
                continue
            previous = None
            fragment = []
            for ordinal, values in sorted(day_rows.items()):
                value = values[index]
                if value <= 0 or (previous is not None and ordinal-previous > 1):
                    self.segment(fragment, COLORS[index])
                    fragment = []
                if value > 0:
                    x = left + (right-left)*(ordinal-first)/span
                    y = top + (bottom-top)*(value-1)/(axis_max-1)
                    fragment.extend((x, y))
                previous = ordinal
            self.segment(fragment, COLORS[index])

    def segment(self, points, color):
        if len(points) > 2:
            self.canvas.create_line(*points, fill=color, width=1.6)
        elif points:
            x, y = points
            self.canvas.create_oval(x-1.8, y-1.8, x+1.8, y+1.8, fill=color, outline="")

    def hover(self, event):
        self.canvas.delete("hover")
        if not self.plot:
            return
        left, right, first, span, rows = (self.plot[k] for k in ("left", "right", "first", "span", "rows"))
        if not left <= event.x <= right:
            return
        ordinal = round(first + span*(event.x-left)/(right-left))
        values = rows.get(ordinal)
        if values is None:
            return
        self.canvas.create_line(event.x, 12, event.x, self.canvas.winfo_height()-34,
                                fill=MUTED, dash=(3, 4), tags="hover")
        info = [str(date.fromordinal(ordinal))]
        info.extend(f"{engine}  {describe_rank(value)}" for engine, value in zip(ENGINE_NAMES, values))
        x = min(event.x+12, max(8, self.canvas.winfo_width()-148))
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

