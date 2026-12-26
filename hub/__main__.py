import argparse, contextlib, hmac, http.server, json, os, re, sys, pathlib, urllib.parse, wave, io, array, math, socket, threading, mimetypes
from .app import App,ROOT
from .navidrome import Navidrome,RemoteError
import providers

MAX_JSON=25*1024*1024
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    server_version='MusicHub/0.1'
    def log_message(self,*args):pass # never log URLs or query credentials
    @property
    def app(self):return self.server.app
    def setup(self):
        super().setup();self.connection.settimeout(35)
    def _headers(self,status,ctype,length,extra=None):
        self.close_connection=True;self.send_response(status);self.send_header('Connection','close');self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(length));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer');self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https: http://127.0.0.1:* http://localhost:*; media-src 'self' blob: https: http://127.0.0.1:* http://localhost:*; frame-src 'none'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")
        for k,v in (extra or {}).items():self.send_header(k,v)
        self.end_headers()
    def out(self,data,status=200):
        b=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf-8');self._headers(status,'application/json; charset=utf-8',len(b));self.wfile.write(b)
    def raw(self,b,ctype,status=200):self._headers(status,ctype,len(b));self.wfile.write(b)
    def error(self,status,message,code='request_error'):
        self.close_connection=True
        self.out({'error':str(message)[:400],'code':code},status)
    def length(self,limit=MAX_JSON):
        if self.headers.get('Transfer-Encoding'):raise ValueError('Chunked upload not supported: Content-Length required')
        try:n=int(self.headers.get('Content-Length',0))
        except (ValueError,TypeError):raise ValueError('Invalid Content-Length') from None
        if n<0 or n>limit:raise ValueError('Content-Length outside configured limit')
        return n
    def body(self):
        n=self.length()
        if n==0:return {}
        try:data=json.loads(self.rfile.read(n).decode('utf-8'))
        except (ValueError,UnicodeError):raise ValueError('Invalid JSON body') from None
        if not isinstance(data,dict):raise ValueError('JSON object required')
        return data
    def auth(self):
        return hmac.compare_digest(self.headers.get('Authorization','').encode(),('Bearer '+self.app.token).encode())
    def serve_demo(self,tid):
        if not self.app.demo:raise KeyError('Demo sound unavailable')
        row=self.app.store.track(tid)
        with self.app.store.db() as c:file=c.execute('SELECT local_path FROM tracks WHERE id=?',(tid,)).fetchone()[0]
        if file:
            path=pathlib.Path(file).resolve();root=self.app.managed_dir.resolve()
            if not path.is_relative_to(root) or not path.is_file():raise PermissionError('Unauthorized file')
            ctype=mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            self._headers(200,ctype,path.stat().st_size)
            with path.open('rb') as f:
                while True:
                    b=f.read(65536)
                    if not b:break
                    self.wfile.write(b)
            return
        # Short non-musical technical signal generated in-process, for testing only.
        sr=16000;n=sr*min(8,max(1,int(row.get('duration',8))))
        samples=array.array('h',(int(1700*math.sin(2*math.pi*220*i/sr)*min(1,i/300,(n-i)/300)) for i in range(n)))
        if sys.byteorder!='little':samples.byteswap()
        buf=io.BytesIO()
        with wave.open(buf,'wb') as w:w.setparams((1,2,sr,n,'NONE','not compressed'));w.writeframes(samples.tobytes())
        self.raw(buf.getvalue(),'audio/wav')
    def do_GET(self):self.handle_request('GET')
    def do_POST(self):self.handle_request('POST')
    def do_PUT(self):self.handle_request('PUT')
    def do_DELETE(self):self.handle_request('DELETE')
    def do_PATCH(self):self.error(405,'Resumable upload not implemented; use PUT with Content-Length','not_supported')
    def handle_request(self,method):
        try:
            u=urllib.parse.urlsplit(self.path);path=u.path.rstrip('/') or '/';q={k:v[-1] for k,v in urllib.parse.parse_qs(u.query,keep_blank_values=True).items()};a=self.app
            if method=='GET' and path in ('/','/index.html','/styles.css','/app.js'):
                f=ROOT/'web'/('index.html' if path=='/' else path[1:]);self.raw(f.read_bytes(),mimetypes.guess_type(f.name)[0]+'; charset=utf-8');return
            if path=='/v1/health' and method=='GET':return self.out(a.health())
            if path=='/v1/config' and method=='GET':return self.out(a.config())
            if not path.startswith('/v1/'):return self.error(404,'Unknown route','not_found')
            if not self.auth():return self.error(401,'Bearer token required','unauthorized')
            # Never pass unchecked network URL supplied by HTTP request to remote clients.
            p=[urllib.parse.unquote(x) for x in path.split('/')[1:]]
            if any('/' in x or '\\' in x or len(x)>300 for x in p):raise ValueError('Invalid route ID')
            # A denied catalog blocks authenticated routes by default. Recovery and
            # privacy controls remain available, with sync status redacted below.
            if not ((method,path) in {('POST','/v1/sync'),('GET','/v1/me/history/settings'),
                                       ('PUT','/v1/me/history/settings'),('DELETE','/v1/me/history')}
                    or method=='GET' and len(p)==3 and p[:2]==['v1','jobs']):
                a.ensure_catalog()
            if method=='GET' and len(p)==3 and p[:2]==['v1','catalog'] and p[2] in ('tracks','albums','artists'):
                return self.out(a.store.list(p[2],q))
            if method=='GET' and len(p)==4 and p[:2]==['v1','artists'] and p[3]=='discography':
                al=[x for x in a.store.all_albums() if x['artist_id']==p[2]]
                if not al:raise KeyError('Artist not found')
                al.sort(key=lambda x:(x['year'] is None,x['year'] or 99999,x['title'],x['id']));return self.out({'artist':{'id':p[2],'name':al[0]['artist']},'albums':al})
            if method=='GET' and len(p)==4 and p[:2]==['v1','albums'] and p[3]=='tracks':return self.out(a.store.album_tracks(p[2]))
            if method=='GET' and len(p)==3 and p[:2]==['v1','tracks']:return self.out(a.store.track(p[2]))
            if method=='GET' and len(p)==4 and p[:3]==['v1','demo','audio']:return self.serve_demo(p[3])
            if path=='/v1/sync' and method=='POST':return self.out(a.schedule('sync',{},None),202)
            if path=='/v1/jobs/model-refresh' and method=='POST':return self.out(a.schedule('model',{},None),202)
            if method=='GET' and len(p)==3 and p[:2]==['v1','jobs']:return self.out(a.job_status(p[2]))
            if path=='/v1/models/active' and method=='GET':return self.out(a.store.get('active_model',{'active':False}))
            if path=='/v1/recommendations' and method=='POST':return self.out(a.recommend(self.body()))
            if len(p)==4 and p[:2]==['v1','recommendations'] and method=='POST':
                if p[3]=='publish':return self.out(a.rec_publish(p[2],self.body()),202)
                if p[3]=='feedback':return self.out(a.rec_feedback(p[2],self.body()))
            if len(p)==5 and p[:3]==['v1','me','ratings'] and method in ('GET','PUT'):return self.out(a.rating(p[3],p[4],self.body() if method=='PUT' else None))
            if len(p)==5 and p[:3]==['v1','me','albums'] and p[4]=='progress' and method=='PUT':return self.out(a.progress(p[3],self.body()))
            if path=='/v1/me/stats' and method=='GET':return self.out(a.stats())
            if path=='/v1/me/history/settings' and method in ('GET','PUT'):return self.out(a.history_setting(self.body() if method=='PUT' else None))
            if path=='/v1/me/playback/events' and method=='POST':return self.out(a.playback(self.body()))
            if path=='/v1/me/history' and method=='DELETE':return self.out(a.delete_history())
            if path=='/v1/me/history' and method=='GET':
                with a.store.db() as c:items=[dict(x) for x in c.execute('SELECT * FROM playback_events ORDER BY received_at DESC LIMIT 1000')]
                return self.out({'items':items})
            if path=='/v1/imports' and method=='POST':return self.out(a.imports.preview(self.body()),200)
            if path=='/v1/imports/playlists' and method=='GET':return self.out(a.imports.playlists())
            if len(p)==5 and p[:3]==['v1','imports','playlists'] and p[4]=='publish' and method=='POST':
                tracks=a.imports.playlist_tracks(p[3]);key=self.headers.get('Idempotency-Key','') or p[3]+':'+stable_list(tracks)
                names=a.imports.playlists()['items'];name=next((x['name'] for x in names if x['id']==p[3]),'Imported playlist');return self.out(a.schedule('publish',{'title':name,'track_ids':tracks},'im:'+key),202)
            if len(p)>=3 and p[:2]==['v1','imports']:
                if method=='GET' and len(p)==3:return self.out(a.imports.get(p[2]))
                if len(p)==4 and p[3]=='matches' and method=='GET':return self.out(a.imports.matches(p[2]))
                if len(p)==5 and p[3]=='matches' and method=='PUT':return self.out(a.imports.resolve(p[2],p[4],self.body()))
                if len(p)==4 and p[3]=='commit' and method=='POST':return self.out(a.imports.commit(p[2]))
            if path=='/v1/me/collection' and method=='GET':return self.out(a.imports.collection(q))
            if path=='/v1/me/wishlist' and method=='GET':return self.out(a.imports.wishlist(q))
            if path=='/v1/me/wishlist' and method=='POST':return self.out(a.external_wishlist(self.body()))
            if path=='/v1/uploads' and method=='POST':return self.out(a.ingest.create(self.body()),201)
            if len(p)>=3 and p[:2]==['v1','uploads']:
                uid=p[2]
                if len(p)==3 and method=='GET':return self.out(a.ingest.get(uid))
                if len(p)==3 and method=='DELETE':return self.out(a.ingest.cancel(uid))
                if len(p)==4 and p[3]=='content' and method=='PUT':return self.out(a.ingest.write(uid,self.rfile,self.length(a.max_upload)))
                if len(p)==4 and p[3]=='commit' and method=='POST':
                    result=a.ingest.commit(uid,self.body());a.store.bump()
                    if a.demo and result.get('track_id'):
                        with a.store.db() as c:c.execute('UPDATE tracks SET available=1 WHERE id=? AND local_path IS NOT NULL',(result['track_id'],))
                        result['demo_local_playable']=True
                    return self.out(result)
            if path=='/v1/discovery/sources' and method=='GET':return self.out(providers.sources())
            if path in ('/v1/search/external','/v1/discovery/preview') and method=='POST':
                b=self.body();q=b.get('q',b.get('query',''));src=b.get('source','musicbrainz');lim=b.get('limit',10)
                if src=='local':return self.out(dict(a.store.list('tracks',{'q':str(q),'limit':str(lim),'cursor':str(b.get('cursor',''))}),source='local'))
                return self.out(providers.discover(q,src,lim,entity=b.get('entity','recording'),cursor=b.get('cursor',0)))
            if path=='/v1/acquisitions/preview' and method=='POST':return self.out(a.ingest.acquisitions.preview(self.body()))
            if len(p)>=3 and p[:2]==['v1','acquisitions']:
                if len(p)==3 and method=='GET':return self.out(a.ingest.acquisitions.get(p[2]))
                if len(p)==3 and method=='DELETE':return self.out(a.ingest.acquisitions.cancel(p[2]))
                if len(p)==4 and p[3]=='commit' and method=='POST':return self.out(a.ingest.acquisitions.acquire(p[2],confirm=self.body().get('confirm') is True))
            if path=='/v1/playlists' and method=='GET':
                with a.store.db() as c:items=[{'id':r['id'],'name':r['remote_name'],'remote_id':r['remote_id'],'track_count':len(json.loads(r['track_ids'])),'track_ids':json.loads(r['track_ids'])} for r in c.execute('SELECT * FROM managed_playlists ORDER BY created DESC')]
                return self.out({'items':items})
            if method=='GET' and len(p)==4 and p[:2]==['v1','playlists'] and p[3]=='tracks':
                with a.store.db() as c:row=c.execute('SELECT track_ids FROM managed_playlists WHERE id=?',(p[2],)).fetchone()
                if not row:raise KeyError('Playlist not found')
                tracks=[]
                for tid in json.loads(row[0]):
                    try:tracks.append(a.store.track(tid))
                    except KeyError:pass
                return self.out({'items':tracks})
            return self.error(404,'Unknown route','not_found')
        except providers.ProviderError as e:self.error(e.status,str(e),e.code)
        except RemoteError as e:self.error(e.status,str(e),e.code)
        except PermissionError as e:self.error(403,str(e),'forbidden')
        except KeyError as e:self.error(404,str(e).strip("'"),'not_found')
        except (ValueError,TypeError,OverflowError) as e:self.error(400,str(e),'bad_request')
        except (BrokenPipeError,ConnectionResetError,socket.timeout):self.close_connection=True
        except Exception as e:
            # Print class only, not request bodies, remote URLs, paths or credentials.
            print('Unhandled request error:',type(e).__name__,file=sys.stderr)
            self.error(500,'Internal server error','internal_error')

def stable_list(items):
    import hashlib
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()
class Server(http.server.ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,address,app):
        self.app=app
        self.slots=threading.BoundedSemaphore(32)
        if ':' in address[0]:
            self.address_family=socket.AF_INET6
        super().__init__(address,Handler)
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            with contextlib.suppress(OSError):request.sendall(b'HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n')
            self.shutdown_request(request);return
        try:super().process_request(request,client_address)
        except BaseException:self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:super().process_request_thread(request,client_address)
        finally:self.slots.release()

def main(argv=None):
    p=argparse.ArgumentParser(description='Independent MusicHub local server');p.add_argument('--host',default=os.getenv('MUSICHUB_HOST','127.0.0.1'));p.add_argument('--port',type=int,default=int(os.getenv('MUSICHUB_PORT','8080')));p.add_argument('--data-dir',default=os.getenv('MUSICHUB_DATA','./data'));p.add_argument('--managed-dir',default=os.getenv('MUSICHUB_MANAGED_DIR'));p.add_argument('--demo',action='store_true');p.add_argument('--allow-http',action='store_true');p.add_argument('--upload-max-bytes',type=int,default=int(os.getenv('MUSICHUB_UPLOAD_MAX_BYTES','262144000')));args=p.parse_args(argv)
    token=os.getenv('HUB_TOKEN') or ('demo-token' if args.demo else '')
    if not token: p.error('Set HUB_TOKEN to a private random token (or --demo for synthetic metadata only)')
    if not args.demo and len(token)<20:p.error('HUB_TOKEN must contain at least 20 characters outside demo')
    if args.demo and args.host not in ('127.0.0.1','localhost','::1') and token=='demo-token':p.error('Demo default token only allowed on loopback')
    if args.demo:
        os.environ['MUSICHUB_ACQUISITION_ENABLED']='0'
        os.environ.pop('MUSICHUB_MUSICBRAINZ_CONTACT',None)
        nd=Navidrome()
    else:nd=Navidrome(os.getenv('NAVIDROME_URL',''),os.getenv('NAVIDROME_API_KEY',''),os.getenv('NAVIDROME_OWNER',''),args.allow_http or os.getenv('MUSICHUB_ALLOW_HTTP')=='1')
    app=App(args.data_dir,token,args.demo,nd,None if args.demo else args.managed_dir,args.upload_max_bytes);server=Server((args.host,args.port),app)
    url_host=f'[{args.host}]' if server.address_family==socket.AF_INET6 else args.host
    print(f'MusicHub listening at http://{url_host}:{server.server_port}/ (demo={args.demo}); press Ctrl-C to stop',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();app.close()
if __name__=='__main__':main()
