import tempfile
import unittest
from pathlib import Path
import tkinter as tk
from trophies import Collection, TrophyRoom, successful_tool, BY_KEY, BADGES, PAGE_SIZE, AchievementToast, EFFECTS
from pastel_ui import DAY_PALETTE, NIGHT_PALETTE
from bookmark_delta import snapshot_project
from multi_file_mode import _safe_path

class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.path=self.root/'.kitty_vault'/'badges.json'
        self.c=Collection(self.path)
    def test_persistent_one_time_award_and_no_prompt_snapshot(self):
        self.assertEqual(self.c.unlock('bookmark'), BY_KEY['bookmark'])
        self.assertIsNone(self.c.unlock('bookmark'))
        self.assertIsNone(self.c.unlock('nonexistent'))
        self.assertIn('bookmark',Collection(self.path).unlocked)
        self.assertEqual(snapshot_project(self.root),{})
        with self.assertRaises(ValueError): _safe_path(self.root,'.kitty_vault/badges.json')
    def test_tool_threshold_and_failure_detection(self):
        for _ in range(99): self.assertIsNone(self.c.tool())
        self.assertEqual(self.c.tool(),BY_KEY['tools']); self.assertIsNone(self.c.tool())
        for name,result in [('run_python','EXIT CODE: 1'),('run_javascript','TIMEOUT after 3s'),('read_file','TOOL ERROR: missing'),('batch_edit_files','FAILED edit 1')]:
            self.assertFalse(successful_tool(name,result))
        self.assertTrue(successful_tool('run_python','EXIT CODE: 0\nSTDOUT:\nhi'))
    def test_corrupt_file_and_write_failure(self):
        self.path.parent.mkdir();self.path.write_text('not json');self.assertEqual(Collection(self.path).unlocked,{})
        from unittest.mock import patch
        with patch('trophies.atomic_write',side_effect=OSError('disk full')):
            self.assertEqual(self.c.unlock('game'),BY_KEY['game']);self.assertIsNotNone(self.c.error)

class VaultWindowTests(unittest.TestCase):
    def setUp(self):
        try:self.root=tk.Tk()
        except tk.TclError:self.skipTest('Tk display unavailable')
        self.addCleanup(self.root.destroy)
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.c=Collection(Path(self.temp.name)/'badges.json')
        self.root.geometry('1000x700');self.root.update()
    def drive(self,ms=100):
        self.root.after(ms,self.root.quit);self.root.mainloop()
    def test_room_rotates_and_stops_when_hidden(self):
        self.c.unlock('bookmark');r=TrophyRoom(self.root,self.c,NIGHT_PALETTE);r.pack(fill="both",expand=True);self.root.update()
        medal=r.medals[1][0];a=r.canvas.coords(medal.face);self.drive(180);b=r.canvas.coords(medal.face)
        self.assertNotEqual(a,b);self.assertIsNotNone(r.timer);self.assertEqual(len(r.medals),PAGE_SIZE)
        r.choose(1);self.assertIn('Butterfly Effect',r.detail.cget('text'))
        r.pack_forget();self.root.update();self.assertIsNone(r.timer)
        r.pack(fill="both",expand=True);self.root.update();self.assertIsNotNone(r.timer)
        r.destroy();self.assertIsNone(r.timer)
    def test_empty_room_has_no_timer_then_can_refresh(self):
        r=TrophyRoom(self.root,self.c,DAY_PALETTE);r.pack(fill="both",expand=True);self.root.update();self.assertIsNone(r.timer)
        self.c.unlock('game');r._layout();self.assertIsNotNone(r.timer)
        r.destroy()

    def test_pages_click_effects_and_no_offpage_timer(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        self.c.unlock('bookmark');r=TrophyRoom(self.root,self.c,DAY_PALETTE);r.pack(fill='both',expand=True);self.root.update()
        self.assertEqual(r.page_count,2); self.assertEqual(len(r.medals),12)
        a,b,d,e=r.boxes[1]
        with patch('trophies.random.choice',return_value='sparkles'):
            r._select(SimpleNamespace(x=(a+d)/2,y=(b+e)/2))
        self.assertEqual(r.effects[1][0],'sparkles'); self.assertEqual(len(r.particles[1]),10)
        self.drive(50); self.assertTrue(r.particles)
        for effect in ('bounce','turbo','wobble'):
            with patch('trophies.random.choice',return_value=effect): r.play_effect(1)
            r._render(); self.assertEqual(r.effects[1][0],effect)
        r.turn_page(1);self.assertEqual(r.page,1);self.assertEqual(len(r.medals),4);self.assertIsNone(r.timer);self.assertFalse(r.effects);self.assertFalse(r.particles)
        r.play_effect(12);self.assertFalse(r.effects)
        self.c.unlock('pilot');r.show_badge('pilot');r._layout();self.assertEqual(r.selected,15);self.assertIn('Sky Royalty',r.detail.cget('text'));self.assertIsNotNone(r.timer)
        r.turn_page(-1);self.assertEqual(r.page,0);self.assertEqual(len(r.medals),12)
        r.destroy()

    def test_toast_click_queue_and_cleanup(self):
        opened=[]; toast=AchievementToast(self.root,DAY_PALETTE,opened.append)
        toast.push(BY_KEY['bookmark']);toast.push(BY_KEY['pilot']);self.drive(300)
        self.assertEqual(toast.active.key,'bookmark');self.assertTrue(toast.canvas is not None and toast.canvas.winfo_viewable());self.assertEqual(len(toast.pending),1)
        self.assertEqual(float(toast.canvas.place_info()['relx']),.5)
        self.assertEqual(toast.canvas.place_info()['anchor'],'s')
        self.assertTrue(toast.canvas.find_all())
        toast.canvas.event_generate('<Button-1>');self.root.update();self.assertEqual(opened,['bookmark']);self.assertIsNone(toast.timer);self.assertIsNone(toast.active);self.assertFalse(toast.pending);self.assertFalse(toast.canvas is not None and toast.canvas.winfo_viewable())
        toast.push(BY_KEY['pilot']);self.root.update();self.root.withdraw();self.root.update();self.assertIsNone(toast.timer);self.assertIsNone(toast.active)
        toast.destroy()

    def test_original_toast_geometry_and_timing(self):
        from unittest.mock import patch
        toast=AchievementToast(self.root,DAY_PALETTE,lambda key:None)
        with patch('trophies.time.monotonic',return_value=100.):
            toast.push(BY_KEY['bookmark'])
        self.assertIs(toast.canvas.master,self.root)
        self.assertEqual(toast.palette['panel'],DAY_PALETTE['panel'])
        self.assertEqual((int(toast.canvas.cget('width')),int(toast.canvas.cget('height'))),(440,100))
        self.assertEqual(toast.duration,3.3)
        for t,y in ((.05,58),(.15,5),(.38,-22),(1.5,-22),(3.,-21),(3.22,35)):
            self.root.after_cancel(toast.timer)
            with patch('trophies.time.monotonic',return_value=100+t): toast._frame()
            self.assertEqual(int(toast.canvas.place_info()['y']),y)
            self.assertAlmostEqual(toast.canvas.coords(toast.progress)[2],99+303*(1-t/3.3))
        toast.destroy()
        self.assertIsNone(toast.canvas);self.assertIsNone(toast.timer)
