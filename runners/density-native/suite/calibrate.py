"""One fresh isolated replay per case. This is a correctness gate, not a benchmark."""
from pathlib import Path
import argparse, json, os, time, queue, concurrent.futures, shutil
import seed
from job import job, root, suite

def run_worker(idx,q,target):
    first=idx*16
    pair=f'{first},{first+2}'
    while True:
        try: key=q.get_nowait()
        except queue.Empty: break
        try:
            if (target/key).exists():
                print('already staged',key,flush=True); continue
            if shutil.disk_usage(root).free<25*1024**3: raise OSError('low space')
            if not (root/'prep/ready'/f'{key}.json').exists():print('pending',key,flush=True);continue
            if not (root/'prep/configured'/f'{key}.json').exists():seed.prepare(key)
            job(key,target/key,pair,52100+idx)
        except Exception as e:
            print('ERROR',key,repr(e),flush=True)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--jobs',type=int,default=8,choices=range(1,17))
    parser.add_argument('--output',default='calibration')
    parser.add_argument('cases',nargs='*')
    a=parser.parse_args()
    active=set(os.sched_getaffinity(0))
    assert max(range(a.jobs))*16+2 in active
    target=root/'results'/a.output
    target.mkdir(exist_ok=True,mode=0o700)
    wanted=a.cases or sorted(set((suite/'slots.txt').read_text().splitlines()))
    assert all(k in (suite/'slots.txt').read_text().splitlines() for k in wanted)
    q=queue.Queue()
    for k in wanted:q.put(k)
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as pool:
        tasks=[pool.submit(run_worker,i,q,target) for i in range(a.jobs)]
        for task in tasks:task.result()
    data=[json.loads(p.read_text()) for p in target.glob('*/result.json')]
    print('finished',len(data),'clean',sum(not v['errors'] for v in data),flush=True)
    if len(data)<len(set(wanted)) or any(x['errors'] for x in data):raise SystemExit(1)
if __name__=='__main__':main()
