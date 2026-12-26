import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from ml import worker as w

ROOT=Path(__file__).resolve().parents[2]
FIX=ROOT/"ml"/"examples"/"snapshot.json"
NOW="2026-01-02T00:00:00Z"
THEN="2026-01-01T00:00:00Z"
NEXT="2026-01-03T00:00:00Z"
A="00000000-0000-4000-8000-000000000001"
B="00000000-0000-4000-8000-000000000002"
C="00000000-0000-4000-8000-000000000003"


class Rank(unittest.TestCase):
    def setUp(self): self.s=w.read(FIX)
    def test_from_seed(self):
        r=w.build(self.s)
        self.assertEqual(r["playable"][0]["album_id"],"next")
        self.assertIn("Общие жанры",r["playable"][0]["reason"])
        self.assertEqual([x["album_id"] for x in r["discovery"]],["external"])
        self.assertEqual(r["coverage"]["eligible_albums"],4)
    def test_one_candidate_per_artist(self):
        self.s["albums"].append(dict(self.s["albums"][1],id="second"))
        rows=w.build(self.s)["playable"]
        self.assertEqual(len(set(x["artist_id"] for x in rows)),len(rows))
    def test_all_methods_and_modes(self):
        for m in w.STYLES:
            r=w.build(self.s,k=1,method=m)
            self.assertEqual(len(r["playable"]),1)
            self.assertEqual(len(r["discovery"]),1)
            self.assertTrue(all(0<=row["score"]<=1 for row in r["playable"]+r["discovery"]))
    def test_provenance(self):
        self.s["albums"][1]["source"]="spotify"
        self.s["albums"][2]["may_train"]=False
        self.s["ratings"].append({"entity_kind":"artist","entity_id":"d","stars":1,"source":"yandex","at":THEN})
        r=w.build(self.s)
        self.assertEqual(r["playable"],[])
        self.assertEqual(r["coverage"]["excluded_catalog_source"],2)
        self.assertEqual(r["coverage"]["excluded_feedback_source"],1)
        self.assertEqual(len(r["discovery"]),1)
    def test_opt_out_and_repeat(self):
        event=dict(id="same",album_id="next",kind="completed",source="user",at=THEN)
        self.s["events"]=[event,event]
        self.assertEqual(w.build(self.s)["coverage"]["accepted_event_ids"],0)
        self.s["history_opt_in"]=True
        self.assertEqual(w.build(self.s)["coverage"]["accepted_event_ids"],1)
    def test_unknown_untagged(self):
        self.s["albums"]=[dict(id="x",artist_id="y",source="local",playable=True)]
        r=w.build(self.s)["playable"][0]
        self.assertEqual(r["score"],0); self.assertIn("мало данных",r["reason"])
    def test_explicit_latest_not_future(self):
        self.s["ratings"]+=[dict(album_id="next",stars=1,source="user",at=THEN),dict(album_id="next",stars=5,source="user",at=NEXT)]
        self.assertNotIn("next",[r["album_id"] for r in w.build(self.s)["playable"]])
        self.s["ratings"].append(dict(album_id="next",stars=None,source="user",at=NOW))
        self.assertIn("next",[r["album_id"] for r in w.build(self.s)["playable"]])
    def test_negative_artist_and_future_catalog(self):
        self.s["ratings"]+=[dict(entity_kind="artist",entity_id="b",reaction="dislike",source="user",at=THEN)]
        self.s["albums"][2]["known_at"]=NEXT
        self.assertEqual(w.build(self.s)["playable"],[])
    def test_bad_input(self):
        for snapshot in [dict(self.s,schema_version=2),dict(self.s,as_of="2026-01-01"),dict(self.s,albums=self.s["albums"]*2)]:
            with self.assertRaises(ValueError): w.build(snapshot)
    def test_invariant_order(self):
        old=w.build(self.s)["playable"]
        self.s["albums"].reverse(); self.assertEqual(old,w.build(self.s)["playable"])
    def test_external_signal_never_implicit(self):
        self.s["history_opt_in"]=True
        self.s["events"]=[dict(kind="completed",source="spotify",id="z",album_id="next",at=THEN)]
        r=w.build(self.s);self.assertEqual(r["coverage"]["accepted_event_ids"],0)
        self.assertEqual(r["coverage"]["excluded_event_source"],1)
    def test_artist_and_track(self):
        self.s["tracks"]=[dict(id="t",album_id="seed",source="user")]
        self.s["ratings"]=[dict(entity_kind="track",entity_id="t",stars=5,source="user",at=THEN)]
        self.assertEqual(w.build(self.s)["playable"][0]["album_id"],"next")
    def test_explicit_seed(self):
        self.s["ratings"]=[]; seed=w.build(self.s,seed_album="next")
        self.assertNotIn("next",[r["album_id"] for r in seed["playable"]])
        with self.assertRaises(ValueError):w.build(self.s,seed_album="not-allowed")
    def test_future_or_invalid_prior(self):
        prior=dict(schema_version=1,source="listenbrainz_public_cc0",license="CC0-1.0",as_of=NEXT)
        with self.assertRaises(ValueError): w.build(self.s,prior=prior)
        with self.assertRaises(ValueError): w.build(self.s,prior=dict(prior,source="lastfm"))


class Integration(unittest.TestCase):
    def test_cli_build_and_atomic(self):
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)/"artifact.json"
            cmd=[sys.executable,str(ROOT/"ml"/"worker.py"),"build",str(FIX),str(output)]
            subprocess.run(cmd,check=True)
            data=w.read(output);self.assertEqual(data["playable"][0]["album_id"],"next")
            broken=Path(d)/"bad.json";broken.write_text("{}")
            cmd[-2]=str(broken)
            self.assertNotEqual(subprocess.run(cmd,capture_output=True).returncode,0)
            self.assertEqual(w.read(output),data)
    def test_replay(self):
        b=ROOT/"ml"/"examples"/"replay.json"
        report=w.evaluate(b,3)
        self.assertEqual(report["metrics"]["playable/hybrid"]["hit_at_k"],1)
        self.assertIn("genre_diversity_at_k",report["metrics"]["playable/genre"])
        case=w.read(b)["cases"][0];case["snapshot"]=str(FIX)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"bundle.json"
            w.save(p,{"schema_version":1,"cases":[dict(case,feedback="dislike")]})
            negative=w.evaluate(p,3)["metrics"]["playable/hybrid"]
            self.assertEqual(negative["negative_cases"],1)
            self.assertEqual(negative["negative_exposure_at_k"],1)
            self.assertIsNone(negative["hit_at_k"])
            for bad in [dict(case,chosen_at=THEN),dict(case,source="yandex")]:
                w.save(p,{"schema_version":1,"cases":[bad]})
                with self.assertRaises(ValueError):w.evaluate(p,3)
    def test_optional_als(self):
        try: import numpy
        except ImportError: self.skipTest("NumPy optional")
        neighbors,pop=w.als_neighbors({"u1":{A:4,B:2},"u2":{A:3,B:2},"u3":{C:2}},2,20)
        self.assertNotIn(A,[b for b,_ in neighbors[A]])
        self.assertEqual(neighbors[A][0][0],B); self.assertEqual(pop[B],2)
        self.assertEqual((neighbors,pop),w.als_neighbors({"u1":{A:4,B:2},"u2":{A:3,B:2},"u3":{C:2}},2,20))

    def test_prior(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"listens.jsonl"
            rows=[dict(listener_id="private-demo",artist_mbids=[A],listened_at=THEN),dict(listener_id="private-demo",artist_mbids=[B],listened_at=THEN),
                  dict(user_name="other",track_metadata={"mbid_mapping":{"artist_mbids":[A]}},listened_at=THEN),
                  dict(listener_id="private-demo",artist_mbids=[C],listened_at=NEXT)]
            p.write_text("".join(json.dumps(x)+"\n" for x in rows))
            man=dict(source="listenbrainz_public_cc0",license="CC0-1.0",may_train=True,sha256=hashlib.sha256(p.read_bytes()).hexdigest())
            prior=w.make_prior(p,man,NOW)
            self.assertNotIn("private-demo",json.dumps(prior));self.assertNotIn(C,prior["popularity"])
            self.assertEqual(prior["n_mapped_train"],3);self.assertEqual(prior["neighbors"][A][0][0],B)
            s=w.read(FIX);s["albums"][0]["artist_mbid"]=A;s["albums"][1]["artist_mbid"]=B
            self.assertIn("открытых",w.build(s,prior=prior)["playable"][0]["reason"])
            with self.assertRaises(ValueError):w.make_prior(p,dict(man,license="unknown"),NOW)
            with self.assertRaises(ValueError):w.make_prior(p,dict(man,sha256="0"*64),NOW)


if __name__=="__main__": unittest.main()
