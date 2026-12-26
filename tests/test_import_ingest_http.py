"""Entrypoint-level regression test, running a disposable demo server on loopback."""
import io,json,os,socket,subprocess,sys,tempfile,time,unittest,wave
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
class EntryPointTests(unittest.TestCase):
    def test_import_upload_and_policy(self):
        with tempfile.TemporaryDirectory() as state:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            prefix=f"http://127.0.0.1:{port}";headers={"Authorization":"Bearer demo-token"}
            def call(path,payload=None,method=None,raw=False):
                h=dict(headers);body=payload
                if payload is not None and not isinstance(payload,bytes):
                    h["Content-Type"]="application/json";body=json.dumps(payload).encode()
                with urlopen(Request(prefix+path,data=body,headers=h,method=method),timeout=10) as r:
                    b=r.read()
                    return b if raw else json.loads(b)
            env=dict(os.environ);env.update(MUSICHUB_ACQUISITION_ENABLED="0",HUB_TOKEN="demo-token",NAVIDROME_URL="",NAVIDROME_API_KEY="",NAVIDROME_OWNER="",PYTHONDONTWRITEBYTECODE="1")
            server=subprocess.Popen([sys.executable,"-m","hub","--demo","--data-dir",state,"--port",str(port)],cwd=Path(__file__).parents[1],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            try:
                for _ in range(120):
                    if server.poll() is not None:self.fail("Server failed: "+server.stderr.read(700).decode())
                    try:
                        if call("/v1/health")["status"]=="ok":break
                    except (URLError,TimeoutError):pass
                    time.sleep(.05)
                # Every state-changing media/metadata route rejects a missing token before input processing.
                for route in ("/v1/imports","/v1/uploads","/v1/acquisitions/preview"):
                    with self.assertRaises(HTTPError) as denied:
                        urlopen(Request(prefix+route,data=b"{}",headers={"Content-Type":"application/json"}),timeout=3)
                    self.assertEqual(denied.exception.code,401);denied.exception.close()
                self.assertEqual(call("/v1/config")["acquisition_enabled"],False)
                sample="artist,title,album,duration_ms,external_id\nExample,Silence,Fixture,1000,local-id"
                b=call("/v1/imports",{"provider":"spotify","source_account_key":"demo","filename":"tracks.csv","content":sample})
                self.assertEqual(b["status"],"preview");self.assertEqual(call("/v1/imports/"+b["batch_id"]+"/matches")["items"][0]["status"],"unmatched")
                result=call("/v1/imports/"+b["batch_id"]+"/commit",{},method="POST")
                self.assertTrue(result["ok"]);self.assertEqual(call("/v1/me/wishlist")["items"][0]["title"],"Silence")
                f=io.BytesIO()
                with wave.open(f,"wb") as w:w.setparams((1,2,8000,0,"NONE",""));w.writeframes(bytes(16000))
                data=f.getvalue()
                u=call("/v1/uploads",{"filename":"silence.wav","size":len(data)})
                uid=u["id"]
                self.assertEqual(call("/v1/uploads/"+uid+"/content",data,"PUT")["status"],"validated")
                t=call("/v1/uploads/"+uid+"/commit",{"artist":"Example","album":"Fixture","title":"Silence"})
                self.assertTrue(t["demo_local_playable"]);self.assertEqual(call("/v1/demo/audio/"+t["track_id"],raw=True),data)
                deadline=time.monotonic()+5
                while call("/v1/me/wishlist")["items"] and time.monotonic()<deadline:time.sleep(.05)
                self.assertEqual(call("/v1/me/wishlist")["items"],[])
                self.assertEqual(call("/v1/me/collection")["items"][0]["track_id"],t["track_id"])
                with self.assertRaises(HTTPError) as err:call("/v1/acquisitions/preview",{"source_id":"demo","asset_id":"test","permission_id":"test"})
                self.assertEqual(err.exception.code,403);err.exception.close()
            finally:
                server.terminate()
                try:server.wait(5)
                except subprocess.TimeoutExpired:server.kill();server.wait()
                server.stderr.close()
if __name__=="__main__":unittest.main()
