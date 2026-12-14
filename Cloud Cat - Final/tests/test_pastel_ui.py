"""Real Tk smoke tests for the lightweight skin; skip on headless systems."""
import tkinter as tk
import unittest
from unittest.mock import patch, Mock

import gui
from pastel_ui import SoftButton, DAY_PALETTE, NIGHT_PALETTE


class PastelUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display unavailable')
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.cancel_timers)

    def cancel_timers(self):
        for timer in self.root.tk.splitlist(self.root.tk.call("after", "info")):
            self.root.after_cancel(timer)

    def test_button_state_and_toggle(self):
        callback = Mock()
        variable = tk.BooleanVar(value=False)
        button = SoftButton(self.root, text='Loop', command=callback, variable=variable)
        button.pack()
        self.root.update()
        button.invoke()
        self.assertTrue(variable.get())
        callback.assert_called_once()
        button.configure(state='disabled', text='Paused')
        button.invoke()
        self.assertTrue(variable.get())
        callback.assert_called_once()
        self.assertEqual(button.cget('text'), 'Paused')
        self.assertEqual(button.cget('state'), 'disabled')
        button.configure(state='normal')
        button._keyboard(None)
        self.assertFalse(variable.get())
        self.assertEqual(callback.call_count, 2)
        button.destroy()
        self.assertFalse(variable.trace_info())

    def test_all_pages_and_rating_stay_visible_at_minimum_size(self):
        cfg = dict(gui.DEFAULTS, sim_enabled=True)
        session = {'root': 'demo', 'history': [], 'state': {}}
        with patch.object(gui, 'load_cfg', return_value=cfg), \
             patch.object(gui, 'load_project_state', return_value=session), \
             patch.object(gui.ChatApp, '_probe_server_on_start'):
            app = gui.ChatApp(self.root)
        self.root.geometry('1080x720')
        for night, palette in ((False, DAY_PALETTE), (True, NIGHT_PALETTE)):
            app.cfg['night_mode'] = night
            app.apply_theme()
            app.show_page('chat')
            app.maybe_ask_rating('prompt', 'answer')
            self.root.update()
            self.assertTrue(app.entry.winfo_ismapped())
            self.assertTrue(app.send_btn.winfo_ismapped())
            self.assertTrue(app.rating_bar.winfo_ismapped())
            self.assertTrue(app.bookmark_button.winfo_ismapped())
            self.assertEqual(app.chat.cget('background'), palette['chat_bg'])
            app.rating_bar.grid_remove()
            for page in ('project', 'sim', 'settings'):
                app.show_page(page)
                self.root.update()
                self.assertTrue(app.pages[page].winfo_ismapped())
        app.show_page('chat')
        app.set_busy(True)
        self.assertEqual(app.send_btn.cget('state'), 'disabled')
        self.assertEqual(app.stop_btn.cget('state'), 'normal')
        app.set_busy(False)
        self.assertEqual(app.send_btn.cget('state'), 'normal')
        self.assertEqual(app.stop_btn.cget('state'), 'disabled')


if __name__ == '__main__':
    unittest.main()
