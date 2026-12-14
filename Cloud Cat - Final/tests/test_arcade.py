import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tkinter as tk
import gui
from kitty_arcade import Progress, Flight, FX, FH, Hopper
from kitty_arcade import Run
from trophies import Collection, BADGES, PAGE_SIZE

class ArcadeRules(unittest.TestCase):
    def test_persistence_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'arcade.json'; p=Progress(path)
            p.data['coins']=99;self.assertFalse(p.unlocked)
            p.data['coins']+=1; p.data['runner_best']=400;self.assertTrue(p.unlocked);self.assertTrue(p.save())
            self.assertTrue(Progress(path).unlocked);self.assertTrue(p.reset());self.assertFalse(Progress(path).unlocked)
            c=Collection(Path(tmp)/'badges.json');c.unlock('coins');c.tools=30;self.assertTrue(c.reset());self.assertFalse(Collection(c.path).unlocked);self.assertEqual(c.tools,0)
    def test_acceleration(self):
        r=Run(); speeds=[]
        for coins in (0,10,25,50,100):r.treats=coins;speeds.append(r.speed)
        self.assertEqual(speeds,sorted(set(speeds)));self.assertGreater(speeds[-1],8*speeds[0])
    def test_flight_collision_scoring(self):
        r=Flight();r.flap();r.step(.04);self.assertLess(r.y,FH/2)
        r.y=FH/2;r.v=0;r.gates=[[FX-90,FH/2,170,False]];r.step(.01);self.assertEqual(r.score,1);r.step(.01);self.assertEqual(r.score,1)
        r.gates=[[FX-10,100,100,False]];r.step(.01);self.assertTrue(r.over)

class ArcadeGUI(unittest.TestCase):
    def setUp(self):
        try:self.root=tk.Tk()
        except tk.TclError:self.skipTest('Tk display unavailable')
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.addCleanup(self.root.destroy);self.addCleanup(self.cancel)
        with patch.object(gui,'BASE_DIR',self.tmp.name),patch.object(gui,'load_cfg',return_value=dict(gui.DEFAULTS)),patch.object(gui,'load_project_state',return_value={'root':'demo','history':[],'state':{}}),patch.object(gui.ChatApp,'_probe_server_on_start'):
            self.app=gui.ChatApp(self.root)
        self.root.geometry('1440x950');self.root.update()
    def cancel(self):
        for t in self.root.tk.splitlist(self.root.tk.call('after','info')):self.root.after_cancel(t)
    def test_embedded_navigation_unlock_and_reset(self):
        a=self.app;a._open_runner_before_unlock();self.root.update();self.assertEqual(a.current_page,'arcade_game')
        self.assertNotIn('arcade',a.pages)
        g=a._kitty_game;a._launch_arcade_game(1);self.assertIs(a._kitty_game,g)
        a._open_kitty_game();self.assertIs(a._kitty_game,g);self.assertTrue(g.winfo_viewable())
        g.close_btn.invoke();self.assertEqual(a.current_page,'chat')
        a._open_kitty_game();self.root.update();g=a._kitty_game;g.activate();self.assertIsNotNone(g.timer)
        a._kitty_coins(100,100);self.assertTrue(a._arcade_progress.unlocked);a._open_kitty_game();self.root.update();self.assertIsNone(g.timer)
        a._launch_arcade_game(1);self.root.update();self.assertIsInstance(a._kitty_game,Hopper);a._kitty_game.activate();self.assertIsNotNone(a._kitty_game.timer)
        a._open_trophy_room();self.root.update();self.assertIsNone(a._kitty_game.timer);self.assertEqual(len(a._trophy_room.medals),PAGE_SIZE)
        self.assertFalse(any(isinstance(x,tk.Toplevel) for x in self.root.winfo_children()))
        a.show_page('settings');self.root.update();self.assertIsNone(a._trophy_room.timer)
        a._reset_arcade_progress();self.assertTrue(a._arcade_progress.unlocked);a._cancel_progress_reset();self.assertTrue(a._arcade_progress.unlocked)
        a._reset_arcade_progress();a._reset_arcade_progress();self.assertFalse(a._arcade_progress.unlocked);self.assertFalse(a._vault.unlocked)
        self.root.update()
        self.assertIsNone(a.settings_canvas)
        self.assertFalse(a.reset_progress_btn.winfo_viewable())
        self.assertTrue(a.progress_cats.winfo_viewable())
        for widget in [a.progress_cats,*a.settings_fields.values(),a.settings_sp]:
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),a.pages['settings'].winfo_rooty()+a.pages['settings'].winfo_height())
        a.cfg['night_mode']=True;a.apply_theme();a._open_kitty_game();self.root.update();self.assertEqual(a.current_page,'arcade_game');self.assertEqual(a._kitty_game.palette['bg'],'#191919')

    def test_easy_mode_saved_and_menu_revealed_only_at_unlock(self):
        a=self.app;a._open_kitty_game();self.root.update();g=a._kitty_game
        self.assertFalse(g.run.easy);g.activate();g.mode_btn.invoke()
        self.assertEqual(g.state,'ready');self.assertIsNone(g.timer);self.assertTrue(g.run.easy)
        self.assertEqual(Progress(a._arcade_progress.path).data['easy_mode'],1)
        g.activate();self.assertTrue(g.run.easy);a._kitty_coins(99,99);g.on_back()
        self.assertEqual(a.current_page,'chat');self.assertNotIn('arcade',a.pages)
        a._open_kitty_game();self.root.update();self.assertTrue(a._kitty_game.run.easy)
        a._kitty_coins(1,1);self.assertEqual(a.current_page,'arcade_game')
        a._open_kitty_game();self.root.update();self.assertEqual(a.current_page,'arcade')
        menu=a.pages['arcade'];self.assertEqual(menu.close_btn.pack_info()['anchor'],'w')
        menu.close_btn.invoke();self.assertEqual(a.current_page,'chat')
        a._open_runner_before_unlock();self.assertEqual(a.current_page,'chat')
        a._open_kitty_game();self.assertEqual(a.current_page,'arcade')

    def test_hidden_reset_and_click_to_exact_badge(self):
        a=self.app;a.show_page('settings');self.root.update()
        self.assertFalse(a.reset_progress_btn.winfo_viewable());self.assertTrue(a.progress_cats.winfo_viewable());self.assertNotIn('Arcade',a.progress_title.cget('text'))
        a._reset_arcade_progress();self.assertFalse(a._reset_pending)
        a._kitty_coins(100,100);self.root.update();self.assertTrue(a.reset_progress_btn.winfo_viewable());self.assertFalse(a.progress_cats.winfo_viewable())
        a._achievement_toast.clear();a._achievement('pilot');self.root.update()
        self.assertEqual(a._achievement_toast.active.key,'pilot');a._achievement_toast._click();self.root.update()
        self.assertEqual(a.current_page,'vault');self.assertEqual(a._trophy_room.page,1);self.assertEqual(a._trophy_room.selected,15)
        self.assertFalse(any(isinstance(x,tk.Toplevel) for x in self.root.winfo_children()))
        a.show_page('settings');a._reset_arcade_progress();a._reset_arcade_progress();self.root.update()
        self.assertFalse(a.reset_progress_btn.winfo_viewable());self.assertTrue(a.progress_cats.winfo_viewable())
