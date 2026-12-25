"""No remote directory, search resolver, cookies, generic URL field or preapproved provider."""
from __future__ import annotations
import hashlib, json, os, re, subprocess, sys, tempfile, time, threading, uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from .acquire_worker import validate_request

_REQ=("source_id","asset_id","permission_id")
_SAFE=re.compile("[a-zA-Z0-9._-]{1,128}")
def signature(a):
    return hashlib.sha256(json.dumps(a,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
class Acquisitions:
    def __init__(self,svc,root):
        self.svc=svc;self.root=root
        self.gate=threading.BoundedSemaphore(1)
        with svc.store.db() as c:c.execute("""CREATE TABLE IF NOT EXISTS mh_acq(id TEXT PRIMARY KEY,identity TEXT NOT NULL,policy_sig TEXT NOT NULL,status TEXT NOT NULL,expires INTEGER NOT NULL,upload_id TEXT,permission_json TEXT NOT NULL)""")
    @property
    def enabled(self):return os.getenv("MUSICHUB_ACQUISITION_ENABLED","").lower() in ("1","true","yes") and self.manifest.is_file()
    @property
    def manifest(self):return Path(os.getenv("MUSICHUB_ACQUISITION_MANIFEST",str(self.root/"approved-assets.json")))
    def approved(self,identity):
        if not self.enabled:raise PermissionError("Licensed acquisition is disabled; use an official player or add your own file")
        if any(not isinstance(identity.get(k),str) or not _SAFE.fullmatch(identity[k]) for k in _REQ):raise ValueError("Expected reviewed source, asset and permission IDs")
        if self.manifest.stat().st_size>2*1024*1024:raise ValueError("Policy manifest exceeds limit")
        try:manifest=json.loads(self.manifest.read_text())
        except (OSError,ValueError) as err:raise PermissionError("Operator policy unreadable") from err
        if not isinstance(manifest,dict) or manifest.get("schema_version")!=1:raise PermissionError("Unrecognized policy")
        sources=[s for s in manifest.get("sources",[]) if s.get("id")==identity["source_id"] and s.get("enabled") is True]
        assets=[a for a in manifest.get("assets",[]) if all(a.get(k)==identity[k] for k in _REQ)]
        if len(assets)!=1 or len(sources)!=1:raise PermissionError("Missing or ambiguous reviewed permission")
        s,a=sources[0],assets[0];s=dict(s);a=dict(a)
        now=datetime.now(timezone.utc)
        try:
            for obj in (s,a):
                verified=datetime.fromisoformat(obj["verified_at"].replace("Z","+00:00"))
                expires=datetime.fromisoformat(obj["expires_at"].replace("Z","+00:00"))
                if not (verified<=now<expires):raise ValueError
        except (KeyError,ValueError,TypeError,AttributeError) as e:raise PermissionError("Policy expired or unverified") from e
        if s.get("allow_direct_download") is not True or not s.get("terms_url","").startswith("https://") or not s.get("terms_version"):raise PermissionError("File download not authorized by source")
        if a.get("rights") not in {"public-domain","open-license","rights-holder-authorized","owner-controlled"} or a.get("approved") is not True:
            raise PermissionError("Rights must be verified for this precise recording")
        if not all(a.get(k) for k in ("license","evidence","attribution","composition_evidence","recording_evidence")) or not all(k in a.get("permitted_scope",[]) for k in ("download","private-storage")):
            raise PermissionError("Incomplete recording/composition permission and scope")
        if not isinstance(s.get("hosts"),list) or not s["hosts"] or any(not isinstance(x,str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,250}[a-z0-9])?",x) or "*" in x for x in s["hosts"]):raise PermissionError("Need explicit official hostnames")
        validate_request(a.get("file_url",""),s["hosts"])
        if not re.fullmatch("[0-9a-f]{64}",a.get("sha256","")) or type(a.get("size")) is not int or not 1<=a["size"]<=self.svc.limit:raise PermissionError("Reviewed size and digest required")
        return {"source":s,"asset":a}
    def assert_permitted(self,stored):
        p=json.loads(stored);fresh=self.approved(p["identity"])
        if signature(fresh)!=p["signature"]:raise PermissionError("Source terms or asset permission changed")
    def preview(self,b):
        if set(b)-set(_REQ):raise ValueError("Select an approved asset ID; URLs are not accepted")
        identity={k:b.get(k) for k in _REQ}
        policy=self.approved(identity);a=policy["asset"];sig=signature(policy);now=int(time.time())
        id="aq_"+uuid.uuid4().hex;exp=now+600
        safe={"identity":identity,"signature":sig,"license":a["license"],"evidence":a["evidence"],"attribution":a["attribution"],"terms_version":policy["source"]["terms_version"]}
        with self.svc.store.db() as c:c.execute("INSERT INTO mh_acq VALUES(?,?,?,'preview',?,NULL,?)",(id,json.dumps(identity),sig,exp,json.dumps(safe)))
        return {"id":id,"preview_id":id,"status":"preview","expires":exp,"title":a.get("title",""),"artist":a.get("artist",""),"size":a["size"],**safe}
    def get(self,id):
        with self.svc.store.db() as c:
            r=c.execute("SELECT id,status,upload_id,expires FROM mh_acq WHERE id=?",(id,)).fetchone()
            if not r:raise KeyError("Unknown acquisition")
            return dict(r)
    def cancel(self,id):
        with self.svc._lock,self.svc.store.db() as c:
            row=c.execute("SELECT status,upload_id FROM mh_acq WHERE id=?",(id,)).fetchone()
            if not row:raise KeyError("Unknown acquisition")
            if row["upload_id"]:
                up=self.svc._row(c,row["upload_id"])
                if up["status"] in ("awaiting_scan","duplicate"):raise ValueError("Already published; original retained")
                c.execute("UPDATE mh_upload SET status='cancelled' WHERE id=?",(up["id"],))
                (self.svc.stage/(up["id"]+".bin")).unlink(missing_ok=True)
            c.execute("UPDATE mh_acq SET status='cancelled' WHERE id=?",(id,))
        return self.get(id)
    def acquire(self,id,confirm=False):
        if confirm is not True:raise ValueError("Explicit confirmation required")
        if not self.gate.acquire(blocking=False):raise ValueError("Acquisition busy; try again later")
        up=None
        try:
            with self.svc.store.db() as c:
                r=c.execute("SELECT * FROM mh_acq WHERE id=?",(id,)).fetchone()
                if not r:raise KeyError("Unknown acquisition")
                if r["status"]=="validated":return {"id":id,"status":"validated","upload_id":r["upload_id"]}
                if r["status"]!="preview" or r["expires"]<=time.time():raise PermissionError("No active user-confirmed preview")
                self.assert_permitted(r["permission_json"]);policy=self.approved(json.loads(r["identity"]));a=policy["asset"]
                c.execute("UPDATE mh_acq SET status='transferring' WHERE id=?",(id,))
            with tempfile.TemporaryFile(dir=self.svc.stage) as tmp:
                req={"url":a["file_url"],"hosts":policy["source"]["hosts"],"size":a["size"],"sha256":a["sha256"]}
                result=subprocess.run([sys.executable,"-I",str(Path(__file__).with_name("acquire_worker.py"))],input=json.dumps(req).encode(),stdout=tmp,stderr=subprocess.DEVNULL,timeout=95,env={"LANG":"C"},close_fds=True,check=False)
                if result.returncode or tmp.tell()!=a["size"]:raise ValueError("Trusted source did not return the exact permitted file")
                self.assert_permitted(r["permission_json"])
                if self.get(id)["status"]!="transferring":raise ValueError("Transfer was cancelled")
                fn=Path(urlsplit(a["file_url"]).path).name
                up=self.svc.create({"filename":fn,"size":a["size"]})["id"]
                tmp.seek(0);stored=self.svc.write(up,tmp,a["size"])
                if stored["sha256"]!=a["sha256"]:raise ValueError("Content integrity check failed")
                self.assert_permitted(r["permission_json"])
            with self.svc.store.db() as c:
                if c.execute("SELECT status FROM mh_acq WHERE id=?",(id,)).fetchone()[0]!="transferring":raise ValueError("Request cancelled")
                c.execute("UPDATE mh_upload SET permission=? WHERE id=?",(r["permission_json"],up))
                c.execute("UPDATE mh_acq SET status='validated',upload_id=? WHERE id=?",(up,id))
            return {"id":id,"status":"validated","upload_id":up,"next":"review metadata and commit upload explicitly"}
        except BaseException:
            if up:self.svc.cancel(up)
            with self.svc.store.db() as c:c.execute("UPDATE mh_acq SET status='failed' WHERE id=? AND status='transferring'",(id,))
            raise
        finally:self.gate.release()
