#!/usr/bin/env python3
"""Offline, single-owner recommendation worker. Python 3.10+, no network or SQL writes."""
import argparse
import collections
import datetime as dt
import hashlib
import itertools
import json
import math
import os
import pathlib
import tempfile
import uuid

SCHEMA = 1
VERSION = "local-recs/1.0"
ALBUM_SOURCES = {"local", "user", "navidrome", "musicbrainz_core", "synthetic"}
PERSONAL_SOURCES = {"user", "local", "hub", "synthetic"}
STYLES = ("baseline", "genre", "tfidf", "hybrid", "popularity", "random")


def utc(x):
    if not isinstance(x, str):
        raise ValueError("UTC timestamp required")
    t = dt.datetime.fromisoformat(x.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("timestamps need timezone")
    return t.astimezone(dt.timezone.utc)


def idstr(x):
    if not isinstance(x, (str, int)) or not str(x).strip():
        raise ValueError("nonempty ID required")
    return str(x)


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".model-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def checked(snapshot):
    if snapshot.get("schema_version") != SCHEMA or "snapshot_id" not in snapshot:
        raise ValueError("unsupported snapshot schema or missing snapshot_id")
    idstr(snapshot["snapshot_id"])
    utc(snapshot["as_of"])
    for key in ("albums", "ratings", "events", "tracks"):
        if not isinstance(snapshot.get(key, []), list):
            raise ValueError(f"{key} must be a list")


def tags(a):
    vals = a.get("genres") or []
    if not isinstance(vals, list):
        raise ValueError("genres must be an array")
    return frozenset(t.strip().casefold() for t in vals if isinstance(t, str) and t.strip())


def pick_year(a):
    y = a.get("year")
    return y if type(y) is int and 1 <= y <= 9999 else None


def source_ok(r, allowed):
    return r.get("source") in allowed and r.get("may_train", True) is True


def weighted(pairs):
    valid = [(w, v) for w, v in pairs if v is not None]
    return sum(w*v for w,v in valid)/sum(w for w,_ in valid) if valid else 0.


def unit(vector):
    n = math.sqrt(sum(x*x for x in vector.values()))
    return {k:v/n for k,v in vector.items()} if n else {}


def dot(v,w):
    if len(v)>len(w):
        v,w=w,v
    return sum(x*w.get(i,0.) for i,x in v.items())


def tie(seed,key):
    return hashlib.blake2b(f"{seed}:{key}".encode(),digest_size=8).hexdigest()


def build(snapshot, k=3, seed_album=None, method="hybrid", prior=None, seed=7):
    """Project one frozen snapshot into ranked, diverse album candidates, no network."""
    checked(snapshot)
    if not 1<=k<=100 or method not in STYLES:
        raise ValueError("k must be 1..100 and method known")
    cutoff=utc(snapshot["as_of"]); counts=collections.Counter(); albums={}
    for row in snapshot.get("albums", []):
        if not source_ok(row,ALBUM_SOURCES):
            counts["excluded_catalog_source"]+=1; continue
        if row.get("known_at") and utc(row["known_at"])>cutoff:
            continue
        a=dict(row); i=idstr(a["id"]); artist=idstr(a["artist_id"])
        if i in albums:
            raise ValueError("duplicate canonical album_id")
        if type(a.get("playable")) is not bool:
            raise ValueError("playable must be boolean")
        a.update(id=i,artist_id=artist,genres=tags(a),year=pick_year(a))
        albums[i]=a
    tracks={idstr(t["id"]):idstr(t["album_id"]) for t in snapshot.get("tracks",[]) if source_ok(t,ALBUM_SOURCES)}
    latest={}
    for index,r in enumerate(snapshot.get("ratings",[])):
        if not source_ok(r,PERSONAL_SOURCES):
            counts["excluded_feedback_source"]+=1; continue
        at=utc(r["at"])
        if at>cutoff: continue
        kind=r.get("entity_kind","album")
        if kind not in {"artist","album","track"}: continue
        target=idstr(r.get("entity_id",r.get(kind+"_id")))
        stars=r.get("stars"); reaction=r.get("reaction")
        if stars is not None and (type(stars) is not int or stars not in range(1,6)):
            raise ValueError("stars must be null or integer in 1..5")
        if reaction not in {None,"none","like","dislike"}:
            raise ValueError("invalid reaction")
        key=(kind,target)
        # One current opinion. Explicit reactions take precedence in a row.
        val=(1 if reaction=="like" else -1) if reaction in {"like","dislike"} else (stars-3)/2 if stars else None
        version=int(r.get("version",0))
        if key not in latest or (at,version,index)>latest[key][:3]: latest[key]=(at,version,index,val)
    votes={kind:{} for kind in ("album","artist","track")}
    for (kind,target),(_,__,___,v) in latest.items():
        if v is not None: votes[kind][target]=v
    per_album=collections.defaultdict(list)
    for t,v in votes["track"].items():
        if t in tracks: per_album[tracks[t]].append(v)
    # A track preference is not an album rating. Used only weakly for profile learning.
    positive={a: min(1.,sum(max(0.,x) for x in vv)/len(vv))*.25 for a,vv in per_album.items()}
    for a,v in votes["album"].items(): positive[a]=max(0.,v)
    excluded_a={str(x) for x in snapshot.get("completed_album_ids",[])}
    excluded_r={str(x) for x in snapshot.get("completed_artist_ids",[])}
    implicit=collections.Counter(); popularity=collections.Counter(); ids=set()
    for e in snapshot.get("events",[]):
        if snapshot.get("history_opt_in") is not True: break
        if not source_ok(e,PERSONAL_SOURCES):
            counts["excluded_event_source"]+=1; continue
        if utc(e["at"])>cutoff: continue
        eid=idstr(e["id"])
        if eid in ids: continue
        ids.add(eid); aid=str(e.get("album_id",""))
        if aid not in albums: continue
        # These are verified/aggregated hub events, not inferred heartbeat timestamps.
        if e.get("kind") in {"chosen","completed","replay"}:
            implicit[aid]+={"chosen":.15,"completed":.08,"replay":.04}[e["kind"]]
            popularity[albums[aid]['artist_id']]+=1
        elif e.get("kind")=="skip" and e.get("manual") is True and e.get("uninterrupted") is True and type(e.get("played_ms")) is int and 0<=e["played_ms"]<20000:
            implicit[aid]-=.03
    if seed_album is not None:
        seed_album=str(seed_album)
        if seed_album not in albums: raise ValueError("seed album absent or excluded by source policy")
        positive[seed_album]=1.; excluded_a.add(seed_album)
    df=collections.Counter(g for a in albums.values() for g in a["genres"])
    def vec(a):
        return unit({g:math.log((1+len(albums))/(1+df[g]))+1 for g in a["genres"]})
    pref=collections.Counter(); pref_genres=collections.Counter(); years=[]
    source_artists=collections.Counter()
    for i,a in albums.items():
        v=max(0.,min(1.,positive.get(i,0.)+.4*max(0,votes["artist"].get(a["artist_id"],0.))+min(.15,max(0.,implicit[i]))))
        if v<=0 or votes["album"].get(i,0)<0 or votes["artist"].get(a["artist_id"],0)<0: continue
        for g,w in vec(a).items(): pref[g]+=v*w
        for g in a["genres"]: pref_genres[g]+=v
        if a["year"]: years.append((v,a["year"]))
        mb=a.get("artist_mbid")
        if mb: source_artists[mb]=max(source_artists[mb],v)
    pref=unit(pref); year0=weighted(years) if years else None
    denom=sum(pref_genres.values())
    top_genres={g for g,v in pref_genres.most_common(8) if v>=max(.01,denom*.03)}
    pn={}; pop={}
    if prior is not None:
        if prior.get("schema_version")!=1 or prior.get("source")!="listenbrainz_public_cc0" or prior.get("license")!="CC0-1.0":
            raise ValueError("invalid prior policy")
        if utc(prior["as_of"])>cutoff: raise ValueError("future prior not eligible")
        pop=prior["popularity"]
        for mb,v in source_artists.items():
            for n,s in prior["neighbors"].get(mb,[]):
                pn[n]=max(pn.get(n,0.),v*float(s))
    high=max((pop if prior is not None else popularity).values(),default=1)
    groups={"playable":[],"discovery":[]}
    for i,a in albums.items():
        artist=a["artist_id"]; mb=a.get("artist_mbid")
        if i in excluded_a or artist in excluded_r or votes["album"].get(i,0)<0 or votes["artist"].get(artist,0)<0: continue
        shared=sorted(a["genres"]&top_genres); j=len(shared)/len(a["genres"]|top_genres) if a["genres"] and top_genres else None
        y=max(0.,1.-abs(a["year"]-year0)/20.) if a["year"] and year0 is not None else None
        explicit=votes["album"].get(i,votes["artist"].get(artist))
        explicit=(explicit+1)/2 if explicit is not None else None
        weak=max(0.,min(1.,.5+implicit[i])) if implicit[i] else None
        base=weighted([(.4,j),(.15,y),(.30,explicit),(.15,weak)])
        cos=max(0.,dot(pref,vec(a))) if pref and a["genres"] else None
        prior_score=pn.get(mb)
        if method=="baseline": score=base
        elif method=="genre": score=j or 0.
        elif method=="tfidf": score=cos or 0.
        elif method=="popularity":
            count=pop.get(mb,0) if prior is not None else popularity[artist]
            score=math.log1p(count)/math.log1p(max(1,high))
        elif method=="random": score=int(tie(seed,i),16)/2**64
        else: score=weighted([(.60,base if any(x is not None for x in (j,y,explicit,weak)) else None),(.15,cos),(.25,prior_score)])
        reasons=[]
        if shared: reasons.append("Общие жанры: "+", ".join(shared[:3]))
        if explicit is not None: reasons.append("Ваша оценка")
        if prior_score: reasons.append("Связь исполнителей в открытых прослушиваниях")
        if y and y>.5: reasons.append("Близкие годы релизов")
        if weak is not None: reasons.append("Локальная история по согласию")
        if method=="random": reasons=["Случайный контроль"]
        if method=="popularity": reasons=["Популярность в разрешённой выборке" if count else "Нет данных о популярности"]
        g="playable" if a["playable"] else "discovery"
        groups[g].append({"album_id":i,"artist_id":artist,"score":round(score,8),"reason":"; ".join(reasons) or "Знакомство: мало данных","source":a["source"],"playable":a["playable"]})
    for g,rows in groups.items():
        rows.sort(key=lambda r:(-r["score"],tie(seed,r["album_id"]),r["album_id"]))
        artists=set(); chosen=[]
        for r in rows:
            if r["artist_id"] not in artists:
                chosen.append(r); artists.add(r["artist_id"])
                if len(chosen)==k: break
        groups[g]=chosen
    fingerprint=hashlib.sha256(json.dumps(snapshot,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    return {"schema_version":1,"model_version":VERSION,"snapshot_id":snapshot["snapshot_id"],"snapshot_sha256":fingerprint,"as_of":snapshot["as_of"],"generated_at":dt.datetime.now(dt.timezone.utc).isoformat(),"algorithm":method,"seed":seed,"k":k,"coverage":{"eligible_albums":len(albums),"albums_with_artist_mbid":sum(bool(a.get("artist_mbid")) for a in albums.values()),"accepted_event_ids":len(ids),**counts},**groups}


def canonical_mbid(val):
    try:
        u=uuid.UUID(str(val))
        return str(u) if u.int else None
    except (ValueError,TypeError):
        return None


def als_neighbors(listeners, k, cap, seed=7, factors=12, steps=4):
    """Optional CPU implicit-feedback ALS. Exact neighbors only within a bounded catalog."""
    try:
        import numpy as np
    except ImportError as err:
        raise ValueError("optional ALS requires NumPy; use ItemKNN without dependencies") from err
    names=sorted({a for cnt in listeners.values() for a in cnt})
    if not names or not listeners: return {},{}
    if len(names)>2500 or len(listeners)>10000: raise ValueError("ALS home profile: select at most 2500 artists and 10000 listeners")
    idx={a:i for i,a in enumerate(names)}; by_user=[]; by_artist=[[] for _ in names]; pop=collections.Counter()
    for u,cnt in enumerate(listeners.values()):
        row=[]
        for a,v in sorted(cnt.items(),key=lambda x:(-x[1],x[0]))[:cap]:
            i=idx[a]; confidence=1+10*math.log1p(min(v,20))
            row.append((i,confidence));by_artist[i].append((u,confidence));pop[a]+=1
        by_user.append(row)
    rng=np.random.default_rng(seed); dim=min(factors,len(names),len(by_user))
    Y=rng.normal(0,.1,(len(names),dim)); reg=.1
    def update(rows,V):
        gram=V.T@V+reg*np.eye(dim); W=np.zeros((len(rows),dim))
        for i,row in enumerate(rows):
            if not row: continue
            ids,cs=zip(*row); B=V[list(ids)]; c=np.asarray(cs)
            W[i]=np.linalg.solve(gram+B.T@((c-1)[:,None]*B),B.T@c)
        return W
    for _ in range(steps):
        X=update(by_user,Y);Y=update(by_artist,X)
    ns=np.linalg.norm(Y,axis=1)
    D=Y/np.where(ns>0,ns,1)[:,None]; out={}
    for i,a in enumerate(names):
        sims=D@D[i]; order=np.argsort(-sims,kind="stable")
        out[a]=[[names[j],round(float(min(1.,sims[j])),8)] for j in order if j!=i and sims[j]>0][:k]
    return out,dict(pop)


def make_prior(listens_path, manifest, as_of, k=25, cap=32, algorithm="itemknn", seed=7):
    """Bounded artist ItemKNN over trusted local ListenBrainz CC0 samples, never audio."""
    if not (manifest.get("source")=="listenbrainz_public_cc0" and manifest.get("license")=="CC0-1.0" and manifest.get("may_train") is True):
        raise ValueError("confirmed ListenBrainz CC0 manifest required")
    if k not in range(1,101) or cap not in range(2,129): raise ValueError("bounded k/cap required")
    cutoff=utc(as_of); digest=hashlib.sha256()
    with open(listens_path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): digest.update(chunk)
    if manifest.get("sha256")!=digest.hexdigest(): raise ValueError("dataset checksum mismatch")
    # Use only an approved bounded subset, not an entire unbounded dump. No raw listener IDs in output.
    by_listener=collections.defaultdict(collections.Counter); total=mapped=0
    with open(listens_path,encoding="utf-8") as f:
        for line in f:
            if not line.strip(): continue
            total+=1
            if total>250000: raise ValueError("select at most 250000 rows for the home prior")
            row=json.loads(line); t=row.get("listened_at")
            moment=dt.datetime.fromtimestamp(t,dt.timezone.utc) if type(t) in (float,int) else utc(t)
            if moment>cutoff: continue
            who=row.get("listener_id",row.get("user_name"))
            if not who: continue
            meta=row.get("track_metadata") or {}; mapping=meta.get("mbid_mapping") or {}; info=meta.get("additional_info") or {}
            mbids=row.get("artist_mbids") or mapping.get("artist_mbids") or info.get("artist_mbids") or []
            if not isinstance(mbids,list): continue
            mbids={m for s in mbids if (m:=canonical_mbid(s))}
            if not mbids: continue
            mapped+=1
            private_key=hashlib.sha256(str(who).encode()).digest()
            for a in mbids: by_listener[private_key][a]+=1
    if algorithm not in {"itemknn","als"}: raise ValueError("unknown prior algorithm")
    if algorithm=="als":
        neighbors,pop=als_neighbors(by_listener,k,cap,seed)
        return {"schema_version":1,"model":"artist-implicit-als-v1","source":"listenbrainz_public_cc0","license":"CC0-1.0","as_of":as_of,"sha256":digest.hexdigest(),"n_rows":total,"n_mapped_train":mapped,"n_listeners":len(by_listener),"max_artists_per_listener":cap,"k":k,"seed":seed,"steps":4,"max_factors":12,"alpha":10,"regularization":.1,"neighbors":neighbors,"popularity":pop}
    norm=collections.Counter(); joint=collections.Counter(); popular=collections.Counter()
    for cnt in by_listener.values():
        # Truncate each public listener to a fixed number of artists: memory is sparse, no N^2 of all tracks.
        nz=sorted(cnt.items(),key=lambda x:(-x[1],x[0]))[:cap]
        weight={a:math.log1p(min(v,20)) for a,v in nz}
        for a,w in weight.items(): norm[a]+=w*w;popular[a]+=1
        for a,b in itertools.combinations(sorted(weight),2): joint[a,b]+=weight[a]*weight[b]
    neighbors=collections.defaultdict(list)
    for (a,b),v in joint.items():
        score=round(v/math.sqrt(norm[a]*norm[b]),8)
        neighbors[a].append([b,score]);neighbors[b].append([a,score])
    return {"schema_version":1,"model":"artist-itemknn/logcount-cosine-v1","source":"listenbrainz_public_cc0","license":"CC0-1.0","as_of":as_of,"sha256":digest.hexdigest(),"n_rows":total,"n_mapped_train":mapped,"n_listeners":len(by_listener),"max_artists_per_listener":cap,"k":k,"neighbors":{a:sorted(vv,key=lambda x:(-x[1],x[0]))[:k] for a,vv in neighbors.items()},"popularity":dict(popular)}


def evaluate(bundle_path, k, prior=None):
    """Evaluate only recorded frozen snapshots against the next future deliberate choice."""
    cfg=read(bundle_path); root=pathlib.Path(bundle_path).parent
    if cfg.get("schema_version")!=1: raise ValueError("unsupported evaluation bundle")
    cases=cfg.get("cases",[])
    if not cases: raise ValueError("no decided next-album choices")
    previous=None; rowmetrics=collections.defaultdict(list); seen=collections.defaultdict(set)
    diversity=collections.defaultdict(list); rejected=collections.defaultdict(list)
    artists=collections.defaultdict(set); universe=collections.defaultdict(set); unmapped=collections.Counter()
    for case in cases:
        snapshot=read(root / case["snapshot"]); checked(snapshot)
        t=utc(snapshot["as_of"]); chosen_at=utc(case["chosen_at"]); mode=case["mode"]
        if mode not in {"playable","discovery"} or chosen_at<=t or previous is not None and t<previous:
            raise ValueError("disjoint chronological cases required: snapshot < next choice <= next snapshot")
        previous=chosen_at
        if not source_ok(case,PERSONAL_SOURCES): raise ValueError("test labels must be consented local choices")
        action=case.get('feedback','selected')
        if action not in ('selected','completed','like','skip','dislike'):
            raise ValueError('Unknown evaluation feedback')
        chosen=idstr(case["album_id"])
        allowed={str(a["id"]) for a in snapshot.get("albums",[]) if source_ok(a,ALBUM_SOURCES) and a.get("playable") is (mode=="playable") and (not a.get("known_at") or utc(a["known_at"])<=t)}
        universe[mode].update(allowed)
        genres={str(a['id']):tags(a) for a in snapshot['albums'] if str(a['id']) in allowed}
        if chosen not in allowed: unmapped[mode]+=1
        for method in STYLES:
            ranked=build(snapshot,k,case.get("seed_album"),method,prior)[mode]
            ids=[a["album_id"] for a in ranked]; key=f"{mode}/{method}"
            seen[key].update(ids); artists[key].update(a["artist_id"] for a in ranked)
            rank=ids.index(chosen)+1 if chosen in ids else None
            if action in ('skip','dislike'):
                rejected[key].append(bool(rank))
            else:
                rowmetrics[key].append((int(rank is not None),1/math.log2(1+rank) if rank else 0))
            distances=[1-len(a&b)/len(a|b) for a,b in itertools.combinations((genres[i] for i in ids if genres[i]),2)]
            if distances:diversity[key].append(sum(distances)/len(distances))
    metrics={}
    for key in sorted(seen):
        rows=rowmetrics[key]
        metrics[key]={"n":len(rows),"hit_at_k":sum(v for v,_ in rows)/len(rows) if rows else None,
            "ndcg_at_k":sum(v for _,v in rows)/len(rows) if rows else None,
            "catalog_coverage":len(seen[key])/max(1,len(universe[key.split('/')[0]])),"distinct_artists":len(artists[key]),
            "genre_diversity_at_k":sum(diversity[key])/len(diversity[key]) if diversity[key] else None,
            "diversity_cases":len(diversity[key]),"negative_cases":len(rejected[key]),
            "negative_exposure_at_k":sum(rejected[key])/len(rejected[key]) if rejected[key] else None}
    return {"schema_version":1,"k":k,"cases":len(cases),"unmapped_targets":dict(unmapped),"metrics":metrics}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__); sub=p.add_subparsers(dest="command",required=True)
    b=sub.add_parser("build",help="rank from an immutable single-owner JSON snapshot");b.add_argument("snapshot");b.add_argument("output");b.add_argument("--k",type=int,default=3);b.add_argument("--seed-album");b.add_argument("--method",choices=STYLES,default="hybrid");b.add_argument("--prior");b.add_argument("--seed",type=int,default=7)
    e=sub.add_parser("evaluate",help="chronological replay on stored snapshots and labelled choices");e.add_argument("bundle");e.add_argument("output");e.add_argument("--k",type=int,default=3);e.add_argument("--prior")
    l=sub.add_parser("prior",help="aggregate a local CC0 ListenBrainz sample");l.add_argument("listens");l.add_argument("manifest");l.add_argument("output");l.add_argument("--as-of",required=True);l.add_argument("--k",type=int,default=25);l.add_argument("--cap",type=int,default=32);l.add_argument("--algorithm",choices=("itemknn","als"),default="itemknn");l.add_argument("--seed",type=int,default=7)
    a=p.parse_args(argv)
    try:
        if a.command=="build": out=build(read(a.snapshot),a.k,a.seed_album,a.method,read(a.prior) if a.prior else None,a.seed)
        elif a.command=="prior": out=make_prior(a.listens,read(a.manifest),a.as_of,a.k,a.cap,a.algorithm,a.seed)
        else: out=evaluate(a.bundle,a.k,read(a.prior) if a.prior else None)
        save(a.output,out)
    except (OSError,ValueError,KeyError,TypeError) as err:
        p.exit(2, "worker refused input: "+str(err)+"\n")
    return 0


if __name__=="__main__":
    raise SystemExit(main())
