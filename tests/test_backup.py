import io
import os
import tempfile
import unittest
import wave
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from hub.app import App
from hub.backup import create, restore, verify


class BackupTests(unittest.TestCase):
    def test_live_backup_and_restore(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            source=root/'data'
            original=root/'original'
            original.mkdir()
            app=App(source,'disposable',demo=True)
            audio=io.BytesIO()
            with wave.open(audio,'wb') as wav:
                wav.setparams((1,2,8000,0,'NONE',''))
                wav.writeframes(bytes(16000))
            contents=audio.getvalue()
            (original/'日本語.wav').write_bytes(contents)
            try:
                app.rating('album','a1',{'value':5,'reaction':'like'})
                app.history_setting({'enabled':True})
                app.playback({'events':[{'event_id':'e','session_id':'s','track_id':'a1t1','sequence':0,'event_type':'start','position_ms':0,'duration_ms':8000}]})
                batch=app.imports.preview({'provider':'csv','filename':'fixture.csv','content':
                    'artist,title,album,duration_ms,playlist\nИсполнитель,作品,Альбом,8000,Тестовый список'})
                app.imports.commit(batch['batch_id'])
                up=app.ingest.create({'filename':'fixture.wav','size':len(contents)})
                app.ingest.write(up['id'],io.BytesIO(contents),len(contents))
                app.ingest.commit(up['id'],{'title':'Private fixture'})
                app.build_model('fixture')
                with app.store.read() as c:
                    expected={table:[tuple(r) for r in c.execute('SELECT * FROM '+table+' ORDER BY 1')] for table in
                              ('settings','ratings','playback_events','im_record','im_source','im_playlist','im_entry')}
                snapshot=create(source,root/'snapshots',original=original)
                app.rating('album','a1',{'value':1})
                verify(snapshot)
                recovered=restore(snapshot,root/'fresh')
                restored=App(recovered,'disposable',demo=True)
                try:
                    with restored.store.read() as c:
                        self.assertEqual(expected,{table:[tuple(r) for r in c.execute('SELECT * FROM '+table+' ORDER BY 1')] for table in expected})
                        local=Path(c.execute('SELECT local_path FROM tracks WHERE local_path IS NOT NULL').fetchone()[0])
                    self.assertTrue(local.is_relative_to(recovered/'managed'))
                    self.assertEqual(local.read_bytes(),contents)
                    self.assertEqual((recovered/'original'/'日本語.wav').read_bytes(),contents)
                finally:restored.close()
                with self.assertRaises(ValueError):restore(snapshot,recovered)
                managed=next((snapshot/'managed').rglob('*.wav'))
                managed.write_bytes(b'modified')
                with self.assertRaisesRegex(ValueError,'checksum'):restore(snapshot,root/'corrupt')
                self.assertFalse((root/'corrupt').exists())
            finally:app.close()

    @unittest.skipUnless(find_spec('cryptography'),'optional backup encryption dependency')
    def test_encrypted_environment_and_retention(self):
        from cryptography.fernet import Fernet
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            app=App(root/'data','disposable',demo=True)
            app.close()
            secrets=root/'server.env'
            secrets.write_bytes(b'HUB_TOKEN=fixture-private\n')
            with patch.dict(os.environ,{'MUSICHUB_BACKUP_KEY':Fernet.generate_key().decode('ascii')}):
                first=create(app.data_dir,root/'snapshots',secrets=secrets)
                second=create(app.data_dir,root/'snapshots',secrets=secrets,keep=1)
                self.assertFalse(first.exists())
                self.assertNotIn(secrets.read_bytes(),(second/'server.env.fernet').read_bytes())
                with patch.dict(os.environ,{'MUSICHUB_BACKUP_KEY':Fernet.generate_key().decode('ascii')}):
                    with self.assertRaisesRegex(ValueError,'Invalid backup key'):restore(second,root/'wrong')
                self.assertFalse((root/'wrong').exists())
                self.assertEqual((restore(second,root/'fresh')/'server.env').read_bytes(),secrets.read_bytes())
