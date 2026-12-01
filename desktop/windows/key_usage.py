import hashlib
import json
import msvcrt
import sqlite3
import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk


class KeyUsage:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=0.5)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS layouts (
                id TEXT PRIMARY KEY, model TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS counts (
                layout TEXT, day TEXT, layer INTEGER, pos INTEGER, hits INTEGER NOT NULL,
                PRIMARY KEY(layout, day, layer, pos)
            ) WITHOUT ROWID;
        """)
        self.previous = None
        self.layout = None
        self.lock_path = path.with_suffix(".lock")
        self.lock = None

    def acquire(self):
        if self.lock is not None:
            return
        handle = self.lock_path.open("a+b")
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            handle.close()
            raise
        self.lock = handle

    def release(self):
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    def select_layout(self, model):
        layout = {k: model[k] for k in ("layers", "positions", "combos", "encoders") if k in model}
        encoded = json.dumps(layout, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        key = hashlib.sha256(encoded.encode()).hexdigest()
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO layouts VALUES (?,?)", (key, encoded))
        self.layout = key
        self.size = len(model["positions"])
        self.layers = len(model["layers"])
        self.previous = None

    def observe(self, mask, layer, record):
        prev, self.previous = self.previous, mask
        if not record or prev is None or self.layout is None or not 0 <= layer < self.layers:
            return
        rising = mask & ~prev & ((1 << self.size) - 1)
        if not rising:
            return
        day = date.today().isoformat()
        rows = []
        while rising:
            bit = rising & -rising
            rows.append((self.layout, day, layer, bit.bit_length()-1))
            rising ^= bit
        with self.db:
            self.db.executemany("""INSERT INTO counts VALUES (?,?,?,?,1)
                ON CONFLICT(layout,day,layer,pos) DO UPDATE SET hits=hits+1""", rows)

    def totals(self, layout, layer, days):
        since = (date.today()-timedelta(days=days-1)).isoformat() if days else ""
        return dict(self.db.execute("""SELECT pos,SUM(hits) FROM counts
            WHERE layout=? AND day>=? AND (?<0 OR layer=?) GROUP BY pos""",
                                    (layout, since, layer, layer)))


class UsageWindow:
    def __init__(self, root, usage, caption, name):
        self.usage, self.caption, self.name = usage, caption, name
        self.win = tk.Toplevel(root)
        self.win.title("LiNEA40 · キー使用統計")
        self.win.geometry("940x360")
        self.win.minsize(680, 280)
        bar = ttk.Frame(self.win, padding=6)
        bar.pack(fill="x")
        self.selectors = []
        for label, width in (("配列", 21), ("レイヤー", 16), ("期間", 11)):
            ttk.Label(bar, text=label).pack(side="left")
            box = ttk.Combobox(bar, state="readonly", width=width)
            box.pack(side="left", padx=(3,10))
            self.selectors.append(box)
        self.layout, self.layer, self.period = self.selectors
        self.period["values"] = ("今日", "直近7日", "全期間")
        self.period.current(1)
        self.ids = []
        self.layout.bind("<<ComboboxSelected>>", lambda _: self.set_model())
        self.layer.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.period.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.summary = ttk.Label(self.win, padding=5)
        self.summary.pack(side="bottom")
        self.canvas = tk.Canvas(self.win, bg="#182326", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.refresh()

    def refresh(self):
        ids = [row[0] for row in self.usage.db.execute("SELECT id FROM layouts ORDER BY rowid DESC")]
        if ids != self.ids or getattr(self, "current_layout", None) != self.usage.layout:
            selected = self.ids[self.layout.current()] if self.ids else self.usage.layout
            self.ids = ids
            self.current_layout = self.usage.layout
            self.layout["values"] = [("使用中 " if i == self.current_layout else "保存済 ") + i[:8] for i in ids]
            if ids:
                self.layout.current(ids.index(selected) if selected in ids else 0)
                self.set_model()
        self.draw()
        self.win.after(1000, self.refresh)

    def set_model(self):
        key = self.ids[self.layout.current()]
        self.model = json.loads(self.usage.db.execute("SELECT model FROM layouts WHERE id=?", (key,)).fetchone()[0])
        self.layer["values"] = ["全レイヤー"] + [self.name(n) for n, _ in self.model["layers"]]
        self.layer.current(0)
        self.draw()

    def draw(self):
        if not self.ids:
            self.summary.configure(text="接続後に集計した配列がここに表示されます")
            return
        model = self.model
        layer = self.layer.current()-1
        totals = self.usage.totals(self.ids[self.layout.current()], layer, (1,7,0)[self.period.current()])
        peak = max(totals.values(), default=1)
        pos = model["positions"]
        c = self.canvas
        c.delete("all")
        sx = c.winfo_width()/max(x+w for w,h,x,y in pos)
        sy = c.winfo_height()/max(y+h for w,h,x,y in pos)
        for i,(w,h,x,y) in enumerate(pos):
            hits = totals.get(i,0)
            level = (hits/peak)**0.5
            color = "#%02x%02x%02x" % (int(36+140*level),int(54+38*level),int(58-30*level))
            c.create_rectangle(x*sx+2,y*sy+2,(x+w)*sx-2,(y+h)*sy-2,fill=color,outline="#57716d")
            keys = model["layers"]
            key = keys[max(0,layer)][1][i]
            if key == "trans":
                key = keys[0][1][i]
            label = self.caption(key,keys).splitlines()[0]
            c.create_text((x+w/2)*sx,(y+h/2)*sy,text=f"{label}\n{hits:,} 回",
                          justify="center",fill="white",font=("Yu Gothic UI",9))
        self.summary.configure(text=f"合計 {sum(totals.values()):,} 回　｜　濃いオレンジほど使用頻度が高い　｜　同時押しは物理キーごとに集計")
