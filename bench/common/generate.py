"""Offline, synthetic, deterministic MusicHub corpus. No audio or external services."""
import hashlib, json, random, sqlite3
from pathlib import Path
P=2147483647
SQL=(Path(__file__).parent/'query.sql').read_text().strip()
def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for buf in iter(lambda:f.read(1024*1024),b''): h.update(buf)
    return h.hexdigest()
def norm(s): return s.strip(" ").translate(str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ","abcdefghijklmnopqrstuvwxyz"))
def key(a,t,v,d): return "\x1f".join([norm(a),norm(t),norm(v),str(d)])
def query_args(q): return ('artist:band'+str(q%193),30000+(q*71)%90000, (q%3)*10)
def build(out,n,seed,queries,masks,blob_mib):
    out.mkdir(parents=True,exist_ok=True)
    rng=random.Random(seed)
    db=sqlite3.connect(out/'catalog.sqlite')
    db.executescript((Path(__file__).parent/'schema.sql').read_text())
    rows=[]; overlap=(n*7)//10
    with (out/'tracks.tsv').open('w',encoding='utf-8',newline='') as base,(out/'imports.tsv').open('w',encoding='utf-8',newline='') as imp:
        for i in range(1,n+1):
            a='band'+str(rng.randrange(193)); t=('Луна ☾ '+str(i) if i%7==0 else 'Song '+str(i))
            v=['','Live','Demo','Remix'][i%4]; d=rng.randrange(27000,300000); tag=rng.randrange(1,65536)
            row=(i,a,t,v,d,tag); rows.append(row); base.write('\t'.join(map(str,row))+'\n')
            if i<=overlap: ai,ti=a.upper()+' ', ' '+t.upper() if i%7!=0 else ' '+t
            else: ai,ti=a,'Exclusive '+str(i)
            imp.write('\t'.join(map(str,(i,ai,ti,v,d,tag)))+'\n')
    db.executemany('INSERT INTO records VALUES (?,?,?,?,?,?)',rows)
    db.executemany('INSERT INTO imported(k) VALUES (?)',((key(a,t,v,d),) for i,a,t,v,d,tags in rows))
    db.execute("INSERT INTO search(search) VALUES ('rebuild')"); db.commit()
    calc=0
    for q in range(queries):
        calc=(calc+sum(j*row[0] for j,row in enumerate(db.execute(SQL,query_args(q)),1)))%P
    cold=sum(j*row[0] for j,row in enumerate(db.execute(SQL,query_args(0)),1))%P
    ranks=0
    for q in range(masks):
        mask=(q*7919+2731)&65535
        top=sorted(((16*(tag&mask).bit_count()-(tag^mask).bit_count()+i%17,-i) for i,a,t,v,d,tag in rows),reverse=True)[:3]
        ranks=(ranks+sum(j*(-neg) for j,(_,neg) in enumerate(top,1)))%P
    plan=list(db.execute('EXPLAIN QUERY PLAN '+SQL,query_args(0))); db.close()
    with (out/'blob.bin').open('wb') as f:
        block=bytes(range(256))*4096
        for i in range(blob_mib): f.write(block)
    manifest={'n':n,'seed':seed,'queries':queries,'masks':masks,'blob_mib':blob_mib,
              'fixture_sqlite_version':sqlite3.sqlite_version,'explain':plan,
              'fixture_sha256':{f.name:sha(f) for f in out.iterdir() if f.is_file()},
              'expected':{'search':str(calc),'cold-search':str(cold),'upload':sha(out/'blob.bin'),'import':str(n+n-overlap),'rank':str(ranks),'hash':sha(out/'blob.bin')}}
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    return manifest
