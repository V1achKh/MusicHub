#!/usr/bin/env python3
"""Measure the actual packaged server, NOT one of the three language workers.
Starts an isolated loopback process against a throwaway metadata-only collection."""
import argparse, concurrent.futures, csv, hashlib, json, os, platform, secrets, socket, statistics, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from hub.store import Store
def mdigest():return {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'hub').rglob('*.py')}
def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--size',default='10000,50000,100000');parser.add_argument('--requests',type=int,default=200);parser.add_argument('--workers',type=int,default=4);parser.add_argument('--out',required=True,type=Path);args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False);result={'source_sha256_at_start':mdigest(),'platform':platform.platform(),'python':sys.version,'workers':args.workers,'requests_per_workload':args.requests,'warmups':20,'observations':[], 'errors':[]}
    rows=[]
    try:
        for size in map(int,args.size.split(',')):
            with tempfile.TemporaryDirectory() as td:
                data=Path(td);store=Store(data/'hub.sqlite3');t=time.perf_counter()
                with store.db() as c:
                    for i in range(size):
                        disc=i//10;ar=disc%193
                        store.upsert_track(c,dict(id=f't{i}',title=f'Трек {i}',artist=f'Band{ar}',artist_id=f'ar{ar}',album=f'Альбом {disc}',album_id=f'b{disc}',genre=f'Genre{ar%6}',year=1970+disc%52,duration=100+i%300,disc=1,track=i%10+1,available=True))
                store.bump();seed_s=time.perf_counter()-t
                with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
                token=secrets.token_urlsafe(32);url=f'http://127.0.0.1:{port}';env={k:v for k,v in os.environ.items() if not k.startswith(('NAVIDROME_','MUSICHUB_','HUB_'))};env.update(HUB_TOKEN=token,PYTHONDONTWRITEBYTECODE='1')
                with tempfile.TemporaryFile() as logs:
                    proc=subprocess.Popen([sys.executable,'-B','-m','hub','--data-dir',td,'--host','127.0.0.1','--port',str(port)],cwd=ROOT,env=env,stdout=logs,stderr=logs)
                    def req(path,body=None):
                        headers={'Authorization':'Bearer '+token};b=None
                        if body is not None:b=json.dumps(body).encode();headers['Content-Type']='application/json'
                        with urllib.request.urlopen(urllib.request.Request(url+path,data=b,headers=headers),timeout=30) as f:return json.load(f)
                    try:
                        for _ in range(80):
                            try:
                                req('/v1/health');break
                            except OSError:
                                if proc.poll() is not None:logs.seek(0);raise RuntimeError('Hub exited: '+logs.read().decode(errors='replace')[-1000:])
                                time.sleep(.1)
                        for op in ('search','recommend'):
                            def call(i):
                                t=time.perf_counter_ns()
                                if op=='search':
                                    ar=i%min(193,size//10);v=req(f'/v1/catalog/tracks?q=Band{ar}&genre=Genre{ar%6}&limit=50');items=v['items'];assert 0<len(items)<=50 and v['total']>=len(items)
                                else:
                                    v=req('/v1/recommendations',{'seed_album_id':f'b{i%(size//10)}','mode':'next','limit':3});items=v['items'];assert len(items)==3 and len({j['album']['artist_id'] for j in items})==3
                                return (time.perf_counter_ns()-t)/1e6
                            for q in range(20):call(q)
                            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                                t=time.perf_counter();lat=list(pool.map(call,range(args.requests)));wall=time.perf_counter()-t
                            hwm=None
                            try:hwm=int(next(l.split()[1] for l in Path(f'/proc/{proc.pid}/status').read_text().splitlines() if l.startswith('VmHWM:')))
                            except (OSError,StopIteration):pass
                            sort=sorted(lat);p95=sort[max(0,(95*len(sort)+99)//100-1)];p99=sort[max(0,(99*len(sort)+99)//100-1)]
                            budget={'search':{10000:150,50000:250,100000:400},'recommend':{10000:500,50000:1000,100000:2000}}[op].get(size)
                            r=dict(size=size,workload=op,count=len(lat),median_ms=statistics.median(lat),p95_ms=p95,p99_ms=p99,throughput_rps=len(lat)/wall,hub_peak_rss_kib=hwm,synthetic_seed_elapsed_s=seed_s,fts=store.fts,p95_target_ms=budget,meets_latency_budget=None if not budget else p95<=budget)
                            result['observations'].append(r);rows.extend((size,op,i,v) for i,v in enumerate(lat));print(r,flush=True)
                    finally:
                        proc.terminate();proc.wait(timeout=10)
    except Exception as e:result['errors'].append(str(e));raise
    finally:
        result['source_sha256_at_end']=mdigest();(args.out/'result.json').write_text(json.dumps(result,indent=2))
        with (args.out/'samples.csv').open('w',newline='') as f:w=csv.writer(f);w.writerow(['size','workload','request','ms']);w.writerows(rows)
if __name__=='__main__':main()
