#!/usr/bin/env python3
"""Build once, verify deterministic results, collect every run. Linux native / WSL2.
Diagrams/source docs are at README.md in this directory. No off-machine requests."""
import argparse, csv, ctypes, ctypes.util, datetime as dt, gzip, hashlib, http.server, json, math, os, platform, random, re, resource, shutil, socketserver, sqlite3, statistics, subprocess, sys, tempfile, threading, time
from pathlib import Path
B=Path(__file__).resolve().parent
sys.path.insert(0,str(B/'common'))
from generate import build,sha,key
def build_workers(tmp,langs,env):
    cc=env.get('CC','cc')
    sqlite=ctypes.util.find_library('sqlite3') or 'libsqlite3.so.0'
    subprocess.run([cc,'-O2','-shared','-fPIC',str(B/'common/bridge.c'),'-l:'+sqlite,'-o',str(tmp/'libmbbench.so')],check=True)
    env['LD_LIBRARY_PATH']=str(tmp)+os.pathsep+env.get('LD_LIBRARY_PATH','')
    env['MB_BENCH_LIB']=str(tmp/'libmbbench.so');env['MB_BENCH_QUERY']=str(B/'common/query.sql')
    workers={};versions={'python':sys.version,'sqlite_runtime':None,'C':subprocess.check_output([cc,'--version'],text=True).splitlines()[0]}
    lib=ctypes.CDLL(env['MB_BENCH_LIB']);lib.mb_sqlite_version.restype=ctypes.c_char_p
    versions['sqlite_runtime']=lib.mb_sqlite_version().decode()
    if 'python' in langs: workers['python']=[sys.executable,'-B',str(B/'python/main.py')]
    if 'go' in langs:
        go=env.get('GO','go');versions['go']=subprocess.check_output([go,'version'],text=True).strip()
        ge=dict(env,CGO_ENABLED='1',GO111MODULE='off',GOTOOLCHAIN='local',CGO_LDFLAGS=f'-L{tmp} -lmbbench')
        subprocess.run([go,'build','-trimpath','-o',str(tmp/'go-worker'),str(B/'go/main.go')],env=ge,check=True)
        workers['go']=[str(tmp/'go-worker')]
    if 'rust' in langs:
        rs=env.get('RUSTC','rustc');versions['rust']=subprocess.check_output([rs,'--version'],text=True).strip()
        subprocess.run([rs,'--edition=2021','-C','opt-level=3','-L',str(tmp),str(B/'rust/main.rs'),'-o',str(tmp/'rust-worker')],env=env,check=True)
        workers['rust']=[str(tmp/'rust-worker')]
    return workers,versions
class Srv(http.server.ThreadingHTTPServer):
    request_queue_size=256;daemon_threads=True
class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_GET(self):
        m=re.fullmatch(r'/track/([0-9]+)\?delay=(0|30|100)',self.path)
        if not m:self.send_error(404);return
        i,d=map(int,m.groups()); time.sleep(d/1000);body=str(i*7+3).encode()
        self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
def child(cmd,env,deadline=180):
    # wait4 yields individual child peak RSS even after many prior runs, unlike RUSAGE_CHILDREN.
    with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
        t=time.perf_counter_ns();p=subprocess.Popen(cmd,stdout=out,stderr=err,env=env)
        while True:
            pid,status,usage=os.wait4(p.pid,os.WNOHANG)
            if pid:break
            if (time.perf_counter_ns()-t)/1e9>deadline:
                p.kill();p.wait();raise TimeoutError(cmd)
            time.sleep(.001)
        wall=(time.perf_counter_ns()-t)/1e6;p.returncode=os.waitstatus_to_exitcode(status)
        err.seek(0)
        if p.returncode:raise RuntimeError(f'{cmd[0]} exit {p.returncode}: '+err.read().decode(errors='replace')[-2000:])
        out.seek(0); lines=out.read().decode().splitlines();digest,units,setup,work=lines[0].split('\t')
        return digest,list(map(int,lines[1].split(','))) if len(lines)>1 and lines[1] else [],dict(units=int(units),setup_ms=int(setup)/1000,work_ms=int(work)/1000,process_wall_ms=wall,process_cpu_ms=(usage.ru_stime+usage.ru_utime)*1000,baseline_rss_kib=int(lines[2].split()[0]),peak_rss_kib=int(lines[2].split()[1]),wait4_highwater_kib=usage.ru_maxrss)
def imported_hash(path):
    with sqlite3.connect(path) as db:return hashlib.sha256(b''.join(k.encode()+b'\0' for (k,) in db.execute('SELECT k FROM imported ORDER BY k'))).hexdigest()
def expected_import(root):
    keys=set()
    for f in ('tracks.tsv','imports.tsv'):
        with (root/f).open(encoding='utf8') as fp:
            for line in fp:
                _,a,t,v,d,_=line.rstrip('\n').split('\t');keys.add(key(a,t,v,d).encode())
    return hashlib.sha256(b''.join(k+b'\0' for k in sorted(keys))).hexdigest()
def pct(v,q):return sorted(v)[max(0,math.ceil(q*len(v))-1)] if v else None
def sysinfo():
    info={'platform':platform.platform(),'arch':platform.machine(),'cpus_visible':os.cpu_count()}
    for path,field,key_ in [('/proc/cpuinfo','model name','cpu'),('/proc/meminfo','MemTotal','memory_reported')]:
        try:info[key_]=next(l.split(':',1)[1].strip() for l in Path(path).read_text().splitlines() if l.startswith(field))
        except (OSError,StopIteration):pass
    for p in ('/sys/fs/cgroup/cpu.max','/sys/fs/cgroup/memory.max'):
        try:info[p]=Path(p).read_text().strip()
        except OSError:pass
    return info
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lang',default='all');parser.add_argument('--size','--sizes',default='10000,50000,100000')
    parser.add_argument('--repeat',type=int,default=3);parser.add_argument('--queries',type=int,default=5000)
    parser.add_argument('--masks',type=int,default=16);parser.add_argument('--http-requests',type=int,default=32)
    parser.add_argument('--concurrency',default='1,4,16');parser.add_argument('--delay-ms',default='0,30,100')
    parser.add_argument('--blob-mib',type=int,default=16);parser.add_argument('--seed',type=int,default=26027)
    parser.add_argument('--ops',default='startup,cold-search,search,import,rank,hash,upload,http');parser.add_argument('--out',type=Path)
    a=parser.parse_args(); sizes=list(map(int,a.size.split(',')))
    langs=['python','go','rust'] if a.lang=='all' else a.lang.split(','); ops=a.ops.split(',')
    if not set(langs)<={'go','rust','python'} or not set(ops)<={'startup','cold-search','search','import','rank','hash','upload','http'} or not all(n>=3 for n in sizes):parser.error('unsupported language, workload or size')
    if min([a.repeat,a.queries,a.masks,a.http_requests,a.blob_mib]+list(map(int,a.concurrency.split(','))))<1 or not set(a.delay_ms.split(','))<={'0','30','100'}:parser.error('invalid experiment parameters')
    stamp=dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ'); out=(a.out or B/'results'/stamp).resolve()
    out.mkdir(parents=True,exist_ok=False)
    rows=[];fx={};cfg=vars(a).copy();cfg['out']=out.name
    env=dict(os.environ,PYTHONHASHSEED='0',PYTHONDONTWRITEBYTECODE='1')
    with tempfile.TemporaryDirectory(prefix='musichub-bench-') as td:
        tmp=Path(td);workers,versions=build_workers(tmp,langs,env);rng=random.Random(a.seed)
        src=[p for d in ('common','python','rust','go') for p in sorted((B/d).glob('*')) if p.is_file()]+[Path(__file__)]
        report={'config':cfg,'versions':versions,'system':sysinfo(),'source_sha256':{str(p.relative_to(B)):sha(p) for p in src},'binary_bytes':{l:Path(c[0]).stat().st_size for l,c in workers.items() if l!='python'},'fixtures':fx,'order':[],'errors':[]}
        stub=Srv(('127.0.0.1',0),Stub) if 'http' in ops else None
        if stub:threading.Thread(target=stub.serve_forever,daemon=True).start()
        port=stub.server_port if stub else 0
        with gzip.open(out/'raw-latency-us.csv.gz','wt',newline='') as raw:
            lw=csv.writer(raw);lw.writerow(['run','sample','microseconds'])
            try:
                for size in sizes:
                    d=tmp/f'fixture-{size}'; fx[size]=build(d,size,a.seed,a.queries,a.masks,a.blob_mib)
                    expected_keys=expected_import(d);fx[size]['imported_keys_sha256']=expected_keys
                    for repeat in range(1,a.repeat+1):
                        order=[]
                        for op in ops:
                            for l in langs:
                                params=[(w,delay) for w in map(int,a.concurrency.split(',')) for delay in map(int,a.delay_ms.split(','))] if op=='http' else ([(1,0),(2,0)] if op=='upload' else [(1,0)])
                                for w,delay in params: order.append((l,op,w,delay))
                        rng.shuffle(order)
                        for lang,op,w,delay in order:
                            rid=f'{size}.{repeat}.{lang}.{op}.{w}.{delay}'
                            print(rid,flush=True)
                            report['order'].append(rid)
                            arg={'search':a.queries,'rank':a.masks,'http':a.http_requests}.get(op,1)
                            expect=fx[size]['expected'].get(op,'0' if op=='startup' else str(sum(i*7+3 for i in range(arg))%2147483647))
                            with tempfile.TemporaryDirectory(dir=tmp) as wd:
                                db=Path(wd)/'copy.sqlite'
                                if op in ('search','cold-search','import'):shutil.copyfile(d/'catalog.sqlite',db)
                                actual,lat,m=child([*workers[lang],op,str(d),str(db),str(arg),str(w),str(port),str(delay)],env)
                                if actual!=expect:raise AssertionError(f'{rid}: expected {expect}, got {actual}')
                                if op=='upload' and (len(list(Path(wd).glob('upload-*')))!=w or any(sha(p)!=expect for p in Path(wd).glob('upload-*'))):raise AssertionError('persisted upload hash mismatch')
                                if op=='import' and imported_hash(db)!=expected_keys:raise AssertionError(f'{rid}: wrong semantic DB keys')
                            for k,us in enumerate(lat):lw.writerow([rid,k,us])
                            row=dict(run=rid,size=size,repeat=repeat,lang=lang,op=op,concurrency=w,delay_ms=delay,**m,
                                     units_per_s=m['units']*1000/m['work_ms'] if m['work_ms'] else None,latency_samples=len(lat),
                                     p50_us=pct(lat,.5),p95_us=pct(lat,.95),p99_us=pct(lat,.99),checksum=actual,success=True)
                            rows.append(row)
            except Exception as e:
                report['errors'].append(str(e));raise
            finally:
                if stub:stub.shutdown();stub.server_close()
                (out/'manifest.json').write_text(json.dumps(report,indent=2,ensure_ascii=False))
                if rows:
                    with (out/'measurements.csv').open('w',newline='') as f:
                        writer=csv.DictWriter(f,list(rows[0]));writer.writeheader();writer.writerows(rows)
                    summarize(out,rows)
    print(f'PASS: {len(rows)} runs; {out}')
def summarize(out,rows):
    groups={}
    for r in rows:groups.setdefault((r['size'],r['op'],r['concurrency'],r['delay_ms'],r['lang']),[]).append(r)
    head=['# Measured results / результаты стенда','', 'Every row below is the median across all successful repetitions; ranges retain the minimum and maximum. Missing samples are not estimates. Query quantiles apply to individual operations, not batch durations. Read the limitations in ../README.md.','','| Tracks | Workload | Workers/delay ms | Language | n | work ms (min…max) | process wall ms | CPU ms | peak KiB | p95 µs |','|---:|:---|:---|:---|---:|---:|---:|---:|---:|---:|']
    for (size,op,w,d,lang),rs in sorted(groups.items()):
        def med(k):return statistics.median(r[k] for r in rs) if rs[0][k] is not None else None
        vals=[r['work_ms'] for r in rs]
        head.append(f'|{size}|{op}|{w}/{d}|{lang}|{len(rs)}|{med("work_ms"):.2f} ({min(vals):.2f}…{max(vals):.2f})|{med("process_wall_ms"):.2f}|{med("process_cpu_ms"):.2f}|{med("peak_rss_kib"):.0f}|{med("p95_us") if med("p95_us") is not None else "—"}|')
    (out/'summary.md').write_text('\n'.join(head)+'\n')
if __name__=='__main__':main()
