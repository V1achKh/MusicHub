"""Optional production-mode interoperability smoke, verified with official Navidrome 0.66.0.

    python tests/qa_real_navidrome.py --navidrome /path/to/verified/navidrome

Requires the native server binary and ffmpeg on PATH. The test never downloads either;
use the official release for your platform and verify its checksum first. The script
only connects to disposable loopback instances it starts itself. It generates silent
FLAC fixtures, ephemeral credentials and a private playlist; no music service, account
credentials or personal library is needed. The first owner is required only for initial
setup. The player key for the Hub belongs to a different, non-admin test user.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import io
import json
import os
import pathlib
import secrets
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

ROOT = pathlib.Path(__file__).resolve().parents[1]


def unused_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def browser_playback(browser_path, hub, token, nd, private_key, title):
    from playwright.sync_api import sync_playwright

    allowed = {urllib.parse.urlsplit(url).netloc for url in (hub, nd)}
    blocked = []

    def local_only(route):
        if urllib.parse.urlsplit(route.request.url).netloc in allowed:
            route.continue_()
        else:
            blocked.append(True)
            route.abort()

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=browser_path)
        try:
            page = browser.new_page()
            page.route('**/*', local_only)
            page.set_default_timeout(10000)
            page.goto(hub)
            page.get_by_label('Токен доступа').fill(token)
            page.get_by_role('button', name='Подключиться', exact=True).click()
            page.get_by_role('link', name='Настройки', exact=True).click()
            page.get_by_label('Адрес Navidrome').fill(nd)
            page.get_by_label('Личный API-ключ Navidrome').fill(private_key)
            page.get_by_role('button', name='Сохранить до закрытия страницы').click()
            page.get_by_text('Настройки плеера сохранены в памяти.').wait_for()
            page.get_by_role('link', name='Медиатека', exact=True).click()
            page.get_by_role('button', name='Треки', exact=True).click()
            track = page.locator('article').filter(has_text=title)
            track.get_by_role('button', name='Слушать', exact=True).click()
            page.wait_for_function("""origin => {
                const player = document.querySelector('audio');
                return player.currentSrc.startsWith(origin + '/rest/stream.view?') &&
                    player.currentTime > 0.1 && !player.error;
            }""", arg=nd)
            assert not blocked, 'Unexpected non-local browser request'
        finally:
            browser.close()
    print('PASS: Chrome decoded and played the native Navidrome FLAC through the production web UI.')


def mixed_load(call, sync, stream):
    """Run realistic, independent HTTP clients against the disposable stack."""
    gate=threading.Barrier(5,timeout=10)
    count=10_000
    score={}
    csv='artist,title,album,duration_ms\n'+''.join(f'Synthetic {i%101},Fixture {i},Set {i//10},2000\n' for i in range(count))
    blob=io.BytesIO()
    with wave.open(blob,'wb') as audio:
        audio.setparams((1,2,8000,0,'NONE',''))
        audio.writeframes(bytes(32000))
    payload=blob.getvalue()

    def import_tracks():
        data={'provider':'csv','filename':'fixture.csv','content':csv}
        batch=call('/v1/imports',data=data)
        result=call('/v1/imports/'+batch['batch_id']+'/commit',data={})
        assert result['summary']['rows']==count and not result['summary']['ambiguous']
        assert call('/v1/imports',data=data)['batch_id']==batch['batch_id']

    def upload():
        uid=call('/v1/uploads',data={'filename':'fixture.wav','size':len(payload)})['id']
        assert call('/v1/uploads/'+uid+'/content',data=payload,method='PUT')['status']=='validated'
        assert call('/v1/uploads/'+uid+'/commit',data={'title':'Uploaded silence'})['status']=='awaiting_scan'

    def repeated(operation):
        elapsed=[]
        for _ in range(60):
            at=time.perf_counter()
            operation()
            elapsed.append((time.perf_counter()-at)*1000)
            time.sleep(.025)
        return {'samples':len(elapsed),'p95_ms':round(sorted(elapsed)[56],2)}

    def check_page():
        assert len(call('/v1/catalog/tracks?limit=2')['items'])==2

    def measure(name,operation):
        gate.wait()
        start=time.perf_counter()
        samples=operation()
        score[name]=dict(samples or {},wall_seconds=round(time.perf_counter()-start,3))

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        futures=[pool.submit(measure,name,fn) for name,fn in (
            ('import_10000',import_tracks),('navidrome_sync',sync),('wav_upload',upload),
            ('flac_stream',lambda:repeated(stream)),('catalog_page',lambda:repeated(check_page)),
        )]
        for future in futures:future.result()
    page=call('/v1/me/collection?limit=50')
    assert len(page['items'])==50 and page['next_cursor']
    print('PASS mixed load: '+json.dumps(score,sort_keys=True))


def run(navidrome, ffmpeg, browser=None, concurrent_check=False):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def fetch(url, *, data=None, headers=None, raw=False, method=None):
        body = data if isinstance(data,bytes) else (json.dumps(data).encode() if data is not None else None)
        request = urllib.request.Request(url, method=method, data=body,
                                         headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with opener.open(request, timeout=15) as result:
                value = result.read(2_000_000)
                return value if raw else json.loads(value)
        except urllib.error.HTTPError as error:
            # Never include credentials, URL query strings, response bodies or tokens.
            raise RuntimeError(f"HTTP {error.code} at {urllib.parse.urlsplit(url).path}") from None

    def wait(process, url):
        for _ in range(240):
            if process.poll() is not None:
                raise RuntimeError(f"Process exited before serving {urllib.parse.urlsplit(url).path}")
            try:
                fetch(url, raw=True)
                return
            except (OSError, RuntimeError):
                time.sleep(0.1)
        raise RuntimeError("Timed out waiting for local test service")

    def credentials(token):
        return {"Authorization": "Bearer " + token, "X-ND-Authorization": "Bearer " + token}

    with tempfile.TemporaryDirectory(prefix="musichub-interoperability-") as temp, contextlib.ExitStack() as stack:
        state = pathlib.Path(temp)
        (state / "nd").mkdir()
        (state / "music").mkdir()
        env = {k: v for k, v in os.environ.items() if k in {
            "PATH", "SYSTEMROOT", "SystemRoot", "WINDIR", "LD_LIBRARY_PATH", "LANG", "LC_ALL"}}
        env.update(HOME=temp, USERPROFILE=temp, TMPDIR=temp, TEMP=temp, TMP=temp, PYTHONDONTWRITEBYTECODE="1")

        def spawn(command, additions, cwd=state):
            p = subprocess.Popen(command, cwd=cwd, env={**env, **additions},
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

            def stop():
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait(timeout=5)

            stack.callback(stop)
            return p

        titles = ["Silence 1.02", "Silence 1.10", "Silence 2.01", "Other silence"]
        for idx, (disc, track, title) in enumerate([(1, 2, titles[0]), (1, 10, titles[1]),
                                                     (2, 1, titles[2]), (1, 1, titles[3])]):
            artist, album = (("QA Artist", "QA Silence") if idx < 3 else ("Other QA Artist", "Other Silence"))
            subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=16000:cl=mono", "-t", "2", "-metadata", "artist=" + artist,
                            "-metadata", "album=" + album, "-metadata", "title=" + title, "-metadata",
                            "track=" + str(track), "-metadata", "disc=" + str(disc),
                            str(state / "music" / f"fixture{idx}.flac")], check=True, timeout=20)

        nd_port = unused_port()
        prefix = "/mh-qa-" + secrets.token_hex(8)
        nd = f"http://127.0.0.1:{nd_port}" + prefix
        nd_proc = spawn([navidrome, "--address", "127.0.0.1", "--port", str(nd_port), "--baseurl", prefix,
                         "--datafolder", str(state / "nd"), "--musicfolder", str(state / "music"), "--nobanner",
                         "--loglevel", "error"], {"ND_ENABLEEXTERNALSERVICES": "false",
                         "ND_ENABLEINSIGHTSCOLLECTOR": "false", "ND_ENABLEGRAVATAR": "false",
                         "ND_ENABLEARTWORKPRECACHE": "false", "ND_ENABLEPLUGINSSYSTEM": "false"})
        wait(nd_proc, nd + "/app/")
        # Only bootstrap our newly-created, uniquely routed, loopback-only test server.
        admin = fetch(nd + "/auth/createAdmin", data={"username": "qa-admin", "password": secrets.token_urlsafe(34)})
        username = "syntheticregular"
        password = secrets.token_urlsafe(34)
        fetch(nd + "/api/user", data={"userName": username, "name": "Synthetic QA Owner", "password": password,
                                     "isAdmin": False, "libraryIds": [1]}, headers=credentials(admin["token"]))
        owner = fetch(nd + "/auth/login", data={"username": username, "password": password})
        assert owner.get("username") == username and owner.get("isAdmin") is not True
        private_key = "nds_" + "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(22))
        player = fetch(nd + "/api/player", data={"name": "MusicHub synthetic test", "apiKey": private_key},
                       headers=credentials(owner["token"]))
        assert player.get("id"), "Native player enrollment failed"
        token = secrets.token_urlsafe(32)
        hub_headers = {"Authorization": "Bearer " + token}
        p = unused_port()
        hub = f"http://127.0.0.1:{p}"
        hp = spawn([sys.executable, "-B", "-m", "hub", "--host", "127.0.0.1", "--port", str(p), "--data-dir",
                    str(state / "hub"), "--allow-http"], {"NAVIDROME_URL": nd, "NAVIDROME_API_KEY": private_key,
                    "NAVIDROME_OWNER": username, "HUB_TOKEN": token}, ROOT)
        wait(hp, hub + "/v1/health")
        assert fetch(hub + "/v1/health")["demo"] is False

        def job(j):
            for _ in range(300):
                obj = fetch(hub + "/v1/jobs/" + j["job_id"], headers=hub_headers)
                if obj["status"] == "done":
                    return obj["result"]
                if obj["status"] in ("failed", "needs_review"):
                    raise RuntimeError(f"{obj['kind']} job: {obj['status']}: {obj['error']}")
                time.sleep(0.1)
            raise RuntimeError("Timed out waiting for MusicHub job")

        # First-run scanning is asynchronous; use a bounded, isolated retry only for a not-yet-indexed library.
        for _ in range(35):
            job(fetch(hub + "/v1/sync", data={}, headers=hub_headers))
            tracks = fetch(hub + "/v1/catalog/tracks", headers=hub_headers)["items"]
            if len(tracks) == len(titles):
                break
            time.sleep(0.4)
        assert {t["title"] for t in tracks} == set(titles), "Catalog did not mirror the synthetic fixture"
        reference = {t["title"]: t for t in tracks}
        remote_ids = [reference[name]["navidrome_id"] for name in titles[:3]]

        def sub_args(**kw):
            return urllib.parse.urlencode({"apiKey": private_key, "v": "1.16.1", "c": "MusicHub", **kw})

        stream = fetch(nd + "/rest/stream.view?" + sub_args(id=remote_ids[0]), raw=True)
        assert stream == (state / "music" / "fixture0.flac").read_bytes(), "Direct stream is not the own fixture"
        if browser:
            browser_playback(browser, hub, token, nd, private_key, titles[0])
        if concurrent_check:
            def call(path,**kwargs):return fetch(hub+path,headers=hub_headers,**kwargs)
            def rescan():
                result=job(call('/v1/sync',data={}))
                assert result['tracks']==len(titles)
            def check_stream():
                assert fetch(nd+'/rest/stream.view?'+sub_args(id=remote_ids[0]),raw=True)==stream
            mixed_load(call,rescan,check_stream)
        rec = fetch(hub + "/v1/recommendations", data={"mode": "next", "limit": 2}, headers=hub_headers)
        aid = reference[titles[0]]["album_id"]
        assert any(it["album"]["id"] == aid for it in rec["items"])
        post = hub + "/v1/recommendations/" + rec["id"] + "/publish"
        first = fetch(post, data={"album_id": aid}, headers=hub_headers)
        result = job(first)
        assert result["verified"] and result["songs"] == 3
        assert fetch(post, data={"album_id": aid}, headers=hub_headers)["job_id"] == first["job_id"]
        body = fetch(nd + "/rest/getPlaylist.view?" + sub_args(id=result["playlist_id"], f="json"))
        playlist = body["subsonic-response"]["playlist"]
        assert [x["id"] for x in playlist["entry"]] == remote_ids and playlist["owner"] == username
        # Unlike Navidrome's JSON omitempty, XML unambiguously exports public=false.
        import xml.etree.ElementTree as ET
        xml = ET.fromstring(fetch(nd + "/rest/getPlaylist.view?" + sub_args(id=result["playlist_id"], f="xml"), raw=True))
        assert xml.find("{*}playlist").attrib["public"] == "false"
        # Revoke the *test* key using the native owner UI API, then require a fresh sync failure.
        fetch(nd + "/api/player/" + urllib.parse.quote(player["id"], safe=""),
              headers=credentials(owner["token"]), method="DELETE", raw=True)
        status = fetch(hub + "/v1/sync", data={}, headers=hub_headers)
        for _ in range(120):
            record = fetch(hub + "/v1/jobs/" + status["job_id"], headers=hub_headers)
            if record["status"] == "failed":
                break
            if record["status"] == "done":
                raise AssertionError("Revoked Navidrome credentials unexpectedly worked")
            time.sleep(.1)
        else:
            raise AssertionError("No definitive failed sync after revocation")
        try:
            fetch(hub + "/v1/catalog/tracks", headers=hub_headers)
        except RuntimeError as err:
            if not str(err).startswith("HTTP 403 "):
                raise
        else:
            raise AssertionError("Catalog not locked after Navidrome revoked access")
        print("PASS: native Navidrome + production MusicHub; non-admin key, 4 own silent tracks, exact FLAC direct "
              "playback, 3-track ordered private playlist, idempotent publish; key revocation locks Hub catalog. "
              "External integrations disabled.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--navidrome", required=True, help="Installed official executable, not an URL")
    p.add_argument("--ffmpeg", default="ffmpeg", help="Installed FFmpeg executable")
    p.add_argument("--browser", help="Chromium executable for optional production web playback check (requires Playwright)")
    p.add_argument("--mixed-load", action="store_true", help="Also exercise concurrent import, catalog sync, upload and stream")
    args = p.parse_args()
    binary = shutil.which(args.navidrome)
    ffmpeg_bin = shutil.which(args.ffmpeg)
    if not binary or not ffmpeg_bin:
        p.error("Verify the Navidrome and ffmpeg executable paths; no installer is bundled.")
    run(str(pathlib.Path(binary).resolve()), str(pathlib.Path(ffmpeg_bin).resolve()), args.browser,args.mixed_load)
