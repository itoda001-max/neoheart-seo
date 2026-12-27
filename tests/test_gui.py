"""Start the Windows UI against an empty data folder (needs a display)."""
import os
import unittest
from unittest import mock

from support import StoreCase

try:
    import tkinter as tk
    root = tk.Tk()
    root.destroy()
    HAS_DISPLAY = True
except Exception:  # no Tk or no display
    HAS_DISPLAY = False


@unittest.skipUnless(HAS_DISPLAY, "Tk display is not available")
class GuiSmokeTest(StoreCase):
    def test_pages_open_and_reload_with_data(self):
        import app
        import grc
        import grc_fixture as fx
        from grc_store import import_archives
        path = self.folder / "a.dat"
        path.write_bytes(fx.sample_dat())
        import_archives(self.store, grc.inspect_many([path]))
        self.store.enable_grc_keywords()
        root = tk.Tk()
        try:
            desktop = app.Desktop(root, self.store, skip_update=True)
            root.update()
            for pane in list(desktop.pages):
                desktop.show_page(pane)
                root.update()
            self.assertGreater(len(desktop.rank_view.catalog), 0)
            self.assertGreater(len(desktop.dashboard.table.get_children()), 0)
            dashboard = desktop.dashboard
            desktop.show_page(dashboard.pane)
            self.assertFalse(dashboard.notice.winfo_ismapped())
            self.store.save({"vps_snapshot_generated_at": "2026-01-01T09:00:00+09:00"})
            app.config_file(self.store).write_text("{}", encoding="utf-8")
            with mock.patch("dashboard.LIMIT_NOTICE_AT", 1):
                desktop.reload()
                root.update()
            self.assertTrue(dashboard.notice.winfo_ismapped())
            self.assertIn("上限まで残り", dashboard.notes[3]["text"])
            desktop.filter_query.set("パソコン修理")
            desktop.reload_history()
            root.update()
            opened = []
            words = [f"語{i}" for i in range(30)]
            with mock.patch("webbrowser.open_new_tab", lambda url: opened.append(url) or True):
                desktop.edit_bing_priority(self.folder / "vps-sync.json",
                                           {"keywords": words, "candidates": words, "revision": "r"})
                root.update()
                window = root.winfo_children()[-1]
                def walk(widget):
                    yield widget
                    for child in widget.winfo_children():
                        yield from walk(child)
                from tkinter import ttk
                target = next(b for b in walk(window) if isinstance(b, ttk.Button) and "3社" in str(b.cget("text")))
                target.invoke()
            self.assertEqual(len(opened), 3)
            self.assertIn("search.yahoo.co.jp", opened[2])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
