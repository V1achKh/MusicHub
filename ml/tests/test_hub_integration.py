"""No web requests: verify revision and eligibility around the actual Hub/worker boundary."""
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from hub.app import App


class Persistence(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.a=App(self.temp.name,"disposable",demo=True)
    def tearDown(self):
        self.a.close()
        self.temp.cleanup()
    def test_rating_invalidates_artifact_and_filters_in_baseline(self):
        self.a.build_model("test")
        self.assertIsNotNone(self.a.store.get("active_model"))
        self.a.rating("album","a2",{"value":1})
        self.assertIsNone(self.a.store.get("active_model"))
        self.assertNotIn("a2",[x["album"]["id"] for x in self.a.recommend({"mode":"next","limit":20})["items"]])
    def test_non_ascii_model_exchange_and_seed(self):
        with self.a.store.db() as c:
            c.execute("UPDATE tracks SET artist=?,album=? WHERE album_id='a2'",('Исполнитель','日本語'))
        self.a.rating('album','a2',{'value':5})
        self.a.build_model('fixture')
        items=self.a.recommend({'seed_album_id':'a1','mode':'next','limit':5})['items']
        self.assertTrue(any('локальная пакетная модель' in row['reason'] for row in items))
    def test_erase_mid_build_never_reactivates(self):
        original=subprocess.run
        def delayed(*args,**kwargs):
            result=original(*args,**kwargs)
            self.a.delete_history()
            return result
        with patch("hub.app.subprocess.run",side_effect=delayed):
            with self.assertRaisesRegex(ValueError,"stale"):
                self.a.build_model("test")
        self.assertIsNone(self.a.store.get("active_model"))
    def test_disable_and_enable_mid_build_does_not_restore_stale_personalization(self):
        self.a.history_setting({"enabled":True})
        original=subprocess.run
        def toggled(*args,**kwargs):
            result=original(*args,**kwargs)
            self.a.history_setting({"enabled":False}); self.a.history_setting({"enabled":True})
            return result
        with patch("hub.app.subprocess.run",side_effect=toggled):
            with self.assertRaisesRegex(ValueError,"stale"):
                self.a.build_model("test")
        self.assertIsNone(self.a.store.get("active_model"))


if __name__=="__main__":unittest.main()
