import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import Desktop
from sources import SitePause
from store import connect


class UpdateFlow(unittest.TestCase):
    def test_baseline_update_dedup_and_site_pause(self):
        with tempfile.TemporaryDirectory() as folder:
            db=connect(Path(folder)/"test.sqlite")
            root=tk.Tk()
            try:
                ui=Desktop(root,db)
                for query in ("artist one","artist two"):
                    db.execute("INSERT INTO rules(site,kind,query) VALUES('Pixiv','作者',?)",(query,))
                items=[("1","旧作","https://www.pixiv.net/artworks/1")]
                def finish(rule, data, error=None):
                    ui.active=rule
                    ui.results.put((data,error))
                    db.execute("INSERT OR REPLACE INTO sites VALUES('Pixiv',9999999999,'')")
                    ui.poll()
                finish(1,items)
                finish(2,items)
                self.assertIsNone(ui.banner)
                root.iconify()
                root.update()
                items.append(("2","模拟新作","https://www.pixiv.net/artworks/2"))
                import winsound
                with patch("app.winsound.PlaySound",wraps=winsound.PlaySound) as sound:
                    finish(1,items)
                    root.update()
                    self.assertTrue(ui.banner.winfo_ismapped())
                    self.assertTrue(ui.banner.attributes("-topmost"))
                    finish(2,items)
                    finish(1,items)
                    sound.assert_called_once()
                finish(1,[],SitePause("模拟限流",7200))
                self.assertEqual(db.execute("SELECT count(*) FROM history").fetchone()[0],1)
                self.assertEqual(db.execute("SELECT note FROM sites").fetchone()[0],"模拟限流")
                self.assertEqual(db.execute("SELECT failures FROM rules WHERE id=1").fetchone()[0],1)
                db.close()
                db=connect(Path(folder)/"test.sqlite")
                self.assertEqual(db.execute("SELECT count(*) FROM seen").fetchone()[0],4)
            finally:
                root.destroy()
                db.close()


if __name__=="__main__":
    unittest.main()

