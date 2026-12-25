"""Transactional single-owner import coordinator. Nothing is written to Navidrome here."""
from __future__ import annotations
import json
from itertools import groupby
from imports import Index, key_for, normalized, parse, semhash
from imports.parse import digest

VERSION=1
SCHEMA=[
"""CREATE TABLE IF NOT EXISTS im_batch(id TEXT PRIMARY KEY, source TEXT NOT NULL, account TEXT NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS im_row(batch TEXT NOT NULL, rowid_ TEXT NOT NULL, pos INTEGER NOT NULL, ek TEXT NOT NULL, data TEXT NOT NULL, status TEXT NOT NULL, target TEXT, candidates TEXT NOT NULL, manual INTEGER DEFAULT 0, PRIMARY KEY(batch,rowid_))""",
"""CREATE TABLE IF NOT EXISTS im_record(id TEXT PRIMARY KEY,data TEXT NOT NULL,localid TEXT)""",
"""CREATE TABLE IF NOT EXISTS im_source(source TEXT NOT NULL,account TEXT NOT NULL,ek TEXT NOT NULL,record_id TEXT NOT NULL,data TEXT NOT NULL,manual INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(source,account,ek))""",
"""CREATE TABLE IF NOT EXISTS im_playlist(id TEXT PRIMARY KEY,source TEXT NOT NULL,account TEXT NOT NULL,name TEXT NOT NULL,batch TEXT NOT NULL)""",
"""CREATE TABLE IF NOT EXISTS im_entry(playlist TEXT NOT NULL,batch TEXT NOT NULL,position INTEGER NOT NULL,item TEXT NOT NULL,record_id TEXT,PRIMARY KEY(playlist,batch,position))""",
"""CREATE TABLE IF NOT EXISTS im_release_entry(record_id TEXT NOT NULL,edition TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(record_id,edition))""",
"CREATE INDEX IF NOT EXISTS ix_im_record_localid ON im_record(localid)",
"CREATE INDEX IF NOT EXISTS ix_im_source_record ON im_source(record_id)",
"CREATE INDEX IF NOT EXISTS ix_im_row_status ON im_row(batch,status)"
]
def _dump(o):return json.dumps(o,ensure_ascii=False,separators=(",",":"))
def _id(prefix,value):return prefix+digest(value)[:36]
def _base(i):return {k:v for k,v in i.items() if k not in ("position","playlist","playlist_id","external_id")}
def _recid(provider,account,i):
    # Strong evidence yields same identifier regardless of import order; no weak global title fingerprint.
    ids=[i[k] for k in ("mbid","isrc") if i.get(k)]
    if ids:key=[ids,normalized(i['artist']),normalized(i['title']),normalized(i.get('version'))]
    elif i['duration_ms'] and i['album']:key=[normalized(i[k]) for k in ('artist','title','album','version')]+[i['duration_ms']]
    else:key=[provider,account,key_for(i)]
    return _id("ir_",key)
class ImportService:
    def __init__(self,store):
        self.store=store
        with store.db() as c:
            for stmt in SCHEMA:c.execute(stmt)
    def _relink(self,c):
        # Never guess from a title. Auto-link only a previously missing, non-manual
        # recording with unique strong evidence after an independent local catalog scan.
        pending=c.execute("""SELECT r.id,r.data FROM im_record r WHERE r.localid IS NULL AND NOT EXISTS
                         (SELECT 1 FROM im_source s WHERE s.record_id=r.id AND s.manual=1)""").fetchall()
        if not pending:return
        local=Index(dict(r) for r in c.execute("SELECT id,title,artist,album,duration FROM tracks WHERE available=1"))
        for r in pending:
            m=local.lookup(json.loads(r["data"]))
            if m["status"]=="matched":
                c.execute("UPDATE im_record SET localid=? WHERE id=?",(m["track_id"],r["id"]))
    def _index(self,c):
        self._relink(c)
        rows=[dict(r) for r in c.execute("SELECT id,title,artist,album,duration,disc,track FROM tracks")]
        idx=Index(rows)
        for r in c.execute("SELECT id,data,localid FROM im_record"):
            item=json.loads(r["data"])
            # local canonical record and its imported alias count as one candidate
            idx.add({**item,"id":r["localid"] or r["id"]})
        return idx
    def _known(self,c,source,account,ek,i):
        row=c.execute("SELECT s.record_id,s.data,r.localid FROM im_source s LEFT JOIN im_record r ON r.id=s.record_id WHERE source=? AND account=? AND ek=?",(source,account,ek)).fetchone()
        if not row:return None
        tgt=row["localid"] or row["record_id"]
        old=json.loads(row["data"])
        conflict=any(i.get(k) and old.get(k) and normalized(i[k])!=normalized(old[k]) for k in ("title","artist","version","mbid","isrc"))
        return dict(status="ambiguous" if conflict else "matched",track_id=None if conflict else tgt,candidates=[tgt])
    def preview(self,body):
        source=body.get("provider","");account=body.get("source_account_key","default")
        if not isinstance(account,str) or not account.strip() or len(account)>120:raise ValueError("Invalid source account alias")
        if body.get("mode","merge")!="merge":raise ValueError("Only non-destructive merge is supported")
        data=parse(source,body.get("filename",""),body.get("content",""))
        batch=_id("ib_",[source,account,VERSION,semhash(data)])
        with self.store.db() as c:
            existing=c.execute("SELECT * FROM im_batch WHERE id=?",(batch,)).fetchone()
            if existing:return {"batch_id":batch,"status":existing["status"],"summary":json.loads(existing["summary"])}
            idx=self._index(c);seen={};conflicts=set()
            for item in data:
                ek=key_for(item);sig=tuple(normalized(item[k]) for k in ("artist","title","version"))
                if ek in seen and seen[ek]!=sig:conflicts.add(ek)
                seen[ek]=sig
            report=dict(rows=len(data),matched=0,ambiguous=0,unmatched=0)
            for pos,item in enumerate(data):
                ek=key_for(item)
                info=self._known(c,source,account,ek,item) or idx.lookup(item)
                if ek in conflicts:info=dict(status="ambiguous",track_id=None,candidates=[])
                report[info["status"]]+=1
                c.execute("INSERT INTO im_row VALUES(?,?,?,?,?,?,?,?,0)",(batch,str(pos),pos,ek,_dump(item),info["status"],info["track_id"],_dump(info["candidates"])))
            c.execute("INSERT INTO im_batch VALUES(?,?,?,?,?)",(batch,source,account,"preview",_dump(report)))
        return {"batch_id":batch,"status":"preview","summary":report}
    def _batch(self,c,b):
        r=c.execute("SELECT * FROM im_batch WHERE id=?",(b,)).fetchone()
        if not r:raise KeyError("Unknown import batch")
        return r
    def get(self,b):
        with self.store.db() as c:
            r=self._batch(c,b)
            return {"id":b,"batch_id":b,"status":r["status"],"summary":json.loads(r["summary"]),"provider":r["source"]}
    def matches(self,b):
        with self.store.db() as c:
            meta=self._batch(c,b)
            return {"items":[{**json.loads(r["data"]),"id":r["rowid_"],"source":meta["source"],"status":r["status"],"track_id":r["target"],"candidates":json.loads(r["candidates"])} for r in c.execute("SELECT * FROM im_row WHERE batch=? ORDER BY pos",(b,))]}
    def resolve(self,b,item_id,body):
        with self.store.db() as c:
            self._batch(c,b)
            if "track_id" not in body:raise ValueError("track_id required (null = keep as separate version)")
            row=c.execute("SELECT * FROM im_row WHERE batch=? AND rowid_=?",(b,item_id)).fetchone()
            if not row:raise KeyError("Invalid item ID")
            target=body["track_id"]
            if target is not None and not isinstance(target,str):raise ValueError("Invalid target")
            if target and not (c.execute("SELECT 1 FROM tracks WHERE id=?",(target,)).fetchone() or c.execute("SELECT 1 FROM im_record WHERE id=?",(target,)).fetchone()):raise KeyError("Target not found")
            # An external item is the review unit, even if it occurs at multiple positions.
            c.execute("UPDATE im_row SET manual=1,status=?,target=? WHERE batch=? AND ek=?",("matched" if target else "unmatched",target,b,row["ek"]))
            c.execute("UPDATE im_batch SET status='preview' WHERE id=?",(b,))
        return {"ok":True}
    def commit(self,b):
        with self.store.db() as c:
            meta=self._batch(c,b)
            if meta["status"]=="committed":return {"ok":True,"summary":json.loads(meta["summary"])}
            idx=self._index(c);source=meta["source"];account=meta["account"]
            summary=dict(rows=0,matched=0,ambiguous=0,unmatched=0)
            poslists={}
            for r in list(c.execute("SELECT * FROM im_row WHERE batch=? ORDER BY pos",(b,))):
                i=json.loads(r["data"]);ek=r["ek"];target=r["target"];status=r["status"]
                summary["rows"]+=1
                if not r["manual"] and status!="ambiguous":
                    fresh=self._known(c,source,account,ek,i) or idx.lookup(i)
                    target=fresh["track_id"];status=fresh["status"]
                    c.execute("UPDATE im_row SET status=?,target=?,candidates=? WHERE batch=? AND rowid_=?",(status,target,_dump(fresh["candidates"]),b,r["rowid_"]))
                recid=None
                if status!="ambiguous":
                    localid=target if target and c.execute("SELECT 1 FROM tracks WHERE id=?",(target,)).fetchone() else None
                    if localid:
                        prior=c.execute("SELECT id FROM im_record WHERE localid=? ORDER BY id LIMIT 1",(localid,)).fetchone()
                        recid=prior["id"] if prior else "local:"+localid
                    elif target:recid=target
                    else:recid=(_id("distinct_",[source,account,ek]) if r["manual"] else _recid(source,account,i))
                    c.execute("INSERT INTO im_record(id,data,localid) VALUES(?,?,?) ON CONFLICT(id) DO NOTHING",(recid,_dump(_base(i)),localid))
                    c.execute("""INSERT INTO im_source VALUES(?,?,?,?,?,?) ON CONFLICT(source,account,ek) DO UPDATE SET record_id=excluded.record_id,data=excluded.data,manual=MAX(im_source.manual,excluded.manual)""",(source,account,ek,recid,_dump(_base(i)),r["manual"]))
                    edition=tuple(normalized(i.get(k)) for k in ("artist","album","disc","track","version"))
                    if i.get("album"):
                        c.execute("INSERT OR IGNORE INTO im_release_entry(record_id,edition,data) VALUES(?,?,?)",(recid,_dump(edition),_dump({k:i[k] for k in ("artist","album","disc","track","version")})))
                    idx.add({**i,"id":localid or recid})
                summary[status]+=1
                if i["playlist"]:
                    pid=_id("pl_",[source,account,i["playlist_id"]])
                    poslists[pid]=i["playlist"]
                    c.execute("""INSERT INTO im_entry VALUES(?,?,?,?,?) ON CONFLICT(playlist,batch,position) DO UPDATE SET record_id=excluded.record_id,item=excluded.item""",(pid,b,i["position"],_dump(i),recid))
            for pid,name in poslists.items():
                c.execute("INSERT INTO im_playlist VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET batch=excluded.batch,name=excluded.name",(pid,source,account,name,b))
            c.execute("UPDATE im_batch SET status='committed',summary=? WHERE id=?",(_dump(summary),b))
        return {"ok":True,"summary":summary}
    def _items(self,missing):
        with self.store.db() as c:
            self._relink(c)
            editions={}
            for e in c.execute("SELECT record_id,data FROM im_release_entry ORDER BY record_id,edition"):
                editions.setdefault(e["record_id"],[]).append(json.loads(e["data"]))
            rows=c.execute("""SELECT r.*,s.source,s.account,t.available FROM im_record r JOIN im_source s ON r.id=s.record_id LEFT JOIN tracks t ON t.id=r.localid ORDER BY r.id,s.source,s.account""")
            out=[]
            for rid,grp in groupby(rows,key=lambda x:x["id"]):
                g=list(grp);r=g[0];available=bool(r["localid"] and r["available"])
                if missing and available:continue
                meta=json.loads(r["data"]);out.append({**meta,"id":rid,"track_id":r["localid"],"sources":sorted({v["source"] for v in g}),"editions":editions.get(rid,[]),"status":"available" if available else "wishlist"})
            out.sort(key=lambda i:(normalized(i["artist"]),normalized(i["title"]),i["id"]))
            return {"items":out}
    def collection(self):return self._items(False)
    def wishlist(self):return self._items(True)
    def playlists(self):
        with self.store.db() as c:
            return {"items":[dict(r) for r in c.execute("""SELECT p.id,p.name,p.source AS provider,p.batch AS snapshot_id,COUNT(e.position) AS track_count FROM im_playlist p LEFT JOIN im_entry e ON e.playlist=p.id AND e.batch=p.batch GROUP BY p.id ORDER BY p.name,p.id""")]}
    def playlist_tracks(self,id):
        with self.store.db() as c:
            if not c.execute("SELECT 1 FROM im_playlist WHERE id=?",(id,)).fetchone():raise KeyError("Unknown imported playlist")
            rows=c.execute("""SELECT r.localid,t.available FROM im_playlist p JOIN im_entry e ON e.playlist=p.id AND e.batch=p.batch LEFT JOIN im_record r ON r.id=e.record_id LEFT JOIN tracks t ON t.id=r.localid WHERE p.id=? ORDER BY e.position""",(id,)).fetchall()
            if any(not x['localid'] or not x['available'] for x in rows):raise ValueError("Playlist contains unresolved or unavailable recordings; cannot publish a partial list")
            return [x["localid"] for x in rows]
