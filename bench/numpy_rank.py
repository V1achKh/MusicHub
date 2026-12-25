#!/usr/bin/env python3
"""Optional optimized NumPy comparator, same score/tie-break as rank worker.
Run separately (unlike the language comparison, requires NumPy). Outputs
elapsed raw per query + verifies independent golden from generated fixtures."""
import argparse, csv, json, statistics, tempfile, time
from pathlib import Path
import numpy as np
from common.generate import build
def measure(size, masks, repeats, seed):
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        manifest=build(root,size,seed,1,masks,1)
        vals=np.loadtxt(root/'tracks.tsv',delimiter='\t',usecols=(0,5),dtype=np.int64)
        ids=vals[:,0]; tags=vals[:,1];counts=np.fromiter((i.bit_count() for i in range(65536)),dtype=np.int16,count=65536)
        out=[]
        for r in range(repeats):
            checksum=0
            for q in range(masks):
                t=time.perf_counter_ns(); mask=(q*7919+2731)&65535
                score=16*counts[tags&mask]-counts[tags^mask]+ids%17
                # Unique composite rank: higher score first, lower ID first.
                # argpartition is O(n); sorting only the three winners fixes order.
                order=score*(size+1)-ids; candidates=np.argpartition(order,-3)[-3:]
                first=candidates[np.argsort(-order[candidates])]
                checksum=(checksum+int(ids[first]@np.array([1,2,3],dtype=np.int64)))%2147483647
                out.append((r+1,q,(time.perf_counter_ns()-t)/1000))
            assert str(checksum)==manifest['expected']['rank'],(checksum,manifest['expected']['rank'])
        return out
if __name__=='__main__':
    a=argparse.ArgumentParser();a.add_argument('--size',type=int,default=100000);a.add_argument('--masks',type=int,default=16);a.add_argument('--repeat',type=int,default=3);a.add_argument('--seed',type=int,default=26027);a.add_argument('--out',required=True,type=Path);args=a.parse_args()
    rows=measure(args.size,args.masks,args.repeat,args.seed);args.out.mkdir(parents=True,exist_ok=False)
    with (args.out/'latency.csv').open('w',newline='') as f:w=csv.writer(f);w.writerow(['repeat','profile','us']);w.writerows(rows)
    summary={'numpy':np.__version__,'fixture_seed':args.seed,'size':args.size,'masks':args.masks,'repeat':args.repeat,'latency_ms_median':statistics.median(x[2] for x in rows)/1000,'per_run_total_ms':[sum(x[2] for x in rows if x[0]==r+1)/1000 for r in range(args.repeat)],'passed':True}
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2));print(summary)
