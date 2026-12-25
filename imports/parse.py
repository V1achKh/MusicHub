"""Metadata-only import. No URLs are resolved and no remote credentials are used."""
from __future__ import annotations
import csv, hashlib, io, json, re, unicodedata

MAX_BYTES=16*1024*1024
MAX_ROWS=100_000

def normalized(s):
    return " ".join(unicodedata.normalize("NFKC", str(s or "")).casefold().replace("’","'").split())

def digest(v):
    return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def semhash(items):
    # Sets have no order. Positions in a playlist are part of the semantically hashed row.
    return digest(sorted({digest(i) for i in items}))

def key_for(i):
    return i.get("external_id") or ("fp:"+digest([normalized(i.get(k)) for k in ("artist","title","album","version","duration_ms","disc","track")]))

def _txt(v,maxlen=512):
    if isinstance(v,dict):
        v=v.get("name") or v.get("title") or ""
    if isinstance(v,list):
        v=", ".join(_txt(x) for x in v)
    v=str(v or "").strip()
    if len(v)>maxlen or any(ord(c)<32 and c not in "\r\n\t" for c in v):
        raise ValueError("Invalid metadata text or field too long")
    return " ".join(v.split())

def _number(v,limit):
    if v in ("",None): return 0
    try:
        n=int(v)
        if isinstance(v,bool) or n<0 or n>limit: raise ValueError
        return n
    except (ValueError,TypeError,OverflowError):
        raise ValueError("Invalid numeric metadata") from None

def _item(row,playlist="",pid="",position=None):
    if not isinstance(row,dict): raise ValueError("Each track must be an object")
    if isinstance(row.get("track"),dict):
        row={**row,**row["track"]}
    elif isinstance(row.get("track"),str) and not row.get("title"):
        row={**row,"title":row["track"]}
    row={normalized(k):v for k,v in row.items()}
    def pick(*names):
        return next((row[n] for n in names if row.get(n) not in (None,"")),None)
    title=_txt(pick("title","name","trackname","track name","track_name"))
    artist=_txt(pick("artist","artists","artistname","artist name(s)","artist name","artist_name"))
    if not title or not artist: raise ValueError("Track must include title and artist")
    ext=_txt(pick("external_id","id","uri","trackuri","provider_id","track uri","track_id","spotify_track_uri"))
    if ext.startswith("spotify:track:"): ext=ext.split(":",2)[2]
    version=_txt(pick("version"))
    p=_txt(pick("playlist","playlist_name") or playlist)
    pi=_txt(pick("playlist_id") or pid or p)
    tracknum=pick("track_no","tracknumber","track number","track_number")
    if tracknum is None and isinstance(row.get("track"),(int,float)): tracknum=row["track"]
    return dict(title=title,artist=artist,album=_txt(pick("album","albumname","album name","album_name")),
                external_id=ext,version=version,duration_ms=_number(pick("duration_ms","duration ms","track duration (ms)"),86400000),
                track=_number(tracknum,65535),disc=_number(pick("disc","disc_no","discnumber","disc_number"),65535),
                isrc=_txt(pick("isrc"),64).upper().replace("-",""),mbid=_txt(pick("mbid","recording_mbid"),100).lower(),
                playlist=p,playlist_id=pi,position=position)

def _json(payload):
    rows=[]
    def ingest(items,p="",pi=""):
        if not isinstance(items,list):raise ValueError("tracks/items must be a list")
        for index,row in enumerate(items):
            if len(rows)>=MAX_ROWS:raise ValueError("Too many import rows")
            rows.append(_item(row,p,pi,index if p else None))
    if isinstance(payload,list):ingest(payload)
    elif isinstance(payload,dict):
        consumed=False
        if "tracks" in payload: ingest(payload["tracks"]); consumed=True
        if "items" in payload:ingest(payload["items"],_txt(payload.get("name") or "Playlist"),_txt(payload.get("id")));consumed=True
        if "playlists" in payload:
            if not isinstance(payload["playlists"],list):raise ValueError("playlists must be a list")
            for n,p in enumerate(payload["playlists"]):
                if not isinstance(p,dict):raise ValueError("Invalid playlist")
                name=_txt(p.get("name") or p.get("title") or f"Playlist {n+1}")
                # No stable provider ID: disambiguate same-name lists in a single export by ordinal.
                pi=_txt(p.get("id") or p.get("uri") or f"{name}#{n+1}")
                ingest(p.get("items",p.get("tracks")),name,pi)
            consumed=True
        if not consumed: raise ValueError("Unsupported export shape. Supply tracks/items/playlists or normalized CSV.")
    else: raise ValueError("Expected object or list of tracks")
    return rows

def parse(provider,filename,content):
    if provider not in ("spotify","yandex","csv"):raise ValueError("Unknown metadata source")
    if isinstance(content,bytes):content=content.decode("utf-8-sig")
    if not isinstance(content,str) or len(content.encode("utf-8"))>MAX_BYTES:raise ValueError("Import size exceeds limit")
    content=content.lstrip("\ufeff")
    if not isinstance(filename,str) or len(filename)>512:raise ValueError("Invalid metadata filename")
    filename=filename.lower()
    if filename.endswith(".json"):return _json(json.loads(content))
    if not filename.endswith(".csv"):raise ValueError("Only UTF-8 CSV and JSON files are supported (extract archives locally)")
    try: dialect=csv.Sniffer().sniff(content[:5000],delimiters=",;\t")
    except csv.Error:dialect=csv.excel
    reader=csv.DictReader(io.StringIO(content),dialect=dialect)
    if not reader.fieldnames or len(reader.fieldnames)>100:raise ValueError("Invalid CSV header")
    rows=[];positions={}
    for row in reader:
        if len(rows)>=MAX_ROWS:raise ValueError("Too many rows")
        if None in row: raise ValueError("Excess CSV columns")
        i=_item(row)
        if i["playlist"]:
            key=i["playlist_id"]
            i["position"]=positions.get(key,0);positions[key]=i["position"]+1
        rows.append(i)
    return rows
