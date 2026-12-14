import random
import tkinter as tk
import unittest
from kitty_arcade import Run, Thing, KittyRunner, CAT_X, GROUND
from pastel_ui import DAY_PALETTE, NIGHT_PALETTE

class RunnerRulesTests(unittest.TestCase):
    def test_double_jump_and_landing(self):
        r=Run(); r.jump(); r.step(.1); self.assertGreater(r.y, 0)
        r.jump(); self.assertEqual(r.jumps,2); v=r.vy; r.jump(); self.assertEqual(r.vy,v)
        for _ in range(20): r.step(.05)
        self.assertEqual((r.y,r.vy,r.jumps),(0,0,0))
    def test_collision_and_duck(self):
        for duck in (False, True):
            r=Run(); r.duck=duck; r.things=[Thing('bird',CAT_X+15,GROUND-56,44,23)]
            r.step(.01); self.assertEqual(r.over,not duck)
        r=Run(); r.things=[Thing('plant',CAT_X+15,GROUND-47,36,47)];r.step(.01)
        self.assertTrue(r.over)
    def test_treat_score_and_removal(self):
        r=Run(); r.things=[Thing('treat',CAT_X+15,GROUND-20,17,17)];r.step(.01)
        self.assertEqual(r.treats,1);self.assertEqual(r.score,25);self.assertFalse(r.things)
    def test_spawn_spacing_and_speed_cap(self):
        r=Run(random.Random(1));r.until_spawn=0;r.step(.01)
        self.assertEqual(len(r.things),4);self.assertGreater(r.until_spawn,350)
        r.treats=100;self.assertEqual(r.speed,2200)
    def test_original_easy_mode_curve_and_spawn(self):
        r=Run(random.Random(1),easy=True); r.treats=100
        self.assertEqual(r.speed,255);r.distance=10000;self.assertEqual(r.speed,355)
        r.until_spawn=0;r.spawn();rng=random.Random(1);rng.choice(('plant','plant','box','bird'));self.assertAlmostEqual(r.until_spawn,rng.uniform(365,485)+33)
        r.distance=100000;self.assertEqual(r.speed,520)
        self.assertEqual(Run().speed,255)
    def test_game_over_freezes(self):
        r=Run();r.over=True;r.jump();r.step(1);self.assertEqual((r.vy,r.distance),(0,0))

class RunnerWindowTests(unittest.TestCase):
    def setUp(self):
        try: self.root=tk.Tk()
        except tk.TclError: self.skipTest('Tk display unavailable')
        self.addCleanup(self.root.destroy)
        self.game=KittyRunner(self.root,DAY_PALETTE);self.game.pack(fill="both",expand=True);self.root.update()
    def test_timer_lifecycle_and_theme(self):
        g=self.game;self.assertIsNone(g.timer);g.activate();self.assertIsNotNone(g.timer)
        g.pause();self.assertIsNone(g.timer);self.assertEqual(g.state,'paused')
        g.set_palette(NIGHT_PALETTE);self.assertEqual(g.canvas.cget('bg'),NIGHT_PALETTE['surface'])
        g.activate();self.assertEqual(g.state,'playing');g.destroy();self.assertIsNone(g.timer)
    def test_game_over_restart(self):
        g=self.game;g.activate();g.cancel_timer();g.run.over=True;g.tick()
        self.assertEqual(g.state,'over');self.assertIsNone(g.timer)
        g.activate();self.assertFalse(g.run.over);self.assertEqual(g.state,'playing')
