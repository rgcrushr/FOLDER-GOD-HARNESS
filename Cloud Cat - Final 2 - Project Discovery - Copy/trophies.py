"""Local achievement cabinet. No model calls, prompt content or idle polling."""
from dataclasses import dataclass
from datetime import date
import json
import math
import random
from collections import deque
from pathlib import Path
import time
import tkinter as tk
import tkinter.font as tkfont
from pastel_ui import SoftButton, is_night, _photo, _surface_pixels
from paths import atomic_write

FPS = 120
PAGE_SIZE = 12
EFFECTS = ("bounce", "turbo", "sparkles", "wobble")
EFFECT_SECONDS = .85

def frame_delay(epoch):
    """Schedule on a wall-clock 120 Hz grid, skipping missed frames."""
    elapsed = max(0, time.monotonic()-epoch)
    return max(1, math.ceil(((math.floor(elapsed*FPS)+1)/FPS-elapsed)*1000))

@dataclass(frozen=True)
class Badge:
    key: str
    title: str
    detail: str
    symbol: str
    color: str

BADGES = (
    Badge('answer','First Contact','Complete your first model response.','star','#c8a3e5'),
    Badge('bookmark','Butterfly Effect','Set a guarded context bookmark.','hourglass','#e4acbd'),
    Badge('revert','Time Traveler','Successfully restore a bookmark.','clock','#a8c8e9'),
    Badge('delta','Parallel Universe','Restore a bookmark with source changes.','diamond','#a6d7c8'),
    Badge('tools','Certified Wizard','Complete 100 successful tool calls in one session.','spark','#e4c48e'),
    Badge('danger','Living Dangerously','Reach 99% on the context meter.','bolt','#e9a3a3'),
    Badge('loop','Phoenix','Complete a verified Continuous Loop unload.','flame','#e6b691'),
    Badge('sim','School of Meow','Complete a SIM review.','book','#b9b7e6'),
    Badge('game','Curiosity','Start a round of the hidden runner.','cat','#edb8d3'),
    Badge('multitask','Management Material','Start the runner while the model is working.','heart','#e7a2bb'),
    Badge('score','Certified Zoomie','Reach 250 points in a runner session.','bolt','#b1d9c6'),
    Badge('master','Nine Lives','Reach 750 points in a runner session.','crown','#e9d098'),
    Badge('coins','Coin Purrse','Collect 100 lifetime runner coins.','diamond','#e7ce97'),
    Badge('velocity','Warp Whiskers','Collect 50 coins in one runner round.','bolt','#dfacc6'),
    Badge('flight','Airborne','Start a round of Cloud Hopper.','cat','#a8c8e9'),
    Badge('pilot','Sky Royalty','Pass 25 gates in one Cloud Hopper round.','crown','#c8a3e5'),
)
BY_KEY = {b.key:b for b in BADGES}

class Collection:
    def __init__(self, path):
        self.path = Path(path)
        self.unlocked = {}
        self.tools = 0
        self.error = None
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                self.unlocked = {k:v for k,v in data.items() if k in BY_KEY and isinstance(v,str)}
        except (OSError, ValueError):
            pass

    def unlock(self, key):
        if key not in BY_KEY or key in self.unlocked:
            return None
        self.unlocked[key] = date.today().isoformat()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, json.dumps(self.unlocked, indent=2))
            self.error = None
        except OSError as exc:
            self.error = str(exc)  # cosmetic persistence failure must not interrupt chat
        return BY_KEY[key]

    def reset(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, '{}')
            self.unlocked.clear(); self.tools = 0; self.error = None
            return True
        except OSError as exc:
            self.error = str(exc)
            return False

    def tool(self):
        self.tools += 1
        return self.unlock('tools') if self.tools >= 100 else None


def successful_tool(name, result):
    if not result or result.startswith(('TOOL ERROR:', 'TOOL ARGUMENT ERROR:', 'TOOL CALL ERROR:', 'Unknown tool:', 'CANCELLED:', 'TIMEOUT')):
        return False
    if name in ('run_python','run_javascript'):
        return result == 'EXIT CODE: 0' or result.startswith(('EXIT CODE: 0\n', 'EXIT CODE: 0\r\n'))
    if name == 'batch_edit_files' and any(line.startswith(('FAILED edit ', 'SKIPPED edit ', 'ROLLED BACK')) for line in result.splitlines()):
        return False
    return True


def shade(color, amount):
    return '#'+''.join(f'{max(0,min(255,int(int(color[i:i+2],16)*amount))):02x}' for i in (1,3,5))

# Vector emblems, independent of installed fonts. All coordinates are normalized.
SHAPES = {
 'star':[(0,-.8),(.23,-.24),(.8,-.24),(.36,.13),(.5,.75),(0,.4),(-.5,.75),(-.36,.13),(-.8,-.24),(-.23,-.24)],
 'spark':[(0,-.9),(.2,-.2),(.9,0),(.2,.2),(0,.9),(-.2,.2),(-.9,0),(-.2,-.2)],
 'hourglass':[(-.65,-.75),(.65,-.75),(.45,-.4),(0,0),(.45,.4),(.65,.75),(-.65,.75),(-.45,.4),(0,0),(-.45,-.4)],
 'diamond':[(0,-.85),(.75,-.15),(.45,.55),(0,.85),(-.45,.55),(-.75,-.15)],
 'bolt':[(.12,-.88),(-.72,.13),(-.12,.13),(-.25,.9),(.76,-.2),(.15,-.2)],
 'flame':[(0,-.9),(.36,-.32),(.55,-.5),(.72,.22),(.45,.72),(0,.9),(-.55,.65),(-.7,.2),(-.38,-.35),(-.24,.04)],
 'book':[(-.85,-.6),(-.4,-.68),(0,-.38),(.4,-.68),(.85,-.6),(.85,.62),(.4,.55),(0,.8),(-.4,.55),(-.85,.62)],
 'cat':[(-.78,.1),(-.7,-.77),(-.18,-.43),(.18,-.43),(.7,-.77),(.78,.1),(.58,.62),(0,.78),(-.58,.62)],
 'heart':[(0,-.35),(.35,-.72),(.68,-.65),(.85,-.25),(.68,.15),(0,.78),(-.68,.15),(-.85,-.25),(-.68,-.65),(-.35,-.72)],
 'crown':[(-.8,-.48),(-.37,-.02),(0,-.8),(.37,-.02),(.8,-.48),(.58,.65),(-.58,.65)],
 'clock':[(0,-.75),(.09,-.75),(.09,-.06),(.55,.3),(.45,.45),(-.1,.06),(-.1,-.75)],
 'lock':[(-.67,-.08),(-.45,-.08),(-.45,-.6),(-.2,-.8),(.2,-.8),(.45,-.6),(.45,-.08),(.67,-.08),(.67,.72),(-.67,.72)],
}

class Medal:
    """Orthographic 3D coin: projected face, rim, extruded back and emblem."""
    def __init__(self, canvas, badge, locked=False, night=False):
        self.canvas = canvas
        self.symbol = 'lock' if locked else badge.symbol
        self.color = ('#555555' if night else '#d4bfc9') if locked else badge.color
        c = self.color
        self.back = canvas.create_oval(0,0,0,0,fill=shade(c,.55),outline='')
        self.edge = canvas.create_polygon(0,0,0,0,0,0,fill=shade(c,.68),outline='')
        self.face = canvas.create_oval(0,0,0,0,fill=c,outline=shade(c,1.13),width=2)
        self.ring = canvas.create_oval(0,0,0,0,outline=shade(c,.78),width=2)
        self.mark = canvas.create_polygon(0,0,0,0,0,0,fill=shade(c,.40),outline='')
        self.eye1 = canvas.create_oval(0,0,0,0,fill=c,outline='',state='hidden')
        self.eye2 = canvas.create_oval(0,0,0,0,fill=c,outline='',state='hidden')

    def draw(self,x,y,r,angle):
        c=self.canvas
        w=max(.75,r*abs(math.cos(angle)))
        d=r*.21*math.sin(angle)
        front=x+d/2; back=x-d/2
        c.coords(self.back,back-w,y-r,back+w,y+r)
        c.coords(self.edge,back,y-r,front,y-r,front,y+r,back,y+r)
        c.coords(self.face,front-w,y-r,front+w,y+r)
        c.coords(self.ring,front-w*.82,y-r*.82,front+w*.82,y+r*.82)
        points=[v for a,b in SHAPES[self.symbol] for v in (front+a*w*.7,y+b*r*.7)]
        c.coords(self.mark,*points)
        if self.symbol=='cat':
            for item,a in ((self.eye1,-.28),(self.eye2,.28)):
                xx=front+a*w; yy=y+r*.08
                c.coords(item,xx-w*.07,yy-r*.07,xx+w*.07,yy+r*.07)
                c.itemconfigure(item,state='normal')


class TrophyRoom(tk.Frame):
    """Memory-card-inspired cabinet with animated 3D badges, locked mysteries."""
    def __init__(self,root,collection,palette,on_back=None):
        super().__init__(root)
        self.collection=collection; self.palette=palette; self.timer=None
        self.family=tkfont.nametofont("TkDefaultFont",root=root).actual("family")
        self.on_back=on_back or self.destroy
        self.canvas=tk.Canvas(self,highlightthickness=0,bd=0,takefocus=True)
        self.canvas.pack(fill='both',expand=True)
        self.footer=tk.Frame(self); self.footer.pack(fill='x',padx=18,pady=(0,15))
        self.detail=tk.Label(self.footer,anchor='w',justify='left',font=(self.family,12,'bold'))
        self.detail.pack(side='left',fill='x',expand=True)
        self.close_btn=SoftButton(self.footer,text='Back to studio',command=self.on_back)
        self.close_btn.pack(side='right')
        self.next_btn=SoftButton(self.footer,text='Next ›',command=lambda:self.turn_page(1))
        self.next_btn.pack(side='right',padx=5)
        self.page_label=tk.Label(self.footer,font=(self.family,12,'bold'))
        self.page_label.pack(side='right',padx=6)
        self.prev_btn=SoftButton(self.footer,text='‹ Previous',command=lambda:self.turn_page(-1))
        self.prev_btn.pack(side='right',padx=5)
        self.page=0; self.effects={}; self.particles={}
        self.selected=0; self.medals=[]; self.epoch=time.monotonic(); self.signature=None
        self.canvas.bind('<Configure>',self._layout)
        self.canvas.bind('<Button-1>',self._select)
        self.canvas.bind('<Escape>',lambda e:self.on_back())
        self.canvas.bind('<Left>',lambda e:self.choose((self.selected-1)%len(BADGES)))
        self.canvas.bind('<Right>',lambda e:self.choose((self.selected+1)%len(BADGES)))
        self.canvas.bind('<Up>',lambda e:self.choose((self.selected-4)%len(BADGES)))
        self.canvas.bind('<Down>',lambda e:self.choose((self.selected+4)%len(BADGES)))
        self.bind('<Map>',self._map,add='+'); self.bind('<Unmap>',self._unmap,add='+')
        self.set_palette(palette)

    def set_palette(self,p):
        self.palette=p; self.configure(bg=p['bg']); self.footer.configure(bg=p['bg'])
        self.canvas.configure(bg=p['bg']); self.detail.configure(bg=p['bg'],fg=p['fg'])
        self.page_label.configure(bg=p['bg'],fg=p['muted'])
        for btn in (self.close_btn,self.next_btn,self.prev_btn): btn.set_palette(p,'bg')
        self._layout()

    @property
    def page_count(self): return max(1,math.ceil(len(BADGES)/PAGE_SIZE))

    def turn_page(self,delta):
        page=(self.page+delta)%self.page_count
        self.choose(page*PAGE_SIZE)

    def show_badge(self,key):
        for i,badge in enumerate(BADGES):
            if badge.key==key: self.choose(i); break

    def _layout(self,event=None):
        c=self.canvas; p=self.palette; w=c.winfo_width(); h=c.winfo_height()
        if w<50 or h<50: return
        c.delete('all'); self.medals=[]; self.boxes=[]; self.tiles=[]; self.effects.clear(); self.particles.clear()
        self.page_label.configure(text=f'{self.page+1} / {self.page_count}')
        self.signature=tuple(self.collection.unlocked)
        c.create_text(30,24,anchor='nw',text='MEMORY VAULT',font=(self.family,26,'bold'),fill=p['fg'])
        c.create_text(w-30,32,anchor='ne',text=f'{len(self.signature):02d} / {len(BADGES):02d}  •  COLLECTION',font=(self.family,13,'bold'),fill=p['muted'])
        c.create_text(32,69,anchor='nw',text='Little moments, stored forever.  /  Select a memory card',fill=p['muted'],font=(self.family,12,'bold'))
        c.create_line(30,101,w-30,101,fill=p['border'])
        cols=4; rows=3
        cw=(w-60)/cols; ch=(h-125)/rows
        night=is_night(p)
        start=self.page*PAGE_SIZE
        for i,badge in enumerate(BADGES[start:start+PAGE_SIZE],start):
            local=i-start; col,row=local%cols,local//cols; x=30+col*cw; y=112+row*ch
            a,b,d,e=x+8,y+6,x+cw-8,y+ch-7
            # Memory-card socket, beveled shadow and small gold contact strip.
            c.create_rectangle(a+4,b+4,d+4,e+4,fill=p['shadow'],outline='')
            tile=c.create_rectangle(a,b,d,e,fill=p['surface'],outline=p['user'] if i==self.selected else p['border'],width=3 if i==self.selected else 1)
            self.tiles.append(tile); self.boxes.append((a,b,d,e))
            unlocked=badge.key in self.collection.unlocked
            c.create_text(a+10,b+8,anchor='nw',text=f'{i+1:02d}',fill=p['muted'],font=(self.family,10,'bold'))
            for j in range(4): c.create_rectangle(d-13-j*7,b+12,d-9-j*7,b+18,fill=p['border'],outline='')
            cx=(a+d)/2; cy=b+(e-b)*.43; r=min(48,(e-b)*.22,cw*.19)
            c.create_oval(cx-r*.8,cy+r+5,cx+r*.8,cy+r+11,fill=p['shadow'],outline='')
            medal=Medal(c,badge,not unlocked,night); self.medals.append((medal,cx,cy,r,i,unlocked))
            c.create_text(cx,e-24,text=badge.title if unlocked else '???',fill=p['fg'] if unlocked else p['muted'],font=(self.family,12,'bold'),width=max(70,cw-22))
        self.choose(self.selected); self._render(include_locked=True); self._schedule()

    def choose(self,index):
        self.selected=index; b=BADGES[index]; p=self.palette
        page=index//PAGE_SIZE
        if page!=self.page:
            self.page=page; self._layout(); return
        for i,item in enumerate(self.tiles if hasattr(self,'tiles') else [],self.page*PAGE_SIZE):
            self.canvas.itemconfigure(item,outline=p['user'] if i==index else p['border'],width=3 if i==index else 1)
        stamp=self.collection.unlocked.get(b.key)
        self.detail.configure(text=f'{b.title}  •  {stamp}\n{b.detail}' if stamp else 'Unknown memory\nKeep exploring to reveal this badge.')

    def _select(self,e):
        for i,(a,b,d,f) in enumerate(self.boxes if hasattr(self,'boxes') else []):
            if a<=e.x<=d and b<=e.y<=f:
                index=self.page*PAGE_SIZE+i; self.choose(index)
                self.play_effect(index); break
        self.canvas.focus_set()

    def play_effect(self,index):
        if BADGES[index].key not in self.collection.unlocked or index//PAGE_SIZE!=self.page: return
        old=self.effects.get(index)
        choices=[name for name in EFFECTS if not old or name!=old[0]]
        self._clear_particles(index)
        effect=random.choice(choices)
        self.effects[index]=(effect,time.monotonic())
        if effect=='sparkles':
            color=BADGES[index].color
            self.particles[index]=[self.canvas.create_oval(0,0,0,0,fill=color,outline='') for _ in range(10)]
        self._schedule()

    def _clear_particles(self,index):
        for item in self.particles.pop(index,[]): self.canvas.delete(item)

    def _render(self,include_locked=False):
        now=time.monotonic(); t=now-self.epoch
        for medal,x,y,r,i,unlocked in self.medals:
            if not unlocked and not include_locked: continue
            angle=t*1.65+i*.45 if unlocked else .13
            y+=2.5*math.sin(t*2+i) if unlocked else 0
            if i in self.effects:
                effect,started=self.effects[i]; u=(now-started)/EFFECT_SECONDS
                if u>=1:
                    self.effects.pop(i); self._clear_particles(i)
                else:
                    envelope=math.sin(math.pi*u)
                    if effect=='bounce': y-=r*.43*abs(math.sin(3*math.pi*u))*(1-u); r*=1+.13*envelope
                    elif effect=='turbo': angle+=math.tau*3*u
                    elif effect=='wobble': x+=r*.20*math.sin(math.tau*4*u)*(1-u); angle+=.7*math.sin(math.tau*3*u)*(1-u)
                    elif effect=='sparkles':
                        r*=1+.12*envelope
                        for n,item in enumerate(self.particles[i]):
                            a=math.tau*n/10; dist=r*(.6+.65*u)
                            px=x+dist*math.cos(a); py=y+dist*math.sin(a); size=3*(1-u)+.5
                            self.canvas.coords(item,px-size,py-size,px+size,py+size)
                            self.canvas.tag_raise(item)
            medal.draw(x,y,r,angle)

    def _schedule(self):
        active=any(unlocked for *_,unlocked in self.medals)
        if not active: self._cancel()
        elif self.timer is None and self.winfo_viewable():
            self.timer=self.after(frame_delay(self.epoch),self._tick)
    def _tick(self):
        self.timer=None
        if not self.winfo_viewable(): return
        if self.signature!=tuple(self.collection.unlocked): self._layout()
        else: self._render()
        self._schedule()
    def _cancel(self):
        if self.timer is not None: self.after_cancel(self.timer); self.timer=None
    def _map(self,e):
        if e.widget is self:
            self._layout()
            self._schedule()
    def _unmap(self,e):
        if e.widget is self:
            self._cancel(); self.effects.clear()
            for index in list(self.particles): self._clear_particles(index)
    def destroy(self):
        self._cancel(); super().destroy()


class AchievementToast:
    """Non-modal overlay. Wall-clock easing, 120 FPS target, no idle timer."""
    duration=3.3
    def __init__(self,root,palette,on_open):
        self.root=root
        self.on_open=on_open
        self.palette=palette
        self.family=tkfont.nametofont("TkDefaultFont",root=root).actual("family")
        self.pending=deque(); self.timer=None; self.active=None; self.canvas=None
        self._bindings=[(sequence,root.bind(sequence,callback,add='+')) for sequence,callback in (('<Unmap>',self._unmap),('<Map>',self._map),('<Destroy>',self._destroy))]

    def push(self,badge):
        if badge and self.root.winfo_viewable():
            self.pending.append(badge)
            self._next()

    def set_palette(self,p):
        self.palette=p
        if self.canvas:
            self.canvas.configure(bg=self.palette['bg'])
            self._paint()

    def _paint(self):
        c=self.canvas; p=self.palette; c.delete('all')
        # The original full 440×100 antialiased bitmap, rendered once per toast.
        c._toast_image = _photo(c,440,100,_surface_pixels(440,100,p['bg'],p['panel'],p['shadow'],p['border'],24,1))
        c.create_image(0,0,anchor='nw',image=c._toast_image)
        medal=Medal(c,self.active); medal.draw(53,48,30,0.15)
        c.create_text(98,26,anchor='w',text='ACHIEVEMENT UNLOCKED',font=(self.family,10,'bold'),fill=p['muted'])
        c.create_text(98,53,anchor='w',text=self.active.title,font=(self.family,19,'bold'),fill=p['fg'])
        self.progress=c.create_rectangle(99,78,402,81,fill=self.active.color,outline='')

    def _next(self):
        if self.active or not self.pending or not self.root.winfo_viewable(): return
        self.active=self.pending.popleft()
        self.canvas=tk.Canvas(self.root,width=440,height=100,bg=self.palette['bg'],highlightthickness=0,bd=0,takefocus=False,cursor='hand2')
        self.canvas.bind('<Button-1>',self._click)
        self._paint(); self.start=time.monotonic(); self._frame()

    def _frame(self):
        self.timer=None
        if not self.active: return
        if not self.root.winfo_viewable(): self.clear(); return
        t=time.monotonic()-self.start
        if t>=self.duration: self._finish(); self._next(); return
        u=min(1,t/.38,(self.duration-t)/.36)
        ease=1-(1-max(0,u))**3
        self.canvas.place(relx=.5,rely=1,x=0,y=100-122*ease,anchor='s')
        self.canvas.tk.call("raise", self.canvas._w)
        self.canvas.coords(self.progress,99,78,99+303*(1-t/self.duration),81)
        self.timer=self.root.after(frame_delay(self.start),self._frame)

    def _finish(self):
        if self.timer is not None: self.root.after_cancel(self.timer); self.timer=None
        self.active=None
        if self.canvas: self.canvas.destroy(); self.canvas=None

    def _click(self,event=None):
        if self.active is None: return
        key=self.active.key
        self.clear()
        self.on_open(key)
        return 'break'

    def lift(self):
        if self.canvas: self.canvas.tk.call('raise',self.canvas._w)

    def clear(self):
        self.pending.clear(); self._finish()

    def destroy(self):
        self.clear()
        for sequence, ident in self._bindings:
            self.root.unbind(sequence,ident)
        self._bindings.clear()

    def _unmap(self,e):
        if e.widget is self.root: self.clear()
    def _map(self,e):
        if e.widget is self.root: self._next()
    def _destroy(self,e):
        if e.widget is self.root and self.timer is not None:
            self.root.after_cancel(self.timer); self.timer=None
