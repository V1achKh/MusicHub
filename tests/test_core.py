import concurrent.futures, json, tempfile, threading, unittest, urllib.parse, http.server, os, sys, pathlib, subprocess, time, urllib.request, urllib.error
from hub.store import Store
from hub.navidrome import Navidrome,RemoteError

class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_POST(self):
        n=int(self.headers.get('Content-Length',0));p=urllib.parse.parse_qs(self.rfile.read(n).decode(),keep_blank_values=True);m=self.path.split('/')[-1].split('.')[0];state=self.server.state
        if p.get('apiKey')!=['fixture-key'] or state.get('denied'):
            data={'status':'failed','error':{'code':40}}
        elif m=='ping':data={'status':'ok','version':'1.16.1'}
        elif m=='search3':
            at=int(p.get('songOffset',['0'])[0]);count=int(p.get('songCount',['500'])[0])
            if state.get('fail_second') and at>0:data={'status':'failed','error':{'code':0}}
            else:data={'status':'ok','searchResult3':{'song':state['songs'][at:at+count]}}
        elif m=='createPlaylist':
            pid=p.get('playlistId',[None])[0]
            if pid is None:
                state['counter']+=1;pid='p'+str(state['counter']);state['lists'][pid]={'id':pid,'owner':'fixture','public':True,'name':p['name'][0],'entry':[]}
            else:state['lists'][pid]['entry']=[{'id':i} for i in p.get('songId',[])]
            data={'status':'ok','playlist':state['lists'][pid]}
        elif m=='updatePlaylist':
            pid=p['playlistId'][0]
            if 'public' in p:state['lists'][pid]['public']=p['public']==['true']
            if 'name' in p:state['lists'][pid]['name']=p['name'][0]
            data={'status':'ok'}
        elif m=='getPlaylist':
            record=state['lists'][p['id'][0]]
            if p.get('f')==['xml']:
                value='true' if record['public'] else 'false';b=f'<subsonic-response status="ok"><playlist id="{record["id"]}" owner="{record["owner"]}" public="{value}"/></subsonic-response>'.encode();self.send_response(200);self.send_header('Content-Type','application/xml');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b);return
            record=dict(record)
            if state.get('omit_false') and record.get('public') is False:record.pop('public')
            data={'status':'ok','playlist':record,'type':state.get('server_type','navidrome')}
        else:data={'status':'failed','error':{'code':70}}
        b=json.dumps({'subsonic-response':data}).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)

class NavidromeTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory();self.store=Store(pathlib.Path(self.dir.name)/'catalog.db');self.server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Mock);self.server.state={'counter':0,'lists':{},'songs':[dict(id=str(i),title='Synthetic item '+str(i),artist='Fixture artist',artistId='artist',album='Fixture album',albumId='album',year=2020,genre='Ambient',discNumber=1,track=i+1,duration=5) for i in range(501)]};self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start();self.remote=Navidrome('http://127.0.0.1:'+str(self.server.server_address[1]),'fixture-key','fixture',True)
    def tearDown(self):self.server.shutdown();self.server.server_close();self.dir.cleanup()
    def test_paged_sync_and_partial_failure(self):
        self.assertEqual(self.remote.sync(self.store)['tracks'],501);self.assertEqual(self.store.list('tracks',{'limit':1})['total'],501)
        self.remote.sync(self.store);self.assertEqual(self.store.list('tracks',{'limit':1})['total'],501)
        self.server.state['fail_second']=True
        with self.assertRaises(RemoteError):self.remote.sync(self.store)
        self.assertEqual(self.store.list('tracks',{'limit':1})['total'],501)
        self.server.state['denied']=True
        with self.assertRaises(RemoteError):self.remote.sync(self.store)
        self.assertEqual(self.store.get('nav_access'),'denied')
    def test_private_playlist_order_and_repeats(self):
        self.remote.sync(self.store);tracks=self.store.list('tracks',{'limit':3})['items'];ids=[tracks[2]['id'],tracks[0]['id'],tracks[2]['id']];r=self.remote.publish(self.store,ids,'job1','MusicHub fixture');self.assertTrue(r['verified']);p=self.server.state['lists'][r['playlist_id']];self.assertFalse(p['public']);self.assertEqual([x['id'] for x in p['entry']],[tracks[2]['navidrome_id'],tracks[0]['navidrome_id'],tracks[2]['navidrome_id']]);
        with self.assertRaises(RemoteError): self.remote.publish(self.store,ids,'job1','MusicHub fixture')
        self.assertEqual(self.server.state['counter'],1)
    def test_navidrome_json_omits_false_xml_confirms_private(self):
        self.server.state['omit_false']=True;self.remote.sync(self.store);tracks=self.store.list('tracks',{'limit':2})['items'];result=self.remote.publish(self.store,[x['id'] for x in tracks],'xmljob','XML private');self.assertTrue(result['verified'])
    def test_unknown_server_omission_not_private(self):
        self.server.state['omit_false']=True;self.server.state['server_type']='other';self.remote.sync(self.store);tracks=self.store.list('tracks',{'limit':2})['items']
        with self.assertRaises(RemoteError):self.remote.publish(self.store,[x['id'] for x in tracks],'xmljob','Cannot verify')
        self.assertEqual(self.server.state['lists']['p1']['entry'],[])
    def test_deleted_track_requires_two_scans(self):
        self.remote.sync(self.store);self.server.state['songs'].pop();self.remote.sync(self.store)
        with self.store.db() as c:self.assertEqual(c.execute('SELECT available FROM tracks WHERE navidrome_id=\'500\'').fetchone()[0],1)
        self.remote.sync(self.store)
        with self.store.db() as c:self.assertEqual(c.execute('SELECT available FROM tracks WHERE navidrome_id=\'500\'').fetchone()[0],0)

class EntrypointTests(unittest.TestCase):
    def test_http_demo_ipv6_loopback(self):
        import socket
        try:
            with socket.socket(socket.AF_INET6) as sock:
                sock.bind(('::1', 0))
        except OSError:
            self.skipTest('IPv6 loopback is unavailable')

        env=dict(os.environ, HUB_TOKEN='demo-token')
        with tempfile.TemporaryDirectory() as data:
            with subprocess.Popen(
                [sys.executable, '-m', 'hub', '--demo', '--host', '::1', '--port', '0', '--data-dir', data],
                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as process:
                try:
                    with concurrent.futures.ThreadPoolExecutor(1) as pool:
                        line=pool.submit(process.stdout.readline)
                        try:
                            output=line.result(timeout=10)
                        finally:
                            if not line.done():
                                process.kill()
                    self.assertRegex(output, r'^MusicHub listening at http://\[::1\]:[1-9][0-9]*/ ')
                    url=output.split()[3]
                    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(url+'v1/health', timeout=5) as response:
                        self.assertTrue(json.load(response)['demo'])
                finally:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=5)

    def test_http_demo(self):
        with tempfile.TemporaryDirectory() as d:
            import socket
            with socket.socket() as sock:
                sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
            env=dict(os.environ);env.update(NAVIDROME_URL='https://invalid.example.invalid',NAVIDROME_API_KEY='fixture-never-send',MUSICHUB_MUSICBRAINZ_CONTACT='fixture@example.invalid',MUSICHUB_ACQUISITION_ENABLED='1',HUB_TOKEN='demo-token')
            p=subprocess.Popen([sys.executable,'-m','hub','--demo','--port',str(port),'--data-dir',d],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=env)
            base='http://127.0.0.1:'+str(port)
            def call(path,method='GET',body=None,token=True,raw=False):
                b=json.dumps(body).encode() if body is not None else None;h={'Content-Type':'application/json'}
                if token:h['Authorization']='Bearer demo-token'
                with urllib.request.urlopen(urllib.request.Request(base+path,data=b,headers=h,method=method),timeout=10) as r:
                    return r.read() if raw else json.load(r)
            try:
                for _ in range(40):
                    try:call('/v1/health');break
                    except OSError:time.sleep(.1)
                self.assertEqual(call('/v1/health')['status'],'ok')
                cfg=call('/v1/config');self.assertFalse(cfg['navidrome_configured']);self.assertFalse(cfg['acquisition_enabled'])
                self.assertIn(b'MusicHub',call('/',raw=True));self.assertIn(b'function',call('/app.js',raw=True))
                with self.assertRaises(urllib.error.HTTPError) as e:call('/v1/catalog/tracks',token=False)
                self.assertEqual(e.exception.code,401)
                p1=call('/v1/catalog/tracks?limit=2&q=Prism');self.assertEqual(len(p1['items']),2);p2=call('/v1/catalog/tracks?limit=2&q=Prism&cursor='+urllib.parse.quote(p1['next_cursor']));self.assertNotEqual(p1['items'][0]['id'],p2['items'][0]['id'])
                self.assertEqual(call('/v1/albums/a1/tracks')['items'][2]['disc'],2)
                x=call('/v1/me/ratings/album/a1','PUT',{'value':5,'reaction':'like'});self.assertEqual(x['value'],5)
                rec=call('/v1/recommendations','POST',{'seed_album_id':'a1'});self.assertTrue(rec['items']);self.assertNotIn('a1',[x['album']['id'] for x in rec['items']])
                job=call('/v1/recommendations/'+rec['id']+'/publish','POST',{'album_id':rec['items'][0]['album']['id']})
                for _ in range(40):
                    result=call('/v1/jobs/'+job['job_id'])
                    if result['status']!='queued' and result['status']!='running':break
                    time.sleep(.05)
                self.assertEqual(result['status'],'done');self.assertTrue(result['result']['demo']);self.assertFalse(result['result']['remote_published']);pls=call('/v1/playlists')['items'];self.assertEqual(len(call('/v1/playlists/'+pls[0]['id']+'/tracks')['items']),pls[0]['track_count'])
                self.assertTrue(call('/v1/demo/audio/a1t1',raw=True).startswith(b'RIFF'))
                with self.assertRaises(urllib.error.HTTPError) as e:call('/v1/me/playback/events','POST',{'events':[]})
                self.assertEqual(e.exception.code,403);call('/v1/me/history/settings','PUT',{'enabled':True});event={'event_id':'fixture','session_id':'s','sequence':1,'track_id':'a1t1','event_type':'heartbeat','position_ms':2000,'duration_ms':8000,'played_delta_ms':2000};self.assertEqual(call('/v1/me/playback/events','POST',{'events':[event]})['accepted'],1);self.assertEqual(call('/v1/me/playback/events','POST',{'events':[event]})['duplicates'],1);call('/v1/me/history','DELETE');self.assertEqual(call('/v1/me/stats')['events'],0)
            finally:
                p.terminate()
                try:p.wait(5)
                except subprocess.TimeoutExpired:p.kill();p.wait()
                if p.stderr:p.stderr.close()
if __name__=='__main__':unittest.main()
