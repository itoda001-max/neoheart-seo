"""NeoHeart SEO Windows desktop entry point."""
import argparse
import json
import os
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlencode
import webbrowser

import grc
import updater
from vps_sync import read_bing_priority, synchronize, write_bing_priority
from core import ACTIVE_LIMIT, FIELDS, Store, clean_row, csv_preview, export_csv, keyword, now, site_url
from grc_store import import_archives, date_at
from rank_view import RankView, COLORS, SURFACE, GRID, MUTED
from dashboard import Dashboard
from jobs import collect, period, scheduled_cycle, send_report, windows_schedule
from providers import google_authorize, secret_read, secret_save, suggestions

RELEASE = json.loads((Path(__file__).parent / "version.json").read_text(encoding="utf-8"))
VERSION = RELEASE["version"]
NAVY, TEXT, TEAL, PAPER = "#142741", "#152238", "#087D82", "#F1F4F8"
SEARCH_PAGES = {
    "Google": ("https://www.google.co.jp/search", "q"),
    "Bing": ("https://www.bing.com/search", "q"),
    "Yahoo! JAPAN": ("https://search.yahoo.co.jp/search", "p"),
}


class Desktop:
    def __init__(self, root, store, skip_update=False):
        self.root, self.store = root, store
        self.queue, self.busy = queue.Queue(), False
        root.title("NeoHeart SEO " + VERSION)
        root.geometry("1280x780")
        root.minsize(960, 650)
        root.configure(bg=PAPER)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("Yu Gothic UI", 10), foreground=TEXT, background=PAPER,
                        bordercolor=GRID, lightcolor=GRID, darkcolor=GRID)
        style.configure("Treeview", rowheight=29, background=SURFACE, fieldbackground=SURFACE, foreground=TEXT)
        style.map("Treeview", background=[("selected", "#DCEEF4")], foreground=[("selected", TEXT)])
        style.configure("Treeview.Heading", background="#F5F7FA", foreground="#33465F",
                        font=("Yu Gothic UI", 9, "bold"), padding=(5, 5))
        style.map("Treeview.Heading", background=[("active", "#E8EEF5")])
        style.configure("TEntry", fieldbackground=SURFACE, foreground=TEXT, insertcolor=TEXT, padding=4)
        style.configure("TCombobox", fieldbackground=SURFACE, foreground=TEXT, arrowcolor=MUTED, padding=3)
        style.map("TCombobox", fieldbackground=[("readonly", SURFACE)],
                  foreground=[("readonly", TEXT)], selectbackground=[("readonly", SURFACE)],
                  selectforeground=[("readonly", TEXT)])
        root.option_add("*TCombobox*Listbox.background", SURFACE)
        root.option_add("*TCombobox*Listbox.foreground", TEXT)
        root.option_add("*TCombobox*Listbox.selectBackground", "#DCEEF4")
        style.configure("TButton", background="#F5F7FA", foreground=TEXT, padding=(11, 6))
        style.map("TButton", background=[("active", "#E8EEF5")])
        style.configure("Primary.TButton", background=TEAL, foreground="#FFFFFF",
                        font=("Yu Gothic UI", 10, "bold"), padding=(12, 6))
        style.map("Primary.TButton", background=[("active", "#086C70")])
        style.configure("TScrollbar", background="#D7E0E8", troughcolor=PAPER, arrowcolor=MUTED)
        style.configure("TPanedwindow", background=PAPER)
        style.configure("ViewTitle.TLabel", font=("Yu Gothic UI", 21, "bold"))
        style.configure("Section.TLabel", font=("Yu Gothic UI", 13, "bold"))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Card.TFrame", background=SURFACE, relief="solid", borderwidth=1)
        style.configure("Stat.TLabel", background=SURFACE, font=("Yu Gothic UI", 15, "bold"))
        style.configure("CardMuted.TLabel", background=SURFACE, foreground=MUTED)
        for index, color in enumerate(COLORS):
            style.configure(f"Engine{index}.TCheckbutton", foreground=color, indicatorbackground=SURFACE)
            style.map(f"Engine{index}.TCheckbutton", indicatorcolor=[("selected", color)])
        style.configure("Toolbar.TFrame", background=SURFACE)
        style.configure("Version.TLabel", background="#E9EEF4", foreground=MUTED, padding=(9, 5))
        style.configure("KPI.TLabel", background=SURFACE, font=("Segoe UI", 24, "bold"))
        style.configure("CardTitle.TLabel", background=SURFACE, font=("Yu Gothic UI", 12, "bold"))
        sidebar = tk.Frame(root, width=185, bg=NAVY)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="NeoHeart SEO", bg=NAVY, fg="white", anchor="w", padx=17,
                 font=("Segoe UI", 18, "bold")).pack(fill="x", pady=(16, 17))
        self.sidebar = sidebar
        self.pages = {}
        self.current_page = None
        main = ttk.Frame(root)
        main.pack(side="left", fill="both", expand=True)
        header = ttk.Frame(main, padding=(17, 12), style="Toolbar.TFrame")
        header.pack(fill="x")
        self.url = tk.StringVar()
        self.url_box = ttk.Combobox(header, textvariable=self.url, state="readonly", width=40)
        self.url_box.pack(side="left")
        self.url_box.bind("<<ComboboxSelected>>", self.select_dashboard_url)
        ttk.Label(header, text="v" + VERSION, style="Version.TLabel").pack(side="right", padx=(8, 0))
        ttk.Button(header, text="今すぐ取得", style="Primary.TButton",
                   command=lambda: self.guard(self.fetch)).pack(side="right")
        self.status = tk.StringVar(value="「設定・接続」で取得元を登録できます。")
        ttk.Label(main, textvariable=self.status, padding=(17, 6)).pack(side="bottom", fill="x")
        self.content = ttk.Frame(main)
        self.content.pack(fill="both", expand=True)
        self.dashboard = Dashboard(self)
        self.history_tab()
        self.rank_view = RankView(self)
        self.keyword_tab()
        pane = self.page("GRC取込")
        ttk.Label(pane, text="GRCデータを取り込む", style="ViewTitle.TLabel").pack(anchor="w")
        ttk.Label(pane, text="引越しデータやバックアップDATの登録URL・検索語・順位履歴を取り込みます。").pack(
            anchor="w", pady=(8, 12))
        bar = ttk.Frame(pane)
        bar.pack(fill="x")
        self.button(bar, "DATファイルを選択", self.import_dat, True)
        self.setup_tab()
        self.activity_tab()
        self.reload()
        self.show_page(self.dashboard.pane)
        self.poll_id = root.after(150, self.poll)
        root.after_idle(lambda: self.guard(self.startup_data if skip_update else self.startup_update))

    def page(self, text):
        box = ttk.Frame(self.content, padding=(17, 14))
        button = tk.Button(self.sidebar, text=text, command=lambda: self.show_page(box), anchor="w",
                           padx=17, pady=9, relief="flat", bd=0, bg=NAVY, fg="#DDE7F3",
                           activebackground="#2A425D", activeforeground="white",
                           highlightthickness=0, font=("Yu Gothic UI", 11))
        button.pack(fill="x")
        self.pages[box] = button
        return box

    def show_page(self, pane):
        if self.current_page is not None:
            self.current_page.pack_forget()
            self.pages[self.current_page].configure(bg=NAVY, fg="#DDE7F3")
        pane.pack(fill="both", expand=True)
        self.pages[pane].configure(bg="#2A425D", fg="white")
        self.current_page = pane

    def select_dashboard_url(self, _event=None):
        self.dashboard.refresh()
        self.show_page(self.dashboard.pane)

    def fetch(self):
        if (self.store.root / "vps-sync.json").is_file():
            self.startup_data(manual=True)
            return
        rows = self.store.keywords()
        if not any(row["enabled"] for row in rows):
            if rows:
                self.choose_fetch_keywords(rows)
            else:
                self.show_page(self.keyword_pane)
                self.status.set("検索語を登録すると検索実績を取得できます。")
            return
        if not self.has_fetch_source():
            self.show_page(self.settings_pane)
            self.status.set("検索実績を取得するには Google OAuth または Bing API を接続してください。")
            return
        self.work("公式APIから取得中…", lambda: collect(self.store, 90), self.completed)

    def has_fetch_source(self):
        return any((self.store.root / f"{name}.dpapi").is_file() and self.store.setting(name + "_property")
                   for name in ("google", "bing"))

    def choose_fetch_keywords(self, rows):
        window = tk.Toplevel(self.root)
        window.title("取得するキーワードを選択")
        window.geometry("670x480")
        window.transient(self.root)
        window.grab_set()
        pane = ttk.Frame(window, padding=14)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text=f"取得したい検索語を選んでください。最大{ACTIVE_LIMIT}語まで有効にできます。").pack(anchor="w")
        ttk.Label(pane, text="Ctrlキーで複数選択できます。GRCの順位履歴はそのまま残ります。").pack(anchor="w")
        selected_url = self.url.get()
        tree = self.tree(pane, ("query", "url"), ("検索語", "登録URL"), (235, 340))
        for row in sorted(rows, key=lambda row: (row["url"] != selected_url, row["url"], row["query"])):
            tree.insert("", "end", iid=str(row["rowid"]), values=(row["query"], row["url"]))
        selection = self.dashboard.table.selection()
        if selection:
            query = self.dashboard.table.set(selection[0], "query")
            chosen = next((str(row["rowid"]) for row in rows
                           if row["url"] == selected_url and row["query"] == query), None)
            if chosen:
                tree.selection_set(chosen)
                tree.see(chosen)
        tree.focus_set()
        bar = ttk.Frame(pane)
        bar.pack(fill="x", pady=(8, 0))

        def confirm():
            ids = tree.selection()
            if not ids:
                messagebox.showinfo("今すぐ取得", "一覧から取得したい検索語を選んでください。", parent=window)
                return
            self.store.enable_keywords(map(int, ids))
            window.destroy()
            self.reload()
            self.fetch()

        def activate_grc():
            self.store.enable_grc_keywords()
            window.destroy()
            self.reload()
            if any(row["enabled"] for row in self.store.keywords()):
                self.fetch()
            else:
                self.status.set("有効にできるGRCキーワードがありません。")

        self.button(bar, "有効にして取得", confirm, True)
        if self.rank_view.catalog:
            self.button(bar, "GRC全件を有効にして取得", activate_grc)
        self.button(bar, "キャンセル", window.destroy)

    def startup_update(self, manual=False):
        url = RELEASE["update_url"]
        executable = updater.executable_path()
        if executable is None:
            if manual:
                self.status.set("本体の更新確認には配布版の実行ファイルを使用してください。")
            else:
                self.startup_data()
            return

        def check():
            try:
                return updater.stage_update(url, VERSION, executable), None
            except (OSError, ValueError) as exc:
                return None, str(exc)

        def checked(result):
            candidate, failure = result
            if failure:
                self.status.set("本体を更新できませんでした。 " + failure)
                if not manual:
                    self.startup_data()
            elif candidate:
                try:
                    updater.install_after_exit(candidate, executable, self.store.root)
                except OSError as exc:
                    candidate[1].unlink(missing_ok=True)
                    self.status.set("本体の更新を開始できませんでした。 " + str(exc))
                    return
                self.root.after_cancel(self.poll_id)
                self.root.destroy()
            elif manual:
                self.status.set("更新URLに新しいバージョンはありません。")
            else:
                self.status.set("ソフト本体は更新不要です。")
                self.startup_data()

        self.work("ソフト本体の更新を確認中…", check, checked)

    def startup_data(self, manual=False):
        config = self.store.root / "vps-sync.json"
        if not config.is_file():
            self.startup_fetch()
            return
        def sync():
            try:
                return synchronize(self.store, config)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                return "VPSと同期できませんでした。 " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        def done(detail):
            self.completed(detail)
            if manual and detail.startswith("VPS同期済み"):
                self.open_google_results()

        self.work("VPSから最新順位を同期中…", sync, done)

    def open_google_results(self):
        self.filter_query.set("")
        self.filter_engine.set("Google")
        self.filter_device.set("")
        self.filter_url.set("")
        self.reload_history()
        self.show_page(self.history_pane)

    def startup_fetch(self):
        if self.store.setting("startup_fetch", "0") != "1":
            return
        if not any(row["enabled"] for row in self.store.keywords()):
            return
        if not self.has_fetch_source():
            return
        self.work("起動時に検索実績を更新中…",
                  lambda: collect(self.store, 90),
                  self.completed)

    def button(self, parent, label, action, primary=False):
        ttk.Button(parent, text=label, command=lambda: self.guard(action),
                   style="Primary.TButton" if primary else "TButton").pack(side="left", padx=(0, 5))

    def guard(self, action):
        if self.busy:
            self.status.set("処理中です。完了までお待ちください。")
            return
        try:
            action()
        except Exception as exc:
            self.error(exc)

    def error(self, exc):
        self.status.set("操作を完了できませんでした。")
        messagebox.showerror("NeoHeart SEO", str(exc) or type(exc).__name__, parent=self.root)

    def work(self, label, action, success):
        self.busy = True
        self.status.set(label)
        def run():
            try:
                self.queue.put((success, action(), None))
            except Exception as exc:
                self.queue.put((None, None, exc))
        threading.Thread(target=run, daemon=True).start()

    def poll(self):
        self.poll_id = self.root.after(150, self.poll)
        try:
            callback, result, error = self.queue.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.status.set("処理が完了しました。")
            self.guard(lambda: self.error(error) if error else callback(result))

    def tree(self, parent, columns, names, widths, height=10):
        container = ttk.Frame(parent)
        container.pack(fill="both", expand=True, pady=(7, 0))
        tree = ttk.Treeview(container, columns=columns, show="headings", height=height)
        for key, name, width in zip(columns, names, widths):
            tree.heading(key, text=name)
            tree.column(key, width=width, minwidth=60)
        scroll = ttk.Scrollbar(container, orient="vertical", command=tree.yview)
        horizontal = ttk.Scrollbar(container, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        tree.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        return tree

    def history_tab(self):
        pane = self.history_pane = self.page("順位と検索実績")
        buttons = ttk.Frame(pane)
        buttons.pack(fill="x")
        self.button(buttons, "実績を取得", self.fetch, True)
        self.button(buttons, "Yahoo!順位を記録", self.manual_rank)
        self.button(buttons, "CSV取込", self.import_csv)
        self.button(buttons, "CSV出力", self.save_csv)
        self.button(buttons, "レポート確認", self.report_preview)
        filters = ttk.Frame(pane)
        filters.pack(fill="x", pady=(9, 3))
        self.filter_query, self.filter_engine = tk.StringVar(), tk.StringVar()
        self.filter_device, self.filter_url = tk.StringVar(), tk.StringVar()
        self.filter_days, self.metric = tk.StringVar(value="90"), tk.StringVar(value="掲載順位")
        self.filters = []
        for caption, value, options, width in (
            ("検索語", self.filter_query, [], 19), ("取得元", self.filter_engine, ["", "Google", "Bing", "Yahoo! JAPAN", "不明"], 11),
            ("端末", self.filter_device, [], 8), ("期間", self.filter_days, ["28", "90", "全期間"], 7),
            ("表示", self.metric, ["掲載順位", "表示回数", "クリック"], 9)
        ):
            ttk.Label(filters, text=caption).pack(side="left", padx=(0, 3))
            box = ttk.Combobox(filters, textvariable=value, values=options, width=width,
                               state="readonly" if options else "normal")
            box.pack(side="left", padx=(0, 7))
            box.bind("<<ComboboxSelected>>", lambda _: self.guard(self.reload_history))
            self.filters.append(box)
        self.button(filters, "絞り込み", self.reload_history)
        urlbar = ttk.Frame(pane)
        urlbar.pack(fill="x")
        ttk.Label(urlbar, text="対象URL").pack(side="left", padx=(0, 6))
        ttk.Entry(urlbar, textvariable=self.filter_url, width=44).pack(side="left")
        self.chart = tk.Canvas(pane, height=220, bg=SURFACE, highlightthickness=0)
        self.chart.pack(fill="x", pady=(7, 0))
        self.chart.bind("<Configure>", lambda _: self.draw())
        self.rows = []
        self.history = self.tree(pane, FIELDS,
             ("日付", "検索語", "取得元", "指標", "端末", "URL", "地域", "順位", "表示", "クリック", "状態"),
             (95, 175, 93, 65, 80, 220, 70, 60, 60, 60, 65))

    def keyword_tab(self):
        pane = self.keyword_pane = self.page("キーワード")
        bar = ttk.Frame(pane)
        bar.pack(fill="x")
        self.button(bar, "検索語を登録", self.add_terms, True)
        self.button(bar, "サイトを調査", self.research)
        self.button(bar, "選択項目の有効・停止", self.toggle)
        self.button(bar, "選択語を編集", self.edit_keyword)
        self.button(bar, "GRC履歴を表示", self.show_keyword_archive)
        grc_bar = ttk.Frame(pane)
        grc_bar.pack(fill="x", pady=(6, 0))
        self.button(grc_bar, "GRC取込キーワードをすべて有効化", self.enable_grc_keywords)
        self.button(grc_bar, "重点30語・手動順位確認", self.open_bing_priority)
        ttk.Label(pane, text="調査した候補は確認画面から選んで登録できます。").pack(anchor="w", pady=(8, 0))
        self.keywords = self.tree(pane, ("enabled", "site", "query", "url", "group"),
            ("状態", "サイト", "検索語", "対象URL", "グループ"), (80, 160, 230, 350, 120))

    def open_bing_priority(self):
        config = self.store.root / "vps-sync.json"
        if not config.is_file():
            raise ValueError("重点30語を読み込むにはVPS同期設定が必要です。")
        self.work("VPSの重点キーワードを確認中…", lambda: read_bing_priority(config),
                  lambda result: self.edit_bing_priority(config, result))

    def edit_bing_priority(self, config, result):
        window = tk.Toplevel(self.root)
        window.title("重点30語・手動順位確認")
        window.transient(self.root)
        window.geometry("760x600")
        window.minsize(520, 430)
        pane = ttk.Frame(window, padding=16)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text="1語ずつブラウザーで確認し、目視した自然検索順位を記録します。",
                  wraplength=480).pack(anchor="w")
        selected = list(result["keywords"])
        candidates = result["candidates"]
        actions = ttk.Frame(pane)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        feedback = tk.StringVar(window, "一覧から1語を選び、登録語を入力するか候補から選んでください。")
        ttk.Label(pane, textvariable=feedback, wraplength=480).pack(side="bottom", anchor="w")
        replacement = tk.StringVar(window)
        choices = ttk.Combobox(pane, textvariable=replacement, values=candidates)
        choices.pack(side="bottom", fill="x", pady=(10, 4))
        manual = ttk.Frame(pane)
        manual.pack(side="bottom", fill="x", pady=(8, 0))
        engine = tk.StringVar(window, "Google")
        ttk.Combobox(manual, textvariable=engine, values=tuple(SEARCH_PAGES), width=13,
                     state="readonly").pack(side="left", padx=(0, 5))
        listing = self.tree(pane, ("number", "query", *SEARCH_PAGES),
                            ("No.", "重点キーワード", *(f"{name} 前回" for name in SEARCH_PAGES)),
                            (45, 250, 95, 95, 115), height=10)

        def selected_query():
            slots = listing.selection()
            if len(slots) != 1:
                raise ValueError("一覧からキーワードを1つ選んでください。")
            return selected[int(slots[0])]

        def open_search(names=None):
            query = selected_query()
            for name in names or (engine.get(),):
                url, parameter = SEARCH_PAGES[name]
                if not webbrowser.open_new_tab(f"{url}?{urlencode({parameter: query})}"):
                    raise ValueError("既定のブラウザーを開けませんでした。")

        def record_rank():
            query, source = selected_query(), engine.get()
            value = simpledialog.askstring("手動順位を記録",
                f"{source} ／ {query}\n自然検索順位を整数で入力。見つからなければ「未掲載」と入力してください。",
                parent=window)
            if value is None:
                return
            value = value.strip()
            if value != "未掲載" and (not value.isdecimal() or len(value) > 6 or int(value) < 1):
                raise ValueError("1以上の整数、または「未掲載」を入力してください。")
            found = value != "未掲載"
            self.store.add_rows([clean_row(dict(day=now().date().isoformat(), query=query,
                engine=source, kind="手動定点", device="PC", position=int(value) if found else None,
                status="取得" if found else "確認範囲に未掲載"))], refresh=True)
            feedback.set(f"{source} ／ {query} の手動順位を記録しました。")
            redraw(int(listing.selection()[0]))

        def show_history():
            self.filter_query.set(selected_query())
            self.filter_engine.set(engine.get())
            self.filter_device.set("")
            self.filter_url.set("")
            self.reload_history()
            self.show_page(self.history_pane)
            window.destroy()

        def redraw(index=0):
            listing.delete(*listing.get_children())
            latest = self.store.latest_manual(selected)
            for slot, query in enumerate(selected):
                listing.insert("", "end", iid=str(slot), values=(slot + 1, query, *(
                    manual_label(latest.get((keyword(query), name))) for name in SEARCH_PAGES)))
            listing.selection_set(str(index))
            listing.see(str(index))

        def filter_candidates(_event):
            fragment = replacement.get().strip().casefold()
            choices.configure(values=[query for query in candidates if fragment in query.casefold()])

        def replace():
            query = replacement.get().strip()
            slots = listing.selection()
            if len(slots) != 1 or query not in candidates or query in selected:
                feedback.set("入れ替える1語と、一覧に含まれていない登録語を選んでください。")
                return
            index = int(slots[0])
            selected[index] = query
            redraw(index)
            replacement.set("")
            choices.configure(values=candidates)
            feedback.set("変更をVPSに反映するには保存してください。")

        def save():
            if selected == result["keywords"]:
                feedback.set("変更はありません。")
                return
            values = list(selected)
            self.work("Bing週次キーワードを保存中…",
                      lambda: write_bing_priority(config, result["revision"], values), saved)

        def saved(response):
            if response.get("error"):
                feedback.set("保存できません。画面を開き直して最新の設定を読み込んでください。")
                return
            window.destroy()
            self.status.set("Bingの週次計測キーワード30語をVPSに保存しました。")

        choices.bind("<KeyRelease>", filter_candidates)
        self.button(manual, "検索を開く", open_search)
        self.button(manual, "3社まとめて開く", lambda: open_search(tuple(SEARCH_PAGES)))
        self.button(manual, "順位を記録", record_rank, True)
        self.button(manual, "履歴", show_history)
        self.button(actions, "選択した語を入れ替え", replace)
        self.button(actions, "VPSに保存", save, True)
        redraw()

    def setup_tab(self):
        pane = self.settings_pane = self.page("設定・接続")
        self.settings = {}
        grid = ttk.Frame(pane)
        grid.pack(fill="x")
        data = (
            ("site", "サイト名", "ネオハート"), ("url", "調査するサイトURL", "https://neoheart.jp/"),
            ("region", "対応地域", ""), ("preferred", "優先キーワード（読点区切り）", "パソコン修理、データ復旧"),
            ("google_property", "Googleプロパティ", "sc-domain:neoheart.jp"),
            ("bing_property", "BingサイトURL", "https://neoheart.jp/")
        )
        for row, (key, label, default) in enumerate(data):
            variable = tk.StringVar(value=self.store.setting(key, default))
            ttk.Label(grid, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            ttk.Entry(grid, textvariable=variable, width=65).grid(row=row, column=1, sticky="ew", pady=4)
            self.settings[key] = variable
        grid.columnconfigure(1, weight=1)
        tool = ttk.Frame(pane)
        tool.pack(fill="x", pady=(10, 4))
        self.button(tool, "設定を保存", self.save_settings, True)
        self.button(tool, "Google OAuth接続", self.connect_google)
        self.button(tool, "Bing APIキー", self.connect_bing)
        self.button(tool, "DBバックアップ", self.backup)
        self.button(tool, "DB復元", self.restore)
        self.connections = ttk.Label(pane, text="", padding=(0, 8))
        self.connections.pack(anchor="w")
        ttk.Label(pane, text="データ保存先  " + str(self.store.root), wraplength=650).pack(anchor="w")
        ttk.Label(pane, text="ソフト本体の自動更新", style="Section.TLabel").pack(anchor="w", pady=(13, 2))
        ttk.Label(pane, text="起動時に配布元の新版を確認します。").pack(anchor="w")
        ttk.Label(pane, text=RELEASE["update_url"]).pack(anchor="w", pady=(2, 4))
        update_bar = ttk.Frame(pane)
        update_bar.pack(fill="x")
        self.button(update_bar, "本体の更新を確認", lambda: self.startup_update(manual=True))
        pane = self.page("スケジュール・メール")
        ttk.Label(pane, text="スケジュール・メール", style="ViewTitle.TLabel").pack(anchor="w")
        self.startup_enabled = tk.BooleanVar(value=self.store.setting("startup_fetch", "0") == "1")
        ttk.Checkbutton(pane, text="起動時にGoogle・Bingの検索実績を取得する", variable=self.startup_enabled,
                        command=lambda: self.store.save({"startup_fetch": "1" if self.startup_enabled.get() else "0"})
                        ).pack(anchor="w", pady=(12, 4))
        ttk.Label(pane, text="接続済みの取得元と有効な検索語がある場合に実行します。").pack(anchor="w")
        self.settings["schedule_time"] = tk.StringVar(value=self.store.setting("schedule_time", "09:00"))
        timing = ttk.Frame(pane)
        timing.pack(fill="x", pady=(16, 4))
        ttk.Label(timing, text="計測開始時刻（日本時間）").pack(side="left", padx=(0, 8))
        ttk.Entry(timing, textvariable=self.settings["schedule_time"], width=8).pack(side="left")
        tool = ttk.Frame(pane)
        tool.pack(fill="x", pady=4)
        self.button(tool, "メール設定", self.mail_settings)
        self.button(tool, "Windows定期実行を有効化", lambda: self.schedule(True))
        self.button(tool, "定期実行を停止", lambda: self.schedule(False))

    def activity_tab(self):
        pane = self.page("処理履歴")
        bar = ttk.Frame(pane)
        bar.pack(fill="x")
        self.button(bar, "最新に更新", self.reload)
        self.activity = self.tree(pane, ("time", "action", "detail"),
            ("時刻（日本時間）", "処理", "結果"), (205, 135, 550))

    def completed(self, detail):
        self.reload()
        self.status.set(detail.replace("\n", " ／ "))

    def reload(self):
        self.keywords.delete(*self.keywords.get_children())
        rows = self.store.keywords()
        query_list = {r["query"] for r in rows}
        for row in rows:
            self.keywords.insert("", "end", iid=str(row["rowid"]), values=(
                "有効" if row["enabled"] else "停止", row["site"], row["query"], row["url"], row["group_name"]))
        self.activity.delete(*self.activity.get_children())
        with self.store.connect() as db:
            query_list.update(row["query"] for row in db.execute("SELECT DISTINCT query FROM metrics"))
            for row in db.execute("SELECT * FROM activity ORDER BY rowid DESC LIMIT 200"):
                self.activity.insert("", "end", values=(row["time"][:19].replace("T", " "), row["action"], row["detail"]))
        self.filters[0]["values"] = ["", *sorted(query_list)]
        def connected(name):
            return "設定済み" if (self.store.root / (name + ".dpapi")).exists() else "未設定"
        self.connections["text"] = ("Google " + connected("google") + "   Bing " + connected("bing")
                                     + "   SMTP " + connected("smtp")
                                     + "   定期実行 " + ("有効" if self.store.setting("schedule_enabled") == "1" else "停止"))
        self.reload_history()
        self.rank_view.refresh()
        self.dashboard.reload(rows, self.rank_view.catalog)

    def history_args(self):
        days = self.filter_days.get()
        return dict(query=self.filter_query.get().strip(), engine=self.filter_engine.get(),
                    device=self.filter_device.get(), url=self.filter_url.get().strip(),
                    days=int(days) if days.isdigit() else 0)

    def reload_history(self):
        self.rows = self.store.history(**self.history_args(), limit=2500)
        self.history.delete(*self.history.get_children())
        for row in self.rows:
            display = dict(row)
            for key in ("position", "impressions", "clicks"):
                value = display[key]
                if value is not None:
                    display[key] = (f"{value:.2f}".rstrip("0").rstrip(".") if key == "position" else f"{value:,.0f}")
            self.history.insert("", "end", values=[display[k] if display[k] is not None else "—" for k in FIELDS])
        self.filters[2]["values"] = ["", "DESKTOP", "MOBILE", "TABLET", "PC", "モバイル", "全端末", "不明"]
        self.draw()

    def draw(self):
        from datetime import date
        c = self.chart
        c.delete("all")
        width, height = c.winfo_width(), c.winfo_height()
        query = self.filter_query.get().strip()
        field = {"掲載順位": "position", "表示回数": "impressions", "クリック": "clicks"}[self.metric.get()]
        series = {}
        for row in reversed(self.rows):
            if not query or row["query"] != query or row[field] is None:
                continue
            key = (row["engine"], row["kind"], row["device"], row["url"], row["region"])
            series.setdefault(key, []).append((date.fromisoformat(row["day"]).toordinal(), row[field]))
        if not series or width < 160:
            c.create_text(width//2, height//2, text="検索語を選択すると推移を表示します。" if not query
                          else "選択した条件で表示できるデータがありません。", fill=TEXT)
            return
        colors = ("#147D77", "#415CD6", "#BD562E", "#8C49A6", "#567D20")
        x_values = [x for values in series.values() for x, _ in values]
        maximum = max((y for values in series.values() for _, y in values), default=1)
        xmin, xmax = min(x_values), max(x_values)
        left, right, top, bottom = 56, width-18, 25, height-48
        for step in range(5):
            y = top + (bottom-top)*step/4
            c.create_line(left, y, right, y, fill=GRID)
            val = maximum*step/4 if field == "position" else maximum*(4-step)/4
            c.create_text(left-8, y, text=f"{val:.1f}" if field == "position" else f"{val:.0f}", anchor="e", fill=TEXT)
        for index, (key, points) in enumerate(list(series.items())[:5]):
            color = colors[index]
            last = None
            for ordinal, value in points:
                x = left+(right-left)*(ordinal-xmin)/max(1, xmax-xmin)
                fraction = value/max(1, maximum)
                y = top+(bottom-top)*(fraction if field == "position" else 1-fraction)
                if last and ordinal-last[2] == 1:
                    c.create_line(last[0], last[1], x, y, fill=color, width=2)
                c.create_oval(x-2, y-2, x+2, y+2, fill=color, outline="")
                last = (x, y, ordinal)
            c.create_text(left+index*(right-left)/5, height-16, anchor="w",
                          text=" ".join(key[:3]), fill=color, font=("Yu Gothic UI", 8))
        c.create_text(left, height-32, text=str(date.fromordinal(xmin)), anchor="w", fill=TEXT)
        c.create_text(right, height-32, text=str(date.fromordinal(xmax)), anchor="e", fill=TEXT)
        if len(series) > 5:
            c.create_text(left, 10, anchor="w", text="先頭5系列を表示。取得元・端末・URLで絞り込めます。", fill=TEXT)

    def ask(self, label, initial=""):
        return simpledialog.askstring("NeoHeart SEO", label, initialvalue=initial, parent=self.root)

    def manual_rank(self):
        query = self.ask("検索語", self.filter_query.get())
        if not query:
            return
        day = self.ask("確認日 YYYY-MM-DD", now().date().isoformat())
        if not day:
            return
        position = self.ask("順位（空欄の場合は未計測扱い）")
        if position is None:
            return
        device = self.ask("端末", "PC")
        if device is None:
            return
        region = self.ask("地域", self.store.setting("region"))
        if region is None:
            return
        url = self.ask("ランクインURL（未計測なら空欄）")
        if url is None:
            return
        row = clean_row(dict(day=day, query=query, position=position, engine="Yahoo! JAPAN",
                             kind="手動定点", device=device, region=region, url=url,
                             status="取得" if position else "未計測"))
        self.store.add_rows([row], refresh=True)
        self.completed("手動順位を記録しました。")

    def save_csv(self):
        name = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if name:
            export_csv(name, self.store.history(**self.history_args()))
            self.status.set("CSVを保存しました。")

    def import_csv(self):
        path = filedialog.askopenfilename(filetypes=[("CSV", "*.csv")])
        if path:
            self.work("CSVを確認中…", lambda: csv_preview(path), self.confirm_csv)

    def confirm_csv(self, details):
        rows, errors = details
        prompt = f"有効 {len(rows)}行、エラー {len(errors)}行。既存行は保持します。"
        if errors:
            prompt += " エラー行 " + "、".join(map(str, errors[:8]))
        if rows and messagebox.askyesno("CSV取込", prompt, parent=self.root):
            added = self.store.add_rows(rows)
            self.store.log("CSV取込", f"追加{added}・重複{len(rows)-added}・エラー{len(errors)}")
            self.completed(f"CSVを{added}行追加しました。")
        else:
            self.status.set(prompt)

    def show_keyword_archive(self):
        selected = self.keywords.selection()
        if len(selected) != 1:
            raise ValueError("GRC順位履歴を表示する検索語を1件選択してください。")
        item = self.keywords.item(selected[0], "values")
        self.rank_view.refresh(focus=True, search_query=item[2], search_url=item[3])

    def import_dat(self):
        paths = filedialog.askopenfilenames(
            parent=self.root, filetypes=[("GRC引越し・バックアップDAT", "*.dat"), ("すべて", "*.*")])
        if paths:
            if len(paths) > 5:
                raise ValueError("1回に選択できるDATは5ファイルまでです。")
            self.work("DATの構造・検査値・順位履歴を確認中…", lambda: grc.inspect_many(paths), self.confirm_dat)

    def confirm_dat(self, previews):
        lines = []
        for preview in previews:
            samples = [point[0] for series in preview.series for point in (series.points[0], series.points[-1])]
            dates = f" / {date_at(min(samples))} 〜 {date_at(max(samples))}" if samples else ""
            lines.append(f"{preview.file_name}　順位 {preview.point_count:,}件{dates}\n"
                         f"  通常順位 {len(preview.series)}項目 / 特殊・検索語なし等 {preview.skipped_types + preview.unknown_items}項目")
        lines.append("通常順位の履歴を登録します。特殊項目のデータは対象外です。重複履歴は追加されません。")
        lines.append("新しい検索語は停止状態で登録します。")
        if messagebox.askyesno("GRC DAT 取込プレビュー", "\n".join(lines), parent=self.root):
            def done(result):
                keywords, points, duplicates = result
                self.completed(f"検索語 {keywords:,}件 / 順位履歴 {points:,}件を追加 / 同一主データ {duplicates}件")
                self.rank_view.refresh(focus=True)
            self.work("順位履歴を検証済みの状態で保存中…",
                      lambda: import_archives(self.store, previews), done)
        else:
            self.status.set("DATを確認しました。取込は確定されていません。")

    def add_terms(self):
        self.save_settings()
        text = self.ask("検索語（読点またはカンマ区切り）")
        if not text:
            return
        rows = [(self.store.setting("site"), self.store.setting("url"), q, "") for q in split_terms(text)]
        added = self.store.add_keywords(rows)
        self.completed(f"{added}件を新規登録しました。")

    def enable_grc_keywords(self):
        count = self.store.enable_grc_keywords()
        self.completed(f"有効キーワードは全体で{count:,}語です。取得ボタンから検索実績を更新できます。")

    def toggle(self):
        self.store.toggle(map(int, self.keywords.selection()))
        self.reload()

    def edit_keyword(self):
        selection = self.keywords.selection()
        if len(selection) != 1:
            raise ValueError("編集する検索語を1件選択してください。")
        item = self.keywords.item(selection[0], "values")
        result = []
        for label, value in zip(("サイト名", "検索語", "対象URL", "グループ"), item[1:]):
            answer = self.ask(label, value)
            if answer is None:
                return
            result.append(answer.strip())
        site, query, url, group = result
        self.store.edit_keyword(int(selection[0]), site, url, query, group)
        self.completed("検索語を更新しました。")

    def research(self):
        self.save_settings()
        url, region = self.store.setting("url"), self.store.setting("region")
        terms = split_terms(self.store.setting("preferred"))[:5]
        self.work("公開ページとrobots.txtを確認中…",
                  lambda: suggestions(url, terms, region), self.choose_candidates)

    def choose_candidates(self, rows):
        window = tk.Toplevel(self.root)
        window.title("キーワード候補")
        window.geometry("850x470")
        pane = ttk.Frame(window, padding=12)
        pane.pack(fill="both", expand=True)
        ttk.Label(pane, text=f"候補 {len(rows)}件　Ctrl または Shift で複数選択できます。").pack(anchor="w")
        tree = self.tree(pane, ("query", "reason", "url"), ("キーワード", "根拠", "出典URL"), (215, 190, 310))
        for index, row in enumerate(rows):
            tree.insert("", "end", iid=str(index), values=row)
        bar = ttk.Frame(pane)
        bar.pack(fill="x", pady=(8, 0))
        def accept():
            selected = [rows[int(i)] for i in tree.selection()]
            if selected:
                added = self.store.add_keywords((self.store.setting("site"), url, q, "") for q, _, url in selected)
                window.destroy()
                self.completed(f"候補から{added}件を追加しました。")
        self.button(bar, "選択した候補を登録", accept, True)

    def save_settings(self):
        import re
        values = {key: value.get().strip() for key, value in self.settings.items()}
        site_url(values["url"])
        if not values["site"] or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", values["schedule_time"]):
            raise ValueError("サイト名と計測開始時刻（HH:MM）を確認してください。")
        self.store.save(values)
        self.dashboard.reload(self.store.keywords(), self.rank_view.catalog)
        self.status.set("設定を保存しました。")

    def connect_google(self):
        self.save_settings()
        path = filedialog.askopenfilename(filetypes=[("Desktop OAuth JSON", "*.json")])
        if path:
            def connect():
                secret_save(self.store, "google", google_authorize(path))
                return "Google OAuthを保存しました。"
            self.work("ブラウザーでGoogleへの接続を許可してください…", connect, self.completed)

    def connect_bing(self):
        self.save_settings()
        value = simpledialog.askstring("Bing設定", "Bing Webmaster Tools APIキー（空欄で解除）",
                                     show="*", parent=self.root)
        if value is not None:
            secret_save(self.store, "bing", value.strip())
            self.completed("Bingの設定を更新しました。")

    def mail_settings(self):
        window = tk.Toplevel(self.root)
        window.title("SMTP・レポート")
        pane = ttk.Frame(window, padding=14)
        pane.pack(fill="both", expand=True)
        config = secret_read(self.store, "smtp") or {}
        values = {}
        for row, (key, label) in enumerate((
            ("host", "SMTPサーバー"), ("port", "SMTP SSLポート"), ("user", "SMTPユーザー"),
            ("password", "パスワード"), ("from", "差出人"), ("to", "配信先（最大2件、カンマ区切り）")
        )):
            values[key] = tk.StringVar(value=config.get(key, "465" if key == "port" else ""))
            ttk.Label(pane, text=label).grid(row=row, column=0, sticky="w", pady=3)
            ttk.Entry(pane, textvariable=values[key], width=42, show="*" if key == "password" else "").grid(
                row=row, column=1, sticky="ew")
        cycle = tk.StringVar(value=self.store.setting("mail_cycle", "weekly"))
        enabled = tk.BooleanVar(value=self.store.setting("mail_enabled") == "1")
        ttk.Label(pane, text="配信周期").grid(row=6, column=0, sticky="w")
        ttk.Combobox(pane, textvariable=cycle, values=("weekly", "monthly"), state="readonly").grid(row=6, column=1, sticky="w")
        ttk.Checkbutton(pane, text="定期配信を有効化（週次は水曜、月次は4日）", variable=enabled).grid(
            row=7, columnspan=2, sticky="w", pady=4)
        bar = ttk.Frame(pane)
        bar.grid(row=8, columnspan=2, sticky="w")
        def save():
            from email.headerregistry import Address
            data = {key: value.get().strip() for key, value in values.items()}
            if not data["host"] or not data["port"].isdigit() or not 1 <= int(data["port"]) <= 65535:
                raise ValueError("SMTPホストとSSLポートを確認してください。")
            addresses = [a.strip() for a in data["to"].split(",") if a.strip()]
            if not 1 <= len(addresses) <= 2:
                raise ValueError("配信先は1〜2件です。")
            Address(addr_spec=data["from"])
            for address in addresses:
                Address(addr_spec=address)
            data["to"] = ", ".join(addresses)
            secret_save(self.store, "smtp", data)
            self.store.save({"mail_enabled": "1" if enabled.get() else "0", "mail_cycle": cycle.get()})
            self.completed("メール設定を保存しました。")
        self.button(bar, "保存", save, True)
        def test():
            save()
            if messagebox.askyesno("試験配信", "設定した宛先へ試験メールを送信しますか。", parent=window):
                self.work("試験メール送信中…", lambda: send_report(self.store), self.completed)
        self.button(bar, "保存して試験配信", test)

    def report_preview(self):
        _, report = period(self.store, now().date(), self.store.setting("mail_cycle", "weekly"))
        messagebox.showinfo("検索レポート", report, parent=self.root)

    def schedule(self, enable):
        self.save_settings()
        windows_schedule(enable, self.store.root)
        self.store.save({"schedule_enabled": "1" if enable else "0"})
        self.completed("Windows定期実行を有効化しました。" if enable else "Windows定期実行を停止しました。")

    def backup(self):
        path = filedialog.asksaveasfilename(defaultextension=".sqlite3", filetypes=[("NeoHeart SEO DB", "*.sqlite3")])
        if path:
            self.work("バックアップ中…", lambda: self.store.backup(path),
                      lambda _: self.completed("バックアップしました。認証情報はWindows内に保持されます。"))

    def restore(self):
        path = filedialog.askopenfilename(filetypes=[("NeoHeart SEO DB", "*.sqlite3")])
        if path and messagebox.askyesno("DB復元", "現在のDBを置き換えます。元のDBを別名で保存してから復元しますか。", parent=self.root):
            def restore():
                target = self.store.root / ("before-restore-" + now().strftime("%Y%m%d-%H%M%S-%f") + ".sqlite3")
                self.store.backup(target)
                self.store.restore(path)
            self.work("復元中…", restore, lambda _: self.completed("復元しました。アプリ再起動後に設定を確認してください。"))


def manual_label(row):
    if row is None:
        return "—"
    value = f"{row['position']:.0f}位" if row["position"] is not None else "未掲載"
    return f"{value} ({row['day'][5:].replace('-', '/')})"


def split_terms(text):
    import re
    return [x.strip() for x in re.split(r"[、,\n]", text) if x.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--skip-update", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--inspect-dat")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--import-grc", nargs="+", metavar="DAT")
    args = parser.parse_args()
    if args.inspect_dat:
        report = grc.inspect(args.inspect_dat)
        print(json.dumps({"version": report.version, "files": report.files, "folders": report.folders,
                          "keywords": len(report.items), "blank": report.without_keyword, "sha256": report.digest,
                          "main_sha256": report.main_digest, "rank_records": report.point_count,
                          "rank_series": len(report.series), "skipped": report.skipped_types,
                          "unknown": report.unknown_items}))
        return
    store = Store(args.data_dir) if args.data_dir else Store()
    if args.import_grc:
        report = import_archives(store, grc.inspect_many(args.import_grc))
        print(json.dumps(dict(zip(("keywords_added", "ranks_added", "identical_archives"), report))))
        return
    if args.scheduled:
        try:
            scheduled_cycle(store)
        except Exception as exc:
            store.log("予約実行失敗", str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
            raise SystemExit(1)
        return
    root = tk.Tk()
    Desktop(root, store, skip_update=args.skip_update)
    root.mainloop()


if __name__ == "__main__":
    main()

