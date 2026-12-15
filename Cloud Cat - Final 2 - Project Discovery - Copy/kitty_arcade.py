"""Embedded, offline arcade. Progress never enters model context."""
from dataclasses import dataclass
import json
import random
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from paths import atomic_write
from pastel_ui import SoftButton, is_night

WIDTH, HEIGHT, GROUND, CAT_X = 820, 350, 278, 100

@dataclass
class Thing:
    kind: str
    x: float
    y: float
    w: int
    h: int

    @property
    def box(self):
        return self.x, self.y, self.x + self.w, self.y + self.h


def overlap(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


class Run:
    """Time-based game rules, independent of Tk and the harness."""
    def __init__(self, rng=None, easy=False):
        self.easy = bool(easy)
        self.rng = rng if rng is not None else random.Random()
        self.y = self.vy = self.distance = 0.0
        self.jumps = self.treats = 0
        self.duck = self.over = False
        self.things = []
        self.until_spawn = 310.0

    @property
    def score(self):
        return int(self.distance / 12) + 25 * self.treats

    @property
    def speed(self):
        if self.easy:
            return min(520, 255 + self.distance / 100)
        return min(2200, 255 + self.distance / 180 + 9 * self.treats + .12 * self.treats ** 2)

    def jump(self):
        if not self.over and self.jumps < 2:
            self.vy = 410 if not self.jumps else 330
            self.jumps += 1
            self.duck = False

    def hitbox(self):
        h = 24 if self.duck and self.y == 0 else 43
        return CAT_X + 8, GROUND - self.y - h + 5, CAT_X + 45, GROUND - self.y - 4

    def spawn(self):
        kind = self.rng.choice(('plant', 'plant', 'box', 'bird')) if self.distance > 750 else self.rng.choice(('plant','box'))
        w, h, y = {'plant': (36, 47, GROUND-47), 'box': (46, 31, GROUND-31),
                   'bird': (44, 23, GROUND-56)}[kind]
        x = WIDTH + 25
        self.things.append(Thing(kind, x, y, w, h))
        # Treats trace a reachable route over ground obstacles or under birds.
        ty = GROUND - (19 if kind == 'bird' else 100)
        for off in (-36, 12, 60):
            self.things.append(Thing('treat', x + off, ty, 17, 17))
        self.until_spawn += self.rng.uniform(365, 485) + max(0, self.speed - 300) * (.6 if self.easy else 1.05)

    def step(self, dt):
        if self.over or dt <= 0:
            return
        # Small substeps avoid tunneling even when the GUI is briefly busy.
        remaining = min(dt, .12)
        while remaining > 1e-9 and not self.over:
            t = min(remaining, 1/120 if self.easy else 1/240)
            remaining -= t
            if self.y > 0 or self.vy > 0:
                self.y += self.vy * t
                self.vy -= 1050 * t
                if self.y <= 0:
                    self.y = self.vy = 0.0
                    self.jumps = 0
            dx = self.speed * t
            self.distance += dx
            self.until_spawn -= dx
            if self.until_spawn <= 0:
                self.spawn()
            box = self.hitbox()
            kept = []
            for thing in self.things:
                thing.x -= dx
                if thing.x + thing.w < 0:
                    continue
                if overlap(box, thing.box):
                    if thing.kind == 'treat':
                        self.treats += 1
                        continue
                    self.over = True
                kept.append(thing)
            self.things = kept


class KittyRunner(tk.Frame):
    """Embedded runner, 30 FPS only during play."""
    def __init__(self, parent, palette, best=0, on_best=None, on_play=None, on_coins=None, on_back=None, *, on_studio=None, easy=False, on_mode=None):
        super().__init__(parent)
        self.palette = palette
        self.family = tkfont.nametofont("TkDefaultFont", root=self).actual("family")
        self.best, self.on_best = best, on_best
        self.on_play = on_play
        self.on_coins = on_coins
        self.on_back = on_back or self.destroy
        self.on_studio = on_studio or self.on_back
        self.on_mode = on_mode
        self.easy_mode = tk.BooleanVar(master=self, value=easy)
        self.run = Run(easy=self.easy_mode.get())
        self.state = 'ready'
        self.timer = None
        self.last = 0.0
        self.configure(bg=palette['bg'])
        self.canvas = tk.Canvas(self, width=WIDTH, height=HEIGHT, bd=0, highlightthickness=0, takefocus=True)
        self.canvas.pack(padx=12, pady=(24, 5))
        self.controls = tk.Frame(self, bg=palette['bg'])
        self.controls.pack(side='bottom', fill='x', padx=20, pady=(0, 12))
        self.close_btn = SoftButton(self.controls, text='Back to studio', command=self.on_studio)
        self.close_btn.pack(side='left', padx=(0, 10))
        self.hint = tk.Label(self.controls, text='Space / ↑ jump twice   ↓ duck   P pause   Esc back', anchor='w')
        self.hint.pack(side='left', expand=True, fill='x')
        self.action = SoftButton(self.controls, text='Play ♡', command=self.activate, role='accent')
        self.action.pack(side='right', padx=(6,0))
        self.mode_btn = SoftButton(self.controls, text='Easy mode', variable=self.easy_mode, command=self.change_mode)
        self.mode_btn.pack(side='right', padx=6)
        for key in ('space','Up','w'):
            self.canvas.bind(f'<KeyPress-{key}>', self._jump_key)
            self.canvas.bind(f'<KeyRelease-{key}>', self._release_jump)
        self.jump_held = set()
        self.canvas.bind('<KeyPress-Down>', self._duck_key)
        self.canvas.bind('<KeyRelease-Down>', self._release_duck)
        self.canvas.bind('<KeyPress-p>', lambda e: self._pause_key())
        self.canvas.bind('<Escape>', lambda e: self.on_back())
        self.canvas.bind('<FocusOut>', self._focus_out, add='+')
        self.bind('<Unmap>', self._unmap, add='+')
        self.canvas.bind('<Button-1>', lambda e: self.activate() if self.state != 'playing' else self.run.jump())
        self.set_palette(palette)

    def set_palette(self, p):
        self.palette = p
        self.configure(bg=p['bg'])
        self.controls.configure(bg=p['bg'])
        self.hint.configure(bg=p['bg'], fg=p['fg'])
        self.action.set_palette(p, 'bg')
        self.close_btn.set_palette(p, 'bg')
        self.mode_btn.set_palette(p, 'bg')
        self.canvas.configure(bg=p['surface'])
        self.draw_background()
        self.draw()

    def change_mode(self):
        # Switching modes starts a fresh round; collected lifetime coins stay saved.
        self.cancel_timer()
        self.run = Run(easy=self.easy_mode.get())
        self.state = 'ready'
        self.jump_held.clear()
        self.action.configure(text='Play ♡')
        if self.on_mode: self.on_mode(self.easy_mode.get())
        self.draw()
        self.canvas.focus_set()

    def activate(self):
        if self.state == 'playing':
            self.pause()
            return
        if self.state != 'paused':
            self.run = Run(easy=self.easy_mode.get())
            if self.on_play: self.on_play()
        self.jump_held.clear()
        self.run.duck = False
        self.state = 'playing'
        self.action.configure(text='Pause')
        self.canvas.focus_set()
        self.last = time.monotonic()
        self.draw()
        self.schedule()

    def _jump_key(self, e):
        if e.keysym in self.jump_held:
            return 'break'
        if self.state != 'playing':
            self.activate()
        else:
            self.run.jump()
        self.jump_held.add(e.keysym)
        return 'break'

    def _release_jump(self, e):
        self.jump_held.discard(e.keysym)
        return 'break'

    def _duck_key(self, e):
        self.run.duck = True
        return 'break'

    def _release_duck(self, e):
        self.run.duck = False
        return 'break'

    def _pause_key(self):
        if self.state == 'playing': self.pause()
        elif self.state == 'paused': self.activate()
        return 'break'

    def _focus_out(self, event):
        # Focus moves between canvas and buttons without pausing the window.
        if event.widget in (self, self.canvas):
            self.pause()

    def _unmap(self, event):
        if event.widget in (self, self.canvas):
            self.pause()

    def schedule(self):
        if self.state == 'playing' and self.timer is None:
            self.timer = self.after(33, self.tick)

    def cancel_timer(self):
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None

    def pause(self):
        if self.state != 'playing': return
        self.cancel_timer()
        self.state = 'paused'
        self.jump_held.clear()
        self.run.duck = False
        self.action.configure(text='Resume')
        self.draw()

    def tick(self):
        self.timer = None
        if self.state != 'playing': return
        now = time.monotonic()
        before = self.run.treats
        self.run.step(now - self.last)
        if self.on_coins and self.run.treats > before:
            self.on_coins(self.run.treats - before, self.run.treats)
        self.last = now
        if self.run.score > self.best:
            self.best = self.run.score
            if self.on_best: self.on_best(self.best)
        if self.run.over:
            self.state = 'over'
            self.action.configure(text='Try again ♡')
        self.draw()
        self.schedule()

    def destroy(self):
        self.cancel_timer()
        super().destroy()

    def draw_background(self):
        c, p = self.canvas, self.palette
        c.delete('scenery')
        def oval(*args, **kw): c.create_oval(*args, tags='scenery', outline='', **kw)
        if is_night(p):
            oval(677,32,737,92,fill=p['muted']); oval(695,24,744,78,fill=p['surface'])
        else:
            oval(677,32,737,92,fill=p['pink'])
        for x,y in ((90,95),(350,75),(540,125)):
            for dx,dy,w,h in ((0,10,65,22),(12,0,32,27),(36,5,31,22)):
                oval(x+dx,y+dy,x+dx+w,y+dy+h,fill=p['panel'])
        c.create_rectangle(0,GROUND,WIDTH,HEIGHT,fill=p['panel'],outline='',tags='scenery')
        c.create_line(0,GROUND,WIDTH,GROUND,fill=p['border'],width=2,tags='scenery')
        c.tag_lower('scenery')

    def draw(self):
        c,p,r = self.canvas,self.palette,self.run
        c.delete('motion')
        def oval(*a, **kw): c.create_oval(*a,tags='motion',**kw)
        def poly(*a, **kw): c.create_polygon(*a,tags='motion',**kw)
        def line(*a, **kw): c.create_line(*a,tags='motion',**kw)
        def text(*a, **kw): c.create_text(*a,tags='motion',**kw)
        for x in range(-40,WIDTH+60,64):
            x -= r.distance % 64
            line(x,GROUND+18,x+18,GROUND+18,fill=p['border'],width=2,capstyle='round')
        for t in r.things:
            x,y,w,h = t.x,t.y,t.w,t.h
            if t.kind == 'treat':
                # Tiny heart-shaped treats, with a readable outline.
                oval(x,y,x+10,y+10,fill=p['accent'],outline='')
                oval(x+7,y,x+17,y+10,fill=p['accent'],outline='')
                poly(x,y+6,x+17,y+6,x+8.5,y+17,fill=p['accent'],outline='')
            elif t.kind == 'plant':
                poly(x+4,y+23,x+w-4,y+23,x+w-9,y+h,x+9,y+h,fill=p['pink'],outline=p['user'])
                oval(x+2,y+2,x+21,y+25,fill=p['mint'],outline=p['mint_fg'])
                oval(x+17,y,x+w-2,y+23,fill=p['mint'],outline=p['mint_fg'])
                line(x+w/2,y+10,x+w/2,y+26,fill=p['mint_fg'],width=2)
            elif t.kind == 'box':
                c.create_rectangle(x,y,x+w,y+h,fill=p['pink'],outline=p['user'],tags='motion')
                line(x+3,y+8,x+w-3,y+8,fill=p['user']); line(x+w/2,y,x+w/2,y+8,fill=p['user'])
            else:
                oval(x,y+3,x+w-5,y+h,fill=p['accent'],outline=p['user'])
                oval(x+8,y,x+28,y+14,fill=p['panel'],outline=p['user'])
                poly(x+w-5,y+8,x+w+2,y+12,x+w-5,y+15,fill=p['muted'])
                oval(x+w-12,y+8,x+w-9,y+11,fill=p['fg'],outline='')
        x,b = CAT_X, GROUND-r.y
        crouch = r.duck and r.y == 0
        head = b-(19 if crouch else 34)
        oval(x+1,GROUND-3,x+53,GROUND+5,fill=p['shadow'],outline='')
        line(x+13,b-12,x-5,b-20,x-9,b-30,fill=p['user'],width=5,smooth=True,capstyle='round')
        oval(x+4,b-(23 if crouch else 31),x+43,b-4,fill=p['pink'],outline=p['user'],width=2)
        poly(x+20,head,x+21,head-13,x+31,head-5,x+43,head-5,x+51,head-13,x+52,head,fill=p['pink'],outline=p['user'],width=2)
        oval(x+17,head-5,x+55,head+18,fill=p['pink'],outline=p['user'],width=2)
        for ex in (x+30,x+46): oval(ex,head+4,ex+3,head+8,fill=p['fg'],outline='')
        line(x+35,head+10,x+38,head+12,x+41,head+10,fill=p['fg'],width=1)
        phase = int(r.distance/20)%2
        for fx in (x+12,x+35):
            oval(fx+(3 if phase and not r.y else 0),b-9,fx+12,b-2,fill=p['pink'],outline=p['user'])
        text(18,18,anchor='nw',text=f'SCORE {r.score:05d}    COINS {r.treats}    {r.speed/255:.1f}x',fill=p['fg'],font=(self.family, 14, 'bold'))
        text(WIDTH-18,18,anchor='ne',text=f'BEST  {self.best:05d}',fill=p['fg'],font=(self.family, 14, 'bold'))
        if self.state != 'playing':
            c.create_rectangle(197,105,623,221,fill=p['panel'],outline=p['border'],width=2,tags='motion')
            title, sub = {'ready':('=^._.^=  Midnight zoomies','Classic speed. Double jump!' if r.easy else 'Collect coins to accelerate. Double jump!'), 'paused':('A little catnap…','Press Space or Resume to continue'), 'over':('Oh no!  >.<',f'{r.score} points  •  Space to try again')}[self.state]
            text(410,142,text=title,fill=p['fg'],font=(self.family,22,'bold'))
            text(410,186,text=sub,fill=p['muted'],font=(self.family,13,'bold'))


# Arcade menu, progress and Cloud Hopper.
UNLOCK_COINS = 100

class Progress:
    defaults = dict(coins=0, runner_best=0, flight_best=0, easy_mode=0)
    def __init__(self, path):
        self.path = Path(path)
        self.data = self.defaults.copy()
        self.error = None
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            for k in self.data:
                v = saved.get(k, 0)
                if type(v) is int and v >= 0: self.data[k] = v
        except (OSError, ValueError, AttributeError): pass

    @property
    def unlocked(self): return self.data['coins'] >= UNLOCK_COINS

    def save(self, data=None):
        data = self.data if data is None else data
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps(data, indent=2))
            self.error = None
            return True
        except OSError as exc:
            self.error = str(exc)
            return False

    def reset(self):
        fresh = self.defaults.copy()
        if self.save(fresh):
            self.data = fresh
            return True
        return False

class Arcade(tk.Frame):
    def __init__(self, parent, palette, progress, launch, back):
        super().__init__(parent)
        self.progress, self.launch, self.back = progress, launch, back
        self.family = tkfont.nametofont('TkDefaultFont', root=self).actual('family')
        self.canvas = tk.Canvas(self, highlightthickness=0, takefocus=True)
        self.canvas.pack(fill='both', expand=True, padx=16, pady=10)
        self.close_btn = SoftButton(self, text='Back to studio', command=back)
        self.close_btn.pack(anchor='w', padx=20, pady=12)
        self.canvas.bind('<Configure>', lambda e: self.draw())
        self.canvas.bind('<Escape>', lambda e: back())
        self.canvas.bind('<Button-1>', self.click)
        self.boxes = []
        self.set_palette(palette)

    def set_palette(self,p):
        self.palette=p; self.configure(bg=p['bg']); self.canvas.configure(bg=p['bg'])
        self.close_btn.set_palette(p,'bg'); self.draw()

    def click(self,e):
        for i,(x,y,x2,y2) in enumerate(self.boxes):
            if x<=e.x<=x2 and y<=e.y<=y2 and (i==0 or self.progress.unlocked):
                self.launch(i); break

    def draw(self):
        c,p=self.canvas,self.palette; w,h=c.winfo_width(),c.winfo_height()
        if w<100 or h<100:return
        c.delete('all'); self.boxes=[]
        def text(x,y,t,size=14,fill=None,**kw): c.create_text(x,y,text=t,font=(self.family,size,'bold'),fill=fill or p['fg'],**kw)
        text(20,12,'CLOUD KITTY  /  SECRET ARCADE',24,anchor='nw')
        text(w-20,18,f"COINS  {self.progress.data['coins']} / 100",15,anchor='ne')
        c.create_line(20,64,w-20,64,fill=p['border'],width=2)
        cw=min(440,(w-70)/2); ch=min(440,h-100); x0=(w-2*cw-24)/2
        for i,title in enumerate(('Midnight Zoomies','Cloud Hopper')):
            x=x0+i*(cw+24); y=82; x2=x+cw; y2=y+ch
            self.boxes.append((x,y,x2,y2)); locked=i==1 and not self.progress.unlocked
            c.create_rectangle(x+5,y+5,x2+5,y2+5,fill=p['shadow'],outline='')
            c.create_rectangle(x,y,x2,y2,fill=p['surface'],outline=p['border'],width=2)
            a,b=x+12,y+12; aw=cw-24; ah=ch*.62
            # Original vector cover art: moonlit rooftops / cloud gates.
            sky=('#303030' if is_night(p) else ('#d9c5e8' if i==0 else '#e8d9ee'))
            c.create_rectangle(a,b,a+aw,b+ah,fill=sky,outline='')
            c.create_oval(a+aw*.70,b+ah*.08,a+aw*.87,b+ah*.35,fill=p['pink'],outline='')
            for u,v in ((.15,.16),(.4,.12),(.63,.44),(.28,.56)):
                text(a+aw*u,b+ah*v,'✦',14,p['fg'])
            if i==0:
                for j in range(5):
                    bx=a+j*aw/5; by=b+ah*(.78-.08*(j%2)); c.create_rectangle(bx,by,bx+aw/5,b+ah,fill=p['panel'],outline=p['border'])
                    c.create_rectangle(bx+8,by+9,bx+15,by+18,fill=p['muted'],outline='')
                cat(c,a+aw*.44,b+ah*.64,min(aw,ah)*.25,p,False)
            else:
                for u in (.18,.68):
                    bx=a+aw*u; c.create_rectangle(bx,b,bx+aw*.10,b+ah*.28,fill=p['mint'],outline=p['mint_fg']); c.create_rectangle(bx,b+ah*.72,bx+aw*.10,b+ah,fill=p['mint'],outline=p['mint_fg'])
                cat(c,a+aw*.49,b+ah*.50,min(aw,ah)*.25,p,True)
            if locked:
                c.create_rectangle(a,b+ah*.78,a+aw,b+ah,fill=p['panel'],outline='')
                text(a+aw/2,b+ah*.89,'LOCKED  •  100 coins',14)
            text(x+cw/2,y+ch*.73,title,19)
            text(x+cw/2,y+ch*.83,('Collect coins. Break the speed limit.' if i==0 else 'Flap, weave, and chase the clouds.'),11,p['muted'])
            best=self.progress.data['runner_best' if i==0 else 'flight_best']
            text(x+cw/2,y+ch*.93, f'BEST {best}   •   PLAY' if not locked else f"{max(0,100-self.progress.data['coins'])} coins to unlock",13)

def cat(c,x,y,r,p,wings=True,tag=None):
    opts={'tags':tag} if tag else {}
    if wings:
        c.create_oval(x-r*1.15,y-r*.25,x-r*.15,y+r*.55,fill=p['surface'],outline=p['user'],width=2,**opts)
    c.create_polygon(x-r*.75,y-r*.3,x-r*.67,y-r*1.05,x-r*.16,y-r*.66,x+r*.16,y-r*.66,x+r*.67,y-r*1.05,x+r*.75,y-r*.3,fill=p['pink'],outline=p['user'],width=2,**opts)
    c.create_oval(x-r*.82,y-r*.66,x+r*.82,y+r*.65,fill=p['pink'],outline=p['user'],width=2,**opts)
    for dx in (-.34,.34): c.create_oval(x+r*(dx-.07),y-r*.17,x+r*(dx+.07),y+r*.03,fill=p['fg'],outline='',**opts)
    c.create_line(x-r*.16,y+r*.17,x,y+r*.25,x+r*.16,y+r*.17,fill=p['fg'],width=2,**opts)

FW,FH,FX=820,440,160
class Flight:
    def __init__(self,rng=None):
        self.rng=rng or random.Random(); self.y=FH/2; self.v=0.; self.score=0; self.over=False; self.gates=[]; self.travel=0.; self.next=220.
    @property
    def speed(self): return min(490,190+5*self.score)
    @property
    def gap(self): return max(112,182-self.score*1.5)
    def flap(self):
        if not self.over: self.v=-295
    def step(self,dt):
        left=min(.12,max(0,dt))
        while left>1e-9 and not self.over:
            t=min(left,1/240); left-=t; self.v+=780*t; self.y+=self.v*t
            dx=self.speed*t; self.travel+=dx; self.next-=dx
            if self.next<=0:
                g=self.gap; self.gates.append([FW+20,self.rng.uniform(g/2+35,FH-g/2-35),g,False]); self.next+=265+self.speed*.16
            if self.y-14<0 or self.y+14>FH:self.over=True
            for gate in self.gates:
                gate[0]-=dx; x,y,g,passed=gate
                hit=(FX-15,self.y-14,FX+15,self.y+14)
                if overlap(hit,(x,0,x+65,y-g/2)) or overlap(hit,(x,y+g/2,x+65,FH)):self.over=True
                if not passed and x+65<FX-15 and not self.over:gate[3]=True; self.score+=1
            self.gates=[g for g in self.gates if g[0]+65>0]

class Hopper(tk.Frame):
    def __init__(self,parent,palette,best,on_best,on_play,on_back,*,on_studio=None):
        super().__init__(parent); self.best=best; self.on_best=on_best; self.on_play=on_play; self.on_back=on_back
        self.run=Flight(); self.state='ready'; self.timer=None; self.last=0; self.held=set(); self.family=tkfont.nametofont('TkDefaultFont',root=self).actual('family')
        self.canvas=tk.Canvas(self,width=FW,height=FH,bd=0,highlightthickness=0,takefocus=True); self.canvas.pack(pady=(18,8))
        self.footer=tk.Frame(self); self.footer.pack(side='bottom',fill='x',padx=20,pady=12)
        self.back=SoftButton(self.footer,text='Back to studio',command=on_studio or on_back); self.back.pack(side='left',padx=(0,10))
        self.hint=tk.Label(self.footer,text='Space / ↑ / click: flap     P: pause     Esc: arcade'); self.hint.pack(side='left')
        self.action=SoftButton(self.footer,text='Play ♡',command=self.activate,role='accent'); self.action.pack(side='right',padx=5)
        self.arcade_btn=SoftButton(self.footer,text='Back to arcade',command=on_back); self.arcade_btn.pack(side='right')
        for k in ('space','Up','w'):
            self.canvas.bind(f'<KeyPress-{k}>',self.key); self.canvas.bind(f'<KeyRelease-{k}>',lambda e:self.held.discard(e.keysym))
        self.canvas.bind('<Button-1>',lambda e:self.flap()); self.canvas.bind('<KeyPress-p>',lambda e:self.activate()); self.canvas.bind('<Escape>',lambda e:on_back())
        self.canvas.bind('<FocusOut>',lambda e:self.pause()); self.bind('<Unmap>',lambda e:self.pause() if e.widget is self else None)
        self.set_palette(palette)
    def set_palette(self,p):
        self.palette=p; self.configure(bg=p['bg']); self.canvas.configure(bg=p['surface']); self.footer.configure(bg=p['bg']); self.hint.configure(bg=p['bg'],fg=p['fg']); self.action.set_palette(p,'bg'); self.back.set_palette(p,'bg'); self.arcade_btn.set_palette(p,'bg'); self.draw()
    def key(self,e):
        if e.keysym not in self.held:self.flap(); self.held.add(e.keysym)
        return 'break'
    def flap(self):
        if self.state!='playing':self.activate()
        else:self.run.flap()
    def activate(self):
        if self.state=='playing':self.pause();return
        if self.state!='paused':self.run=Flight(); self.run.flap(); self.on_play()
        self.state='playing';self.held.clear();self.canvas.focus_set();self.action.configure(text='Pause');self.last=time.monotonic();self.schedule();self.draw()
    def schedule(self):
        if self.timer is None and self.state=='playing':self.timer=self.after(33,self.tick)
    def cancel(self):
        if self.timer is not None:self.after_cancel(self.timer);self.timer=None
    def pause(self):
        if self.state=='playing':self.cancel();self.state='paused';self.held.clear();self.action.configure(text='Resume');self.draw()
    def tick(self):
        self.timer=None
        if self.state!='playing':return
        now=time.monotonic();self.run.step(now-self.last);self.last=now
        if self.run.score>self.best:self.best=self.run.score;self.on_best(self.best)
        if self.run.over:self.state='over';self.action.configure(text='Try again ♡')
        self.draw();self.schedule()
    def destroy(self):self.cancel();super().destroy()
    def draw(self):
        c,p,r=self.canvas,self.palette,self.run;c.delete('all')
        for j in range(5):
            x=(j*195-r.travel*.18)%FW;y=70+(j%3)*115
            for dx,dy,w,h in ((0,9,65,22),(12,0,32,27),(36,5,31,22)):c.create_oval(x+dx,y+dy,x+dx+w,y+dy+h,fill=p['panel'],outline='')
        for x,y,g,_ in r.gates:
            for a,b in ((0,y-g/2),(y+g/2,FH)):
                c.create_rectangle(x,a,x+65,b,fill=p['mint'],outline=p['mint_fg'],width=2)
                edge=b-12 if a==0 else a;c.create_rectangle(x-5,edge,x+70,edge+12,fill=p['button'],outline=p['border'])
        cat(c,FX,r.y,20,p)
        c.create_text(18,16,anchor='nw',text=f'GATES {r.score}    BEST {self.best}',fill=p['fg'],font=(self.family,14,'bold'))
        if self.state!='playing':
            c.create_rectangle(190,145,630,290,fill=p['panel'],outline=p['border'],width=2)
            title={'ready':'Cloud Hopper ♡','paused':'Floating in place…','over':'Oops!  >.<'}[self.state]
            c.create_text(410,195,text=title,fill=p['fg'],font=(self.family,22,'bold'));c.create_text(410,244,text='Space to flap  •  Avoid the cloud gates',fill=p['muted'],font=(self.family,13,'bold'))
