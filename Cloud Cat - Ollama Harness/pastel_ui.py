"""Small, event-driven Tkinter skin. No images, dependencies or idle animation."""
from functools import lru_cache
import math
import tkinter as tk
import tkinter.font as tkfont

DAY_PALETTE = dict(bg='#f5e5eb', fg='#564051', user='#865478', muted='#735164',
    thinking_fg='#65466b', thinking_bg='#f2dfef', tool='#46766b', panel='#f6e0ed',
    text_bg='#f9e9ee', chat_bg='#faecf1', border='#e7cbd9', indicator_bg='#ead4e7',
    meter_track='#e6cdda', meter_fill='#b591ca', meter_warn='#d99451',
    meter_hot='#d96b68', meter_red='#bd445d', surface='#faecf1',
    shadow='#e7ceda', button='#efd9e8', hover='#e9c7df', pressed='#e0bbd6',
    accent='#e1c5ed', accent_hover='#d7afe8', accent_fg='#644479',
    danger='#f1d0da', danger_hover='#ecc0cf', danger_fg='#8f4860',
    disabled='#efdee6', disabled_fg='#a68a99', selection='#e5c7e9',
    selection_fg='#583a61', mint='#d9e9dd', mint_fg='#426e61',
    pink='#f4d5e3', pink_fg='#89506d', pink_hover='#edc3d6', mint_hover='#c9dfcf', status='#735164')
NIGHT_PALETTE = dict(bg='#191919', fg='#eeeeee', user='#eeeeee', muted='#bcbcbc',
    thinking_fg='#d0d0d0', thinking_bg='#252525', tool='#dedede', panel='#2b2b2b',
    text_bg='#252525', chat_bg='#222222', border='#414141', indicator_bg='#555555',
    meter_track='#444444', meter_fill='#b0b0b0', meter_warn='#e2ae72',
    meter_hot='#e38986', meter_red='#ed617c', surface='#222222',
    shadow='#101010', button='#333333', hover='#454545', pressed='#505050',
    accent='#505050', accent_hover='#626262', accent_fg='#f5f5f5',
    danger='#393939', danger_hover='#4b4b4b', danger_fg='#eeeeee',
    disabled='#2b2b2b', disabled_fg='#999999', selection='#555555',
    selection_fg='#f5f5f5', mint='#393939', mint_fg='#eeeeee',
    pink='#383838', pink_fg='#eeeeee', pink_hover='#494949', mint_hover='#494949', status='#bcbcbc')

def is_night(palette):
    return palette is NIGHT_PALETTE


UI_SIZE = 13
CHAT_SIZE = 13


def _pick_family(root, preferred, fallback):
    families = {name.casefold(): name for name in tkfont.families(root)}
    return next((families[n.casefold()] for n in preferred if n.casefold() in families), fallback)


def configure_fonts(root):
    """Readable, upright sans-serif, with bold text and local-only fonts."""
    family = _pick_family(root, ('Nunito Sans', 'Nunito', 'M PLUS Rounded 1c',
                                'Andika', 'Cabin', 'Clear Sans', 'Segoe UI', 'DejaVu Sans'),
                          tkfont.nametofont('TkDefaultFont', root=root).actual('family'))
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont', 'TkHeadingFont',
                 'TkCaptionFont', 'TkSmallCaptionFont', 'TkIconFont', 'TkTooltipFont'):
        tkfont.nametofont(name, root=root).configure(family=family, size=UI_SIZE,
                                                    weight='bold', slant='roman')
    return family


def code_family(root):
    return _pick_family(root, ('Cascadia Mono', 'Consolas', 'DejaVu Sans Mono', 'Go Mono',
                                'Liberation Mono'),
                        tkfont.nametofont('TkFixedFont', root=root).actual('family'))


@lru_cache(maxsize=128)
def _edge(radius, row):
    # Four-by-four subpixel coverage, computed only for the curved corner.
    return tuple(sum((x+(sx+.5)/4-radius)**2 + (row+(sy+.5)/4-radius)**2 <= radius**2
                     for sx in range(4) for sy in range(4)) for x in range(radius))


def _rgb(color):
    return bytes.fromhex(color[1:])


def _paint_round(buf, stride, x, y, w, h, radius, color):
    r = min(radius, w//2, h//2)
    if w <= 0 or h <= 0: return
    rgb = _rgb(color)
    for row in range(h):
        start = ((y+row)*stride+x)*3
        corner = min(row, h-1-row)
        if corner >= r:
            buf[start:start+w*3] = rgb*w
            continue
        buf[start+r*3:start+(w-r)*3] = rgb*(w-2*r)
        for col, alpha in enumerate(_edge(r, corner)):
            if not alpha: continue
            for j in (col, w-1-col):
                pos = start+j*3
                if alpha == 16: buf[pos:pos+3] = rgb
                else: buf[pos:pos+3] = bytes((buf[pos+k]*(16-alpha)+rgb[k]*alpha+8)//16 for k in range(3))


def _release_surface(event):
    widget = event.widget
    widget._surface_image = None
    widget._surface_tiles = None
    widget._surface_key = None


def _surface_pixels(w, h, bg, fill, shadow, border, radius, inset):
    buf = bytearray(_rgb(bg) * (w*h))
    _paint_round(buf,w,1,3,w-2,h-4,radius,shadow)
    _paint_round(buf,w,0,0,w-3,h-4,radius,border)
    _paint_round(buf,w,inset,inset,w-3-2*inset,h-4-2*inset,max(0,radius-inset),fill)
    return buf


def _photo(canvas, w, h, pixels):
    return tk.PhotoImage(master=canvas, data=f'P6\n{w} {h}\n255\n'.encode()+pixels, format='PPM')


@lru_cache(maxsize=96)
def _corner_pattern(radius, bg, fill, shadow, border, inset):
    """Four small RGB corners and straight-edge color runs, shared by styles.

    A large rounded card is mostly one solid color. Sample a compact canonical
    raster, retaining the same antialiased corners and shadow as the full image.
    The straight edges extend using ordinary Tk rectangles, not large bitmaps.
    """
    edge = radius + 5
    n = 2*edge+1
    pixels = _surface_pixels(n,n,bg,fill,shadow,border,radius,inset)
    def pixel(x,y):
        i = (y*n+x)*3
        return '#' + pixels[i:i+3].hex()
    def crop(x,y):
        return b''.join(pixels[((y+j)*n+x)*3:((y+j)*n+x+edge)*3] for j in range(edge))
    def runs(values):
        result = []
        for i,color in enumerate(values):
            if result and result[-1][2] == color:
                start,_,_ = result[-1]; result[-1] = (start,i+1,color)
            else: result.append((i,i+1,color))
        return tuple(result)
    corners = tuple(crop(x,y) for x,y in ((0,0),(edge+1,0),(0,edge+1),(edge+1,edge+1)))
    return edge, corners, runs(pixel(edge,y) for y in range(edge)), runs(pixel(edge,y) for y in range(edge+1,n)), runs(pixel(x,edge) for x in range(edge)), runs(pixel(x,edge) for x in range(edge+1,n)), pixel(edge,edge)


def smooth_surface(canvas, w, h, bg, fill, shadow, border, radius=18, inset=1):
    """Draw exact rounded styling without allocating a full-screen PhotoImage."""
    if w < 10 or h < 10:
        return
    if not getattr(canvas, '_surface_cleanup_bound', False):
        canvas.bind('<Destroy>', _release_surface, add='+')
        canvas._surface_cleanup_bound = True
    edge = radius+5
    style = (radius,bg,fill,shadow,border,inset)
    if min(w,h) <= 2*edge:
        key = (w,h,style)
        if getattr(canvas,'_surface_key',None) != key:
            canvas._surface_tiles = None
            canvas._surface_image = _photo(canvas,w,h,_surface_pixels(w,h,bg,fill,shadow,border,radius,inset))
            canvas._surface_key = key
        canvas.create_image(0,0,anchor='nw',image=canvas._surface_image)
        return
    edge,corners,top,bottom,left,right,center = _corner_pattern(*style)
    key = ('tiles',style)
    if getattr(canvas,'_surface_key',None) != key:
        canvas._surface_tiles = tuple(_photo(canvas,edge,edge,pixels) for pixels in corners)
        canvas._surface_image = canvas._surface_tiles[0]
        canvas._surface_key = key
    def rect(x1,y1,x2,y2,color):
        canvas.create_rectangle(x1,y1,x2,y2,fill=color,width=0)
    rect(edge,edge,w-edge,h-edge,center)
    for start,stop,color in top: rect(edge,start,w-edge,stop,color)
    for start,stop,color in bottom: rect(edge,h-edge+start,w-edge,h-edge+stop,color)
    for start,stop,color in left: rect(start,edge,stop,h-edge,color)
    for start,stop,color in right: rect(w-edge+start,edge,w-edge+stop,h-edge,color)
    for image,(x,y) in zip(canvas._surface_tiles,((0,0),(w-edge,0),(0,h-edge),(w-edge,h-edge))):
        canvas.create_image(x,y,anchor='nw',image=image)


class Kitty(tk.Canvas):
    """A tiny illustrated mascot; changes expression only on explicit events."""
    def __init__(self, parent):
        super().__init__(parent,width=45,height=36,bd=0,highlightthickness=0)
        self.palette=DAY_PALETTE
        self.busy=False
        self._draw()
    def set_palette(self,palette,surface='surface'):
        self.palette=palette
        self.configure(bg=palette[surface])
        self._draw()
    def set_busy(self,busy):
        if self.busy != busy:
            self.busy=busy
            self._draw()
    def _draw(self):
        p=self.palette; self.delete('all')
        # Rounded cheeky cloud kitten with pink ears and a little sparkle.
        self.create_oval(5,13,39,34,fill=p['shadow'],outline='')
        self.create_polygon(8,17,9,5,20,12,28,12,36,5,38,18,fill=p['pink'],outline=p['user'],smooth=True,splinesteps=24)
        self.create_oval(7,12,39,31,fill=p['pink'],outline=p['user'])
        self.create_polygon(12,13,12,8,17,13,fill=p['accent'],outline='')
        self.create_polygon(30,13,35,8,35,14,fill=p['accent'],outline='')
        for x in (16,30):
            if self.busy:
                self.create_arc(x-3,17,x+3,23,start=0,extent=180,style='arc',outline=p['fg'],width=2)
            else: self.create_oval(x-1.5,18,x+1.5,21,fill=p['fg'],outline='')
        for x in (12,34): self.create_oval(x-2,23,x+2,25,fill=p['muted'] if is_night(p) else p['meter_hot'],outline='')
        self.create_line(20,22,23,24,26,22,fill=p['fg'],smooth=True,width=1)
        self.create_line(23,24,23,26,fill=p['fg'])
        self.create_line(40,2,40,10,fill=p['user']); self.create_line(36,6,44,6,fill=p['user'])


def rounded(canvas, x1, y1, x2, y2, radius, **kw):
    r = max(0, min(radius, (x2-x1)/2, (y2-y1)/2))
    points = []
    for cx, cy, angle in ((x2-r,y1+r,-90),(x2-r,y2-r,0),
                          (x1+r,y2-r,90),(x1+r,y1+r,180)):
        for i in range(9):
            theta = math.radians(angle + i*90/8)
            points.extend((cx+r*math.cos(theta), cy+r*math.sin(theta)))
    return canvas.create_polygon(*points, **kw)


class Card(tk.Frame):
    """Rounded canvas behind a regular, accessible Tk layout."""
    def __init__(self, parent, role='surface', padding=12):
        super().__init__(parent, bd=0, highlightthickness=0)
        self.role = role
        self.palette = DAY_PALETTE
        self.outer_role = "bg"
        self.backdrop = tk.Canvas(self, bd=0, highlightthickness=0, takefocus=0)
        self.backdrop.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bd=0, highlightthickness=0)
        self.body._skin_surface = role
        self.body.pack(fill='both', expand=True, padx=padding, pady=(padding,padding+3))
        self._last_draw = None
        self.bind('<Configure>', self._draw)

    def set_palette(self, palette, surface="bg"):
        self.palette = palette
        self.outer_role = surface
        self.configure(bg=palette[surface])
        self.backdrop.configure(bg=palette[surface])
        self.body.configure(bg=palette[self.role])
        self._draw()

    def _draw(self, event=None):
        c, p = self.backdrop, self.palette
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10 or h < 10: return
        key = (w,h,id(p),self.outer_role,self.role)
        if self._last_draw == key: return
        self._last_draw = key
        c.delete('all')
        smooth_surface(c,w,h,p[self.outer_role],p[self.role],p['shadow'],p['border'],radius=20 if self.role != 'text_bg' else 12)


class SoftButton(tk.Canvas):
    """Button with keyboard activation, visible focus, and standard state/text API."""
    def __init__(self, parent, text='', command=None, state='normal', role='button',
                 variable=None, value=None, **kwargs):
        super().__init__(parent, highlightthickness=0, bd=0, takefocus=int(state != 'disabled'), cursor='arrow' if state == 'disabled' else 'hand2')
        self._text, self._command, self._state = text, command, state
        self.role, self.variable, self.value = role, variable, value
        self.palette = DAY_PALETTE
        self._hover = self._down = self._focused = False
        self._font = tkfont.Font(root=self, family=tkfont.nametofont('TkDefaultFont', root=self).actual('family'), size=UI_SIZE, weight='bold', slant='roman')
        self._trace = variable.trace_add('write', self._variable_changed) if variable is not None else None
        self.bind('<Destroy>', self._cleanup)
        self.bind('<Configure>', self._draw)
        self.bind('<Enter>', lambda e: self._flag('_hover', True))
        self.bind('<Leave>', lambda e: self._flag('_hover', False))
        self.bind('<FocusIn>', lambda e: self._flag('_focused', True))
        self.bind('<FocusOut>', lambda e: self._flag('_focused', False))
        self.bind('<ButtonPress-1>', self._press)
        self.bind('<ButtonRelease-1>', self._release)
        self.bind('<space>', self._keyboard)
        self.bind('<Return>', self._keyboard)
        self._resize()

    def _cleanup(self, event):
        if event.widget is self and self._trace is not None:
            self.variable.trace_remove('write', self._trace)
            self._trace = None

    def _variable_changed(self, *args): self._draw()
    def _selected(self):
        return self.variable is not None and (bool(self.variable.get()) if self.value is None else self.variable.get() == self.value)
    def _flag(self, key, value):
        if getattr(self,key) != value:
            setattr(self, key, value)
            self._draw()
    def _press(self, event):
        if self._state != 'disabled':
            self.focus_set()
            self._flag('_down', True)
    def _release(self, event):
        pressed = self._down
        self._flag('_down', False)
        if pressed and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.invoke()
    def _keyboard(self, event):
        self.invoke()
        return 'break'
    def invoke(self):
        if self._state == 'disabled': return
        if self.variable is not None:
            self.variable.set(not self.variable.get() if self.value is None else self.value)
        if self._command: return self._command()
    def _resize(self):
        super().configure(width=self._font.measure(self._text)+24+(25 if self.variable is not None else 0),
                          height=max(38, self._font.metrics('linespace')+14))
        self._draw()
    def configure(self, cnf=None, **kw):
        if cnf is not None:
            if not isinstance(cnf, dict): return super().configure(cnf, **kw)
            kw = dict(cnf, **kw)
        if not kw: return super().configure()
        resize = 'text' in kw
        self._text = kw.pop('text', self._text)
        self._state = kw.pop('state', self._state)
        self._command = kw.pop('command', self._command)
        super().configure(cursor='arrow' if self._state == 'disabled' else 'hand2',
                          takefocus=int(self._state != 'disabled'), **kw)
        if resize: self._resize()
        else: self._draw()
    config = configure
    def cget(self, key):
        if key == 'text': return self._text
        if key == 'state': return self._state
        if key == 'command': return self._command
        return super().cget(key)
    def set_palette(self, palette, surface='bg'):
        self.palette = palette
        super().configure(bg=palette[surface])
        self._draw()
    def _draw(self, event=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4: return
        p = self.palette
        self.delete('all')
        selected = self._selected()
        role = 'accent' if selected else self.role
        fill = p[role]
        fg = p.get(role+'_fg', p['fg'])
        if self._state == 'disabled': fill, fg = p['disabled'], p['disabled_fg']
        elif self._down or self._hover: fill = p.get(role+'_hover', p['pressed' if self._down else 'hover'])
        smooth_surface(self,w,h,self.cget('bg'),fill,p['shadow'],p['user'] if self._focused else p['border'],radius=15)
        if self.variable is not None:
            x, y = 15, (h-2)/2
            if self.value is None:
                rounded(self, x-6, y-5, x+12, y+5, 5, fill=p['user'] if selected else p['indicator_bg'], outline=p['border'])
                cx = x+7 if selected else x-1
                self.create_oval(cx-4,y-4,cx+4,y+4,fill=p['chat_bg'],outline='')
            else:
                self.create_oval(x-5,y-5,x+5,y+5,fill=p['indicator_bg'],outline=p['user'])
                if selected: self.create_oval(x-3,y-3,x+3,y+3,fill=p['user'],outline='')
            self.create_text(31, (h-2)/2, text=self._text, fill=fg, font=self._font, anchor='w')
        else:
            self.create_text(w/2, (h-2)/2, text=self._text, fill=fg, font=self._font)


class PillScrollbar(tk.Canvas):
    """Small vertical scrollbar with a rounded thumb and native text scrolling."""
    def __init__(self, parent, command):
        super().__init__(parent,width=12,bd=0,highlightthickness=0,takefocus=0)
        self.command=command
        self.palette=DAY_PALETTE
        self.surface='surface'
        self.first,self.last=0.,1.
        self._drag=None
        self.bind('<Configure>',self._draw)
        self.bind('<Button-1>',self._press)
        self.bind('<B1-Motion>',self._move)
        self.bind('<ButtonRelease-1>',self._release)
    def set_palette(self,palette,surface='surface'):
        self.palette,self.surface=palette,surface
        self.configure(bg=palette[surface]); self._draw()
    def set(self,first,last):
        first,last=float(first),float(last)
        if (first,last) != (self.first,self.last):
            self.first,self.last=first,last
            self._draw()
    def _bounds(self):
        h=max(1,self.winfo_height()-4)
        size=min(h,max(18,(self.last-self.first)*h))
        top=2+(h-size)*self.first/max(1e-9,1-(self.last-self.first))
        return top,top+size,h
    def _draw(self,event=None):
        self.delete('all')
        if self.winfo_height()<8: return
        top,bottom,_=self._bounds()
        p=self.palette
        rounded(self,3,2,9,self.winfo_height()-2,3,fill=p['indicator_bg'],outline='')
        if self.last-self.first<.99999:
            rounded(self,2,top,10,bottom,4,fill=p['meter_fill'],outline='')
    def _press(self,event):
        if self.last-self.first>=.99999: return
        top,bottom,_=self._bounds()
        if top<=event.y<=bottom: self._drag=event.y-top
        else: self.command('scroll',-1 if event.y<top else 1,'pages')
    def _move(self,event):
        if self._drag is None: return
        top,bottom,h=self._bounds()
        travel=h-(bottom-top)
        if travel>0:
            fraction=(event.y-self._drag-2)/travel*(1-(self.last-self.first))
            self.command('moveto',max(0.,min(1.,fraction)))
    def _release(self,event): self._drag=None


def soften_scrollbar(text):
    """Keep ScrolledText's standard Text API and swap only its visual scrollbar."""
    text.vbar.pack_forget()
    bar=PillScrollbar(text.frame, text.yview)
    bar.pack(side='right',fill='y',padx=(3,0),before=text._w)
    text.configure(yscrollcommand=bar.set)
    return bar
