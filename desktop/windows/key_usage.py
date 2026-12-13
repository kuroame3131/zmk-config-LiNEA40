import hashlib
import math
import json
import msvcrt
import sqlite3
import time
import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk


# JIS 109 alphanumeric block; coordinates are in key units relative to A.
# Each row lists HID usages at the physical JIS key positions.
JIS_ROWS = (
    (-0.75,-2,"N1 N2 N3 N4 N5 N6 N7 N8 N9 N0 MINUS EQUAL INT3"),
    (-0.25,-1,"Q W E R T Y U I O P LBKT RBKT"),
    (0,0,"A S D F G H J K L SEMI SQT NUHS"),
    (0.5,1,"Z X C V B N M COMMA DOT SLASH INT1"),
)
JIS_KEYS = {code:(offset+i, row, (0,1,2,3,3,6,6,7,8,9)[min(i,9)])
            for offset,row,codes in JIS_ROWS for i,code in enumerate(codes.split())}


class KeyUsage:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=0.5)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS mouse_trips (
                layout TEXT, day TEXT, layer INTEGER, trips INTEGER,
                PRIMARY KEY(layout,day,layer)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS distance_settings (
                id INTEGER PRIMARY KEY, cm INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS actions (
                layout TEXT, day TEXT, kind INTEGER, idx INTEGER, layer INTEGER, hits INTEGER,
                PRIMARY KEY(layout,day,kind,idx,layer)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS first_keys (
                layout TEXT, day TEXT, layer INTEGER, pos INTEGER, samples INTEGER,
                total_ms INTEGER, pauses INTEGER, PRIMARY KEY(layout,day,layer,pos)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS rhythm (
                layout TEXT, day TEXT, layer INTEGER, pos INTEGER, samples INTEGER,
                pauses INTEGER, pause_ms INTEGER, PRIMARY KEY(layout,day,layer,pos)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS pet_start (
                species TEXT PRIMARY KEY, points INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS growth (
                id INTEGER PRIMARY KEY CHECK(id=1), hidden_ms INTEGER, best_ms INTEGER);
            INSERT OR IGNORE INTO growth VALUES(1,0,0);
            CREATE TABLE IF NOT EXISTS layouts (
                id TEXT PRIMARY KEY, model TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS practice_errors (
                layout TEXT, day TEXT, expected TEXT, actual TEXT, hits INTEGER NOT NULL,
                PRIMARY KEY(layout, day, expected, actual)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS corrections (
                layout TEXT, day TEXT, layer INTEGER, pos INTEGER, hits INTEGER NOT NULL,
                PRIMARY KEY(layout, day, layer, pos)
            ) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS counts (
                layout TEXT, day TEXT, layer INTEGER, pos INTEGER, hits INTEGER NOT NULL,
                PRIMARY KEY(layout, day, layer, pos)
            ) WITHOUT ROWID;
        """)
        self.previous = None
        self.reset_rhythm()
        self.layout = None
        self.hit_cache = None
        self.hit_version = None
        self.lock_path = path.with_suffix(".lock")
        self.lock = None

    def reset_rhythm(self):
        self.hand_state = None
        self.cursor = None
        self.layer_start = None
        self.last_tap = None
        self.blind_since = None

    def layer_changed(self, layer, stamp):
        # A snapshot can repair state but cannot date the original transition.
        self.layer_start = (layer,stamp) if layer > 0 and stamp is not None else None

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

    def register_layout(self, model):
        layout = {k: model[k] for k in ("layers", "positions", "combos", "encoders") if k in model}
        encoded = json.dumps(layout, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        key = hashlib.sha256(encoded.encode()).hexdigest()
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO layouts VALUES (?,?)", (key, encoded))
        return key

    def select_layout(self, model):
        self.reset_rhythm()
        self.layout = self.register_layout(model)
        self.model = model
        self.candidate = self.deleting = None
        xs = [x+w/2 for w,h,x,y in model["positions"]]
        self.right_mask = sum(1 << i for i,x in enumerate(xs) if x > (min(xs)+max(xs))/2)
        self.size = len(model["positions"])
        self.layers = len(model["layers"])
        self.previous = None

    def layer_entries(self, added):
        if not self.layout:
            return
        for layer in range(1,self.layers):
            if added & (1 << layer):
                self.count_action(0,layer,layer)

    def resolved(self, kind, index, layer):
        if not self.layout or not 0 <= layer < self.layers:
            return
        if kind in (1,2):
            if not 0 <= index < self.size or not self.model["layers"][0][1][index].startswith("lt "):
                return
        elif kind == 3:
            if not 0 <= index < len(self.model.get("combos",[])):
                return
        else:
            return
        self.count_action(kind,index,layer)

    def count_action(self, kind, index, layer):
        with self.db:
            self.db.execute("""INSERT INTO actions VALUES (?,?,?,?,?,1)
                ON CONFLICT(layout,day,kind,idx,layer) DO UPDATE SET hits=hits+1""",
                (self.layout,date.today().isoformat(),kind,index,layer))

    def pointer_sample(self, xy):
        # Only keep a baseline in memory. Four pixels reject cursor jitter.
        if self.cursor is None or math.dist(self.cursor, xy) >= 4:
            if self.cursor is not None and self.hand_state == "keyboard":
                self.hand_state = "pointer"
            self.cursor = xy

    def practice_errors(self, layout, pairs):
        with self.db:
            self.db.executemany("""INSERT INTO practice_errors VALUES (?,?,?,?,?)
                ON CONFLICT(layout,day,expected,actual) DO UPDATE SET hits=hits+excluded.hits""",
                [(layout, date.today().isoformat(), expected, actual, n)
                 for (expected, actual), n in pairs.items()])

    def correction(self, prev, mask, layer, stamp):
        # Consider only isolated taps. A second held key could be a combo or a modifier.
        if self.deleting:
            pos, start, source = self.deleting
            self.deleting = None
            if prev == 1 << pos and mask == 0 and layer == source[0] and 0 <= stamp-start < 0.175:
                return source[:2]
        rising = mask & ~prev
        if not rising:
            return
        last, self.candidate = self.candidate, None
        if prev or rising & (rising-1):
            return
        pos = rising.bit_length()-1
        if pos >= self.size:
            return
        binding = self.model["layers"][layer][1][pos].split()
        if binding == ["trans"]:
            binding = self.model["layers"][0][1][pos].split()
        if not binding:
            return
        key = binding[-1]
        if key in ("BACKSPACE", "BSPC", "BSPACE") and binding[0] in ("kp","lt","mt"):
            if last and last[0] == layer and 0 <= stamp-last[2] <= 0.8:
                self.deleting = (pos, stamp, last)
        elif binding[0] == "kp":
            plain = key[3:-1] if key.startswith(("LS(","RS(")) and key.endswith(")") else key
            if plain in JIS_KEYS or plain == "SPACE":
                self.candidate = (layer, pos, stamp)

    def observe(self, mask, layer, record, stamp=None, hidden=False):
        prev, self.previous = self.previous, mask
        if not record or prev is None or self.layout is None or not 0 <= layer < self.layers:
            self.candidate = self.deleting = None
            self.reset_rhythm()
            return
        corrected = self.correction(prev, mask, layer, time.monotonic() if stamp is None else stamp)
        if corrected:
            with self.db:
                self.db.execute("""INSERT INTO corrections VALUES (?,?,?,?,1)
                    ON CONFLICT(layout,day,layer,pos) DO UPDATE SET hits=hits+1""",
                    (self.layout,date.today().isoformat(),*corrected))
        rising = mask & ~prev & ((1 << self.size) - 1)
        if not rising:
            return
        stamp = time.monotonic() if stamp is None else stamp
        day = date.today().isoformat()
        gap = round((stamp-self.last_tap)*1000) if self.last_tap is not None else 0
        self.last_tap = stamp
        if not hidden or not 0 < gap <= 3000:
            self.blind_since = None
        blind_gap = gap if hidden and self.blind_since is not None else 0
        if hidden and self.blind_since is None:
            self.blind_since = stamp
        single = rising.bit_count() == 1
        rows = []
        while rising:
            bit = rising & -rising
            rows.append((self.layout, day, layer, bit.bit_length()-1))
            rising ^= bit
        with self.db:
            mouse = False
            typing = False
            for _, _, _, pos in rows:
                binding = self.model["layers"][layer][1][pos]
                if binding == "trans":
                    binding = self.model["layers"][0][1][pos]
                mouse |= binding.startswith("mkp ")
                typing |= bool(self.right_mask & (1 << pos)) and binding.startswith(("kp ", "lt ", "mt "))
            if mouse and self.hand_state == "keyboard":
                self.hand_state = "pointer"
            elif typing:
                if self.hand_state == "pointer":
                    self.db.execute("""INSERT INTO mouse_trips VALUES (?,?,?,1)
                        ON CONFLICT(layout,day,layer) DO UPDATE SET trips=trips+1""",
                        (self.layout, day, layer))
                self.hand_state = "keyboard"
            if self.layer_start:
                source, entered = self.layer_start
                self.layer_start = None
                elapsed = round((stamp-entered)*1000)
                if single and source == layer and 0 <= elapsed <= 3000:
                    self.db.execute("""INSERT INTO first_keys VALUES (?,?,?,?,1,?,?)
                        ON CONFLICT(layout,day,layer,pos) DO UPDATE SET samples=samples+1,
                        total_ms=total_ms+excluded.total_ms, pauses=pauses+excluded.pauses""",
                        (*rows[0],elapsed,int(elapsed >= 800)))
            if single and 0 < gap <= 3000:
                pause = int(gap >= 800)
                self.db.execute("""INSERT INTO rhythm VALUES (?,?,?,?,1,?,?)
                    ON CONFLICT(layout,day,layer,pos) DO UPDATE SET samples=samples+1,
                    pauses=pauses+excluded.pauses,pause_ms=pause_ms+excluded.pause_ms""",
                    (*rows[0],pause,gap*pause))
            if blind_gap:
                self.db.execute("UPDATE growth SET hidden_ms=hidden_ms+?,best_ms=max(best_ms,?) WHERE id=1",
                                (blind_gap,round((stamp-self.blind_since)*1000)))
            self.db.executemany("""INSERT INTO counts VALUES (?,?,?,?,1)
                ON CONFLICT(layout,day,layer,pos) DO UPDATE SET hits=hits+1""", rows)

        if self.hit_cache is not None:
            self.hit_cache += len(rows)

    def lifetime_hits(self, external_version):
        if self.hit_cache is None or self.hit_version != external_version:
            self.hit_cache = self.db.execute("SELECT COALESCE(SUM(hits),0) FROM counts").fetchone()[0]
            self.hit_version = external_version
        return self.hit_cache

    def totals(self, layout, layer, days, end=None):
        end = end or date.today()
        since = (end-timedelta(days=days-1)).isoformat() if days else ""
        return dict(self.db.execute("""SELECT pos,SUM(hits) FROM counts
            WHERE layout=? AND day BETWEEN ? AND ? AND (?<0 OR layer=?) GROUP BY pos""",
                                    (layout, since, end.isoformat(), layer, layer)))


class UsageWindow:
    def __init__(self, root, usage, caption, name):
        self.usage, self.caption, self.name = usage, caption, name
        self.win = ttk.Frame(root)
        bar = ttk.Frame(self.win, padding=6)
        bar.pack(fill="x")
        views = ttk.Frame(self.win, padding=(6, 0))
        views.pack(fill="x")
        self.view = tk.StringVar(value="ヒートマップ")
        for title in ("ヒートマップ", "レイヤー使用", "コンボ", "変更前後", "レイヤー別上位", "練習ミス", "修正候補", "迷い時間", "移動距離"):
            ttk.Radiobutton(views, style="Tab.TRadiobutton", text=title, variable=self.view, value=title,
                            command=self.draw).pack(side="left", padx=(0,2))
        self.baseline = ttk.Combobox(self.win, state="readonly", width=23)
        self.baseline.bind("<<ComboboxSelected>>", lambda _: self.draw())
        self.timing = ttk.Combobox(self.win,state="readonly",width=28,
                                   values=("切替後の初回打鍵", "打鍵間隔の迷い時間"))
        self.timing.current(0)
        self.timing.bind("<<ComboboxSelected>>",lambda _:self.draw())
        self.mouse_options = ttk.Frame(self.win)
        ttk.Label(self.mouse_options,text="右手ホーム → 外付けマウス中心（片道）").pack(side="left")
        self.mouse_cm = ttk.Combobox(self.mouse_options,state="readonly",width=5,
                                     values=tuple(range(5, 81)))
        setting = usage.db.execute("SELECT cm FROM distance_settings WHERE id=1").fetchone()
        self.mouse_cm.set(setting[0] if setting else 25)
        self.mouse_cm.pack(side="left")
        ttk.Label(self.mouse_options,text=" cm").pack(side="left")
        self.mouse_cm.bind("<<ComboboxSelected>>",self.save_distance)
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
        self.canvas = tk.Canvas(self.win, bg="#191c22", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.refresh()

    def save_distance(self, event=None):
        with self.usage.db:
            self.usage.db.execute("INSERT OR REPLACE INTO distance_settings VALUES (1,?)",
                                  (int(self.mouse_cm.get()),))
        self.draw()

    def refresh(self):
        # total_changes covers this connection; data_version covers other writers.
        db = self.usage.db
        version = (db.total_changes, db.execute("PRAGMA data_version").fetchone()[0],
                   self.usage.layout, date.today())
        self.timer = self.win.after(1000, self.refresh)
        if getattr(self, "version", None) == version:
            return
        self.version = version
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

    def close(self):
        self.win.after_cancel(self.timer)
        self.win.destroy()

    def set_model(self):
        key = self.ids[self.layout.current()]
        self.before_ids = [i for i in self.ids if i != key]
        self.baseline["values"] = ["同じ配列の直前期間"] + ["旧配列 " + i[:8] + "（全期間）" for i in self.before_ids]
        previous = self.ids.index(key) + 1
        self.baseline.current(1 + self.before_ids.index(self.ids[previous]) if previous < len(self.ids) else 0)
        self.model = json.loads(self.usage.db.execute("SELECT model FROM layouts WHERE id=?", (key,)).fetchone()[0])
        self.layer["values"] = ["全レイヤー"] + [self.name(n) for n, _ in self.model["layers"]]
        self.layer.current(0)
        self.draw()

    def draw(self):
        if self.view.get() == "移動距離":
            self.mouse_options.pack(before=self.canvas,anchor="w",padx=6)
        else:
            self.mouse_options.pack_forget()
        compare = self.view.get() == "変更前後"
        if compare:
            self.baseline.pack(before=self.canvas,anchor="w",padx=6)
        else:
            self.baseline.pack_forget()
        self.canvas.delete("all")
        if not self.ids:
            self.summary.configure(text="接続後に集計した配列がここに表示されます")
            return
        model = self.model
        hesitation = self.view.get() == "迷い時間"
        if hesitation:
            self.timing.pack(before=self.canvas,anchor="w",padx=6)
        else:
            self.timing.pack_forget()
        first_choice = "Base以外" if hesitation else "全レイヤー"
        if self.layer["values"][0] != first_choice:
            self.layer["values"] = (first_choice, *self.layer["values"][1:])
            self.layer.current(0)
        layer = self.layer.current()-1
        practice = self.view.get() == "練習ミス"
        overview = self.view.get() in ("移動距離","レイヤー使用")
        self.layer.configure(state="disabled" if practice or overview else "readonly")
        if self.view.get() in ("レイヤー使用","コンボ"):
            self.draw_actions(layer)
            return
        if self.view.get() == "移動距離":
            days = (1,7,0)[self.period.current()]
            since = (date.today()-timedelta(days=days-1)).isoformat() if days else ""
            trips = self.usage.db.execute("""SELECT COALESCE(SUM(trips),0) FROM mouse_trips
                WHERE layout=? AND day>=?""",(self.ids[self.layout.current()],since)).fetchone()[0]
            cm = int(self.mouse_cm.get())
            saved = trips * 2 * cm / 100
            canvas = self.canvas
            x, y = canvas.winfo_width()/2, canvas.winfo_height()/2
            canvas.create_text(x,y-37,text=f"{self.period.get()} · LiNEA40で省けた右手の移動",
                               fill="#c4cfd8",font=("Yu Gothic UI",12))
            canvas.create_text(x,y+3,text=f"{saved:,.2f} m",fill="#8edecb",font=("Segoe UI",32,"bold"))
            canvas.create_text(x,y+45,text=f"推定 {trips:,} 往復 × 片道 {cm} cm × 2" if trips else
                               "この期間の往復記録はまだありません",fill="#b3bdca")
            self.summary.configure(text="一般的なキーボード＋外付けマウスと比較。内蔵トラックボールでは右手を持ち替えない想定です。")
            return
        if self.view.get() == "迷い時間":
            days = (1,7,0)[self.period.current()]
            since = (date.today()-timedelta(days=days-1)).isoformat() if days else ""
            if self.timing.current() == 0 and layer == 0:
                self.summary.configure(text="Baseへの復帰は対象外です。Baseの記録は「打鍵間隔の迷い時間」で確認できます。")
                return
            if self.timing.current() == 0:
                found = self.usage.db.execute("""SELECT layer,pos,SUM(samples),SUM(pauses),
                    SUM(total_ms)*1.0/SUM(samples) AS mean FROM first_keys
                    WHERE layout=? AND day>=? AND ((?<0 AND layer>0) OR layer=?)
                    GROUP BY layer,pos ORDER BY mean DESC,SUM(samples) DESC LIMIT 8""",
                    (self.ids[self.layout.current()],since,layer,layer))
                rows = [(f"{self.name(model['layers'][src][0])} · {self.key_label(model,src,pos)}",
                         mean,f"{mean:.0f} ms　遅め {slow}/{count} 回") for src,pos,count,slow,mean in found]
                self.bars(rows,False)
                self.summary.configure(text="切替通知から最初の単独打鍵までの平均（3秒以内）｜ 遅めは800 ms以上 ｜ 更新後から計測")
                return
            found = self.usage.db.execute("""SELECT layer,pos,SUM(pauses),SUM(pause_ms),SUM(samples)
                FROM rhythm WHERE layout=? AND day>=? AND ((?<0 AND layer>0) OR layer=?)
                GROUP BY layer,pos HAVING SUM(pauses)>0 ORDER BY SUM(pause_ms) DESC,layer,pos LIMIT 8""",
                (self.ids[self.layout.current()],since,layer,layer))
            rows = [(f"{self.name(model['layers'][source][0])} · {self.key_label(model,source,i)}", ms,
                     f"{n}/{samples} 回　平均 {ms/n/1000:.1f} 秒") for source,i,n,ms,samples in found]
            if rows:
                self.bars(rows, False)
            self.summary.configure(text="打鍵間隔0.8〜3秒の合計時間順　｜　回数／計測数・該当時の平均" if rows else "この条件の迷い時間はまだありません")
            return
        if practice or self.view.get() == "修正候補":
            days = (1,7,0)[self.period.current()]
            since = (date.today()-timedelta(days=days-1)).isoformat() if days else ""
            key = self.ids[self.layout.current()]
            if practice:
                pairs = self.usage.db.execute("""SELECT expected,actual,SUM(hits) AS n FROM practice_errors
                    WHERE layout=? AND day>=? GROUP BY expected,actual ORDER BY n DESC,expected,actual LIMIT 8""",
                    (key,since))
                rows = [(f"{expected} → {actual}", n, f"{n:,} 回") for expected,actual,n in pairs]
                note = "全レイヤーの練習課題　お手本 → 実際の入力（上位8組）"
            else:
                positions = self.usage.db.execute("""SELECT pos,SUM(hits) AS n FROM corrections
                    WHERE layout=? AND day>=? AND (?<0 OR layer=?) GROUP BY pos ORDER BY n DESC,pos LIMIT 8""",
                    (key,since,layer,layer))
                rows = [(f"#{i+1}  {self.key_label(model,layer,i)}", n, f"{n:,} 回") for i,n in positions]
                note = "推定　単独打鍵後0.8秒以内にBackspaceを短く押した回数"
            if rows:
                self.bars(rows, False)
            self.summary.configure(text=note if rows else note+"　｜　該当記録なし")
            return
        totals = self.usage.totals(self.ids[self.layout.current()], layer, (1,7,0)[self.period.current()])
        if compare:
            self.draw_change(model, layer, totals)
            return
        if self.view.get() == "レイヤー別上位":
            ranked = sorted(totals, key=lambda pos: (-totals[pos], pos))[:8]
            total = sum(totals.values())
            rows = [(f"#{i+1}  {self.key_label(model, layer, i)}", totals[i],
                     f"{totals[i]:,} 回   {totals[i]/total:.1%}") for i in ranked]
            self.bars(rows, False)
            self.summary.configure(text=f"{self.layer.get()}　打鍵数の上位8位置　｜　合計 {total:,} 回")
            return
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

    def draw_actions(self, layer):
        key = self.ids[self.layout.current()]
        days = (1,7,0)[self.period.current()]
        since = (date.today()-timedelta(days=days-1)).isoformat() if days else ""
        combos = self.view.get() == "コンボ"
        selected = layer if combos else -1
        rows = self.usage.db.execute("""SELECT kind,idx,SUM(hits) FROM actions
            WHERE layout=? AND day>=? AND (?<0 OR layer=?) GROUP BY kind,idx""",
            (key,since,selected,selected))
        counts = {(kind,idx):n for kind,idx,n in rows}
        c = self.canvas
        w,h = c.winfo_width(),c.winfo_height()
        layers = self.model["layers"]
        base = layers[0][1]
        supported = key != self.usage.layout or self.usage.model.get("action_stats")
        if combos:
            items = []
            for idx,combo in enumerate(self.model.get("combos",[])):
                if selected >= 0 and combo["layers"] and selected not in combo["layers"]:
                    continue
                keys = " + ".join(self.key_label(self.model,0,p).split()[0] for p in combo["positions"])
                action = self.caption(combo["key"],layers).replace("\n"," ")
                items.append((counts.get((3,idx),0),keys,action))
            items.sort(key=lambda row:-row[0])
            total = sum(n for n,_,_ in items)
            nrows = max(1,(len(items)+1)//2)
            step = min(32,(h-6)/nrows)
            peak = max([n for n,_,_ in items]+[1])
            for i,(n,keys,action) in enumerate(items):
                x,y = (i//nrows)*w/2+12, 4+(i%nrows+0.5)*step
                c.create_rectangle(x,y-10,x+105,y+10,fill="#303b48",outline="#627585")
                c.create_text(x+52,y,text=keys,fill="#eef2f6")
                c.create_text(x+116,y,text=action,anchor="w",fill="#b3bdca")
                right = x+w/2-32
                span = max(0,w/2-300)
                c.create_rectangle(right-62-span,y-4,right-62-span+span*n/peak,y+4,fill="#73c7b7",outline="")
                c.create_text(right,y,text=f"{n:,} 回",anchor="e",fill="#8eddec")
            self.summary.configure(text=f"成立したコンボ　合計 {total:,} 回　｜　キー表記はBase位置" if items else "このレイヤーで使えるコンボはありません")
        else:
            taps = {}
            for pos,binding in enumerate(base):
                parts = binding.split()
                if len(parts)==3 and parts[0]=="lt" and parts[1].isdigit():
                    taps[int(parts[1])] = (pos,parts[2])
            peak = max([counts.get((0,i),0) for i in range(1,len(layers))]+[1])
            step = min(32,(h-24)/max(1,len(layers)-1))
            c.create_text(12,12,text="レイヤー",anchor="w",fill="#b3bdca")
            c.create_text(w*.43,12,text="切替回数",anchor="e",fill="#b3bdca")
            c.create_text(w*.48,12,text="親指キーの使い分け　タップ ／ 長押し",anchor="w",fill="#b3bdca")
            for idx,(name,_) in enumerate(layers[1:],1):
                y = 24+(idx-.5)*step
                n = counts.get((0,idx),0)
                c.create_text(12,y,text=self.name(name),anchor="w",fill="#edf6f4")
                c.create_rectangle(108,y-5,108+max(0,w*.43-180)*n/peak,y+5,fill="#73c7b7",outline="")
                c.create_text(w*.43,y,text=f"{n:,} 回",anchor="e",fill="#edf6f4")
                if idx not in taps:
                    continue
                pos,code = taps[idx]
                tap,hold = counts.get((1,pos),0),counts.get((2,pos),0)
                label = "Backspace" if code=="BACKSPACE" else self.caption("kp "+code,layers)
                ratio = f"長押し {hold/(tap+hold):.0%}" if tap+hold else "—"
                c.create_text(w*.48,y,text=f"{label}  {tap:,} 回   ／   {self.name(name)}  {hold:,} 回",
                              anchor="w",fill="#ffce8b")
                c.create_text(w-14,y,text=ratio,anchor="e",fill="#8eddec")
            self.summary.configure(text="Base以外に入った回数　｜　親指キーはタップ・長押しの確定結果を集計")
        if not supported:
            self.summary.configure(text="タップ・長押しとコンボの計測には右手ファーム #93 以降が必要です")

    def key_label(self, model, layer, pos):
        layers = model["layers"]
        key = layers[max(layer, 0)][1][pos]
        if key == "trans":
            key = layers[0][1][pos]
        return self.caption(key, layers).replace("\n", " ")

    def draw_change(self, model, layer, after):
        days = (1, 7, 0)[self.period.current()]
        selected = self.baseline.current()
        key = self.ids[self.layout.current()]
        old, old_layer = model, layer
        if selected > 0:
            prior = self.before_ids[selected-1]
            old = json.loads(self.usage.db.execute("SELECT model FROM layouts WHERE id=?", (prior,)).fetchone()[0])
            if layer >= 0:
                names = [name for name, keys in old["layers"]]
                current_name = model["layers"][layer][0]
                if current_name not in names:
                    self.summary.configure(text="旧配列には選択中のレイヤーがありません")
                    return
                old_layer = names.index(current_name)
            before = self.usage.totals(prior, old_layer, 0)
        else:
            if not days:
                self.summary.configure(text="直前期間と比べるには「今日」か「直近7日」を選んでください")
                return
            before = self.usage.totals(key, layer, days, date.today()-timedelta(days=days))
        n_before, n_after = sum(before.values()), sum(after.values())
        sample = f"変更前 {n_before:,} 回 → 変更後 {n_after:,} 回"
        if not n_before or not n_after:
            self.summary.configure(text=sample+"　｜　両方の期間に打鍵記録があると比較できます")
            return
        # Physical coordinates identify the same switch even when binding order changes.
        old_positions = {tuple(p): i for i,p in enumerate(old["positions"])}
        new_positions = {tuple(p): i for i,p in enumerate(model["positions"])}
        rows = []
        for location in sorted(old_positions.keys() | new_positions.keys()):
            i, j = old_positions.get(location), new_positions.get(location)
            b, a = before.get(i,0), after.get(j,0)
            delta = 1000 * (a*n_before - b*n_after) / (n_before*n_after)
            if not delta:
                continue
            old_key = self.key_label(old, old_layer, i) if i is not None else "—"
            new_key = self.key_label(model, layer, j) if j is not None else "—"
            label = old_key if old_key == new_key else f"{old_key} → {new_key}"
            pos = j if j is not None else i
            rows.append((f"#{pos+1}  {label}", delta, f"{delta:+.1f}    {b:,} → {a:,} 回"))
        rows.sort(key=lambda row: -abs(row[1]))
        self.bars(rows[:8], True)
        self.summary.configure(text=sample+"　｜　1,000打鍵あたりの差　左＝減少　右＝増加")

    def bars(self, rows, diverging):
        c = self.canvas
        w,h = c.winfo_width(),c.winfo_height()
        if not rows:
            c.create_text(w/2,h/2,text="使用割合に差がありません" if diverging else "この条件の打鍵記録はありません",
                          fill="#c9d9d8")
            return
        left = min(230, w*0.28)
        right = w-min(200, w*0.3)
        zero = (left+right)/2 if diverging else left
        scale = (right-zero)/(max(abs(value) for _,value,_ in rows) or 1)
        step = max(1, min(29, (h-8)/len(rows)))
        c.create_line(zero, 4, zero, 4+step*len(rows), fill="#819795")
        for n,(label,value,detail) in enumerate(rows):
            y = 4+(n+0.5)*step
            if self.view.get() == "移動距離":
                c.create_text(9,y,text=label,anchor="w",fill="#edf6f4")
            else:
                cursor = 8
                for idx, key in enumerate(label.split(" → ")):
                    if idx:
                        arrow = c.create_text(cursor,y,text=" → ",anchor="w",fill="#9babb8")
                        cursor = c.bbox(arrow)[2]
                    item = c.create_text(cursor+6,y-1,text=key,anchor="w",fill="#f3f6f8")
                    box = c.bbox(item)
                    cap = c.create_rectangle(cursor,box[1]-1,box[2]+5,box[3]+1,
                                             fill="#343e4c",outline="#728499")
                    c.tag_lower(cap,item)
                    cursor = box[2]+7
            x = zero + value*scale
            c.create_rectangle(min(zero,x),y-step*.25,max(zero,x),y+step*.25,
                               fill="#e3a365" if value<0 else "#73c7b7",outline="")
            c.create_text(w-9,y,text=detail,anchor="e",fill="#edf6f4")
