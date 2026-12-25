"""Private, content-addressed uploads. Only accepted media go to the managed directory."""
from __future__ import annotations
import hashlib, json, os, shutil, tempfile, time, unicodedata, uuid
from pathlib import Path
from contextlib import suppress
from threading import RLock, BoundedSemaphore
from ingest.audio import copy_limited, inspect

def name(v,default="",limit=255):
    if v in ("",None):return default
    if not isinstance(v,str) or len(v)>limit or any(ord(c)<32 for c in v):raise ValueError("Invalid text field")
    return " ".join(v.split())
def num(v,lo,hi,default):
    if v is None or v=="":return default
    try:
        if isinstance(v,bool):raise ValueError
        val=int(str(v).split("/")[0])
        if lo<=val<=hi:return val
    except (ValueError,TypeError):pass
    raise ValueError("Invalid numeric metadata")
def cid(p,*values):
    return p+hashlib.sha256(json.dumps([unicodedata.normalize("NFKC",x).casefold() for x in values],ensure_ascii=False).encode()).hexdigest()[:24]

class IngestService:
    def __init__(self,store,data_dir,managed_dir,upload_max_bytes):
        self.store=store;self.stage=Path(data_dir).resolve()/"stage";self.managed=Path(managed_dir).resolve();self.limit=int(upload_max_bytes)
        self.stage.mkdir(mode=0o700,parents=True,exist_ok=True);self.managed.mkdir(parents=True,exist_ok=True)
        self._lock=RLock();self._receivers=BoundedSemaphore(2)
        with store.db() as c:c.execute("""CREATE TABLE IF NOT EXISTS mh_upload(id TEXT PRIMARY KEY,filename TEXT NOT NULL,size INTEGER NOT NULL,status TEXT NOT NULL,sha TEXT,meta TEXT,track_id TEXT,permission TEXT,created REAL NOT NULL)""")
        from ingest.acquire import Acquisitions
        self.acquisitions=Acquisitions(self,Path(data_dir).resolve())
    @property
    def acquisition_enabled(self):return self.acquisitions.enabled
    def _row(self,c,key):
        row=c.execute("SELECT * FROM mh_upload WHERE id=?",(key,)).fetchone()
        if not row:raise KeyError("Unknown upload")
        return row
    def _render(self,r):
        return {"id":r["id"],"filename":r["filename"],"size":r["size"],"status":r["status"],"metadata":json.loads(r["meta"] or "{}"),"sha256":r["sha"],"track_id":r["track_id"]}
    def create(self,b):
        fname=name(b.get("filename"))
        if not fname or fname in (".","..") or any(char in fname for char in ("/","\\",":")):raise ValueError("A plain filename is required")
        size=b.get("size")
        if isinstance(size,bool) or not isinstance(size,int) or not 0<size<=self.limit:raise ValueError("File size outside configured quota")
        key="up_"+uuid.uuid4().hex;now=time.time()
        with self.store.db() as c:
            # Release expired inactive reservations. Do not remove published files.
            stale=c.execute("SELECT id FROM mh_upload WHERE status IN ('created','validated','failed','receiving') AND created<?",(now-86400,)).fetchall()
            for row in stale:
                (self.stage/(row["id"]+".bin")).unlink(missing_ok=True)
                c.execute("UPDATE mh_upload SET status='expired' WHERE id=?",(row["id"],))
            count,used=c.execute("SELECT COUNT(*),coalesce(SUM(size),0) FROM mh_upload WHERE status IN ('created','receiving','validated')").fetchone()
            if count>=64 or used+size>self.limit*4:raise ValueError("Staging quota exceeded; commit or cancel older uploads")
            c.execute("INSERT INTO mh_upload(id,filename,size,status,created) VALUES(?,?,?,'created',?)",(key,fname,size,now))
        return self.get(key)
    def get(self,key):
        with self.store.db() as c:return self._render(self._row(c,key))
    def write(self,key,stream,length):
        if not self._receivers.acquire(blocking=False):raise ValueError("Too many concurrent uploads")
        try:return self._write(key,stream,length)
        finally:self._receivers.release()
    def _write(self,key,stream,length):
        with self.store.db() as c:
            row=self._row(c,key)
            if row["status"]!="created":raise ValueError("Upload state does not accept content")
            if length!=row["size"]:raise ValueError("Content-Length does not match declared size")
            c.execute("UPDATE mh_upload SET status='receiving' WHERE id=?",(key,))
        temp=None;dest=self.stage/(key+".bin")
        try:
            with tempfile.NamedTemporaryFile(dir=self.stage,delete=False) as f:
                temp=Path(f.name);sha=copy_limited(stream,f,self.limit,length)
            meta=inspect(temp)
            with self.store.db() as c:
                if self._row(c,key)["status"]!="receiving":raise ValueError("Upload cancelled")
                os.replace(temp,dest);temp=None
                c.execute("UPDATE mh_upload SET status='validated',sha=?,meta=? WHERE id=?",(sha,json.dumps(meta),key))
        except BaseException:
            with self.store.db() as c:c.execute("UPDATE mh_upload SET status='failed' WHERE id=? AND status='receiving'",(key,))
            raise
        finally:
            if temp:temp.unlink(missing_ok=True)
        return self.get(key)
    def commit(self,key,b):
        with self._lock,self.store.db() as c:
            r=self._row(c,key)
            if r["status"] in ("awaiting_scan","duplicate"):return self._render(r)
            if r["status"]!="validated":raise ValueError("Upload must be validated before commit")
            if r["permission"]:self.acquisitions.assert_permitted(r["permission"])
            meta=json.loads(r["meta"]);tags=meta["tags"]
            src=self.stage/(key+".bin");sha=r["sha"];ext=meta["format"]
            existing=c.execute("SELECT id,local_path FROM tracks WHERE sha256=? AND local_path IS NOT NULL",(sha,)).fetchone()
            if existing and Path(existing["local_path"]).is_file():
                existing_path=Path(existing["local_path"])
                if existing_path.is_symlink() or existing_path.resolve()!=existing_path or not existing_path.is_relative_to(self.managed):raise ValueError("Invalid managed object path")
                with existing_path.open("rb") as f:
                    if existing_path.stat().st_size!=r["size"] or hashlib.file_digest(f,"sha256").hexdigest()!=sha:raise ValueError("Existing managed object changed; refusing to discard staged copy")
                c.execute("UPDATE mh_upload SET status='duplicate',track_id=? WHERE id=?",(existing["id"],key));src.unlink(missing_ok=True);return self._render(self._row(c,key))
            artist=name(b.get("artist"),name(tags.get("artist"),"Unknown artist"));title=name(b.get("title"),name(tags.get("title"),Path(r["filename"]).stem));album=name(b.get("album"),name(tags.get("album"),"Unsorted"))
            genre=name(b.get("genre"),name(tags.get("genre"),""))
            year=num(b.get("year",str(tags.get("date",""))[:4]),1,9999,None);disc=num(b.get("disc",tags.get("disc")),0,65535,1);track=num(b.get("track",tags.get("track")),0,65535,0)
            rd=self.managed/sha[:2]
            if rd.is_symlink() or rd.resolve().parent!=self.managed:raise ValueError("Invalid managed object directory")
            rd.mkdir(mode=0o750,exist_ok=True)
            dest=rd/(sha+"."+ext)
            if dest.is_symlink():raise ValueError("Refusing symbolic link in managed store")
            if dest.exists():
                with dest.open("rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=sha:raise ValueError("Existing managed object hash mismatch; refusing to overwrite")
            else:
                tmp=None
                try:
                    with tempfile.NamedTemporaryFile(dir=rd,delete=False) as f, src.open("rb") as inp:
                        tmp=Path(f.name)
                        if copy_limited(inp,f,self.limit,r["size"],until_eof=True)!=sha:raise ValueError("Staged object changed")
                    os.chmod(tmp,0o640)
                    os.link(tmp,dest)
                finally:
                    if tmp:tmp.unlink(missing_ok=True)
            trackid="upload_"+sha
            record=dict(id=trackid,title=title,artist=artist,artist_id=cid("ar_",artist),album=album,album_id=cid("al_",artist,album),year=year,genre=genre,duration=round(meta["duration"]),disc=disc,track=track,navidrome_id=None,available=0,local_path=str(dest),sha256=sha,cover_art=None)
            self.store.upsert_track(c,record)
            c.execute("UPDATE mh_upload SET status='awaiting_scan',track_id=? WHERE id=?",(trackid,key))
            out=self._render(self._row(c,key))
        src.unlink(missing_ok=True)
        return out
    def cancel(self,key):
        with self._lock,self.store.db() as c:
            r=self._row(c,key)
            if r["status"] in ("awaiting_scan","duplicate"):raise ValueError("Cannot remove published media")
            c.execute("UPDATE mh_upload SET status='cancelled' WHERE id=?",(key,))
            (self.stage/(key+".bin")).unlink(missing_ok=True)
        return {"ok":True,"id":key,"status":"cancelled"}
