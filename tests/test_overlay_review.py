import os
import sqlite3
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "desktop" / "windows"))
import app
import coach


class OverlayRegression(unittest.TestCase):
    def test_session(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            folder = Path(directory) / "LiNEA40-Overlay"
            folder.mkdir()
            (folder / "display.json").write_text('{"fade": "bad", "top": []}')
            root = tk.Tk()
            ui = app.Overlay(root)
            db = ui.usage
            try:
                root.update()
                self.assertFalse(ui.coach.fade.get())
                db.select_layout(ui.model)
                ui.live = True
                b = ui.model["layers"][0][1].index("lt 4 BACKSPACE")
                now = time.monotonic()
                for kind, value in [("keys_sample",0),("keys",(1,now)),("keys",(0,now+.1)),
                                    ("keys_sample",0),("keys",(1<<b,now+.3)),("keys_sample",1<<b)]:
                    app.events.put((kind,value))
                ui.poll()
                self.assertEqual(ui.coach.combo,1)
                app.events.put(("keys",(0,now+.4)))
                ui.poll()
                self.assertEqual(ui.coach.combo,0)
                self.assertEqual(db.db.execute("SELECT hits FROM corrections").fetchone(),(1,))
                self.assertEqual(db.last_tap,now+.3)
                self.assertEqual(db.lifetime_hits(db.db.execute("PRAGMA data_version").fetchone()[0]),2)
                # A mismatch establishes a new baseline without fabricating a recorded key.
                app.events.put(("keys_sample",4))
                ui.poll()
                self.assertIsNone(db.last_tap)
                self.assertEqual(db.previous,4)
                self.assertEqual(ui.diagnostics.mismatches,1)
                for event in [("layer_event",(5,now+1)), ("keys",(5,now+1.95)),
                              ("keys",(4,now+2)), ("keys",(6,now+2.2))]:
                    app.events.put(event)
                ui.poll()
                self.assertEqual(db.db.execute("SELECT layer,pos,samples,total_ms,pauses FROM first_keys").fetchall(),
                                 [(2,0,1,950,1)])
                ui.inertia.stamp = 12
                app.events.put(("key_status","別プロファイル待機"))
                app.events.put(("mask",5))
                ui.poll()
                self.assertFalse(ui.live)
                self.assertEqual(ui.pressed,0)
                self.assertIsNone(ui.inertia.stamp)
                self.assertFalse(ui.flash_until)
                app.events.put(("key_status","対応"))
                app.events.put(("mask",1))
                ui.poll()
                self.assertTrue(ui.live)
                with sqlite3.connect(folder/"key-usage.sqlite3") as other:
                    other.execute("UPDATE counts SET hits=hits+2")
                other.close()
                self.assertEqual(db.lifetime_hits(db.db.execute("PRAGMA data_version").fetchone()[0]),12)
                for event in [("keys_sample",0),("resolved",(1,b,0)),("layer_event",(17,now+3)),
                              ("resolved",(2,b,0)),("layer_event",(17,now+3.1)),
                              ("layer_event",(1,now+3.2)),("resolved",(3,4,0)),("resolved",(3,255,0))]:
                    app.events.put(event)
                ui.poll()
                self.assertEqual(db.db.execute("SELECT kind,idx,hits FROM actions WHERE kind>0 OR idx=4 ORDER BY kind").fetchall(),
                                 [(0,4,1),(1,b,1),(2,b,1),(3,4,1)])
                ui.coach.strike(now+5,True)
                ui.coach.update_wave(now+15)
                self.assertEqual(ui.coach.combo,0)
                ui.coach.strike(now+16,True)
                ui.coach.strike(now+27,True)
                self.assertEqual(ui.coach.combo,1)
                ui.open_stats()
                root.update_idletasks()
                s = ui.stats_window
                for view,label in [("レイヤー使用","Backspace"),("コンボ"," + ")]:
                    s.view.set(view)
                    s.draw()
                    self.assertTrue(any(label in s.canvas.itemcget(i,"text") for i in s.canvas.find_all() if s.canvas.type(i)=="text"))
                ui.close_panels()
                ui.toggle_trainer()
                ui.trainer.start()
                current = ui.trainer
                ui.open_stats()
                ui.open_stats()
                self.assertIs(ui.trainer,current)
                self.assertIsNotNone(current.started)
                ui.open_stats()
                current.end_round()
                ui.open_stats()
                root.update()
                self.assertTrue(current.scores.winfo_ismapped())
                ui.close_panels()
                count = len(ui.canvas._tclCommands)
                for _ in range(80):
                    ui.draw()
                self.assertEqual(len(ui.canvas._tclCommands),count)
                ui.coach.click.set(True)
                ui.settings.pack(before=ui.canvas)
                root.update_idletasks()
                ui.coach.display(95)
                self.assertFalse(ui.coach.recovery_hint.winfo_manager())
                ui.settings.pack_forget()
                ui.coach.mode.set(ui.coach.modes[1])
                with patch.object(coach.user,"GetAsyncKeyState",return_value=0):
                    ui.coach.display(96)
                    root.update_idletasks()
                    self.assertTrue(ui.coach.recovery_hint.winfo_ismapped())
                    self.assertIn("Ctrl + Alt + F8",ui.coach.recovery_hint.cget("text"))
                    self.assertFalse(ui.coach.hidden)
                    ui.coach.display(100)
                    self.assertTrue(ui.coach.hidden)
                with patch.object(coach.user,"GetAsyncKeyState",return_value=32768):
                    ui.coach.display(100)
                    self.assertTrue(ui.coach.click.get())
                    ui.coach.display(101.01)
                    self.assertFalse(ui.coach.click.get())
                    self.assertFalse(ui.coach.recovery_hint.winfo_manager())
                    self.assertFalse(ui.coach.hidden)
                ui.coach.changed()
                ui.diagnostics.sample(550)
                ui.diagnostics.flush(float("inf"))
                log = next((folder/"diagnostics").glob("*.log")).read_text("utf-8")
                self.assertIn("550 ms",log)
                self.assertIn("別プロファイル待機",log)
                self.assertEqual(list(folder.glob("display-*.tmp")),[])
            finally:
                ui.close_panels()
                db.release()
                db.db.close()
                root.destroy()

    def test_effects_without_recording_and_pet_restart(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            root = tk.Tk()
            ui = app.Overlay(root)
            try:
                db = ui.usage.db
                ui.live = True
                ui.recording.set(False)
                ui.toggle_recording()
                ui.show_keys.set(False)
                ui.toggle_keys()
                self.assertTrue(app.preferences()[0])
                for scene in ("ブロック崩し", "お掃除", "波形"):
                    ui.coach.effect.set(scene)
                    ui.coach.select_effect()
                    app.events.put(("keys_sample", 0))
                    for _ in range(12):
                        for mask in (1, 0):
                            app.events.put(("keys", (mask, time.monotonic())))
                    ui.poll()
                    self.assertEqual(ui.coach.scene_hits, 12)
                    self.assertTrue(ui.coach.wave.find_all())
                self.assertEqual(db.execute("SELECT count(*) FROM counts").fetchone()[0], 0)
                db.execute("UPDATE growth SET hidden_ms=6000000")
                ui.coach.species.set("塊根植物")
                ui.coach.changed()
                ui.coach.tick()
                self.assertEqual(ui.coach.pet_state, ("塊根植物", 0))
                db.execute("UPDATE growth SET hidden_ms=hidden_ms+5000000")
                ui.coach.next_update = 0
                ui.coach.tick()
                self.assertEqual(ui.coach.pet_state, ("塊根植物", 3))
                with patch.object(coach.messagebox, "askyesno", return_value=True):
                    ui.coach.restart_pet()
                self.assertEqual(ui.coach.pet_state, ("塊根植物", 0))
                self.assertEqual(db.execute("SELECT hidden_ms FROM growth").fetchone()[0], 11000000)
                self.assertEqual(app.ttk.Style(root).lookup("Treeview","fieldbackground"), "#282d36")
            finally:
                root.update_idletasks()
                for timer in root.tk.splitlist(root.tk.call("after", "info")):
                    root.after_cancel(timer)
                ui.usage.release()
                ui.usage.db.close()
                root.destroy()


class PracticeDistance(unittest.TestCase):
    def test_pointer_round_trip_and_training(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, LOCALAPPDATA=directory):
            root = tk.Tk()
            ui = app.Overlay(root)
            try:
                usage = ui.usage
                usage.select_layout(ui.model)
                for mask in (0, 1<<7, 0):
                    usage.observe(mask,0,True)
                usage.pointer_sample((10,10))
                usage.pointer_sample((40,10))
                usage.observe(1,0,True)
                usage.observe(0,0,True)
                usage.observe(1<<8,0,True)
                self.assertEqual(usage.db.execute("SELECT sum(trips) FROM mouse_trips").fetchone(),(1,))
                ui.toggle_trainer()
                t = ui.trainer
                self.assertTrue(t.catalog["記号・数字レイヤー道場"])
                self.assertTrue(t.catalog["親指タップとMod-Tap"])
                t.start()
                now = time.monotonic()
                for i,mask in enumerate((0,1,0,1<<7,0,1)):
                    t.hand_sample(mask,True,now+i*.1)
                self.assertEqual((t.left_hits,t.right_hits,t.alternations,t.transitions),(2,1,2,2))
                t.target = "test"
                t.entry.insert("1.0","tx")
                t.edited()
                t.end_round()
                self.assertTrue(t.trend_rows)
                self.assertEqual(t.weak_exercises()[0][0],"苦手な連続入力「te」")
                ui.open_stats()
                s = ui.stats_window
                s.view.set("移動距離")
                s.layer.current(2)  # Distance always includes the entire keyboard.
                for source in (0,2,3):
                    usage.db.execute("INSERT OR REPLACE INTO rhythm VALUES (?,?,?,?,?,?,?)",
                                     (usage.layout,"2099-01-01",source,0,1,1,900))
                s.view.set("迷い時間")
                s.timing.current(1)
                s.draw()
                self.assertEqual(s.layer.get(),"Base以外")
                def labels():
                    return [s.canvas.itemcget(i,"text") for i in s.canvas.find_all() if s.canvas.type(i)=="text"]
                for source in (2,3):
                    self.assertIn(app.layer_name(ui.model['layers'][source][0])+" · "+s.key_label(ui.model,source,0),labels())
                self.assertFalse(any(l.startswith("Base ·") for l in labels()))
                s.layer.current(1)
                s.draw()
                self.assertTrue(any(l.startswith("Base ·") for l in labels()))
                s.view.set("移動距離")
                s.draw()
                s.layer.current(2)
                s.mouse_cm.set(30)
                s.save_distance()
                root.update_idletasks()
                self.assertTrue(any("0.60 m" in s.canvas.itemcget(item,"text") for item in s.canvas.find_all()
                                    if s.canvas.type(item)=="text"))
            finally:
                ui.close_panels()
                ui.usage.release()
                ui.usage.db.close()
                root.update_idletasks()
                for timer in root.tk.splitlist(root.tk.call("after","info")):
                    root.after_cancel(timer)
                root.destroy()

if __name__ == "__main__":
    unittest.main()
