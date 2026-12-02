"""Focused typing practice using the layout advertised by LiNEA40."""
from collections import Counter
import hashlib
import math
import json
import sqlite3
import time
import tkinter as tk
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox, ttk


def tap(binding):
    parts = binding.split()
    if parts and parts[0] in ("kp", "mt", "lt"):
        return parts[-1]
    return ""


WEAK = "弱点バイグラム"
TEXT_MODES = {
    "英文": [("短い英文", s) for s in ("Keep the notes close.", "Read the next line.", "Find the missing link.", "Start small and test often.")],
    "日本語ローマ字": [("IMEオフでローマ字入力", s) for s in ("kougi no youten", "kyou no manabi", "tsugi no kadai", "gijiroku wo nokosu")],
    "日常メッセージ": [("日本語IMEで入力", s) for s in ("確認しました。", "あとで共有します。", "明日もよろしくお願いします。", "お時間ありがとうございます。")],
    "プログラミング記号": [("コードの区切り", s) for s in ("items[i] = {0};", "if (x >= 0) {", "args => args[0]", "user_id -= 1;")],
}


def courses(model, short, name):
    layers, positions = model["layers"], model["positions"]
    base = layers[0][1]
    holds = {}
    for i, key in enumerate(base):
        parts = key.split()
        if parts[0] == "lt" and parts[1].isdigit():
            holds.setdefault(int(parts[1]), (i, tap(key)))
    def position(i):
        w,h,x,y = positions[i]
        row = sorted((a[2],j) for j,a in enumerate(positions) if a[3] == y)
        # Split at the wide gap between the two upper halves; thumb row spans it.
        mid = (min(a[2] for a in positions)+max(a[2] for a in positions))/2
        side = [(xx,j) for xx,j in row if (xx < mid) == (x < mid)]
        rows = sorted({a[3] for a in positions})
        return f"{'左' if x < mid else '右'}{rows.index(y)+1}段目・左から{side.index((x,i))+1}番"
    routes = {}
    shift = next((position(i) for i,key in enumerate(base)
                  if key.startswith(("mt LEFT_SHIFT ", "mt RIGHT_SHIFT ")) or key in ("kp LEFT_SHIFT","kp RIGHT_SHIFT")), None)
    letters, symbols = [], []
    for layer,(title, keys) in enumerate(layers):
        prefix = ""
        if layer:
            if layer not in holds:
                continue
            idx, holdkey = holds[layer]
            prefix = f"{short(holdkey)} 長押し（{position(idx)}）→ {name(title)} → "
        for i,key in enumerate(keys):
            code = tap(key)
            if not code:
                continue
            label = {"SPACE":" ", "ENTER":"\n", "TAB":"\t"}.get(code, short(code))
            if len(code)==1 and code.isascii() and code.isalpha():
                label = code.lower()
                if not layer:
                    letters.append((positions[i][3], label))
            route = prefix + position(i)
            routes.setdefault(label, route)
            if shift and label.isascii() and label.islower() and len(label)==1:
                routes.setdefault(label.upper(), "Shiftを保持 ＋ " + route)
            if layer and len(label)==1 and label.isascii() and not label.isalnum() and not label.isspace():
                if label not in symbols:
                    symbols.append(label)
    for combo in model.get("combos", []):
        if combo["layers"] and 0 not in combo["layers"]:
            continue
        code = tap(combo["key"])
        if code:
            routes.setdefault(short(code), "同時押し " + " ＋ ".join(position(i) for i in combo["positions"]))
    rows = sorted({y for y,_ in letters})
    ordered = ([rows[1],rows[0],*rows[2:]] if len(rows)>1 else rows)
    basic = []
    for y in ordered:
        line = "".join(c for row,c in letters if row==y)
        basic.append(("同じ段の文字", line+" "+line[::-1]))
    signs = [("記号の位置", " ".join(symbols[i:i+6])) for i in range(0,len(symbols),6)]
    practice = {
        "1　配列の基礎": basic,
        "2　レイヤーと記号": signs,
        "3　Obsidian 講義ノート": [
            ("見出しと要点", "## 要点\n- 関数の戻り値を確認する"),
            ("チェックリストと内部リンク", "- [ ] [[復習]] に演習結果を追記する"),
            ("講義の記録", "## 疑問\n- 配列とポインタの違いは何か\n## 次回\n- サンプルで確認する")],
        "4　Cコード入力": [
            ("配列と文末記号", "int count = 0;\ncount = items[i];"),
            ("条件分岐", "if (size > 0) {\n    return size;\n}"),
            ("ポインタとループ", "for (int i = 0; i < len; i++) {\n    *dst++ = *src++;\n}")],
        "5　Visual Studio 操作": [
            ("コードを検索・参照・ビルド", [("検索","Ctrl+F"),("定義へ移動","F12"),("ソリューションのビルド","Ctrl+Shift+B")])],
        "6　VS Code 操作": [
            ("ファイルとコマンドを開く", [("ファイルに移動","Ctrl+P"),("コマンドパレット","Ctrl+Shift+P"),("定義へ移動","F12")])],
    }
    for i,key in enumerate(base):
        parts = key.split()
        if parts[0] == "mt" and short(parts[1]) in ("Ctrl","Shift"):
            routes.setdefault(short(parts[1]),position(i)+"を長押し")
    if shift:
        for plain, shifted in ((",", "<"),(".", ">")):
            if plain in routes:
                routes.setdefault(shifted, "Shiftを保持 ＋ "+routes[plain])
    practice.update(TEXT_MODES)
    practice["記号・数字レイヤー道場"] = []
    for title, keys in (("括弧と演算子","{}[]()=>-_"), ("数字の往復","01234567899876543210"),
                        ("数字と記号を交互に","[0](1){2}=3-4_5>6")):
        target = "".join(c for c in keys if c in routes)
        if target:
            practice["記号・数字レイヤー道場"].append((title,target))
    home = basic[0][1].split()[0] if basic else ""
    actions = []
    if " " in routes:
        actions.append(("親指で空白", "SPACE"))
    if "\n" in routes:
        actions.append(("親指で改行", "RETURN"))
    if any(tap(b) in ("BACKSPACE","BSPC","BSPACE") for b in base):
        actions.append(("親指で一字削除", "BACKSPACE"))
    control = next((i for i,b in enumerate(base) if b.startswith(("mt LCTRL ", "mt RCTRL "))),None)
    if control is not None:
        actions.append((position(control)+"を保持して F", "Ctrl+F"))
    practice["ホーム段と親指"] = [("ホーム段・親指Space・Enter", home+" "+home+"\n"+home)] if home else []
    if actions:
        practice["親指タップとMod-Tap"] = [("空白・改行・削除・ショートカット",actions)]
    for layer,(title,keys) in enumerate(layers):
        if layer in holds:
            char = next((c for c,path in routes.items() if len(c)==1 and c.isascii() and not c.isspace() and f"→ {name(title)} →" in path),None)
            if char and home:
                practice["ホーム段と親指"].append((f"親指で{name(title)}に切替",home[0]+char+home[-1]+char))
    practice[WEAK] = [("まずは基礎の組み合わせ", "as sk ka")]
    return {k:v for k,v in practice.items() if v}, routes


class Trainer:
    duration = 60

    def __init__(self, root, model, short, name, directory, toggle_trainer, open_stats, usage=None, practice_effect=None):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory/"trainer.sqlite3")
        self.db.execute("""CREATE TABLE IF NOT EXISTS attempts (
            layout TEXT, course TEXT, lesson INTEGER, day TEXT, elapsed REAL, units INTEGER)""")
        self.practice_effect = practice_effect
        self.usage = usage
        self.short, self.name = short, name
        self.db.execute("""CREATE TABLE IF NOT EXISTS rounds (
            layout TEXT, course TEXT, day TEXT, seconds INTEGER, score INTEGER,
            units INTEGER, mistakes INTEGER, inputs INTEGER, lessons INTEGER)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS bigram_misses (
            layout TEXT, pair TEXT, hits INTEGER, PRIMARY KEY(layout,pair))""")
        self.timer = None
        self.started = None
        self.toggle_trainer = toggle_trainer
        self.open_stats = open_stats
        self.win = ttk.Frame(root)
        frame = ttk.Frame(self.win, padding=12)
        self.practice = frame
        frame.pack(fill="both", expand=True)
        top = ttk.Frame(frame)
        top.pack(fill="x")
        self.note_course = None
        self.course = ttk.Combobox(top, state="readonly", width=42)
        self.course.pack(side="left")
        self.note_button = ttk.Button(top,text="練習素材を開く…",command=self.open_note)
        self.note_button.pack(side="left",padx=6)
        self.clock = ttk.Label(top,text="60 秒")
        self.clock.pack(side="right")
        self.course.bind("<<ComboboxSelected>>", lambda _: self.select())
        self.heading = ttk.Label(frame, padding=(0,6))
        self.heading.pack(anchor="w")
        self.prompt = tk.Text(frame, height=3, wrap="word", font=("Yu Gothic UI",15),
                              relief="flat", bg="#242932", fg="#f5f6f8", padx=8,pady=6, state="disabled")
        self.prompt.pack(fill="both",expand=True)
        self.prompt.bind("<Configure>", self.follow_target)
        self.prompt.bind("<Map>", self.follow_target)
        self.prompt.tag_configure("current", underline=True, foreground="#a7e7f2")
        self.prompt.tag_configure("done", foreground="#96a6b7")
        self.prompt.tag_configure("error", foreground="#ffffff",background="#aa373d",underline=True)
        self.preview = ttk.Label(frame, foreground="#a3adbc",wraplength=720,padding=(0,4))
        self.preview.pack(anchor="w")
        self.tip = ttk.Label(frame, wraplength=730, padding=(0,6))
        self.tip.pack(anchor="w")
        self.entry = tk.Text(frame,height=2,wrap="word",font=("Yu Gothic UI",12),undo=True,
                             bg="#22262e", fg="#edf2f5", insertbackground="#92deec",
                             relief="flat", padx=8, pady=4)
        self.entry.pack(fill="both",expand=True)
        self.entry.tag_configure("error", foreground="#ffffff",background="#aa373d",underline=True)
        self.entry.bind("<<Modified>>", self.edited)
        self.entry.bind("<KeyPress>", self.keypress)
        self.entry.bind("<<Paste>>", lambda _: "break")
        self.entry.bind("<<PasteSelection>>", lambda _: "break")
        bar = ttk.Frame(frame,padding=(0,6))
        bar.pack(fill="x")
        self.start_button = ttk.Button(bar,text="開始",command=self.start)
        self.start_button.pack(side="left")
        self.skip = ttk.Button(bar,text="次の課題",command=self.next)
        self.skip.pack(side="left",padx=6)
        self.result = ttk.Label(frame)
        self.result.pack(anchor="w")
        self.history = ttk.Label(frame)
        self.history.pack(anchor="w")
        self.scores = ttk.Frame(self.win,padding=10)
        ttk.Label(self.scores,text="練習結果",font=("Yu Gothic UI",16,"bold")).pack(anchor="w")
        self.score_title = ttk.Label(self.scores,font=("Yu Gothic UI",22,"bold"),padding=(0,4))
        self.score_title.pack(anchor="w")
        def table(parent, headings, widths, rows):
            view = ttk.Treeview(parent, columns=headings, show="headings", height=rows)
            for name, width in zip(headings, widths):
                view.heading(name, text=name)
                view.column(name, width=width, minwidth=35, anchor="center")
            view.pack(fill="x", expand=True)
            return view

        self.metrics = table(self.scores, ("正しく進んだ量", "速度", "正確率", "ミス", "完了課題"),
                             (110, 110, 80, 65, 80), 1)
        self.comparison = ttk.Label(self.scores)
        self.comparison.pack(anchor="w", pady=3)
        details = ttk.Frame(self.scores)
        details.pack(fill="x")
        history, errors = ttk.Frame(details), ttk.Frame(details)
        for panel, title in ((history, "日別成績（今回を含む）"), (errors, "今回の練習ミス 上位3件")):
            panel.pack(side="left", fill="x", expand=True, padx=2)
            ttk.Label(panel, text=title).pack(anchor="w")
        self.past = table(history, ("日付", "回数", "最高点"), (100, 45, 65), 3)
        self.error_table = table(errors, ("課題", "入力", "回数"), (65, 65, 45), 3)
        self.trend = tk.Canvas(self.scores,height=62,bg="#20252e",highlightthickness=0)
        self.trend.pack(fill="x",pady=2)
        self.trend.bind("<Configure>",lambda e:self.draw_trend())
        actions = ttk.Frame(self.scores)
        actions.pack(anchor="w", pady=4)
        ttk.Button(actions,text="もう一度（60秒）",command=self.start).pack(side="left")
        ttk.Button(actions,text="コース選択へ",command=self.select).pack(side="left", padx=6)
        ttk.Label(bar, text="↑↓  コース    Space / Enter  開始    F5  リトライ    Esc  コース選択").pack(side="right")
        ttk.Label(self.scores, text="Space / Enter  再挑戦    Esc  コース選択").pack(anchor="w")
        # Handle commands before Text or Button class bindings consume the event.
        tag = str(self.win)
        stack = list(self.win.winfo_children())
        while stack:
            widget = stack.pop()
            widget.bindtags((tag, *widget.bindtags()))
            stack.extend(widget.winfo_children())
        for key in ("space", "Return", "KP_Enter", "F5", "Escape", "F6", "F7", "Up", "Down"):
            self.win.bind("<"+key+">", self.command)
        self.layout_id = None
        self.set_layout(model)

    def command(self, event):
        key = event.keysym
        if key == "F6":
            self.toggle_trainer()
        elif key == "F7":
            self.open_stats()
        elif key in ("Up", "Down"):
            if event.widget != self.win or self.started is not None or self.scores.winfo_manager():
                return
            index = self.course.current() + (1 if key == "Down" else -1)
            self.course.current(index % len(self.catalog))
            self.select()
        elif key == "Escape":
            self.select()
            self.win.focus_set()
        elif key == "F5":
            self.stop_clock()
            self.start()
        elif self.started is None:
            if isinstance(event.widget, (ttk.Button, ttk.Combobox)):
                return
            self.start()
        else:
            return
        return "break"

    def open_note(self):
        selected = filedialog.askopenfilename(parent=self.win,title="練習する文章・コードを選択",
                                               filetypes=[("文章・コード","*.md *.txt *.py *.c *.h *.cpp *.cs *.js *.ts *.html *.json *.csv"),("すべてのファイル","*.*")])
        if not selected:
            return
        try:
            text = Path(selected).read_text("utf-8-sig")
        except (OSError,UnicodeError) as exc:
            messagebox.showerror("講義ノート",str(exc),parent=self.win)
            return
        lines = text.splitlines()
        if Path(selected).suffix.lower()==".md" and lines and lines[0].strip()=="---":
            end = next((i for i,s in enumerate(lines[1:],1) if s.strip() in ("---","...")),None)
            if end is not None:
                lines = lines[end+1:]
        exercises = []
        for i,line in enumerate(lines,1):
            line = line.expandtabs(4).rstrip()
            if line.strip():
                exercises.extend((f"ノート本文 {i} 行目",line[n:n+80]) for n in range(0,len(line),80))
        if not exercises:
            messagebox.showinfo("講義ノート","練習できる本文がありません。",parent=self.win)
            return
        if self.note_course:
            self.catalog.pop(self.note_course[0],None)
        key = "素材 · "+Path(selected).stem
        self.note_id = "note-"+hashlib.sha256(text.encode()).hexdigest()
        self.note_course = (key,exercises)
        self.catalog[key] = exercises
        self.course["values"] = list(self.catalog)
        self.course.set(key)
        self.select()

    def course_id(self):
        if self.note_course and self.course.get()==self.note_course[0]:
            return self.note_id
        return self.course.get()

    def close(self):
        self.stop_clock()
        self.db.close()
        self.win.destroy()

    def set_layout(self, model):
        encoded = json.dumps([model["layers"],model["positions"],model.get("combos",[])],
                             sort_keys=True,ensure_ascii=False).encode()
        key = hashlib.sha256(encoded).hexdigest()
        if key == self.layout_id:
            return
        self.layout_id = key
        xs = [x+w/2 for w,h,x,y in model['positions']]
        self.right_bits = sum(1<<i for i,x in enumerate(xs) if x > (min(xs)+max(xs))/2)
        self.valid_bits = (1<<len(xs))-1
        self.hand_mask = None
        self.usage_layout = self.usage.register_layout(model) if self.usage else None
        self.catalog,self.routes = courses(model,self.short,self.name)
        if self.note_course:
            self.catalog[self.note_course[0]] = self.note_course[1]
        current = self.course.get()
        self.course["values"] = list(self.catalog)
        self.course.set(current if current in self.catalog else next(iter(self.catalog)))
        self.select()

    def weak_exercises(self):
        ranked = [row[0] for row in self.db.execute("""SELECT pair FROM bigram_misses
            WHERE layout=? ORDER BY hits DESC,pair LIMIT 8""",(self.layout_id,))]
        if not ranked:
            return [("まだ記録がありません · 基礎練習","as sk ka")]
        corpus = [s for course,items in self.catalog.items() if course != WEAK
                  for _,s in items if isinstance(s,str)]
        result = []
        for pair in ranked:
            example = next((s for s in corpus if pair in s),None)
            if example:
                i = example.index(pair)
                phrase = example[max(0,i-12):i+14].strip()
            else:
                phrase = pair+" "+pair
            result.append((f"苦手な連続入力「{pair}」",pair+" "+phrase+" "+pair))
        return result

    def hand_sample(self, mask, event, stamp=None):
        prev, self.hand_mask = self.hand_mask, mask
        if self.started is None or prev is None or not event:
            if prev != mask:
                self.last_hand = None
            return
        rising = mask & ~prev & self.valid_bits
        left = (rising & ~self.right_bits).bit_count()
        right = (rising & self.right_bits).bit_count()
        self.left_hits += left
        self.right_hits += right
        if not rising:
            return
        if left+right != 1:
            self.last_hand = None
            return
        if self.last_hand is not None and stamp is not None and 0 <= stamp-self.hand_time <= 2:
            self.transitions += 1
            self.alternations += right != self.last_hand
        self.hand_time = stamp if stamp is not None else time.monotonic()
        self.last_hand = right

    def select(self):
        self.stop_clock()
        self.started = None
        self.scores.pack_forget()
        self.practice.pack(fill="both",expand=True)
        self.course.config(state="readonly")
        for widget in (self.skip,self.note_button,self.start_button):
            widget.config(state="normal")
        self.clock.config(text=f"{self.duration} 秒")
        if self.course.get() == WEAK:
            self.catalog[WEAK] = self.weak_exercises()
        last = self.db.execute("SELECT lesson FROM attempts WHERE layout=? AND course=? ORDER BY rowid DESC LIMIT 1",
                               (self.layout_id,self.course_id())).fetchone()
        self.index = (last[0]+1 if last else 0) % len(self.catalog[self.course.get()])
        self.prepare()

    def next(self):
        self.index = (self.index+1) % len(self.catalog[self.course.get()])
        self.prepare()

    def prepare(self):
        self.step = 0
        self.previous_text = ""
        self.prefix = 0
        items = self.catalog[self.course.get()]
        title,self.target = items[self.index]
        self.heading.config(text=f"{self.index+1} / {len(items)}　{title}")
        self.entry.config(state="normal")
        self.entry.delete("1.0","end")
        self.entry.edit_reset()
        self.entry.edit_modified(False)
        if self.started is None:
            self.entry.config(state="disabled")
        self.start_button.config(text=f"{self.duration} 秒で開始")
        self.result.config(text="")
        self.show_prompt()
        _, successor = items[(self.index+1)%len(items)]
        ahead = successor if isinstance(successor,str) else " → ".join(a for a,_ in successor)
        self.preview.config(text="次　"+ahead.replace("\n"," ↵ ")[:100])
        self.hint("")
        self.show_history()

    def show_prompt(self):
        self.prompt.config(state="normal")
        self.prompt.delete("1.0","end")
        content = self.target if isinstance(self.target,str) else "\n".join(
            f"{'▶' if i==self.step else '　'} {action}　{chord}" for i,(action,chord) in enumerate(self.target))
        self.prompt.insert("1.0",content)
        self.prompt.config(state="disabled")
        self.follow_target()

    def follow_target(self, event=None):
        if hasattr(self, "target"):
            index = (f"{self.step+1}.0" if isinstance(self.target,list)
                     else f"1.0+{self.prefix}c")
            self.prompt.tag_remove("current", "1.0", "end")
            self.prompt.tag_add("current", index, index+"+1c")
            self.prompt.see(index)

    def record_errors(self, pairs):
        if not pairs:
            return
        self.round_errors.update(pairs)
        if self.usage:
            self.usage.practice_errors(self.usage_layout, pairs)

    def show_history(self):
        rows = self.db.execute("""SELECT day,count(*),sum(units),sum(elapsed) FROM attempts
            WHERE layout=? AND course=? GROUP BY day ORDER BY day DESC LIMIT 3""",
            (self.layout_id,self.course_id())).fetchall()
        unit = "字/分" if isinstance(self.target,str) else "操作/分"
        self.history.config(text="日別成績　"+("　｜　".join(f"{d}　{n}件・{u*60/t:.0f}{unit}" for d,n,u,t in rows) or "未完了"))

    def start(self):
        if self.scores.winfo_manager():
            self.select()
        self.started = time.monotonic()
        self.lesson_start = self.started
        self.round_errors = Counter()
        self.last_hand = None
        self.left_hits = self.right_hits = self.transitions = self.alternations = 0
        self.units = self.mistakes = self.inputs = self.completed = 0
        self.prepare()
        for widget in (self.course,self.skip,self.note_button,self.start_button):
            widget.config(state="disabled")
        self.entry.focus_set()
        self.countdown()

    def stop_clock(self):
        if self.timer is not None:
            self.win.after_cancel(self.timer)
            self.timer = None

    def countdown(self):
        self.timer = None
        if self.started is None:
            return
        remaining = self.duration-(time.monotonic()-self.started)
        if remaining <= 0:
            self.end_round()
        else:
            self.clock.config(text=f"残り {math.ceil(remaining)} 秒")
            self.timer = self.win.after(100,self.countdown)

    def hint(self, typed):
        if isinstance(self.target,list):
            keys = self.target[self.step][1].split("+")
            msg = "　＋　".join(k+"："+self.routes.get(k,self.routes.get(k.lower(),""))
                                for k in keys)
        elif not self.target.startswith(typed):
            pos = next((i for i,(a,b) in enumerate(zip(typed,self.target)) if a!=b),len(self.target))
            msg = f"{pos+1} 文字目からお手本と異なります。修正して続けてください。"
        elif len(typed)<len(self.target):
            c = self.target[len(typed)]
            msg = "次は "+{" ":"空白","\n":"改行"}.get(c,c)+"　｜　"+self.routes.get(c,
                "日本語IMEで入力・変換して確定" if not c.isascii() else "Shiftの組み合わせなどで入力")
        else:
            msg = ""
        self.tip.config(text=msg)

    def edited(self,event=None):
        if not self.entry.edit_modified():
            return
        self.entry.edit_modified(False)
        if self.started is None or not isinstance(self.target,str):
            return
        if time.monotonic()-self.started >= self.duration:
            self.end_round()
            return
        typed = self.entry.get("1.0","end-1c")
        previous = self.previous_text
        left = 0
        while left < min(len(previous),len(typed)) and previous[left]==typed[left]:
            left += 1
        end,old_end = len(typed),len(previous)
        while end>left and old_end>left and typed[end-1]==previous[old_end-1]:
            end -= 1
            old_end -= 1
        self.inputs += end-left
        display = {" ": "Space", "\n": "Enter", "\t": "Tab", "": "末尾"}
        pairs = Counter()
        missed = Counter()
        for i in range(left,end):
            expected = self.target[i:i+1]
            if expected != typed[i]:
                if 0 < i < len(self.target):
                    pair = self.target[i-1:i+1]
                    if pair.isprintable():
                        missed[pair] += 1
                pairs[display.get(expected,expected), display.get(typed[i],typed[i])] += 1
        if missed:
            with self.db:
                self.db.executemany("""INSERT INTO bigram_misses VALUES (?,?,?)
                    ON CONFLICT(layout,pair) DO UPDATE SET hits=hits+excluded.hits""",
                    [(self.layout_id,pair,n) for pair,n in missed.items()])
        self.mistakes += sum(pairs.values())
        self.record_errors(pairs)
        self.previous_text = typed
        self.prefix = next((i for i,(a,b) in enumerate(zip(typed,self.target)) if a!=b),
                           min(len(typed),len(self.target)))
        self.prompt.tag_remove("done","1.0","end")
        self.prompt.tag_add("done","1.0",f"1.0+{self.prefix}c")
        for widget in (self.entry,self.prompt):
            widget.tag_remove("error","1.0","end")
        if self.prefix < len(typed):
            start = f"1.0+{self.prefix}c"
            self.entry.tag_add("error",start,start+"+1c")
            self.prompt.tag_add("error",start,start+"+1c")
        self.follow_target()
        if typed == self.target:
            self.finish()
        else:
            self.hint(typed)

    def keypress(self,event):
        if self.started is not None and self.practice_effect:
            self.practice_effect(event)
        if self.started is None or isinstance(self.target,str):
            return
        if time.monotonic()-self.started >= self.duration:
            self.end_round()
            return "break"
        key = event.keysym.upper()
        if key.startswith(("SHIFT_", "CONTROL_", "ALT_")):
            return "break"
        chord = ("Ctrl+" if event.state & 4 else "") + ("Shift+" if event.state & 1 else "") + key
        self.inputs += 1
        if chord == self.target[self.step][1] and not event.state & 0x20008:
            self.step += 1
            if self.step==len(self.target):
                self.finish()
            else:
                self.show_prompt()
                self.hint("")
        else:
            self.mistakes += 1
            actual = ("Alt+" if event.state & 0x20008 else "") + chord
            self.record_errors(Counter({(self.target[self.step][1], actual): 1}))
            self.prompt.tag_add("error",f"{self.step+1}.0",f"{self.step+1}.end")
            self.tip.config(text="次の操作は "+self.target[self.step][1])
        return "break"

    def finish(self):
        now = time.monotonic()
        seconds = max(now-self.lesson_start,0.01)
        units = len(self.target)
        with self.db:
            self.db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?)",(self.layout_id,self.course_id(),
                            self.index,date.today().isoformat(),seconds,units))
        self.units += units
        self.completed += 1
        self.lesson_start = now
        self.next()

    def draw_trend(self):
        rows = getattr(self, "trend_rows", [])
        c = self.trend
        c.delete("all")
        if not rows:
            return
        w = max(240,c.winfo_width())
        for idx,(name,color) in enumerate(((self.speed_unit,"#8eddec"),("正確率 %","#f7bc7e"))):
            data = [row[idx+1] or 0 for row in rows]
            lo,hi = 0,max(1,max(data)) if idx==0 else 100
            x = idx*w/2
            c.create_text(x+6,1,anchor="nw",text=f"{name}　{data[-1]:.1f}",fill=color)
            points = []
            for i,value in enumerate(data):
                px = x+9+i*(w/2-23)/max(1,len(rows)-1)
                py = 42-21*(value-lo)/(hi-lo)
                points.extend((px,py))
            if len(points)>2:
                c.create_line(*points,fill=color,width=2)
            for px,py in zip(points[::2],points[1::2]):
                c.create_oval(px-2,py-2,px+2,py+2,fill=color,outline="")
            c.create_text(x+6,60,anchor="sw",text=rows[0][0],fill="#aab7c2")
            if len(rows)>1:
                c.create_text(x+w/2-6,60,anchor="se",text=rows[-1][0],fill="#aab7c2")

    def end_round(self):
        if self.started is None:
            return
        self.stop_clock()
        self.started = None
        units = self.units + (self.prefix if isinstance(self.target,str) else self.step)
        accuracy = (self.inputs-self.mistakes)/self.inputs if self.inputs else 0
        score = round(units*100*accuracy)
        key = self.layout_id,self.course_id(),self.duration
        prior = self.db.execute("""SELECT count(*),max(score),avg(score) FROM rounds
            WHERE layout=? AND course=? AND seconds=?""",key).fetchone()
        with self.db:
            self.db.execute("INSERT INTO rounds VALUES (?,?,?,?,?,?,?,?,?)",
                            (*key[:2],date.today().isoformat(),self.duration,score,units,
                             self.mistakes,self.inputs,self.completed))
        unit = "字" if isinstance(self.target,str) else "操作"
        self.practice.pack_forget()
        self.scores.pack(fill="both",expand=True)
        if self.win.winfo_ismapped():
            self.win.focus_set()
        self.score_title.config(text=f"{score:,} 点　{self.course.get()} · {self.duration} 秒")
        for view in (self.metrics, self.past, self.error_table):
            view.delete(*view.get_children())
        self.metrics.insert("", "end", values=(f"{units} {unit}", f"{units*60/self.duration:.1f} {unit}/分",
                                               f"{accuracy:.1%}", self.mistakes, self.completed))
        alternate = f"{self.alternations/self.transitions:.0%}" if self.transitions else "—"
        hands = f"左 {self.left_hits}・右 {self.right_hits} 打　交互率 {alternate}" if self.left_hits+self.right_hits else "左右計測なし（実機通知が必要）"
        self.speed_unit = "WPM（5字換算）" if unit=="字" else "操作/分"
        self.trend_rows = list(reversed(self.db.execute("""SELECT day,60.0*sum(units)/sum(seconds)/?,
            100.0*(sum(inputs)-sum(mistakes))/nullif(sum(inputs),0) FROM rounds WHERE layout=? AND course=?
            AND seconds=? GROUP BY day ORDER BY day DESC LIMIT 14""",(5 if unit=="字" else 1,*key)).fetchall()))
        self.draw_trend()
        self.comparison.config(text=hands+"　｜　"+(f"過去 {prior[0]} 回　最高 {prior[1]:,} 点　平均 {prior[2]:,.0f} 点"
                                     if prior[0] else "この条件で初めての記録です"))
        for day, count, best in self.db.execute("""SELECT day,count(*),max(score) FROM rounds
                WHERE layout=? AND course=? AND seconds=? GROUP BY day ORDER BY day DESC LIMIT 3""",key):
            self.past.insert("", "end", values=(day, count, f"{best:,}"))
        for (expected, actual), count in self.round_errors.most_common(3):
            self.error_table.insert("", "end", values=(expected, actual, count))
        if not self.round_errors:
            self.error_table.insert("", "end", values=("ミスなし", "—", 0))
