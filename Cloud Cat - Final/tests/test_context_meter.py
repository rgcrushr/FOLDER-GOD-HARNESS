"""Context meter regression tests; GUI checks skip if no display is available."""
import tkinter as tk
import unittest
from unittest.mock import Mock

from gui import ChatApp, ContextMeter, DAY_PALETTE, NIGHT_PALETTE


class ContextUsageTests(unittest.TestCase):
    def test_usage_display_preserves_exact_percent_for_thresholds(self):
        app = ChatApp.__new__(ChatApp)
        app.cfg = {"num_ctx": 45000}
        app.context_bar = Mock()
        app.context_label = Mock()
        app._set_context_usage(33000, 750)
        self.assertEqual(app.context_used, 33750)
        app.context_bar.set_value.assert_called_once_with(75.0)
        app.context_label.configure.assert_called_once_with(
            text="Context: 33,750 / 45,000 (75%)")


class ContextMeterTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        self.addCleanup(self.root.destroy)
        self.frame = tk.Frame(self.root)
        self.frame.pack(fill="both", expand=True)
        self.meter = ContextMeter(self.frame)
        self.meter.pack()
        self.root.update()

    def test_compact_size_and_theme_thresholds(self):
        meter = self.meter
        self.assertEqual(meter.winfo_width(), 144)
        self.assertEqual(meter.winfo_height(), 13)
        app = ChatApp.__new__(ChatApp)
        for pal in (DAY_PALETTE, NIGHT_PALETTE):
            app._apply_theme_widget(self.frame, pal)
            self.assertEqual(meter.cget("background"), pal["bg"])
            self.assertEqual(meter.itemcget(meter._track, "fill"), pal["meter_track"])
            for pct, key in ((74.99, "meter_fill"), (75, "meter_warn"),
                             (89.99, "meter_warn"), (90, "meter_hot"),
                             (100, "meter_red")):
                meter.set_value(pct)
                self.assertEqual(meter.itemcget(meter._fill, "fill"), pal[key])
            meter.set_value(95)
            self.assertNotIn(meter._color(), (pal["meter_hot"], pal["meter_red"]))

    def test_jitter_is_single_timer_one_pixel_and_stops_after_reset(self):
        meter = self.meter
        meter.set_value(95)
        timer = meter._timer
        self.assertIsNotNone(timer)
        meter.set_value(96)
        self.assertEqual(meter._timer, timer)
        baseline = meter.coords(meter._fill)
        # Drive a real scheduled animation frame through Tk's event loop.
        self.root.after(180, self.root.quit)
        self.root.mainloop()
        moved = meter.coords(meter._fill)
        self.assertEqual(moved[0::2], baseline[0::2])
        self.assertEqual(abs(moved[1] - baseline[1]), 1)
        self.assertEqual(meter.coords(meter._track), [2, 2, 142, 11])
        meter.set_value(0)
        self.assertIsNone(meter._timer)
        self.assertEqual(meter._phase, 0)
        self.assertEqual(meter.itemcget(meter._fill, "state"), "hidden")
        meter.set_value(80)
        self.assertIsNone(meter._timer)

    def test_animation_pauses_when_page_hidden_and_on_destroy(self):
        meter = self.meter
        meter.set_value(99)
        self.frame.pack_forget()
        self.root.update()
        self.assertIsNone(meter._timer)
        self.frame.pack()
        self.root.update()
        self.assertIsNotNone(meter._timer)
        meter.destroy()
        self.assertIsNone(meter._timer)


if __name__ == "__main__":
    unittest.main()
