"""Run a single independent trial on the prepared Linux host. No host-wide changes."""
from pathlib import Path
import argparse,collections,concurrent.futures as futures,csv,fcntl,json,math,os,platform,resource,shutil,signal,subprocess,threading,time,urllib.request
import job
from validate import outcome

root=Path.cwd()
def cpu_layout():
    topo={}
    cpus=sorted(os.sched_getaffinity(0))
    for c in cpus:
        p=Path(f'/sys/devices/system/cpu/cpu{c}')
        def get(name): return (p/name).read_text().strip()
        k=(get('topology/physical_package_id'),get('cache/index3/shared_cpu_list'))
        topo.setdefault(k,{}).setdefault(get('topology/core_id'),[]).append(c)
    # Interleave L3 domains, then distinct cores in each domain; no SMT pair.
    domains=[]
    for groups in topo.values():
        cores=list(groups.values())
        if len(cores)<2 or len(cores)%2 or any(len(g)!=2 for g in cores):raise ValueError('Require sibling pairs')
        # Fill disjoint core pairs on both SMT threads before sharing a CPU.
        domains.append([(cores[i][t],cores[(i+1)%len(cores)][t])
                        for parity in (0,1) for t in (0,1) for i in range(parity,len(cores),2)])
    if len(cpus)!=384 or len(set(map(len,domains)))!=1:raise ValueError('Expected 384 logical CPUs and uniform domains')
    pairs=[p for line in zip(*domains) for p in line]
    assert len(set(x for pair in pairs[:192] for x in pair))==384
    assert set(collections.Counter(x for pair in pairs for x in pair).values())=={2}
    return [f'{a},{b}' for a,b in pairs]

def sample(cpus=()):
    cpu=list(map(int,Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    mem={r.split(':')[0]:int(r.split()[1]) for r in Path('/proc/meminfo').read_text().splitlines()}
    vm={l.split()[0]:int(l.split()[1]) for l in Path('/proc/vmstat').read_text().splitlines() if l.startswith(('pswpin ','pswpout '))}
    req=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with req.open('http://127.0.0.1:3000/sandboxes',timeout=4) as f: active=len(json.load(f))
    measured={}
    for c in ('0',*cpus):
        prefix='cpu0' if c=='0' else f'bound_cpu{c}'
        policy=Path(f'/sys/devices/system/cpu/cpu{c}/cpufreq')
        for field,name in [('khz','scaling_cur_freq'),('governor','scaling_governor')]:
            path=policy/name
            measured[f'{prefix}_{field}']=path.read_text().strip() if path.is_file() else ''
    return dict(epoch=time.time(),**measured,cpu_ticks=sum(cpu),idle_ticks=cpu[3]+cpu[4],mem_available_gib=round(mem['MemAvailable']/1048576,2),
        free_disk_gib=round(shutil.disk_usage(root).free/2**30,2),sandbox_count=active,load1=os.getloadavg()[0],**vm)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('output',type=Path)
    p.add_argument('--slots','--concurrency',type=int,choices=[1,55,192,384],required=True)
    p.add_argument('--rounds',type=int,choices=[1,2],default=1)
    p.add_argument('--delay-scale',type=float,required=True)
    p.add_argument('--diagnostic',action='store_true',help='Inspect suspect cases. Never counts as a valid trial.')
    p.add_argument('--phase',choices=['preflight','warmup','measure'],default='preflight')
    p.add_argument('--upper',choices=['disk','tmpfs'],default='disk')
    p.add_argument('--case',default='microsoft__mssql-jdbc-1838')
    a=p.parse_args()
    if not 0<=a.delay_scale<=1:p.error('Use a delay scale from 0 to 1')
    if a.diagnostic and a.rounds>1:p.error('Diagnostic mode is single-round only')
    if a.phase!='preflight':
        if a.diagnostic or a.delay_scale not in (0,1) or (a.slots,a.rounds) not in ((1,1),(384,2)):
            p.error('Use one isolated trajectory or the complete 384-slot, two-round plan')
        if a.slots==1 and a.upper!='tmpfs':
            p.error('Single-slot comparison with the original 384-slot trial requires --upper tmpfs')
    out=a.output.resolve()
    assert out.is_relative_to(root/'results')
    out.mkdir(exist_ok=False,parents=True,mode=0o700)
    resource.setrlimit(resource.RLIMIT_NOFILE,(min(resource.getrlimit(resource.RLIMIT_NOFILE)[1],65536),resource.getrlimit(resource.RLIMIT_NOFILE)[1]))
    guard=(root/'fleet.lock').open('a')
    fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
    layout=cpu_layout()
    full=(job.suite/'slots.txt').read_text().splitlines()
    assert len(full)==384 and len(set(full))==55
    if a.slots==1:
        if a.case not in full:p.error('Unknown case in slots.txt')
        ordered=[a.case]
    elif a.slots==55:ordered=list(dict.fromkeys(full))
    else:ordered=full[:a.slots]
    actual=[dict(slot=i+1,case=k,cpus=layout[i],uid=53000+i) for i,k in enumerate(ordered)]
    monitored=()
    if a.slots==1:
        # Use the first occurrence in the frozen plan, independent of past timings.
        idx=full.index(a.case)
        actual[0].update(source_slot=idx+1,cpus=layout[idx],uid=53000+idx)
        monitored=layout[idx].split(',')
    for x in actual:
        key=x['case']
        ref=json.load((root/'reference'/f'{key}.json').open())
        if ref['instance_id']!=key:raise RuntimeError('wrong reference '+key)
        if outcome(ref)=='unexpected' and not (a.diagnostic and a.slots<=55):
            raise RuntimeError('invalid reference '+key)
    assert not any(53000<=int(l.split(':')[2])<53384 for l in Path('/etc/passwd').read_text().splitlines())
    if any(Path('/sys/fs/cgroup/memory').glob('native55-*')):raise RuntimeError('Other worker active')
    subprocess.run(['sha256sum','--quiet','-c','traces.sha256'],cwd=job.suite,check=True)
    (out/'plan.json').write_text(json.dumps(dict(slots=actual,phase=a.phase,upper=a.upper,diagnostic=a.diagnostic,rounds=a.rounds,delay_scale=a.delay_scale,arch=platform.machine(),kernel=platform.release()),indent=1))
    fatal=[]
    def stop(reason):
        if not job.halt.is_set():
            fatal.append(reason)
            print('ABORT',reason,flush=True)
            job.cancel()
    start=sample(monitored)
    if ((root/'STOP').exists() or start['sandbox_count'] or start['mem_available_gib']<max(80,2*a.slots)
            or start['free_disk_gib']<max(35,0.35*a.slots)):
        raise RuntimeError('Host not available')
    done=threading.Event()
    def monitor():
        with (out/'host.csv').open('w',buffering=1) as f:
            w=csv.DictWriter(f,fieldnames=list(start)+['workers']);w.writeheader()
            try:
                while not done.is_set():
                    x=sample(monitored)
                    w.writerow(dict(x,workers=len(job.running)))
                    if x['free_disk_gib']<22 or x['mem_available_gib']<55 or x['sandbox_count'] or x['pswpout']-start['pswpout']>32768:
                        stop('host pressure or interference');return
                    if (root/'STOP').exists():stop('stop file');return
                    done.wait(2)
            except Exception as e: stop(str(e))
    thread=threading.Thread(target=monitor,daemon=True)
    gate=threading.Barrier(len(actual)+1,timeout=90)
    signal.signal(signal.SIGTERM,lambda *args:stop('terminated'))
    signal.signal(signal.SIGINT,lambda *args:stop('interrupt'))
    def slot(x):
        gate.wait()
        for rnd in range(a.rounds):
            if job.halt.is_set():break
            key=x['case']
            d=out/f"s{x['slot']:03d}-r{rnd}"
            ok=job.job(key,d,x['cpus'],x['uid'],a.delay_scale,False,root/'reference'/f'{key}.json',wait_start=(rnd==0 and len(actual)>1),upper=a.upper)
            if not ok and not (d/'result.json').is_file():stop('launcher failure');break
    with futures.ThreadPoolExecutor(max_workers=len(actual)) as pool:
        tasks=[pool.submit(slot,x) for x in actual]
        thread.start()
        begin=time.time()
        gate.wait()
        if len(actual)>1:
            # Synchronize first commands after all isolated workers initialize.
            paths=[out/f"s{x['slot']:03d}-r0" for x in actual]
            deadline=time.monotonic()+90
            try:
                while not job.halt.is_set():
                    if any(t.done() for t in tasks) or time.monotonic()>deadline:
                        stop('worker did not reach start barrier')
                        break
                    if all((p/'out/ready').is_file() for p in paths):
                        start_at=time.monotonic()+1
                        for path in paths:
                            marker=path/'runner/release.tmp'
                            marker.write_text(str(start_at))
                            marker.chmod(0o644)
                            marker.rename(marker.with_suffix(''))
                        if time.monotonic()>=start_at:stop('late start release')
                        break
                    time.sleep(.05)
            except Exception as e:stop(repr(e))
        for task in futures.as_completed(tasks):
            try:task.result()
            except Exception as e:stop(repr(e))
        end=time.time()
        done.set();thread.join()
    jobs=[json.loads(f.read_text()) for f in sorted(out.glob('s*/result.json'))]
    states=collections.Counter(outcome(j) for j in jobs)
    errors=[j['instance_id'] for j in jobs if outcome(j)=='unexpected']
    expected=len(actual)*a.rounds
    totals=dict(start=begin,end=end,wall_s=end-begin,completed=len(jobs),expected=expected,failed=len(jobs)-states['matched'],fatal=fatal,
        matched=states['matched'],known_timeout=states['known_timeout'],known_sigpipe=states['known_sigpipe'],unexpected=states['unexpected'],
        command_s=sum(j['command_s'] for j in jobs),steps=sum(j['steps'] for j in jobs),
        scheduled_s=sum(j['scheduled_s'] for j in jobs),invalid=dict(collections.Counter(errors)))
    totals['phase']=a.phase
    totals['diagnostic']=a.diagnostic
    first=[json.loads(f.read_text()) for f in out.glob('s*-r0/result.json')]
    overlap=len(first)==len(actual) and max(r['start'] for r in first)<min(r['end'] for r in first)
    totals['all_slots_overlap']=overlap
    if first:totals['start_spread_s']=max(r['start'] for r in first)-min(r['start'] for r in first)
    if a.phase!='preflight' and any(j.get('memory_failcnt') for j in jobs):fatal.append('memory charge failures')
    if a.slots==1 and a.phase!='preflight' and states['matched']!=1:fatal.append('unmatched single trajectory')
    if a.slots==384 and totals['steps']!=31770*a.rounds:fatal.append('step count mismatch')
    totals['valid']=bool(overlap and not a.diagnostic and not fatal and len(jobs)==expected and not errors and not sample()['sandbox_count'])
    totals['include_in_stats']=totals['valid'] and a.phase=='measure'
    (out/'summary.json').write_text(json.dumps(totals,indent=2)+'\n')
    print('DONE',totals)
    return int(not totals['valid'])
if __name__=='__main__':raise SystemExit(main())
