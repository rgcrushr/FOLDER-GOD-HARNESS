"""Regression coverage for the Cloud Kitty interface and lightweight rendering."""
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch
import tkinter as tk

import gui
from pastel_ui import Card, DAY_PALETTE, NIGHT_PALETTE, _corner_pattern, _surface_pixels


class LightweightRenderingTests(unittest.TestCase):
    def test_corner_tiles_reconstruct_original_pixels(self):
        p = DAY_PALETTE
        for radius in (12, 15, 20):
            args = (radius, p['bg'], p['surface'], p['shadow'], p['border'], 1)
            edge, corners, top, bottom, left, right, center = _corner_pattern(*args)
            w, h = 151, 119
            original = _surface_pixels(w, h, *args[1:5], radius, 1)
            # Compare the actual tile samples and center/edge runs against the
            # original full-size renderer, pixel for pixel.
            def run_color(runs, i):
                return next(bytes.fromhex(c[1:]) for a,b,c in runs if a <= i < b)
            for y in range(h):
                for x in range(w):
                    tx = x if x < edge else x-(w-edge) if x >= w-edge else None
                    ty = y if y < edge else y-(h-edge) if y >= h-edge else None
                    if tx is not None and ty is not None:
                        i = (2 if y >= h-edge else 0)+(1 if x >= w-edge else 0)
                        k = (ty*edge+tx)*3
                        color = corners[i][k:k+3]
                    elif ty is not None:
                        color = run_color(top if y < edge else bottom, ty)
                    elif tx is not None:
                        color = run_color(left if x < edge else right, tx)
                    else:
                        color = bytes.fromhex(center[1:])
                    k = (y*w+x)*3
                    self.assertEqual(color, original[k:k+3], (radius,x,y))

    def test_stream_batching_preserves_order_and_tags(self):
        app = gui.ChatApp.__new__(gui.ChatApp)
        app.q = queue.Queue()
        app.root = Mock(); app.log = Mock(); app._in_thinking = False
        for event in [('chunk', ('a','thinking')), ('chunk', ('b','thinking')),
                      ('tool', 'tool'), ('chunk', ('c','ai')), ('chunk', ('d','ai'))]:
            app.q.put(event)
        app.poll_queue()
        self.assertEqual([c.args for c in app.log.call_args_list], [
            ('» Thinking\n','think_header'), ('ab','thinking'),
            ('\n'+'─'*42+'\n','sep'), ('tool\n','tool'), ('cd','ai')])
        self.assertTrue(app.q.empty())


class CloudGUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display unavailable')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.cancel_timers)
        with patch.object(gui, 'BASE_DIR', self.tmp.name), \
             patch.object(gui, 'load_cfg', return_value=dict(gui.DEFAULTS)), \
             patch.object(gui, 'load_project_state', return_value={'root':'demo','history':[],'state':{}}), \
             patch.object(gui.ChatApp, '_probe_server_on_start'):
            self.app = gui.ChatApp(self.root)
        self.root.geometry('1440x950')
        self.root.update()

    def cancel_timers(self):
        for timer in self.root.tk.splitlist(self.root.tk.call('after','info')):
            self.root.after_cancel(timer)

    def test_cat_only_day_night_games_settings_and_guards(self):
        a = self.app
        self.assertIs(a._arcade_palette(), DAY_PALETTE)
        # Even a legacy developer preference must never affect the interface.
        a.cfg['studio_skin'] = 'developer'
        for night, p in ((False, DAY_PALETTE), (True, NIGHT_PALETTE)):
            a.cfg['night_mode'] = night
            a.apply_theme()
            self.root.update()
            self.assertEqual(a.chat.cget('bg'), p['chat_bg'])
            self.assertEqual(a.brand.cget('text'), 'Cloud Cat  ♡')
            self.assertFalse(hasattr(a, 'skin_btn'))
            a.show_page('settings'); self.root.update()
            for w in [*a.settings_fields.values(),a.settings_sp,a.progress_cats]:
                self.assertTrue(w.winfo_viewable())
                self.assertLessEqual(w.winfo_rooty()+w.winfo_height(), a.pages['settings'].winfo_rooty()+a.pages['settings'].winfo_height())
            a._open_kitty_game(); self.root.update()
            self.assertIs(a._kitty_game.palette,p)
            a._open_trophy_room();self.root.update()
            self.assertIs(a._trophy_room.palette,p)
            a.back_to_chat();self.root.update()
            self.assertIsNone(a._trophy_room.timer)
            self.assertTrue(a.bookmark_button.winfo_viewable())

    def test_large_card_has_only_small_corner_images_and_reuses_them(self):
        c = Card(self.root); c.place(x=0,y=0,width=800,height=600)
        c.set_palette(DAY_PALETTE); self.root.update()
        tiles = c.backdrop._surface_tiles
        self.assertEqual(len(tiles),4)
        self.assertLess(sum(i.width()*i.height() for i in tiles),800*600/100)
        c.place_configure(width=1000,height=700); self.root.update()
        self.assertIs(c.backdrop._surface_tiles,tiles)
        c.set_palette(NIGHT_PALETTE);self.root.update()
        self.assertEqual(len(c.backdrop._surface_tiles),4)
        self.assertIsNot(c.backdrop._surface_tiles,tiles)
        c.destroy()


if __name__ == '__main__':
    unittest.main()
