import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

from hub.__main__ import Server
from hub.app import App
from hub.imports import ImportService, SCHEMA as IMPORT_SCHEMA
from hub.store import Store
from pathlib import Path


class ShelvesAndAccess(unittest.TestCase):
    def setUp(self):
        directory=tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app=App(directory.name,'synthetic-token')
        self.addCleanup(self.app.close)
        server=Server(('127.0.0.1',0),self.app)
        self.base=f'http://127.0.0.1:{server.server_port}'
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.http=urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self,path,method='GET',token=True):
        headers={'Authorization':'Bearer synthetic-token'} if token else {}
        req=urllib.request.Request(self.base+path,headers=headers,method=method)
        with self.http.open(req,timeout=5) as response:
            body=response.read()
            return json.loads(body),len(body)

    def test_returns_only_the_requested_page_of_100000(self):
        def rows():
            for i in range(100_000):
                yield str(i),json.dumps({'artist':'Пример','title':f'作品 {i:06d}','album':'Demo'}),None
        with self.app.store.db() as c:
            c.executemany('INSERT INTO im_record VALUES(?,?,?)',rows())
            c.execute("INSERT INTO im_source SELECT 'csv','fixture',id,id,'{}',0 FROM im_record")
        first,size=self.call('/v1/me/collection?limit=50&source=csv&sort=title')
        self.assertEqual(len(first['items']),50)
        self.assertLess(size,32*1024)
        second,_=self.call('/v1/me/collection?limit=50&source=csv&sort=title&cursor='+first['next_cursor'])
        self.assertEqual(second['items'][0]['title'],'作品 000050')
        search,_=self.call('/v1/me/wishlist?'+urllib.parse.urlencode({'q':'作品 099999','status':'wishlist'}))
        self.assertEqual([row['id'] for row in search['items']],['99999'])
        self.assertIsNone(search['next_cursor'])

    def test_only_dirty_names_reconcile_and_reads_do_not_write(self):
        self.app.close()
        first=self.app.imports.preview({'provider':'csv','filename':'fixture.csv','content':
            'artist,title,album,duration_ms\nА,Песня,Альбом,8000\nБ,Песня,Альбом,8000'})
        self.app.imports.commit(first['batch_id'])
        with self.app.store.db() as c:
            self.app.store.upsert_track(c,dict(id='t',title='Песня',artist='А',album='Альбом',duration=8))
        self.assertEqual(len(self.call('/v1/me/wishlist')[0]['items']),2)
        self.app.imports.relink_pending()
        self.assertEqual([r['artist'] for r in self.call('/v1/me/wishlist')[0]['items']],['Б'])
        with self.app.store.db() as c:c.execute("UPDATE tracks SET title='Different' WHERE id='t'")
        self.app.imports.relink_pending()
        self.assertEqual(len(self.call('/v1/me/wishlist')[0]['items']),2)

    def test_legacy_imports_and_external_wishlist_survive_index_migration(self):
        store=Store(Path(self.app.data_dir)/'legacy.sqlite3')
        with store.db() as c:
            for stmt in IMPORT_SCHEMA:c.execute(stmt)
            info=json.dumps({'artist':'А','title':'Песня','album':'Альбом','duration_ms':8000})
            c.execute('INSERT INTO im_record VALUES(?,?,NULL)',('old',info))
            c.execute('INSERT INTO im_source VALUES(?,?,?,?,?,0)',('csv','fixture','ext','old',info))
            c.execute("INSERT INTO external_wishlist VALUES('outside','musicbrainz','id','Another','Demo','',NULL,'2026-01-01')")
            store.upsert_track(c,dict(id='t',artist='А',title='Песня',album='Альбом',duration=8))
        service=ImportService(store)
        service.relink_pending()
        self.assertEqual(service.collection()['items'][0]['track_id'],'t')
        self.assertEqual([r['id'] for r in service.wishlist()['items']],['outside'])
        self.assertEqual(ImportService(store).collection(),service.collection())

    def test_revocation_blocks_other_catalog_paths(self):
        jid,_=self.app.store.jobs_create('sync',{})
        with self.app.store.db() as c:
            c.execute("UPDATE jobs SET status='done',result=? WHERE id=?",('{"tracks":42}',jid))
        self.app.store.set('nav_access','denied')
        blocked={
            'GET':('catalog/tracks','catalog/albums','catalog/artists','tracks/t','albums/a/tracks',
                   'artists/a/discography','me/collection','me/wishlist','me/history','me/stats',
                   'imports/b/matches','imports/b','imports/playlists','playlists','playlists/p/tracks',
                   'models/active','me/ratings/track/t','uploads/u','acquisitions/u'),
            'POST':('recommendations','recommendations/r/feedback','recommendations/r/publish',
                    'jobs/model-refresh','discovery/preview','search/external','imports',
                    'imports/b/commit','imports/playlists/p/publish','uploads/u/commit','me/playback/events'),
            'PUT':('imports/b/matches/m','me/ratings/track/t','me/albums/a/progress'),
        }
        for method,paths in blocked.items():
            for path in paths:
                with self.subTest(path=path,method=method):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        self.call('/v1/'+path,method)
                    with error.exception as reply:
                        self.assertEqual(reply.code,403)
                        self.assertEqual(json.load(reply)['code'],'access_denied')
        self.assertFalse(self.call('/v1/me/history/settings')[0]['enabled'])
        self.assertTrue(self.call('/v1/me/history','DELETE')[0]['ok'])
        self.assertNotIn('result',self.call('/v1/jobs/'+jid)[0])
        self.assertIn('job_id',self.call('/v1/sync','POST')[0])
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.call('/v1/me/collection',token=False)
        error.exception.close()
        self.assertEqual(error.exception.code,401)

    def test_discovery_is_opt_in_and_separate_from_local_candidates(self):
        with self.app.store.db() as c:
            self.app.store.upsert_track(c,dict(id='t',title='Signal',artist='Known',artist_id='a',album='Album',album_id='b',year=2020))
        with patch('hub.app.providers.album_candidates',return_value=[
            {'id':'external-1','year':2020,'artist':'Known','title':'Local name'},
            {'id':'external-2','year':2021,'artist':'Unknown','title':'External album'},
        ]) as remote:
            self.assertNotIn('discovery',self.app.recommend({'seed_album_id':'b'}))
            remote.assert_not_called()
            result=self.app.recommend({'seed_album_id':'b','include_discovery':True})
            remote.assert_called_once_with(2020)
        self.assertEqual(result['items'],[])
        self.assertEqual([(r['id'],r['playable']) for r in result['discovery']],[('external-2',False)])
