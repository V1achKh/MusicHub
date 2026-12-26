import base64, json, sqlite3, threading, time, unicodedata, re, hashlib, uuid
from contextlib import contextmanager
from pathlib import Path
from imports import normalized

TRACK_COLUMNS = ('id','title','artist','artist_id','album','album_id','year','genre','duration','disc','track','navidrome_id','available','local_path','sha256','cover_art')
ALBUMS_SQL = """SELECT t.album_id id,t.album title,t.artist,t.artist_id,MIN(t.year) year,t.genre,
    COUNT(*) track_count,SUM(t.available) available_count,p.status progress,r.value rating
    FROM tracks t LEFT JOIN progress p ON t.album_id=p.album_id
    LEFT JOIN ratings r ON r.entity_kind='album' AND r.entity_id=t.album_id"""
SCHEMA = '''
CREATE TABLE IF NOT EXISTS tracks(id TEXT PRIMARY KEY,title TEXT NOT NULL,artist TEXT,artist_id TEXT,album TEXT,album_id TEXT,year INTEGER,genre TEXT,duration INTEGER,disc INTEGER,track INTEGER,navidrome_id TEXT,available INTEGER NOT NULL DEFAULT 1,local_path TEXT,sha256 TEXT,cover_art TEXT,missing_count INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS tracks_remote ON tracks(navidrome_id) WHERE navidrome_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS tracks_album ON tracks(album_id,disc,track,id);
CREATE INDEX IF NOT EXISTS tracks_artist ON tracks(artist_id,year,album_id);
CREATE INDEX IF NOT EXISTS tracks_exact ON tracks(title,artist,album);
CREATE INDEX IF NOT EXISTS tracks_genre ON tracks(genre);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ratings(entity_kind TEXT NOT NULL,entity_id TEXT NOT NULL,value INTEGER CHECK(value IS NULL OR value BETWEEN 1 AND 5),reaction TEXT NOT NULL CHECK(reaction IN ('like','dislike','none')),updated_at TEXT NOT NULL,PRIMARY KEY(entity_kind,entity_id));
CREATE TABLE IF NOT EXISTS progress(album_id TEXT PRIMARY KEY,status TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS playback_events(event_id TEXT PRIMARY KEY,session_id TEXT NOT NULL,sequence INTEGER NOT NULL,track_id TEXT NOT NULL,event_type TEXT NOT NULL,position_ms INTEGER,duration_ms INTEGER,played_delta_ms INTEGER NOT NULL DEFAULT 0,client_recorded_at TEXT,context TEXT,received_at TEXT, UNIQUE(session_id,sequence));
CREATE TABLE IF NOT EXISTS recommendations(id TEXT PRIMARY KEY,seed_album_id TEXT,created TEXT,items TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recommendation_feedback(id TEXT PRIMARY KEY,run_id TEXT NOT NULL,album_id TEXT NOT NULL,action TEXT NOT NULL,updated_at TEXT NOT NULL,UNIQUE(run_id,album_id,action));
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,kind TEXT NOT NULL,status TEXT NOT NULL,details TEXT NOT NULL,result TEXT,error TEXT,progress INTEGER NOT NULL DEFAULT 0,job_key TEXT UNIQUE,created TEXT NOT NULL,updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_stage(run_id TEXT NOT NULL,remote_id TEXT NOT NULL,payload TEXT NOT NULL,PRIMARY KEY(run_id,remote_id));
CREATE TABLE IF NOT EXISTS external_wishlist(id TEXT PRIMARY KEY,source TEXT NOT NULL,provider_id TEXT NOT NULL,title TEXT,artist TEXT,album TEXT,official_url TEXT,created TEXT,UNIQUE(source,provider_id));
CREATE TABLE IF NOT EXISTS managed_playlists(id TEXT PRIMARY KEY,remote_id TEXT,track_ids TEXT NOT NULL,remote_name TEXT,job_id TEXT,created TEXT NOT NULL);
'''

def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
def norm(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold().strip()
def stable(*pieces):
    return hashlib.sha256('\x1f'.join(map(str,pieces)).encode()).hexdigest()[:24]
def escaped_like(value):
    return '%'+str(value).replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'

def encode_cursor(offset, sig):
    return base64.urlsafe_b64encode(json.dumps([offset,sig]).encode()).decode().rstrip('=')
def decode_cursor(cursor,sig):
    if not cursor: return 0
    try:
        x,y=json.loads(base64.urlsafe_b64decode(cursor+'='*(-len(cursor)%4)))
        if y != sig or not isinstance(x,int) or x<0 or x>10_000_000: raise ValueError()
        return x
    except Exception: raise ValueError('Invalid or stale cursor') from None

class Store:
    def __init__(self,path):
        self.path=Path(path);self.path.parent.mkdir(parents=True,exist_ok=True)
        self.lock=threading.RLock()
        with self.db() as c:
            c.executescript(SCHEMA)
            self.fts=False
            try:
                c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS tracks_fts USING fts5(title,artist,album,genre,content='tracks',content_rowid='rowid',tokenize='unicode61')")
                c.executescript('''
                CREATE TRIGGER IF NOT EXISTS tracks_ai AFTER INSERT ON tracks BEGIN INSERT INTO tracks_fts(rowid,title,artist,album,genre) VALUES(new.rowid,new.title,new.artist,new.album,new.genre); END;
                CREATE TRIGGER IF NOT EXISTS tracks_ad AFTER DELETE ON tracks BEGIN INSERT INTO tracks_fts(tracks_fts,rowid,title,artist,album,genre) VALUES('delete',old.rowid,old.title,old.artist,old.album,old.genre); END;
                CREATE TRIGGER IF NOT EXISTS tracks_au AFTER UPDATE OF title,artist,album,genre ON tracks BEGIN INSERT INTO tracks_fts(tracks_fts,rowid,title,artist,album,genre) VALUES('delete',old.rowid,old.title,old.artist,old.album,old.genre); INSERT INTO tracks_fts(rowid,title,artist,album,genre) VALUES(new.rowid,new.title,new.artist,new.album,new.genre); END;
                ''')
                self.fts=True
                if not c.execute("SELECT 1 FROM settings WHERE key='fts_ready'").fetchone():
                    c.execute("INSERT INTO tracks_fts(tracks_fts) VALUES('rebuild')")
                    c.execute("INSERT OR REPLACE INTO settings VALUES('fts_ready','true')")
            except sqlite3.OperationalError:
                pass
        self.set('catalog_version', self.get('catalog_version','0'))
    @contextmanager
    def db(self):
        with self.lock:
            c=self._connect()
            try:
                c.execute('PRAGMA foreign_keys=ON');c.execute('PRAGMA busy_timeout=10000');c.execute('PRAGMA journal_mode=WAL')
                yield c
                c.commit()
            except BaseException:
                c.rollback();raise
            finally:c.close()
    def _connect(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        c.create_function('mh_normalize',1,normalized,deterministic=True)
        return c
    @contextmanager
    def read(self):
        c=self._connect()
        try:
            c.execute('PRAGMA query_only=ON')
            c.execute('BEGIN')
            yield c
        finally:
            c.close()
    def get(self,key,default=None):
        with self.read() as c:
            row=c.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
            if row:
                try:return json.loads(row[0])
                except ValueError:return default
            return default
    def set(self,key,value):
        with self.db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(value)))
    @staticmethod
    def bump_in(c):
        c.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('catalog_version',json.dumps(str(uuid.uuid4()))))
        c.execute("DELETE FROM settings WHERE key='active_model'")
    def bump(self):
        with self.db() as c:
            self.bump_in(c)
    def upsert_track(self,c,track):
        t={k:track.get(k) for k in TRACK_COLUMNS};t['title']=t['title'] or 'Untitled';t['available']=int(track.get('available',True));t['disc']=t['disc'] or 1;t['track']=t['track'] or 0
        sql='INSERT INTO tracks('+','.join(TRACK_COLUMNS)+') VALUES('+','.join('?'*len(TRACK_COLUMNS))+') ON CONFLICT(id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in TRACK_COLUMNS if k!='id')+',missing_count=0 WHERE tracks.missing_count!=0 OR '+ ' OR '.join('tracks.'+k+' IS NOT excluded.'+k for k in TRACK_COLUMNS if k!='id')
        c.execute(sql,[t[k] for k in TRACK_COLUMNS]);return t['id']
    def track_dict(self,row):
        d=dict(row);d.pop('local_path',None);d.pop('sha256',None);d.pop('missing_count',None);d['available']=bool(d.get('available'));d['local']=True;return d
    def track(self,tid):
        with self.read() as c:
            row=c.execute('SELECT * FROM tracks WHERE id=?',(tid,)).fetchone()
        if row is None:raise KeyError('Track not found')
        return self.track_dict(row)
    def _where(self,params):
        filters=[];values=[];q=str(params.get('q','')).strip()
        if q:
            words=re.findall(r'[^\W_]+',norm(q),re.UNICODE)[:12]
            if self.fts and words:
                query=' AND '.join('"'+w.replace('"','""')+'"*' for w in words)
                filters.append('t.rowid IN (SELECT rowid FROM tracks_fts WHERE tracks_fts MATCH ?)');values.append(query)
            else:
                filters.append("(t.title LIKE ? ESCAPE '\\' OR t.artist LIKE ? ESCAPE '\\' OR t.album LIKE ? ESCAPE '\\' OR t.genre LIKE ? ESCAPE '\\')");values += [escaped_like(q)]*4
        for key in ('artist_id','album_id','genre'):
            if params.get(key):
                filters.append('t.'+key+(' LIKE ? ESCAPE \'\\\'' if key=='genre' else '=?'));values.append(escaped_like(params[key]) if key=='genre' else params[key])
        if params.get('year_from'):
            filters.append('t.year>=?');values.append(int(params['year_from']))
        if params.get('year_to'):
            filters.append('t.year<=?');values.append(int(params['year_to']))
        if params.get('available')=='true':filters.append('t.available=1')
        return (' WHERE '+' AND '.join(filters)) if filters else '',values
    def list(self,kind,params):
        limit=min(100,max(1,int(params.get('limit',50))));where,vals=self._where(params)
        with self.read() as c:
            version=c.execute("SELECT value FROM settings WHERE key='catalog_version'").fetchone()
            sig=stable(kind,json.dumps({k:v for k,v in params.items() if k not in ('cursor','limit')},sort_keys=True),version[0] if version else '')
            offset=decode_cursor(params.get('cursor',''),sig)
            if kind=='tracks':
                base='SELECT t.* FROM tracks t'+where
                order=' ORDER BY t.artist COLLATE NOCASE,t.album COLLATE NOCASE,t.disc,t.track,t.id'
            elif kind=='albums':
                base=ALBUMS_SQL+where+' GROUP BY t.album_id'
                order=' ORDER BY artist COLLATE NOCASE,year IS NULL,year,title COLLATE NOCASE,id'
            elif kind=='artists':
                base='SELECT t.artist_id id,t.artist name,COUNT(DISTINCT t.album_id) album_count FROM tracks t'+where+' GROUP BY t.artist_id'
                order=' ORDER BY name COLLATE NOCASE,id'
            else:raise ValueError('unknown kind')
            count=c.execute('SELECT COUNT(*) FROM ('+base+')',vals).fetchone()[0]
            rows=c.execute(base+order+' LIMIT ? OFFSET ?',vals+[limit,offset]).fetchall()
        return {'items':[self.track_dict(row) if kind=='tracks' else dict(row) for row in rows],'total':count,'next_cursor':encode_cursor(offset+limit,sig) if offset+limit<count else None}
    def album_tracks(self,aid):
        with self.read() as c:
            rows=c.execute('SELECT * FROM tracks WHERE album_id=? ORDER BY disc,track,id',(aid,)).fetchall()
            if not rows:raise KeyError('Album not found')
            album=dict(c.execute(ALBUMS_SQL+' WHERE t.album_id=? GROUP BY t.album_id',(aid,)).fetchone())
        return {'items':[self.track_dict(row) for row in rows],'album':album}
    def all_albums(self):
        with self.read() as c:rows=c.execute(ALBUMS_SQL+' GROUP BY t.album_id ORDER BY t.album_id').fetchall()
        return [dict(row) for row in rows]
    def demo_seed(self):
        with self.db() as c:
            if c.execute('SELECT 1 FROM tracks LIMIT 1').fetchone():return
            albums=[('a1','Prism Sketches','Example Ensemble','e1',2018,'Ambient'),('a2','Signal Studies','Synthetic Artist','e2',2020,'Ambient'),('a3','Paper Engines','Sample Trio','e3',2022,'Jazz'),('a4','Prism Reflections','Example Ensemble','e1',2021,'Electronic'),('a5','Imaginary Garden','Demo Quartet','e4',2015,'Jazz')]
            for aid,title,artist,arid,year,genre in albums:
                for i in range(1,5):self.upsert_track(c,dict(id=aid+'t'+str(i),title='Test Signal '+str(i),artist=artist,artist_id=arid,album=title,album_id=aid,year=year,genre=genre,duration=8,disc=1 if i<=2 else 2,track=i if i<=2 else i-2,available=True))
        self.bump()
    def job(self,jid):
        with self.read() as c:row=c.execute('SELECT * FROM jobs WHERE id=?',(jid,)).fetchone()
        if not row:raise KeyError('Job not found')
        d=dict(row);d['result']=json.loads(d['result']) if d['result'] else None;d.pop('details',None);d.pop('job_key',None);return d
    def jobs_create(self,kind,details,key=None):
        with self.db() as c:
            if key:
                row=c.execute('SELECT id FROM jobs WHERE job_key=?',(key,)).fetchone()
                if row:return row[0],False
            jid=uuid.uuid4().hex;c.execute('INSERT INTO jobs(id,kind,status,details,job_key,created,updated) VALUES(?,?,?,?,?,?,?)',(jid,kind,'queued',json.dumps(details),key,now(),now()))
            return jid,True
