"""Unprivileged replay worker. Only launched by isolate.sh in a private filesystem."""
import hashlib, json, os, re, signal, subprocess, sys, time
from pathlib import Path
sys.path.insert(0,'/runner')
from validate import assess, compare

def digest(value):
    return hashlib.sha256(value).hexdigest()

def call(command,env,timeout=300):
    t=time.perf_counter()
    p=subprocess.Popen(['/bin/bash','-l','-c',command],stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,
                       cwd='/testbed',start_new_session=True)
    timed=False
    try:
        stdout,stderr=p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed=True
        os.killpg(p.pid,signal.SIGKILL)
        stdout,stderr=p.communicate(timeout=8)
    return p.returncode,stdout,stderr,timed,time.perf_counter()-t

def main():
    if os.getuid()<10000 or os.getpid()!=1 or len(os.sched_getaffinity(0))!=2:
        raise RuntimeError('invalid isolated worker context')
    root=Path('/runner')
    out=Path('/out')
    info=json.loads((root/'info.json').read_bytes())
    t=json.loads((root/'trace.json').read_bytes())
    key=t['id']
    assert os.getcwd()==t['workdir'] and info['instance_id']==key
    scale=float(sys.argv[1])
    forensic=sys.argv[2]=='audit'
    env=dict(info['env'])
    env.update(HOME='/root',TMPDIR='/tmp',USER='replay',LOGNAME='replay',
        GOPROXY='off',GOSUMDB='off',GOTOOLCHAIN='local',
        NPM_CONFIG_OFFLINE='true',NPM_CONFIG_UPDATE_NOTIFIER='false',NPM_CONFIG_FETCH_RETRIES='0',
        COREPACK_ENABLE_NETWORK='0',YARN_ENABLE_NETWORK='false',PIP_NO_INDEX='1',
        GIT_CONFIG_COUNT='1',GIT_CONFIG_KEY_0='safe.directory',GIT_CONFIG_VALUE_0=t['workdir'],
        GIT_TERMINAL_PROMPT='0',PYTHONDONTWRITEBYTECODE='1',CI='true')
    if t['language']=='ts':
        env['NODE_OPTIONS']=(env.get('NODE_OPTIONS','')+' --require=/runner/node-cpus.cjs').strip()
    # Some images have a bootstrap Go plus the toolchain selected by go.mod.
    mod=Path('/testbed/go.mod')
    if t['language']=='go' and mod.is_file():
        selected=re.search(r'^toolchain (go[0-9.]+)$',mod.read_text(),re.M)
        if selected:
            arch=info['arch']
            toolchain=Path('/root/go/pkg/mod/golang.org')/('toolchain@v0.0.1-'+selected[1]+'.linux-'+arch)
            if (toolchain/'bin/go').is_file():
                env['GOROOT']=str(toolchain)
                env['PATH']=str(toolchain/'bin')+':'+env['PATH']
    env['REPLAY_PATH']=env.get('PATH','/usr/local/bin:/usr/bin:/bin')
    prefix='export PATH="$REPLAY_PATH" HOME=/root\n'
    if t['language']=='java':
        assert '<offline>true</offline>' in Path('/root/.m2/settings.xml').read_text()
    if forensic:
        rc,data,err,_,_=call(prefix+'id; nproc; git rev-parse HEAD; command -v python3; python3 --version; '+
            {'java':'java -version; mvn -version', 'ts':'node --version; npm --version','go':'go version; go env GOPATH GOMODCACHE'}[t['language']],env,45)
        (out/'tools.txt').write_bytes(data+err)
        if rc:raise RuntimeError('required tool missing')
    rows=[]
    if (root/'wait_start').is_file():
        (out/'ready').touch()
        deadline=time.monotonic()+120
        while not (root/'release').is_file():
            if time.monotonic()>deadline:raise TimeoutError('no fleet release')
            time.sleep(.05)
        start_at=float((root/'release').read_text())
        time.sleep(max(0,start_at-time.monotonic()))
    begin=time.time()
    logfile=(out/'audit.log').open('wb') if forensic else None
    with (out/'steps.jsonl').open('w',buffering=1) as log:
        for i,s in enumerate(t['steps'],1):
            delay=scale*s['delay_time']
            start=time.perf_counter()
            if delay: time.sleep(delay)
            slept=time.perf_counter()-start
            command=prefix+s['action']+'\nrc=$? stages="${PIPESTATUS[*]}"; printf "\\n__REPLAY_RC__%s\\n" "$stages" >&2; exit "$rc"'
            at=time.time()
            rc,stdout,stderr,timed,duration=call(command,env)
            p=re.search(br'\n__REPLAY_RC__([0-9 ]+)\n$',stderr)
            pipe=[int(v) for v in p[1].split()] if p else []
            if p:stderr=stderr[:p.start()]
            metrics=dict(step=i,exit_code=rc,pipeline=pipe,timeout=timed,seconds=round(duration,7),
                delay_s=round(delay,5),slept_s=round(slept,6),started=at,stdout_bytes=len(stdout),stderr_bytes=len(stderr))
            log.write(json.dumps(metrics,separators=(',',':'))+'\n')
            if logfile:
                logfile.write(f'\n### {i} rc={rc} pipe={pipe} seconds={duration:.4f}\n'.encode()+stdout[-8192:]+stderr[-4096:])
                logfile.flush()
            rows.append(dict(metrics,action=s['action'],stdout=stdout[-8192:].decode(errors='replace'),stderr=stderr[-4096:].decode(errors='replace')))
            if timed:break
    end=time.time()
    if logfile:logfile.close()
    rc,diff,err,_,_=call(prefix+'git diff --no-ext-diff --no-color --no-renames --full-index --binary HEAD --',env,60)
    artifact=Path({'ontodev__robot-1225':'/testbed/template_fix.patch','lingui__js-lingui-807':'/tmp/macroJs_changes.patch'}.get(key,'/testbed/patch.txt'))
    expected=artifact.read_bytes() if artifact.is_file() else b''
    errors=assess(key,rows,diff.decode(errors='replace'))
    if len(rows)!=len(t['steps']):errors.append('incomplete')
    if rc: errors.append('git diff failed')
    if not expected: errors.append('missing or empty submitted patch')
    result=dict(instance_id=key,language=t['language'],source_sha256=t['source_sha256'],image=info['digest'],
                steps=len(rows),command_s=sum(r['seconds'] for r in rows),wall_s=end-begin,delay_scale=scale,
                scheduled_s=sum(r['delay_s'] for r in rows),slept_s=sum(r['slept_s'] for r in rows),
                start=begin,end=end,stdout_sizes=[r['stdout_bytes'] for r in rows],codes=[r['exit_code'] for r in rows],pipelines=[r['pipeline'] for r in rows],
                patch_sha256=digest(diff),artifact_sha256=digest(expected),patch_bytes=len(expected),errors=errors)
    if key=='nats-io__nats-server-5783' and len(rows)>=89:result['step89_s']=rows[88]['seconds']
    if (root/'reference.json').is_file():
        ref=json.loads((root/'reference.json').read_text())
        result['notes']=[]
        errors.extend(compare(key,ref,result,result['notes']))
        if result['source_sha256']!=ref['source_sha256']: errors.append('changed trace')
    if forensic:
        (out/'changes.diff').write_bytes(diff)
        (out/'submitted.patch').write_bytes(expected)
    (out/'result.json').write_text(json.dumps(result,ensure_ascii=False)+'\n')
    print(key,len(rows),round(result['command_s'],3),errors[:6],flush=True)
    return int(bool(errors))
if __name__=='__main__':
    sys.exit(main())
