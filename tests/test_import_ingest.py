"""Offline behavior checks: synthetic metadata, silence, test-only policy; no external I/O."""
import io,json,sqlite3,tempfile,unittest,wave,os,socket,subprocess,hashlib
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
from imports import parse, Index
from hub.imports import ImportService
from hub.ingest import IngestService
from hub.store import Store
from ingest.acquire_worker import approved_addresses, validate_request
class TinyStore:
    def __init__(self):
        self.c=sqlite3.connect(":memory:");self.c.row_factory=sqlite3.Row
        self.c.execute("CREATE TABLE tracks(id TEXT PRIMARY KEY,title,artist,artist_id,album,album_id,year,genre,duration,disc,track,navidrome_id,available,local_path,sha256,cover_art)")
    @contextmanager
    def db(self):
        with self.c:yield self.c
    def upsert_track(self,c,t):
        cols=list(t);c.execute(f"INSERT INTO tracks ({','.join(cols)}) VALUES ({','.join('?'*len(cols))}) ON CONFLICT(id) DO UPDATE SET available=excluded.available",[t[k] for k in cols])
def silent_wav():
    f=io.BytesIO()
    with wave.open(f,"wb") as w:w.setparams((1,2,8000,0,"NONE",""));w.writeframes(bytes(16000))
    return f.getvalue()
class ImportTests(unittest.TestCase):
    def setUp(self):
        self.root=tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.ds=Store(Path(self.root.name)/'test.sqlite3')
        self.s=ImportService(self.ds)
    def batch(self,p,items):
        return self.s.preview(dict(provider=p,source_account_key="home",filename="library.json",content=json.dumps(items)))
    def test_native_spotify_shapes(self):
        rows=parse("spotify","Playlist1.json",json.dumps({"playlists":[{"name":"P","items":[{"track":{"trackName":"X","artistName":"Y","albumName":"Z","trackUri":"spotify:track:abc"}}]}]}))
        self.assertEqual((rows[0]["external_id"],rows[0]["playlist"],rows[0]["position"]),("abc","P",0))
    def test_csv_nonlatin_duration(self):
        i=parse("yandex","example.csv","title;artist;duration_ms\nТест;Робот;200000")[0];self.assertEqual(i["duration_ms"],200000)
    def test_source_order_reimport(self):
        i={"title":"Test","artist":"Example","album":"Fixture","duration_ms":133000}
        b1=self.batch("spotify",[dict(i,id="s-3")]);self.s.commit(b1["batch_id"])
        b2=self.batch("yandex",[dict(i,id="y-3")]);self.s.commit(b2["batch_id"])
        self.assertEqual(self.batch("spotify",[dict(i,id="s-3")])["batch_id"],b1["batch_id"])
        r=self.s.wishlist()["items"];self.assertEqual(len(r),1);self.assertEqual(r[0]["sources"],["spotify","yandex"])
    def test_unknown_durations_need_review(self):
        i={"title":"Test","artist":"Artist"}
        self.s.commit(self.batch("spotify",[dict(i,id="s")])["batch_id"])
        b=self.batch("yandex",[dict(i,id="y")])["batch_id"]
        self.assertEqual(self.s.matches(b)["items"][0]["status"],"ambiguous");self.s.commit(b)
        self.assertEqual(len(self.s.collection()["items"]),1)
        self.s.resolve(b,"0",{"track_id":None});self.s.commit(b);self.assertEqual(len(self.s.collection()["items"]),2)
    def test_playlist_positions_and_repeated_entries(self):
        with self.ds.db() as c:self.ds.upsert_track(c,dict(id="t",title="Test",artist="A",album="B",duration=43,available=1))
        i={"id":"ext","title":"Test","artist":"A","album":"B","duration_ms":43000}
        b=self.batch("spotify",{"playlists":[{"name":"P","items":[i,i]}]});self.s.commit(b["batch_id"])
        playlist=self.s.playlists()["items"][0];self.assertEqual(self.s.playlist_tracks(playlist["id"]),["t","t"]);self.assertEqual(self.s.wishlist()["items"],[])
    def test_invalid_export_does_not_create_batch(self):
        with self.assertRaises(ValueError):self.batch("spotify",[dict(title="")])
        with self.ds.read() as c:self.assertEqual(0,c.execute("SELECT COUNT(*) FROM im_batch").fetchone()[0])
    def test_live_and_studio_not_merged(self):
        r=Index([{"id":"a","artist":"A","title":"T (Live)","duration":12}]).lookup({"artist":"A","title":"T","duration_ms":12000});self.assertIsNone(r["track_id"])
class IngestTests(unittest.TestCase):
    def setUp(self):
        self.ds=TinyStore();self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.s=IngestService(self.ds,self.root,self.root/"managed",2_000_000)
    def tearDown(self):self.ds.c.close();self.temp.cleanup()
    def put(self,blob):
        job=self.s.create(dict(filename="test.wav",size=len(blob)))
        return self.s.write(job["id"],io.BytesIO(blob),len(blob))
    def test_publish_exact_file_once(self):
        a,b=self.put(silent_wav()),self.put(silent_wav());self.assertEqual(a["status"],"validated")
        done=self.s.commit(a["id"],{"title":"Test","artist":"Test maker"});d2=self.s.commit(b["id"],{"title":"Duplicate"})
        self.assertEqual(done["status"],"awaiting_scan");self.assertEqual(d2["status"],"duplicate");self.assertEqual(done["track_id"],d2["track_id"])
        f=list((self.root/"managed").rglob("*.wav"));self.assertEqual(len(f),1);self.assertEqual(f[0].read_bytes(),silent_wav())
    def test_db_failure_does_not_destroy_staging_and_retry_commits_once(self):
        up=self.put(silent_wav())
        with patch.object(self.ds,"upsert_track",side_effect=RuntimeError("test transaction abort")):
            with self.assertRaises(RuntimeError):self.s.commit(up["id"],{})
        self.assertEqual(self.s.get(up["id"])["status"],"validated")
        self.assertEqual(self.ds.c.execute("SELECT COUNT(*) FROM tracks").fetchone()[0],0)
        final=self.s.commit(up["id"],{});self.assertEqual(final["status"],"awaiting_scan")
        self.assertEqual(len(list((self.root/"managed").rglob("*.wav"))),1)
    def test_changed_dedup_destination_does_not_discard_staging(self):
        blob=silent_wav()
        self.s.commit(self.put(blob)["id"],{})
        path=next((self.root/"managed").rglob("*.wav"))
        path.write_bytes(b"fixture for an interrupted disk restore")
        later=self.put(blob)
        with self.assertRaises(ValueError):self.s.commit(later["id"],{})
        self.assertEqual(self.s.get(later["id"])["status"],"validated")
    def test_quarantine_reject_and_quota(self):
        with self.assertRaises(ValueError):self.put(b"not audio")
        with self.assertRaises(ValueError):self.s.create({"filename":"../a.wav","size":20})
        with self.assertRaises(ValueError):self.s.create({"filename":"a.wav","size":3000000})
        self.assertFalse(any((self.root/"managed").iterdir()))
    def test_cancel_before_commit(self):
        a=self.put(silent_wav());self.s.cancel(a["id"])
        with self.assertRaises(ValueError):self.s.commit(a["id"],{})
    def test_deny_network_by_default(self):
        with patch.dict(os.environ,{"MUSICHUB_ACQUISITION_ENABLED":"0"}):
            with self.assertRaises(PermissionError):self.s.acquisitions.preview({"source_id":"s","asset_id":"a","permission_id":"p"})
        with self.assertRaises(ValueError):self.s.acquisitions.preview({"url":"https://example.invalid/a.wav"})
    def test_reviewed_asset_and_revocation_offline(self):
        blob=silent_wav(); policy=json.loads((Path(__file__).parents[1]/"ingest/policy.example.json").read_text())
        for record in [*policy["sources"],*policy["assets"]]:
            record.update(verified_at="2020-01-01T00:00:00Z",expires_at="2099-01-01T00:00:00Z")
        policy["sources"][0].update(enabled=True,allow_direct_download=True)
        a=policy["assets"][0];a.update(approved=True,size=len(blob),sha256=hashlib.sha256(blob).hexdigest())
        manifest=self.root/"approved-assets.json";manifest.write_text(json.dumps(policy))
        realrun=subprocess.run
        def isolated(*args,**kwargs):
            if args[0][-1].endswith("acquire_worker.py"):
                kwargs["stdout"].write(blob)
                return subprocess.CompletedProcess(args[0],0)
            return realrun(*args,**kwargs)
        with patch.dict(os.environ,{"MUSICHUB_ACQUISITION_ENABLED":"1","MUSICHUB_ACQUISITION_MANIFEST":str(manifest)}):
            preview=self.s.acquisitions.preview({k:a[k] for k in ("source_id","asset_id","permission_id")})
            with self.assertRaises(ValueError):self.s.acquisitions.acquire(preview["id"],False)
            with patch("subprocess.run",side_effect=isolated):ready=self.s.acquisitions.acquire(preview["id"],True)
            self.assertEqual(self.s.get(ready["upload_id"])["status"],"validated")
            self.assertEqual(self.s.acquisitions.acquire(preview["id"],True)["upload_id"],ready["upload_id"])
            a.update(approved=False);manifest.write_text(json.dumps(policy))
            with self.assertRaises(PermissionError):self.s.commit(ready["upload_id"],{})
            self.assertFalse(any((self.root/"managed").iterdir()))
    def test_never_connect_to_private_address(self):
        with patch("socket.getaddrinfo",return_value=[(socket.AF_INET,socket.SOCK_STREAM,6,"",("127.0.0.1",443))]):
            with self.assertRaises(ValueError):approved_addresses("example.invalid")
        for u in ("http://example.invalid/f.wav","https://example.invalid/f.m3u8","https://user@example.invalid/f.wav"):
            with self.assertRaises(ValueError):validate_request(u,["example.invalid"])
if __name__=="__main__":unittest.main()
