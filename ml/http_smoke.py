#!/usr/bin/env python3
"""Verify the model-refresh HTTP flow only against an explicitly disposable local demo server."""
import argparse
import json
import time
from urllib import error, parse, request


def run(url, token):
    parts=parse.urlsplit(url)
    if parts.hostname not in {"127.0.0.1","localhost","::1"} or parts.scheme not in {"http","https"}:
        raise ValueError("the smoke check accepts only loopback demo servers")
    def call(method,path,body=None):
        data=json.dumps(body).encode() if body is not None else None
        req=request.Request(url.rstrip("/") + path,data=data,method=method,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"})
        with request.urlopen(req,timeout=10) as r:
            return json.load(r)
    if not call("GET","/v1/health").get("demo"):
        raise ValueError("refusing to modify a non-demo server")
    albums=call("GET","/v1/catalog/albums?limit=20")["items"]
    assert len(albums)>=3,"expected at least three synthetic albums"
    seed=albums[0]["id"]
    call("PUT","/v1/me/ratings/album/"+parse.quote(seed,safe=""),{"value":5,"reaction":"like"})
    job=call("POST","/v1/jobs/model-refresh",{})
    job_id=job.get("job_id",job.get("id")); assert job_id
    deadline=time.monotonic()+25
    while time.monotonic()<deadline:
        loaded=call("GET","/v1/jobs/"+parse.quote(job_id,safe=""))
        if loaded["status"] in {"done","completed","succeeded","success"}: break
        if loaded["status"] in {"failed","error","cancelled"}:
            raise RuntimeError("model refresh failed: "+str(loaded.get("error")))
        time.sleep(.15)
    else: raise RuntimeError("model refresh did not complete")
    active=call("GET","/v1/models/active")
    # Support the direct artifact response or a small metadata envelope.
    actual=active.get("artifact") or active.get("model") or active
    if not isinstance(actual,dict): actual=active
    assert actual.get("schema_version")==1 and actual.get("model_version","").startswith("local-recs/"), active
    assert actual.get("snapshot_id") and actual.get("snapshot_sha256"),"missing identity"
    local=actual["playable"]; assert local and all(r.get("playable") for r in local)
    assert all(r["album_id"] in {a["id"] for a in albums} for r in local)
    result=call("POST","/v1/recommendations",{"seed_album_id":seed,"mode":"next","limit":3})
    assert result.get("id") and result["items"]
    assert all(row["album"]["id"]!=seed and row["reason"] for row in result["items"])
    with_prior=call("POST","/v1/recommendations",{"mode":"next","limit":3})
    assert any("модель" in row["reason"] for row in with_prior["items"]), "activated model wasn't visible in recommendations"
    print(json.dumps({"model_used_by_http":True,"job":"complete","algorithm":actual.get("algorithm"),"artifact_candidates":len(local),"recommended":len(result["items"]),"seed_excluded":True}))


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--url",default="http://127.0.0.1:8080");p.add_argument("--token",default="demo-token");p.add_argument("--disposable-demo",action="store_true",required=True)
    opt=p.parse_args();run(opt.url,opt.token)
