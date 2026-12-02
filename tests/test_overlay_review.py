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
                with sqlite3.connect(folder/"key-usage.sqlite3") as other:
                    other.execute("UPDATE counts SET hits=hits+2")
                other.close()
                self.assertEqual(db.lifetime_hits(db.db.execute("PRAGMA data_version").fetchone()[0]),6)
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
                with patch.object(coach.user,"GetAsyncKeyState",return_value=32768):
                    ui.coach.display(100)
                    self.assertTrue(ui.coach.click.get())
                    ui.coach.display(101.01)
                    self.assertFalse(ui.coach.click.get())
                ui.coach.changed()
                self.assertEqual(list(folder.glob("display-*.tmp")),[])
            finally:
                ui.close_panels()
                db.release()
                db.db.close()
                root.destroy()


if __name__ == "__main__":
    unittest.main()
