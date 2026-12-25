"""Offline unittest for deterministic fixtures, version semantics and reference outputs."""
import json, tempfile, unittest, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent/'common'))
from generate import build, key
class FixtureTests(unittest.TestCase):
    def test_key_only_normalizes_ascii_case_and_outer_space(self):
        self.assertEqual(key(' A ','t','',10),key('a',' T ','',10))
        self.assertNotEqual(key('a','song','live',10),key('a','song','',10))
        self.assertNotEqual(key('a','song','',10),key('a','song','',11))
        self.assertNotEqual(key('A','Я','',10),key('a','я','',10))
    def test_seed_and_golden_reproducibility(self):
        with tempfile.TemporaryDirectory() as td:
            a,b=(build(Path(td)/label,100,26027,32,8,1) for label in ('a','b'))
            self.assertEqual(a,b);self.assertEqual(a['expected']['import'],'130')
            self.assertNotEqual(a['expected']['rank'],'0')
            self.assertEqual(a['expected']['upload'],a['expected']['hash'])
            self.assertTrue(a['explain'])
if __name__=='__main__':unittest.main()
