"""Never guess using names or absent durations alone; retain live/remix editions."""
from __future__ import annotations
from collections import defaultdict
from .parse import normalized
import re
STRONG_ISRC=re.compile(r"^[A-Z]{2}[A-Z0-9]{3}[0-9]{7}$")
STRONG_MBID=re.compile(r"^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$")
def fields(t):
    return (normalized(t.get("artist")),normalized(t.get("title")),normalized(t.get("version")))

class Index:
    def __init__(self,tracks=()):
        self.data={};self.names=defaultdict(set);self.ids=defaultdict(set)
        for t in tracks:self.add(t)
    def add(self,t):
        i=t["id"];self.data[i]=t
        self.names[fields(t)[:2]].add(i)
        for k,r in (("isrc",STRONG_ISRC),("mbid",STRONG_MBID)):
            if r.fullmatch(t.get(k,"") or ""):self.ids[k,t[k]].add(i)
    def lookup(self,item):
        names=fields(item); ids=set(self.names.get(names[:2],()))
        for k,r in (("isrc",STRONG_ISRC),("mbid",STRONG_MBID)):
            if r.fullmatch(item.get(k,"") or ""):ids.update(self.ids.get((k,item[k]),()))
        viable=[];strong=[]
        for i in sorted(ids):
            t=self.data[i]; tn=fields(t)
            if tn != names:continue
            if any(item.get(k) and t.get(k) and item[k]!=t[k] for k in ("isrc","mbid")):continue
            a,b=item.get("duration_ms") or 0,t.get("duration_ms") or int(1000*(t.get("duration") or 0))
            if a and b and abs(a-b)>10000:continue
            viable.append(i)
            verified=any(item.get(k) and item[k]==t.get(k) and r.fullmatch(item[k]) for k,r in (("isrc",STRONG_ISRC),("mbid",STRONG_MBID)))
            same_release=(bool(item.get("album")) and normalized(item["album"])==normalized(t.get("album")))
            if (not a or not b or abs(a-b)<=3000) and (verified or (same_release and a and b and abs(a-b)<=3000)):
                strong.append(i)
        if len(strong)==1 and len(viable)==1: return dict(status="matched",track_id=strong[0],candidates=viable)
        if ids:return dict(status="ambiguous",track_id=None,candidates=sorted(ids)[:50])
        return dict(status="unmatched",track_id=None,candidates=[])
def match(item,tracks):return (tracks if isinstance(tracks,Index) else Index(tracks)).lookup(item)
