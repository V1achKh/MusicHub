import json, urllib.parse, urllib.request, urllib.error, ssl, time, os, re, uuid, ipaddress
from .store import stable, norm

class RemoteError(Exception):
    def __init__(self,message,code='remote_error',status=502):super().__init__(message);self.code=code;self.status=status
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise RemoteError('Navidrome redirect refused',status=502)

class Navidrome:
    def __init__(self,url='',key='',owner='',allow_http=False):
        self.url=url.rstrip('/');self.key=key;self.owner=owner;self.allow_http=allow_http
        self.opener=urllib.request.build_opener(NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()),urllib.request.ProxyHandler({}))
        if self.url:
            u=urllib.parse.urlsplit(self.url)
            if not u.hostname or u.username or u.password or u.query or u.fragment or u.scheme not in ('http','https'):raise ValueError('Invalid NAVIDROME_URL')
            if u.scheme=='http' and not allow_http:raise ValueError('HTTP Navidrome requires explicit MUSICHUB_ALLOW_HTTP=1 on trusted local network')
    @property
    def configured(self):return bool(self.url and self.key)
    def request(self,method,params=None):
        if not self.configured:raise RemoteError('Navidrome not configured; set NAVIDROME_URL and NAVIDROME_API_KEY',status=503,code='not_configured')
        if not re.fullmatch(r'[A-Za-z0-9]+',method):raise ValueError('invalid endpoint')
        pairs=[('v','1.16.1'),('c','MusicHub'),('f','json'),('apiKey',self.key)]
        for k,v in (params or {}).items():
            if isinstance(v,(list,tuple)):pairs.extend((k,str(x)) for x in v)
            else:pairs.append((k,str(v)))
        req=urllib.request.Request(self.url+'/rest/'+method+'.view',data=urllib.parse.urlencode(pairs).encode(),headers={'Content-Type':'application/x-www-form-urlencoded','User-Agent':'MusicHub/0.1'},method='POST')
        try:
            with self.opener.open(req,timeout=20) as res:
                raw=res.read(16*1024*1024+1)
                if len(raw)>16*1024*1024:raise RemoteError('Navidrome response too large')
            data=json.loads(raw).get('subsonic-response',{})
        except urllib.error.HTTPError as e:
            if e.code in (401,403):raise RemoteError('Navidrome access denied',code='access_denied',status=403) from None
            raise RemoteError('Navidrome HTTP '+str(e.code)) from None
        except (urllib.error.URLError,TimeoutError,OSError,json.JSONDecodeError,UnicodeError,AttributeError):raise RemoteError('Navidrome unavailable or invalid response') from None
        if data.get('status')!='ok':
            code=str(data.get('error',{}).get('code','unknown'))
            raise RemoteError('Navidrome API error '+code,code='access_denied' if code in ('40','41','43','44','50') else 'remote_error',status=403 if code in ('40','41','43','44','50') else 502)
        return data
    def _xml_playlist_private(self,pid,owner):
        """Navidrome v0.66.0 JSON omits false but XML has explicit public attribute.
        Require explicit false in XML when JSON does not expose it; no guessing.
        """
        import xml.etree.ElementTree as ET
        pairs=[('v','1.16.1'),('c','MusicHub'),('f','xml'),('apiKey',self.key),('id',pid)]
        req=urllib.request.Request(self.url+'/rest/getPlaylist.view',data=urllib.parse.urlencode(pairs).encode(),headers={'Content-Type':'application/x-www-form-urlencoded','User-Agent':'MusicHub/0.1'},method='POST')
        try:
            with self.opener.open(req,timeout=20) as res: raw=res.read(16*1024*1024+1)
            if len(raw)>16*1024*1024 or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():return False
            tree=ET.fromstring(raw)
            if tree.attrib.get('status')!='ok':return False
            node=next((x for x in tree if x.tag.rsplit('}',1)[-1]=='playlist'),None)
            return node is not None and node.attrib.get('id')==pid and node.attrib.get('owner')==owner and node.attrib.get('public')=='false'
        except (OSError,ValueError,ET.ParseError,RemoteError):return False
    def _expected_owner(self):
        if self.owner:return self.owner
        try:
            data=self.request('tokenInfo').get('tokenInfo',{})
            username=data.get('username') or data.get('user')
            if isinstance(username,str) and username:return username
        except RemoteError:pass
        raise RemoteError('Set NAVIDROME_OWNER or use a server supporting tokenInfo to verify playlist owner',code='review_required')
    def _verified_playlist(self,pid,owner):
        response=self.request('getPlaylist',{'id':pid});p=response.get('playlist',{})
        if not p or str(p.get('id',''))!=pid or p.get('owner')!=owner or p.get('readonly') is True:raise RemoteError('Cannot verify playlist ID, owner or write access',code='review_required')
        if p.get('public') is False:return p
        if 'public' not in p and response.get('type')=='navidrome' and self._xml_playlist_private(pid,owner):return p
        raise RemoteError('Cannot verify explicit private visibility',code='review_required')
    def normalize(self,song):
        if not isinstance(song,dict) or not song.get('id'):raise RemoteError('Invalid song object')
        rid=str(song['id']); artist=str(song.get('artist') or 'Unknown artist');album=str(song.get('album') or 'Unknown album')
        def integer(value,default=None):
            try:return int(value)
            except (TypeError,ValueError):return default
        return {'id':'nd_'+stable(self.url,rid),'title':str(song.get('title') or 'Untitled'),'artist':artist,'artist_id':'nd_ar_'+stable(self.url,song.get('artistId') or norm(artist)),'album':album,'album_id':'nd_al_'+stable(self.url,song.get('albumId') or norm(artist),norm(album)),'year':integer(song.get('year')),'genre':str(song.get('genre') or ''),'duration':integer(song.get('duration'),0),'disc':integer(song.get('discNumber'),1),'track':integer(song.get('track'),0),'navidrome_id':rid,'available':True,'cover_art':song.get('coverArt'),'path_hint':str(song.get('path') or ''),'size_hint':integer(song.get('size'),0)}
    def sync(self,store,progress=lambda n:None):
        run=uuid.uuid4().hex;offset=0;limit=500;seen=0
        try:
            self.request('ping')
            # Never keep partial snapshots as active catalog.
            while True:
                response=self.request('search3',{'query':'','songOffset':offset,'songCount':limit,'artistCount':0,'albumCount':0})
                songs=response.get('searchResult3',{}).get('song',[]) or []
                if not isinstance(songs,list):raise RemoteError('Invalid search3 song list')
                rows=[self.normalize(x) for x in songs]
                with store.db() as c:
                    before=c.total_changes
                    c.executemany('INSERT OR IGNORE INTO sync_stage(run_id,remote_id,payload) VALUES(?,?,?)',[(run,x['navidrome_id'],json.dumps(x,ensure_ascii=False)) for x in rows]);new=c.total_changes-before
                seen+=new
                if rows and new==0:raise RemoteError('Server returned repeated page; old catalog retained')
                offset+=len(rows);progress(min(95,5+offset//1000))
                if len(rows)<limit:break
                if offset>2_000_000:raise RemoteError('Catalog safety size exceeded; no changes committed')
            with store.db() as c:
                old=c.execute('SELECT COUNT(*) FROM tracks WHERE navidrome_id IS NOT NULL AND available=1').fetchone()[0]
                if old>=10 and seen<old//2:raise RemoteError('Suspicious catalog shrink; preserved existing catalog',code='review_required')
                updated=0
                rows=c.execute('SELECT remote_id,payload FROM sync_stage WHERE run_id=? ORDER BY remote_id',(run,))
                for row in rows:
                    t=json.loads(row['payload'])
                    existing=c.execute('SELECT id,local_path,sha256,title,artist,artist_id,album,album_id,year,genre,disc,track FROM tracks WHERE navidrome_id=?',(t['navidrome_id'],)).fetchone()
                    if not existing:
                        hint=t.get('path_hint','').replace('\\','/').rsplit('/',1)[-1]
                        candidate=re.fullmatch(r'([a-f0-9]{64})\.(mp3|flac|wav|ogg|m4a|aac|opus)',hint)
                        if candidate:
                            matches=c.execute('SELECT id,local_path,sha256,title,artist,artist_id,album,album_id,year,genre,disc,track FROM tracks WHERE sha256=? AND local_path IS NOT NULL AND navidrome_id IS NULL LIMIT 2',(candidate.group(1),)).fetchall()
                            if len(matches)==1:
                                from pathlib import Path
                                known=Path(matches[0]['local_path'])
                                if known.is_file() and known.name==hint and t.get('size_hint') and known.stat().st_size==t['size_hint']:
                                    existing=matches[0]
                                    # Preserve owner supplied metadata for untagged managed recording.
                                    for field in ('title','artist','artist_id','album','album_id','year','genre','disc','track'): t[field]=existing[field]
                    if not existing:
                        # Reconcile a managed upload only on a unique strict metadata match.
                        matches=c.execute('SELECT id,local_path,sha256 FROM tracks WHERE local_path IS NOT NULL AND navidrome_id IS NULL AND title=? AND artist=? AND album=? AND disc=? AND track=? AND ABS(COALESCE(duration,0)-?)<=2 LIMIT 2',(t['title'],t['artist'],t['album'],t['disc'],t['track'],t['duration'])).fetchall()
                        if len(matches)==1:existing=matches[0]
                    if existing:
                        t.update(id=existing['id'],local_path=existing['local_path'],sha256=existing['sha256'])
                        if existing['local_path'] and 'title' in existing.keys():
                            for field in ('title','artist','artist_id','album','album_id','year','genre','disc','track'): t[field]=existing[field]
                    store.upsert_track(c,t);updated+=1
                c.execute('UPDATE tracks SET missing_count=missing_count+1 WHERE navidrome_id IS NOT NULL AND navidrome_id NOT IN (SELECT remote_id FROM sync_stage WHERE run_id=?)',(run,))
                c.execute('UPDATE tracks SET available=0 WHERE navidrome_id IS NOT NULL AND missing_count>=2 AND available!=0');c.execute('DELETE FROM sync_stage WHERE run_id=?',(run,))
                c.execute("INSERT OR REPLACE INTO settings VALUES('nav_access',?)",(json.dumps('ok'),))
                store.bump_in(c)
            progress(100)
            return {'tracks':seen,'updated':updated}
        except RemoteError as e:
            if e.code=='access_denied':store.set('nav_access','denied')
            with store.db() as c:c.execute('DELETE FROM sync_stage WHERE run_id=?',(run,))
            raise
        except BaseException:
            with store.db() as c:c.execute('DELETE FROM sync_stage WHERE run_id=?',(run,))
            raise
    def publish(self,store,local_ids,jid,title):
        if not local_ids:raise ValueError('Empty playlist not published')
        owner=self._expected_owner()
        with store.db() as c:
            ids=[]
            for i in local_ids:
                x=c.execute('SELECT navidrome_id,available FROM tracks WHERE id=?',(i,)).fetchone()
                if not x or not x['available'] or not x['navidrome_id']:raise ValueError('Playlist has unavailable track')
                ids.append(x['navidrome_id'])
            saved=c.execute('SELECT * FROM managed_playlists WHERE job_id=?',(jid,)).fetchone()
        marker='MusicHub pending '+jid
        if saved:
            pid=saved['remote_id']
            if not pid:raise RemoteError('Playlist creation needs reconciliation',code='review_required')
        else:
            # Durable intent before remote side effect. A lost response isn't blindly retried.
            with store.db() as c:c.execute('INSERT INTO managed_playlists(id,track_ids,remote_name,job_id,created) VALUES(?,?,?,?,datetime(\'now\'))',(jid,json.dumps(local_ids),marker,jid))
            result=self.request('createPlaylist',{'name':marker});p=result.get('playlist') or {};pid=str(p.get('id') or '')
            if not pid:raise RemoteError('Playlist creation response ambiguous',code='review_required')
            with store.db() as c:c.execute('UPDATE managed_playlists SET remote_id=? WHERE job_id=?',(pid,jid))
        self.request('updatePlaylist',{'playlistId':pid,'public':'false'})
        playlist=self._verified_playlist(pid,owner)
        if playlist.get('entry'):raise RemoteError('Playlist changed; review first',code='review_required')
        self.request('createPlaylist',{'playlistId':pid,'songId':ids})
        self.request('updatePlaylist',{'playlistId':pid,'name':title[:100],'public':'false'})
        final=self._verified_playlist(pid,owner)
        if [str(x.get('id')) for x in final.get('entry',[]) or []]!=ids:raise RemoteError('Published playlist verification mismatch',code='review_required')
        with store.db() as c:c.execute('UPDATE managed_playlists SET remote_name=? WHERE job_id=?',(title[:100],jid))
        return {'playlist_id':pid,'songs':len(ids),'verified':True}
