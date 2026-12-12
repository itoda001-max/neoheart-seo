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
            desktop.filter_query.set("パソコン修理")
            desktop.reload_history()
            root.update()
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
