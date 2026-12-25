import json, os, sys, time, threading, queue, uuid, subprocess, tempfile, hashlib, pathlib, re, math, hmac
from datetime import datetime, timezone
from .store import Store,now,stable,norm
from .navidrome import Navidrome,RemoteError
from .imports import ImportService
from .ingest import IngestService
ROOT=pathlib.Path(__file__).resolve().parents[1]
class App:
    def __init__(self,data_dir,token,demo=False,navidrome=None,managed_dir=None,upload_max_bytes=262144000):
        self.data_dir=pathlib.Path(data_dir); self.data_dir.mkdir(parents=True,exist_ok=True)
        self.managed_dir=pathlib.Path(managed_dir or self.data_dir/'managed');self.managed_dir.mkdir(parents=True,exist_ok=True)
        self.store=Store(self.data_dir/'hub.sqlite3');self.token=token;self.demo=demo;self.nd=navidrome or Navidrome();self.max_upload=upload_max_bytes
        mode='demo' if demo else 'production'
        previous=self.store.get('profile_mode')
        if previous is not None and previous!=mode:raise ValueError('Use a separate data directory for demo and production')
        if previous is None and demo and self.store.list('tracks',{'limit':1})['total']>0:raise ValueError('Demo requires an empty or existing demo data directory')
        self.store.set('profile_mode',mode)
        self.imports=ImportService(self.store);self.ingest=IngestService(self.store,self.data_dir,self.managed_dir,upload_max_bytes)
        if demo:self.store.demo_seed()
        self.stop_event=threading.Event();self.q=queue.Queue();self.worker=threading.Thread(target=self._worker,daemon=True)
        with self.store.db() as c:
            # Never rerun remote mutations on uncertainty. Sync/model jobs can be retried explicitly.
            c.execute("UPDATE jobs SET status='needs_review',error='Interrupted job; review before retry',updated=? WHERE status='running'",(now(),))
            for row in c.execute("SELECT id FROM jobs WHERE status='queued'"):self.q.put(row[0])
        self.worker.start()
    def close(self):self.stop_event.set();self.q.put(None);self.worker.join(timeout=3)
    def health(self):return {'status':'ok','demo':self.demo,'version':'0.1.0'}
    def config(self):return {'demo':self.demo,'navidrome_configured':self.nd.configured,'upload_max_bytes':self.max_upload,'acquisition_enabled':bool(getattr(self.ingest,'acquisition_enabled',False))}
    def ensure_catalog(self):
        if not self.demo and self.store.get('nav_access')=='denied':raise RemoteError('Catalog locked after Navidrome access was revoked; reauthorize and sync',code='access_denied',status=403)
    def schedule(self,kind,details,key=None):
        jid,new=self.store.jobs_create(kind,details,key)
        if new:self.q.put(jid)
        return {'job_id':jid,'status':self.store.job(jid)['status']}
    def _worker(self):
        while not self.stop_event.is_set():
            jid=self.q.get()
            if jid is None:return
            with self.store.db() as c:
                x=c.execute("SELECT kind,details,status FROM jobs WHERE id=?",(jid,)).fetchone()
                if not x or x['status']!='queued':continue
                kind=x['kind'];details=json.loads(x['details']);c.execute("UPDATE jobs SET status='running',updated=? WHERE id=?",(now(),jid))
            def progress(n):
                with self.store.db() as c:c.execute('UPDATE jobs SET progress=?,updated=? WHERE id=?',(int(n),now(),jid))
            try:
                if kind=='sync':
                    if self.demo and not self.nd.configured:result={'tracks':self.store.list('tracks',{'limit':1})['total'],'demo':True}
                    else:result=self.nd.sync(self.store,progress)
                elif kind=='publish':
                    if self.demo and not self.nd.configured:
                        # Explicitly labelled local-only simulated publish to DB; never claims remote success.
                        with self.store.db() as c:c.execute('INSERT INTO managed_playlists(id,track_ids,remote_name,job_id,created) VALUES(?,?,?,?,?)',(jid,json.dumps(details['track_ids']),details['title'],jid,now()))
                        result={'playlist_id':jid,'songs':len(details['track_ids']),'verified':True,'demo':True,'remote_published':False}
                    else:result=self.nd.publish(self.store,details['track_ids'],jid,details['title'])
                elif kind=='model':result=self.build_model(jid)
                else:raise ValueError('Job type not supported')
                with self.store.db() as c:c.execute("UPDATE jobs SET status='done',result=?,progress=100,updated=? WHERE id=?",(json.dumps(result,ensure_ascii=False),now(),jid))
            except Exception as e:
                msg=str(e) if isinstance(e,(ValueError,RemoteError,KeyError,PermissionError)) else 'Internal job failure'
                # Unexpected remote outcomes and unverified playlist writes are not retried.
                status='needs_review' if kind=='publish' or isinstance(e,RemoteError) and e.code=='review_required' else 'failed'
                if isinstance(e,RemoteError) and e.code=='access_denied':self.store.set('nav_access','denied')
                with self.store.db() as c:c.execute('UPDATE jobs SET status=?,error=?,updated=? WHERE id=?',(status,msg[:300],now(),jid))
    @staticmethod
    def _invalidate_model(c):
        # Same SQLite transaction as the change; never resurrect a pre-erasure artifact.
        c.execute("INSERT OR REPLACE INTO settings VALUES('profile_epoch',?)",(json.dumps(uuid.uuid4().hex),))
        c.execute("DELETE FROM settings WHERE key='active_model'")
    def rating(self,kind,entity_id,body=None):
        if kind not in ('album','track','artist'):raise ValueError('Invalid rating kind')
        col={'album':'album_id','track':'id','artist':'artist_id'}[kind]
        with self.store.db() as c:
            if not c.execute('SELECT 1 FROM tracks WHERE '+col+'=? LIMIT 1',(entity_id,)).fetchone():raise KeyError('Entity not found')
            if body is not None:
                value=body.get('value');reaction=body.get('reaction','none')
                if value is not None and (type(value) is not int or not 1<=value<=5):raise ValueError('Rating must be 1..5 or null')
                if reaction not in ('none','like','dislike'):raise ValueError('Invalid reaction')
                c.execute('INSERT INTO ratings VALUES(?,?,?,?,?) ON CONFLICT(entity_kind,entity_id) DO UPDATE SET value=excluded.value,reaction=excluded.reaction,updated_at=excluded.updated_at',(kind,entity_id,value,reaction,now()))
                self._invalidate_model(c)
            row=c.execute('SELECT * FROM ratings WHERE entity_kind=? AND entity_id=?',(kind,entity_id)).fetchone()
        return dict(row) if row else {'entity_kind':kind,'entity_id':entity_id,'value':None,'reaction':'none'}
    def progress(self,aid,body):
        status=body.get('status')
        if status not in ('queued','started','completed','skipped'):raise ValueError('Invalid progress status')
        with self.store.db() as c:
            if not c.execute('SELECT 1 FROM tracks WHERE album_id=?',(aid,)).fetchone():raise KeyError('Album not found')
            c.execute('INSERT INTO progress VALUES(?,?,?) ON CONFLICT(album_id) DO UPDATE SET status=excluded.status,updated_at=excluded.updated_at',(aid,status,now()))
            self._invalidate_model(c)
        return {'album_id':aid,'status':status}
    def history_setting(self,body=None):
        if body is not None:
            if type(body.get('enabled')) is not bool:raise ValueError('enabled boolean required')
            with self.store.db() as c:
                row=c.execute("SELECT value FROM settings WHERE key='history_enabled'").fetchone()
                if (json.loads(row[0]) if row else False)!=body['enabled']:
                    c.execute("INSERT OR REPLACE INTO settings VALUES('history_enabled',?)",(json.dumps(body['enabled']),))
                    self._invalidate_model(c)
        return {'enabled':self.store.get('history_enabled',False)}
    def playback(self,body):
        if not self.store.get('history_enabled',False):raise PermissionError('Playback history has not been enabled')
        events=body.get('events');accepted=0;duplicates=0
        if not isinstance(events,list) or len(events)>500:raise ValueError('events array of maximum 500 required')
        valid={'start','heartbeat','pause','seek','resume','ended','error','manual_skip'}
        with self.store.db() as c:
            current=c.execute("SELECT value FROM settings WHERE key='history_enabled'").fetchone()
            if not current or json.loads(current[0]) is not True:raise PermissionError('Playback history has not been enabled')
            for e in events:
                if not isinstance(e,dict):raise ValueError('Invalid event')
                eid=e.get('event_id');sid=e.get('session_id');tid=e.get('track_id');seq=e.get('sequence');typ=e.get('event_type')
                if any(not isinstance(x,str) or not x or len(x)>150 for x in (eid,sid,tid)) or type(seq) is not int or seq<0 or typ not in valid:raise ValueError('Invalid session event fields')
                row=c.execute('SELECT duration FROM tracks WHERE id=?',(tid,)).fetchone()
                if not row:raise KeyError('Track not found')
                def num(key,default=0):
                    v=e.get(key,default)
                    if type(v) not in (int,float) or not math.isfinite(v) or v<0:raise ValueError('Invalid numeric playback field')
                    return int(v)
                duration=max(0,(row['duration'] or 0)*1000);reported=num('duration_ms');duration=duration or reported;pos=min(num('position_ms'),duration or 2**31);delta=min(num('played_delta_ms'),30000,duration or 30000) if typ in ('heartbeat','ended','pause') else 0
                context=str(e.get('context',''))[:100];stamp=str(e.get('client_recorded_at',''))[:50]
                before=c.total_changes;c.execute('INSERT OR IGNORE INTO playback_events VALUES(?,?,?,?,?,?,?,?,?,?,?)',(eid,sid,seq,tid,typ,pos,duration,delta,stamp,context,now()))
                if c.total_changes>before:accepted+=1
                else:duplicates+=1
            if accepted:self._invalidate_model(c)
        return {'accepted':accepted,'duplicates':duplicates}
    def delete_history(self):
        with self.store.db() as c:c.execute('DELETE FROM playback_events');self._invalidate_model(c)
        # No model artifacts retaining private events beyond deletion.
        for p in (self.data_dir/'models').glob('*.json') if (self.data_dir/'models').exists() else []:
            try:p.unlink()
            except OSError:pass
        return {'ok':True}
    def stats(self):
        with self.store.db() as c:
            complete=c.execute("SELECT count(*) FROM progress WHERE status='completed'").fetchone()[0];ratings=c.execute('SELECT count(*) FROM ratings WHERE value IS NOT NULL OR reaction!=\'none\'').fetchone()[0];row=c.execute('SELECT COUNT(*),COALESCE(SUM(played_delta_ms),0) FROM playback_events').fetchone()
        return {'history_enabled':self.store.get('history_enabled',False),'completed_albums':complete,'ratings':ratings,'events':row[0],'played_ms':row[1],'history_available':row[0]>0}
    def recommend(self,body):
        albums=[x for x in self.store.all_albums() if x['available_count']>0];by={x['id']:x for x in albums};seed_id=body.get('seed_album_id');seed=by.get(seed_id);mode=body.get('mode','next');limit=min(20,max(1,int(body.get('limit',3))))
        if seed_id and not seed:raise KeyError('Seed album not found/available')
        if mode not in ('next','continue'):raise ValueError('Invalid mode')
        results=[]
        with self.store.db() as c:
            prefs= {r['entity_id']:dict(r) for r in c.execute("SELECT * FROM ratings WHERE entity_kind='artist'")}
            album_feedback={r['entity_id']:dict(r) for r in c.execute("SELECT * FROM ratings WHERE entity_kind='album'")}
            last_feedback={}
            for r in c.execute("SELECT album_id,action FROM recommendation_feedback WHERE action IN ('dislike','selected','started','completed') ORDER BY updated_at DESC,rowid DESC"):last_feedback.setdefault(r['album_id'],r['action'])
        def blocked(a):
            if last_feedback.get(a['id'])=='dislike': return True
            return any(row.get('reaction')=='dislike' or (row.get('reaction') not in ('like','dislike') and row.get('value') in (1,2))
                       for row in (album_feedback.get(a['id'],{}),prefs.get(a['artist_id'],{})))
        if mode=='continue' and seed:
            nexts=[a for a in albums if a['artist_id']==seed['artist_id'] and a['id']!=seed_id and a['progress'] not in ('completed','skipped') and not blocked(a)]
            nexts.sort(key=lambda a:(a['year'] is None,a['year'] or 99999,a['title'],a['id']))
            results=[{'album':a,'score':1.0,'reason':'Следующий непройденный альбом выбранного исполнителя'} for a in nexts[:limit]]
        else:
            candidates=[];liked=[a for a in albums if (a['rating'] or 0)>=4];anchor=seed or (liked[0] if liked else None)
            artifact=self.store.get('active_model',{}) or {}; prior={i['album_id']:i for i in artifact.get('playable',[]) if isinstance(i,dict) and 'album_id' in i}
            for a in albums:
                if a['id']==seed_id or a['progress'] in ('completed','skipped'):continue
                if mode=='next' and seed and a['artist_id']==seed['artist_id']:continue
                rating=album_feedback.get(a['id'],{});p=prefs.get(a['artist_id'],{})
                if blocked(a):continue
                score=0.25;reasons=[]
                if anchor:
                    g=set(norm(anchor['genre']).split(', '));h=set(norm(a['genre']).split(', '))
                    if g and h and '' not in g|h:
                        sim=len(g&h)/len(g|h);score+=.40*sim
                        if sim:reasons.append('общий жанр')
                    if anchor.get('year') and a.get('year'):
                        score+=.15*max(0,1-abs(anchor['year']-a['year'])/20)
                for pref in (rating,p):
                    if pref.get('value') is not None:score+=.12*(int(pref['value'])-1)/4;reasons.append('ваша оценка')
                    if pref.get('reaction')=='like':score+=.06;reasons.append('ваш лайк')
                if a['progress']=='queued':score+=.1;reasons.append('в очереди')
                if a['id'] in prior and not seed:
                    pscore=prior[a['id']].get('score',0)
                    if isinstance(pscore,(int,float)) and math.isfinite(pscore):score+=.18*max(0,min(1,pscore));reasons.append('локальная пакетная модель')
                candidates.append((score,a,', '.join(dict.fromkeys(reasons)) or 'новый исполнитель в локальной коллекции'))
            artists=set()
            for score,a,reason in sorted(candidates,key=lambda x:(-x[0],x[1]['artist'],x[1]['year'] or 99999,x[1]['id'])):
                if a['artist_id'] in artists:continue
                artists.add(a['artist_id']);results.append({'album':a,'score':round(min(1,score),4),'reason':reason})
                if len(results)>=limit:break
        rid=uuid.uuid4().hex
        with self.store.db() as c:c.execute('INSERT INTO recommendations VALUES(?,?,?,?)',(rid,seed_id,now(),json.dumps(results,ensure_ascii=False)))
        return {'id':rid,'items':results}
    def rec_feedback(self,rid,body):
        aid=body.get('album_id');action=body.get('action')
        if action not in ('selected','skip','dislike','started','completed'):raise ValueError('Unknown feedback action')
        with self.store.db() as c:
            row=c.execute('SELECT items FROM recommendations WHERE id=?',(rid,)).fetchone()
            if not row:raise KeyError('Recommendation run not found')
            if aid not in {x['album']['id'] for x in json.loads(row[0])}:raise ValueError('Album not in recommendation')
            before=c.total_changes
            c.execute('INSERT OR IGNORE INTO recommendation_feedback VALUES(?,?,?,?,?)',(stable(rid,aid,action),rid,aid,action,now()))
            if c.total_changes>before:self._invalidate_model(c)
        return {'ok':True}
    def rec_publish(self,rid,body):
        aid=body.get('album_id')
        with self.store.db() as c:row=c.execute('SELECT items FROM recommendations WHERE id=?',(rid,)).fetchone()
        if not row:raise KeyError('Recommendation run not found')
        chosen=next((x['album'] for x in json.loads(row[0]) if x['album']['id']==aid),None)
        if not chosen:raise ValueError('Album not in recommendation')
        tracks=self.store.album_tracks(aid)['items']
        if not all(t['available'] for t in tracks):raise ValueError('Some album tracks are unavailable')
        return self.schedule('publish',{'title':'MusicHub: '+chosen['title'],'track_ids':[t['id'] for t in tracks]},'rec:'+rid+':'+aid)
    def model_snapshot(self):
        sid=uuid.uuid4().hex;version=self.store.get('catalog_version');opt=self.store.get('history_enabled',False)
        albums=[dict(a,genres=[x.strip() for x in (a.get('genre') or '').split(',') if x.strip()],playable=a['available_count']>0,source='synthetic' if self.demo else 'navidrome') for a in self.store.all_albums()]
        with self.store.db() as c:
            ratings=[dict(r,stars=r['value'],at=r['updated_at'],source='user') for r in c.execute('SELECT * FROM ratings')]
            tracks=[dict(r,source='synthetic' if self.demo else 'local',playable=bool(r['available'])) for r in c.execute('SELECT id,album_id,artist_id,available FROM tracks')]
            events=[{'id':r['id'],'album_id':r['album_id'],'kind':{'selected':'chosen','completed':'completed','skip':'skip','started':'chosen','dislike':'skip'}.get(r['action']),'at':r['updated_at'],'source':'user'} for r in c.execute('SELECT * FROM recommendation_feedback WHERE action!=\'dislike\'')] if opt else []
            if opt:
                from ml.session_coverage import completed_sessions
                events.extend(completed_sessions(c.execute("SELECT e.*,t.album_id FROM playback_events e JOIN tracks t ON e.track_id=t.id ORDER BY e.session_id,e.track_id,e.sequence")))
            completed=[r[0] for r in c.execute("SELECT album_id FROM progress WHERE status='completed'")]
        return {'schema_version':1,'snapshot_id':sid,'catalog_version':version,'history_opt_in':opt,'as_of':now(),'albums':albums,'tracks':tracks,'ratings':ratings,'events':events,'completed_album_ids':completed,'completed_artist_ids':[]}
    def build_model(self,jid):
        with self.store.lock:
            snap=self.model_snapshot()
            snap['profile_epoch']=self.store.get('profile_epoch','0')
        model_dir=self.data_dir/'models';model_dir.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=model_dir) as d:
            inp=pathlib.Path(d)/'snapshot.json';out=pathlib.Path(d)/'artifact.json';inp.write_text(json.dumps(snap,ensure_ascii=False))
            run=subprocess.run([sys.executable,str(ROOT/'ml/worker.py'),'build',str(inp),str(out),'--k','100'],cwd=ROOT,capture_output=True,timeout=120)
            if run.returncode!=0 or not out.exists() or out.stat().st_size>8*1024*1024:raise ValueError('ML worker failed or artifact exceeded limit')
            artifact=json.loads(out.read_text());allowed={a['id'] for a in snap['albums']}
            if artifact.get('schema_version')!=1 or artifact.get('snapshot_id')!=snap['snapshot_id']:raise ValueError('Invalid ML artifact identity')
            for mode in ('playable','discovery'):
                for item in artifact.get(mode,[]):
                    if item.get('album_id') not in allowed or type(item.get('score')) not in (int,float) or not math.isfinite(item['score']):raise ValueError('Unexpected artifact candidate')
            with self.store.db() as c:
                c.execute('BEGIN IMMEDIATE')
                settings={r['key']:json.loads(r['value']) for r in c.execute("SELECT key,value FROM settings WHERE key IN ('profile_epoch','catalog_version','history_enabled')")}
                if (settings.get('catalog_version')!=snap['catalog_version'] or settings.get('history_enabled',False)!=snap['history_opt_in'] or settings.get('profile_epoch','0')!=snap['profile_epoch']):
                    raise ValueError('Snapshot stale; model not activated')
                artifact['catalog_version']=snap['catalog_version'];artifact['profile_epoch']=snap['profile_epoch']
                c.execute("INSERT OR REPLACE INTO settings VALUES('active_model',?)",(json.dumps(artifact,ensure_ascii=False),))
        return {'model_version':artifact.get('model_version'),'snapshot_id':snap['snapshot_id'],'candidates':len(artifact.get('playable',[]))}
    def external_wishlist(self,body):
        src=str(body.get('source',''));pid=str(body.get('provider_id') or body.get('id') or '');title=str(body.get('title',''));artist=str(body.get('artist',''));album=str(body.get('album',''))
        if src!='musicbrainz' or not pid or not title or any(len(x)>500 for x in (pid,title,artist,album)):raise ValueError('Only permitted MusicBrainz core metadata can be saved here')
        wid='want_'+stable(src,pid)
        with self.store.db() as c:c.execute('INSERT OR REPLACE INTO external_wishlist VALUES(?,?,?,?,?,?,?,?)',(wid,src,pid,title,artist,album,None,now()))
        return {'id':wid,'ok':True}
    def wishlist(self):
        d=self.imports.wishlist();items=d.get('items',[]) if isinstance(d,dict) else d
        with self.store.db() as c:
            for x in c.execute('SELECT * FROM external_wishlist ORDER BY created DESC'):items.append(dict(x,sources=[x['source']],status='unmatched'))
        return {'items':items}
