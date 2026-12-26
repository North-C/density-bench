from pathlib import Path
import json,subprocess,os,sys,time,shutil,threading
root=Path.cwd()
suite=root/'suite'
running=set()
lock=threading.Lock()
halt=threading.Event()
def cancel():
    halt.set()
    with lock:
        for process in list(running):
            if process.poll() is None: process.terminate()

def job(key,d,pair='32,34',uid=52001,delay=0,audit=True,ref=None,wait_start=False,upper='disk'):
    d=Path(d).absolute()
    runner=d/'runner'
    runner.mkdir(mode=0o755,parents=True)
    info=root/'prep/configured'/(key+'.json')
    spec=json.loads(info.read_text())
    (runner/'workdir').write_text(spec['workdir']+'\n')
    for f,name in [(info,'info.json'),(suite/'traces'/(key+'.json'),'trace.json'),(suite/'worker.py','worker.py'),(suite/'validate.py','validate.py')]:
        shutil.copyfile(f,runner/name)
    if spec['language']=='ts':
        shutil.copyfile(suite/'node-cpus.cjs',runner/'node-cpus.cjs')
    if upper=='tmpfs':(runner/'tmpfs_upper').touch()
    if wait_start:(runner/'wait_start').touch()
    if ref:shutil.copyfile(ref,runner/'reference.json')
    for f in runner.iterdir():f.chmod(0o644)
    t=time.monotonic()
    args=['/bin/bash',suite/'isolate.sh',root/'bases'/key,d,pair,str(uid),'--','/native/python3','-B','/runner/worker.py',str(delay),'audit' if audit else 'measure']
    with (d/'launch.log').open('wb') as log:
        with lock:
            if halt.is_set():return False
            p=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT)
            running.add(p)
        try:p.wait()
        finally:
            with lock:running.remove(p)
    dt=time.monotonic()-t
    for f in (d/'out').glob('*'):
        if f.is_file() and not f.is_symlink(): f.rename(d/f.name)
    if (d/'out').exists() and not any((d/'out').iterdir()): (d/'out').rmdir()
    shutil.rmtree(runner)
    result=d/'result.json'
    if not result.exists():
        print('launch error',key,(d/'launch.log').read_text(errors='replace')[-400:],flush=True)
        return False
    r=json.loads(result.read_text())
    r.update(upper=upper,memory_failcnt=int((d/'memory.failcnt').read_text()),cpu_pair=pair,uid=uid,job_sec=dt,peak_bytes=int((d/'memory.peak').read_text()),launcher_rc=p.returncode)
    if (d/'pids.events').exists():
        r['pid_limit_hits']=int((d/'pids.events').read_text().split()[1])
        if r['pid_limit_hits']: r['errors'].append('process limit hit')
    if p.returncode and not r['errors']:r['errors'].append(f'launcher rc={p.returncode}')
    result.write_text(json.dumps(r,ensure_ascii=False)+'\n')
    print(time.strftime('%H:%M:%S'),key,'steps',r['steps'],'command_s',round(r['command_s'],3),'peak_MiB',round(r['peak_bytes']/1048576),'issues',len(r['errors']),r['errors'][:3],flush=True)
    return not r['errors'] and not p.returncode
if __name__=='__main__':
    rc=0
    for key in sys.argv[1:]:
        ok=job(key,root/'results/calibration'/key)
        if not ok:rc=1
    sys.exit(rc)
