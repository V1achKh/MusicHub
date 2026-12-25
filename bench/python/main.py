"""Worker protocol: op fixture-directory db argument concurrency port delay-ms."""
import concurrent.futures,ctypes as C, hashlib, http.client, os, sys,time
from pathlib import Path
from statistics import median
B=Path(__file__).resolve().parents[1]
P=2147483647
lib=C.CDLL(os.environ['MB_BENCH_LIB']); ptr=C.c_void_p
for name,out,inp in [('mb_open',ptr,[C.c_char_p,C.c_char_p]),('mb_search',C.c_int64,[ptr,C.c_int]),('mb_begin',None,[ptr]),('mb_commit',None,[ptr]),('mb_insert',None,[ptr,C.c_char_p]),('mb_count',C.c_int,[ptr]),('mb_close',None,[ptr])]:
    fn=getattr(lib,name);fn.restype=out;fn.argtypes=inp
def now(): return time.perf_counter_ns()
X=str.maketrans('ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')
def norm(v): return v.strip(' ').translate(X)
def run():
    op,folder,dbp,arg,w,port,delay=sys.argv[1:]; p=Path(folder); n,w,port,delay=map(int,(arg,w,port,delay))
    start=now(); samples=[]; total=0; db=None; units=n
    if op in ('search','cold-search','import'): db=lib.mb_open(os.fsencode(dbp),(B/'common/query.sql').read_bytes())
    if op=='rank':
        with (p/'tracks.tsv').open(encoding='utf-8') as f: candidates=[(int(t[0]),int(t[5])) for l in f if (t:=l.rstrip('\n').split('\t'))]
    if op=='search':
        for q in range(32):lib.mb_search(db,q)
    baseline=lib.mb_mem_kib(0); z=now()
    if op in ('search','cold-search'):
        for q in range(n):
            t=now(); total=(total+lib.mb_search(db,q))%P; samples.append((now()-t)//1000)
    elif op=='import':
        units=0
        with (p/'imports.tsv').open(encoding='utf-8') as f:
            for l in f:
                i,a,t,v,d,_=l.rstrip('\n').split('\t')
                if units%500==0: lib.mb_begin(db)
                lib.mb_insert(db,'\x1f'.join((norm(a),norm(t),norm(v),d)).encode())
                units+=1
                if units%500==0: lib.mb_commit(db)
        if units%500:lib.mb_commit(db)
        total=lib.mb_count(db)
    elif op=='rank':
        for q in range(n):
            t=now();m=(q*7919+2731)&65535; best=[]
            for i,tag in candidates:
                score=16*(tag&m).bit_count()-(tag^m).bit_count()+i%17
                candidate=(score,-i)
                if len(best)<3 or candidate>best[-1]:
                    best.append(candidate);best.sort(reverse=True);del best[3:]
            total=(total+sum(k*(-neg) for k,(_,neg) in enumerate(best,1)))%P;samples.append((now()-t)//1000)
    elif op=='hash':
        h=hashlib.sha256();units=0
        with (p/'blob.bin').open('rb') as f:
            for b in iter(lambda:f.read(65536),b''): h.update(b);units+=len(b)
        total=h.hexdigest()
    elif op=='upload':
        def write_file(i):
            t=now(); h=hashlib.sha256(); count=0
            with (p/'blob.bin').open('rb') as inp, (Path(dbp).parent/f'upload-{i}').open('xb') as out:
                for buf in iter(lambda:inp.read(65536),b''):
                    out.write(buf); h.update(buf);count+=len(buf)
                out.flush();os.fsync(out.fileno())
            return h.hexdigest(),count,(now()-t)//1000
        with concurrent.futures.ThreadPoolExecutor(max_workers=w) as ex: result=list(ex.map(write_file,range(w)))
        total=result[0][0]; assert all(h==total for h,_,_ in result);units=sum(count for _,count,_ in result);samples=[lat for _,_,lat in result]
    elif op=='http':
        def req(i):
            t=now(); c=http.client.HTTPConnection('127.0.0.1',port,timeout=10)
            try:
                c.request('GET',f'/track/{i}?delay={delay}',headers={'Connection':'close'})
                r=c.getresponse();data=r.read()
                if r.status!=200:raise ValueError(r.status)
                return int(data),(now()-t)//1000
            finally:c.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=w) as ex:
            for v,lat in ex.map(req,range(n)):total=(total+v)%P;samples.append(lat)
    elif op=='startup':units=1
    else: raise ValueError(op)
    end=now()
    if db:lib.mb_close(db)
    print(total,units,(z-start)//1000,(end-z)//1000,sep='\t')
    print(','.join(map(str,samples)))
    print(baseline,lib.mb_mem_kib(1),sep='\t')
if __name__=='__main__':run()
