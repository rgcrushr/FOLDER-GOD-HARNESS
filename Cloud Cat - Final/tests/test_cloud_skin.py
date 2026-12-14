import tkinter as tk
import unittest
from unittest.mock import Mock
from pastel_ui import Card, DAY_PALETTE, NIGHT_PALETTE, PillScrollbar, SoftButton, configure_fonts, code_family

class CloudSkinTests(unittest.TestCase):
    def setUp(self):
        try: self.root=tk.Tk()
        except tk.TclError: self.skipTest('Tk display unavailable')
        self.addCleanup(self.root.destroy)
    def test_antialiased_card_and_local_font(self):
        self.assertTrue(configure_fonts(self.root))
        card=Card(self.root); card.pack(fill='both',expand=True)
        self.root.geometry('200x100'); card.set_palette(DAY_PALETTE); self.root.update()
        im=card.backdrop._surface_image
        colors={tuple(im.get(x,y)) for x in range(20) for y in range(20)}
        self.assertGreater(len(colors),5) # blended edge pixels, not just flat palette colors
    def test_readable_fonts_and_neutral_night_palette(self):
        import tkinter.font as tkfont
        configure_fonts(self.root)
        font = tkfont.nametofont('TkDefaultFont', root=self.root)
        self.assertGreaterEqual(font.actual('size'), 13)
        self.assertEqual(font.actual('weight'), 'bold')
        self.assertEqual(font.actual('slant'), 'roman')
        self.assertNotIn(font.actual('family'), ('Mali', 'Delius', 'Ink Free', 'Comic Neue'))
        button = SoftButton(self.root, text='Read me')
        self.assertEqual(button._font.actual('weight'), 'bold')
        self.assertTrue(tkfont.Font(root=self.root, family=code_family(self.root)).metrics('fixed'))
        for key, color in NIGHT_PALETTE.items():
            if key not in ('meter_warn', 'meter_hot', 'meter_red'):
                self.assertEqual(color[1:3], color[3:5], key)
                self.assertEqual(color[3:5], color[5:7], key)

    def test_scrollbar_drag(self):
        command=Mock(); bar=PillScrollbar(self.root,command); bar.pack(fill='y',expand=True)
        self.root.geometry('100x200');self.root.update();bar.set(.2,.5)
        from types import SimpleNamespace
        top,bottom,_=bar._bounds(); bar._press(SimpleNamespace(y=(top+bottom)/2))
        bar._move(SimpleNamespace(y=(top+bottom)/2+20));bar._release(None)
        self.assertEqual(command.call_args.args[0],'moveto')
        self.assertGreater(command.call_args.args[1],.2)
