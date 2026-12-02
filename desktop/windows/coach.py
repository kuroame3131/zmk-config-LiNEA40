"""Windows overlay display and the small, event-driven desktop companion."""
from collections import deque
import ctypes
from ctypes import wintypes
import json
import tempfile
import time
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from key_usage import JIS_KEYS
import os

user = ctypes.windll.user32
user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user.GetAncestor.restype = wintypes.HWND
user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]


class Coach:
    modes = ("常時表示", "修飾キー長押し", "画面左端")

    def __init__(self, ui, controls, footer):
        self.ui, self.root = ui, ui.root
        self.path = Path(os.environ["LOCALAPPDATA"])/"LiNEA40-Overlay"/"display.json"
        try:
            saved = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        saved = {k:v for k,v in saved.items()
                 if (k in ("alpha", "species", "effect") and isinstance(v,str)) or isinstance(v,bool)}
        species = ("植物", "猫", "犬", "ペンギン")
        effects = ("波形", "ブロック崩し", "お掃除")
        self.species = tk.StringVar(value=saved.get("species") if saved.get("species") in species else species[0])
        self.effect = tk.StringVar(value=saved.get("effect") if saved.get("effect") in effects else effects[0])
        self.scene_hits = 0
        self.scene_stamp = None
        self.recovery_since = None
        self.fade = tk.BooleanVar(value=saved.get("fade", False))
        self.rhythm = tk.BooleanVar(value=saved.get("rhythm",True))
        self.taps = deque()
        self.combo = 0
        self.pending = None
        self.wave_next = 0
        self.wave_active = True
        self.pet = tk.BooleanVar(value=saved.get("pet", True))
        self.top = tk.BooleanVar(value=saved.get("top", True))
        self.alpha = tk.StringVar(value=saved.get("alpha","100%"))
        if self.alpha.get() not in ("100%","85%","70%","50%"):
            self.alpha.set("100%")
        self.click = tk.BooleanVar()
        self.mode = tk.StringVar(value=self.modes[0])
        self.hidden = False
        self.style_state = None
        self.hold = None
        self.linger = 0
        self.next_update = 0
        self.snapshot = None
        self.stages = {}
        for label,var in (("最前面",self.top),("クリック透過",self.click),
                          ("卒業モード",self.fade),("ペット",self.pet),("打鍵演出",self.rhythm)):
            ttk.Checkbutton(controls,text=label,variable=var,command=self.changed).pack(side="left",padx=3)
        for var,values,width in ((self.alpha,("100%","85%","70%","50%"),6),(self.mode,self.modes,14)):
            box = ttk.Combobox(controls,textvariable=var,values=values,width=width,state="readonly")
            box.pack(side="left",padx=4)
            box.bind("<<ComboboxSelected>>",self.changed)
        options = ttk.Frame(controls.master)
        options.pack(fill="x")
        for label, var, choices in (("ペット", self.species, species), ("打鍵演出", self.effect, effects)):
            ttk.Label(options, text=label).pack(side="left")
            box = ttk.Combobox(options, textvariable=var, values=choices, width=12, state="readonly")
            box.pack(side="left", padx=4)
            box.bind("<<ComboboxSelected>>", self.changed)
        ttk.Label(controls.master,text="透過・トリガー解除　Ctrl + Alt + F8 を約1秒長押し").pack(anchor="w")
        self.badge = ttk.Frame(footer)
        self.sprite = tk.Canvas(self.badge,width=24,height=24,bg="#191c22",highlightthickness=0)
        self.sprite.pack(side="left")
        self.caption = ttk.Label(self.badge)
        self.caption.pack(side="left")
        self.wave = tk.Canvas(footer,width=145,height=23,bg="#191c22",highlightthickness=0)
        self.rate = ttk.Label(footer)
        self.set_pet()

    def reset_input(self):
        self.combo = 0
        self.taps.clear()
        self.pending = None
        self.wave_active = True

    def input(self,prev,mask,stamp,bindings):
        if prev is None:
            self.reset_input()
            return
        code = None
        if self.pending:
            pos,start,held_key = self.pending
            if prev==1<<pos and not mask and 0 <= stamp-start < 0.175:
                code = held_key
            self.pending = None
        rising = mask & ~prev
        if rising.bit_count()==1 and rising.bit_length()<=len(bindings):
            pos = rising.bit_length()-1
            binding = bindings[pos]
            if binding == "trans":
                binding = self.ui.model["layers"][0][1][pos]
            parts = binding.split()
            if parts and parts[0]=="kp":
                code = parts[-1]
            elif parts and parts[0] in ("lt","mt") and not prev:
                self.pending = (pos,stamp,parts[-1])
        if code in ("BACKSPACE","BSPC","BSPACE"):
            self.combo = 0
            self.wave_active = True
        elif code:
            plain = code[3:-1] if code.startswith(("LS(","RS(")) and code.endswith(")") else code
            if plain in JIS_KEYS or plain=="SPACE":
                self.combo += 1
                self.taps.append(stamp)
                if self.rhythm.get() and self.effect.get() != "波形":
                    self.scene_hits = self.scene_hits % 12 + 1
                    self.scene_stamp = stamp
                    self.wave_next = 0
                while self.taps and self.taps[0]<stamp-10:
                    self.taps.popleft()
                self.wave_active = True

    def update_wave(self,now):
        if not self.rhythm.get() or self.hidden or not self.wave_active or now<self.wave_next:
            return
        self.wave_next = now+0.15
        while self.taps and self.taps[0]<now-10:
            self.taps.popleft()
        w = self.wave
        w.delete("all")
        if self.effect.get() == "波形":
            points = [0,17]
            for t in self.taps:
                x = 143-(now-t)*36
                if x > points[-2]+3 and x<143:
                    points.extend((x-2,17,x,3,x+2,20))
            points.extend((145,17))
            w.create_line(*points,fill="#8eddec",width=2)
        else:
            age = now - self.scene_stamp if self.scene_stamp is not None else 1
            self.draw_scene(age)
            if 0 <= age < 0.24:
                self.wave_next = now + 0.032
        self.rate.config(text=f"推定 {len(self.taps)*1.2:.0f} WPM　 {self.combo} COMBO"+(" !" if self.combo>=100 else ""))
        self.wave_active = bool(self.taps)

    def draw_scene(self, age):
        w = self.wave
        bricks = self.effect.get() == "ブロック崩し"
        for n in range(self.scene_hits, 12):
            x, y = 3 + (n // 2)*22, 2 + (n % 2)*10
            if bricks:
                w.create_rectangle(x, y, x+19, y+7, fill=("#d89478", "#edba88")[n%2], outline="")
                w.create_line(x+1, y+1, x+17, y+1, fill="#ffe0ad")
            else:
                for ox, oy in ((1, 3), (8, 1), (15, 5)):
                    w.create_oval(x+ox, y+oy, x+ox+3, y+oy+2, fill="#bcab91", outline="")
        if self.scene_hits and 0 <= age < 0.24:
            n = self.scene_hits-1
            x, y = 12+(n//2)*22, 6+(n%2)*10
            phase = age/0.24
            if bricks:
                for vx, vy in ((-9,-7),(8,-5),(-5,4),(10,3)):
                    px, py = x+vx*phase, y+vy*phase+5*phase*phase
                    w.create_rectangle(px, py, px+3, py+2, fill="#ffe0ad", outline="")
            else:
                x += 14*phase-7
                w.create_line(x, y, x+7, y-9, fill="#bd987c", width=2)
                w.create_polygon(x,y-2,x+3,y,x+1,y+5,x-6,y+3,fill="#8eddec")

    def set_pet(self):
        if self.rhythm.get():
            self.wave.pack(side="left",padx=5)
            self.rate.pack(side="left")
            self.wave_active = True
        else:
            self.wave.pack_forget()
            self.rate.pack_forget()
        if self.pet.get():
            self.badge.pack(side="right")
        else:
            self.badge.pack_forget()

    def changed(self,event=None):
        temporary = None
        try:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=self.path.parent,
                                             prefix="display-",suffix=".tmp",delete=False) as out:
                temporary = Path(out.name)
                json.dump(dict(top=self.top.get(),alpha=self.alpha.get(),fade=self.fade.get(),
                               pet=self.pet.get(),rhythm=self.rhythm.get(),
                               species=self.species.get(), effect=self.effect.get()),out)
            temporary.replace(self.path)
        except OSError:
            self.ui.status.config(text="表示設定は今回の起動中のみ適用")
        finally:
            if temporary and temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass
        self.snapshot = None
        self.next_update = self.wave_next = 0
        self.set_pet()
        self.ui.draw()

    def display(self,now):
        ui = self.ui
        special = self.click.get() or self.mode.get()!=self.modes[0]
        if special and all(user.GetAsyncKeyState(k)&0x8000 for k in (17,18,119)):
            if self.recovery_since is None:
                self.recovery_since = now
            elif now-self.recovery_since >= 1:
                self.click.set(False)
                self.mode.set(self.modes[0])
        else:
            self.recovery_since = None
        mode = self.mode.get()
        editing = bool(ui.settings.winfo_ismapped() or ui.panel)
        show = editing or mode == self.modes[0]
        if mode == self.modes[1]:
            down = any(user.GetAsyncKeyState(k)&0x8000 for k in (16,17,18,91,92))
            if not down:
                self.hold = None
            elif self.hold is None:
                self.hold = now
            show |= self.hold is not None and now-self.hold >= 0.3
        else:
            self.hold = None
        if mode == self.modes[2]:
            x,y = self.root.winfo_pointerxy()
            left = user.GetSystemMetrics(76)
            if x <= left+5:
                self.linger = now+1.5
            inside = (self.root.winfo_rootx() <= x < self.root.winfo_rootx()+self.root.winfo_width()
                      and self.root.winfo_rooty() <= y < self.root.winfo_rooty()+self.root.winfo_height())
            show |= now < self.linger or (not self.hidden and inside)
        hidden = not show
        state = (hidden, self.click.get() and not editing, self.alpha.get(), self.top.get())
        if state != self.style_state:
            if ui.usage and hidden != self.hidden:
                ui.usage.blind_since = None
            self.hidden = hidden
            alpha = 0 if hidden else int(self.alpha.get()[:-1])/100
            self.root.attributes("-topmost",self.top.get())
            self.root.attributes("-alpha",alpha)
            hwnd = user.GetAncestor(self.root.winfo_id(),2)
            style = user.GetWindowLongW(hwnd,-20)
            passthrough = hidden or state[1]
            new = (style | 0x80020) if passthrough else (style & ~0x20)
            if new != style:
                user.SetWindowLongW(hwnd,-20,new)
            self.style_state = state

    def tick(self):
        now = time.monotonic()
        self.display(now)
        self.update_wave(now)
        usage = self.ui.usage
        if not usage or now < self.next_update or not (self.fade.get() or self.pet.get()):
            return
        self.next_update = now+2
        layer = self.ui.choice.current()-1
        if layer < 0:
            layer = self.ui.mask.bit_length()-1
        external_version = usage.db.execute("PRAGMA data_version").fetchone()[0]
        snapshot = (external_version,usage.db.total_changes,usage.layout,layer,self.fade.get(),self.pet.get())
        if snapshot == self.snapshot:
            return
        self.snapshot = snapshot
        if self.pet.get():
            hits = usage.lifetime_hits(external_version)
            ms,best = usage.db.execute("SELECT hidden_ms,best_ms FROM growth WHERE id=1").fetchone()
            points = hits + ms//1000
            level = sum(points >= threshold for threshold in (100,1000,5000))
            kind = self.species.get()
            if getattr(self, "pet_state", None) != (kind, level):
                self.draw_pet(level)
                self.pet_state = kind, level
            stages = ("種","芽","若葉","花") if kind == "植物" else ("赤ちゃん","こども","若者","おとな")
            self.caption.config(text=f"{kind} · {stages[level]}　{hits:,} 打鍵 · 最長 {best//1000}秒")
        if self.fade.get():
            rows = usage.db.execute("""SELECT pos,SUM(samples-pauses) FROM rhythm
                WHERE layout=? AND layer=? GROUP BY pos""",(usage.layout,layer))
            clean = dict(rows)
            for pos,n in usage.db.execute("""SELECT pos,SUM(hits) FROM corrections
                WHERE layout=? AND layer=? GROUP BY pos""",(usage.layout,layer)):
                clean[pos] = clean.get(pos,0)-3*n
            self.stages = {p:sum(n>=t for t in (10,30,60)) for p,n in clean.items()}
            self.stages_layer = (usage.layout,layer)
            self.apply_fade(layer)

    def apply_fade(self,layer):
        ui = self.ui
        if not self.fade.get() or not ui.usage or getattr(self,"stages_layer",None)!=(ui.usage.layout,layer):
            return
        done = 0
        for pos,item in ui.legends.items():
            stage = self.stages.get(pos,0)
            if stage:
                ui.canvas.itemconfigure(item,fill=("#a3aab5","#737d89","#58616d")[stage-1],
                                        state="hidden" if stage==3 else "normal")
            else:
                ui.canvas.itemconfigure(item,state="normal",fill=ui.legend_colors[pos])
            done += stage==3
        if ui.legends and done == len(ui.legends):
            ui.detail.config(text="このレイヤーのキーマップ卒業！")

    def draw_pet(self,level):
        s = self.sprite
        s.delete("all")
        def rect(x,y,w,h,color):
            s.create_rectangle(x,y,x+w,y+h,fill=color,outline="")
        kind = self.species.get()
        if kind != "植物":
            radius = 5 + level
            left, right = 12-radius, 12+radius
            color = {"猫":"#e0a879", "犬":"#bd876d", "ペンギン":"#7897ac"}[kind]
            if kind == "猫":
                for x in (left, right-5):
                    s.create_polygon(x,12,x+1,4,x+6,11,fill=color)
            elif kind == "犬":
                for x in (left-2, right-2):
                    rect(x,9,4,9,"#855f54")
            else:
                rect(left-2,14,2,5,color)
                rect(right,14,2,5,color)
            s.create_oval(left,8,right,20,fill=color,outline="")
            if kind == "ペンギン":
                s.create_oval(left+2,12,right-2,20,fill="#e1eaec",outline="")
            for x in (9,14):
                rect(x,12,2,2,"#20242c")
            rect(11,15,3,2,"#f3b259" if kind=="ペンギン" else "#735147")
            if level == 3:
                rect(8,19,8,2,"#85d5c9")
                rect(13,20,3,3,"#85d5c9")
            return
        rect(6,16,12,6,"#c88766")
        rect(8,18,2,2,"#392b2d")
        rect(14,18,2,2,"#392b2d")
        rect(10,12,4,4,"#ccaa79")
        if level:
            rect(11,7,2,9,"#83ce9c")
            rect(5,7,6,4,"#6daa86")
        if level>=2:
            rect(13,4,7,4,"#94d4a6")
        if level>=3:
            rect(8,2,7,5,"#e8a2b3")
            rect(10,3,3,3,"#ffdb8e")
