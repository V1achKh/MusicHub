"""Exercise the API assumptions of the Android screens against a fresh local Hub.
Run from project root: python android/qa/api_contract.py. No external API or media.
"""
from __future__ import annotations
import json
import pathlib
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[2]

def main():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory() as data:
        server = subprocess.Popen([sys.executable, "-m", "hub", "--demo", "--port", str(port),
                                   "--data-dir", data], cwd=ROOT, stdout=subprocess.DEVNULL)
        try:
            def call(path, body=None, method=None, binary=False):
                req = urllib.request.Request("http://127.0.0.1:%d/v1/%s" % (port, path),
                    data=None if body is None else json.dumps(body).encode("utf-8"),
                    headers={"Authorization":"Bearer demo-token", "Content-Type":"application/json"},
                    method=method)
                with urllib.request.urlopen(req,timeout=10) as response:
                    return response.read() if binary else json.load(response)
            for _ in range(60):
                if server.poll() is not None: raise RuntimeError("Demo server exited")
                try: call("health"); break
                except (OSError,ValueError): time.sleep(.1)
            assert call("config")["demo"] is True
            page=call("catalog/albums?limit=1&cursor=")
            assert page["items"] and page["next_cursor"]
            album=page["items"][0]
            assert call("artists/"+album["artist_id"]+"/discography")["albums"]
            tracks=call("albums/"+album["id"]+"/tracks")["items"]
            assert tracks and [ (x["disc"],x["track"]) for x in tracks ] == sorted((x["disc"],x["track"]) for x in tracks)
            tr=tracks[0]
            assert call("demo/audio/"+tr["id"],binary=True)[:4] == b"RIFF"
            call("me/ratings/track/"+tr["id"],{"value":4,"reaction":"like"},"PUT")
            assert call("me/ratings/track/"+tr["id"])["value"]==4
            call("me/history/settings",{"enabled":True},"PUT")
            event={"event_id":"android-contract-event","session_id":"android-qa","sequence":1,"track_id":tr["id"],
                   "event_type":"heartbeat","position_ms":15000,"duration_ms":90000,"played_delta_ms":15000,
                   "client_recorded_at":"2026-01-01T00:00:15Z","context":"manual_album"}
            assert call("me/playback/events",{"events":[event]})["accepted"]==1
            assert call("me/playback/events",{"events":[event]})["duplicates"]==1
            rec=call("recommendations",{"mode":"next","seed_album_id":album["id"],"limit":3})
            assert rec["items"] and rec["items"][0]["album"]["id"] and rec["items"][0]["reason"]
            batch=call("imports",{"provider":"csv","filename":"android.csv",
                                  "content":"artist,title,album\nTest artist,Fixture One,Test album\nTest artist,Fixture Two,Test album"})
            call("imports/"+batch["batch_id"]+"/commit",{})
            first=call("me/collection?limit=1&q=fixture&sort=title")
            assert first["items"][0]["title"]=="Fixture One" and first["next_cursor"]
            second=call("me/collection?limit=1&q=fixture&sort=title&cursor="+first["next_cursor"])
            assert second["items"][0]["title"]=="Fixture Two" and second["next_cursor"] is None
            call("me/history",method="DELETE")
            assert not call("me/history")["items"]
            print("PASS Android HTTP contract: settings, catalog and collection pages, discography, album order, demo stream, ratings, history, recs.")
        finally:
            server.terminate()
            try:server.wait(5)
            except subprocess.TimeoutExpired:server.kill();server.wait()

if __name__=="__main__":main()
