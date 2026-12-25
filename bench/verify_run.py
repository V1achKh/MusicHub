#!/usr/bin/env python3
"""Verify the stored experiment evidence without its toolchains or any network."""
import argparse,csv,gzip,hashlib,itertools,json,sys
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parent
def check(path):
    m=json.loads((path/'manifest.json').read_text())
    assert not m['errors'],m['errors']
    for rel,expected in m['source_sha256'].items():
        target=(ROOT/rel).resolve()
        assert ROOT in target.parents,rel
        assert hashlib.sha256(target.read_bytes()).hexdigest()==expected,f'{rel}: source differs'
    with (path/'measurements.csv').open() as f:rows=list(csv.DictReader(f))
    c=m['config'];sz=list(map(int,c['size'].split(',')));ls=['python','go','rust'] if c['lang']=='all' else c['lang'].split(',')
    required=set()
    for n,r,l,op in itertools.product(sz,range(1,c['repeat']+1),ls,c['ops'].split(',')):
        params=itertools.product(map(int,c['concurrency'].split(',')),map(int,c['delay_ms'].split(','))) if op=='http' else ([(1,0),(2,0)] if op=='upload' else [(1,0)])
        for w,d in params:required.add(f'{n}.{r}.{l}.{op}.{w}.{d}')
    assert len(rows)==len(required) and {r['run'] for r in rows}==required and [r['run'] for r in rows]==m['order'],'missing/duplicated/out-of-order experiment'
    samples=Counter()
    with gzip.open(path/'raw-latency-us.csv.gz','rt') as f:
        for x in csv.DictReader(f):
            assert x['run'] in required and int(x['microseconds'])>=0 and int(x['sample'])==samples[x['run']]
            samples[x['run']]+=1
    for row in rows:
        t=row['op'];f=m['fixtures'][row['size']]
        expected=f['expected'].get(t,'0' if t=='startup' else str(sum(i*7+3 for i in range(c['http_requests']))%2147483647))
        assert row['success']=='True' and row['checksum']==expected,row['run']
        assert int(row['latency_samples'])==samples[row['run']]
        assert float(row['work_ms'])>=0 and float(row['process_wall_ms'])>=0 and float(row['process_cpu_ms'])>=0
    return len(rows)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('paths',nargs='+',type=Path);a=p.parse_args()
    for path in a.paths:print(f'Verified {check(path)} runs in {path}')
