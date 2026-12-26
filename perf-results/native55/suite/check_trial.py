"""Recheck a diagnostic with the reviewed reference, keeping original results intact."""
from pathlib import Path
import csv, json, sys, collections
from validate import compare, outcome

def read(f):
    return json.loads(f.read_bytes())

def check(d):
    refs=next(p.parent/'reference' for p in d.absolute().parents if p.name=='results')
    summary=read(d/'summary.json')
    plan=read(d/'plan.json')
    assert not summary['fatal'] and summary['completed']==summary['expected']==len(plan['slots'])*plan['rounds']
    sizes=collections.defaultdict(list)
    seconds89={}
    commands=collections.defaultdict(list)
    with (d/'steps.csv').open() as f:
        for t in csv.DictReader(f):
            pair=(int(t['slot']),int(t['round']))
            arr=sizes[pair]
            commands[pair].append((int(t['exit_code']),list(map(int,t['pipeline'].split())),t['timeout']=='True'))
            assert len(arr)+1==int(t['step'])
            arr.append(int(t['stdout_bytes']))
            if len(arr)==89:seconds89[int(t['slot']),int(t['round'])]=float(t['seconds'])
    rows=[]
    for cfg in plan['slots']:
        k=cfg['case']
        baseline=read(refs/(k+'.json'))
        assert baseline['instance_id']==k
        for rnd in range(plan['rounds']):
            slot=cfg['slot']
            r=read(d/f's{slot:03d}-r{rnd}'/'result.json')
            assert r['instance_id']==k and r['source_sha256']==baseline['source_sha256']
            assert r['cpu_pair']==cfg['cpus'] and r['uid']==cfg['uid']
            assert r['steps']==len(sizes[slot,rnd]) and r['delay_scale']==plan['delay_scale']
            r['stdout_sizes']=sizes[slot,rnd]
            notes=[]
            problems=compare(k,baseline,r,notes)
            if r.get('memory_failcnt'):problems.append('memory charge failures')
            observed=commands[slot,rnd]
            if any(x[2] for x in observed):problems.append('outer timeout')
            if [(x[0],x[1]) for x in observed]!=list(zip(r['codes'],r['pipelines'])):
                problems.append('step log differs from recorded statuses')
            problems.extend(i for i in r['errors'] if not i.startswith(k+': pipelines mismatch at '))
            adjusted=dict(r,errors=list(dict.fromkeys(problems)),step89_s=seconds89.get((slot,rnd),0))
            # Older agents exited 1 solely for these reviewed SIGPIPE differences.
            # Preserve that exit status in the original JSON and in review.csv.
            if (not problems and notes and r['errors'] and r['launcher_rc']==1
                    and all(e.startswith(k+': pipelines mismatch at ') for e in r['errors'])):
                adjusted['launcher_rc']=0
            rows.append(dict(slot=slot,round=rnd,case=k,launcher_rc=r['launcher_rc'],
                             trial_valid=summary['valid'],diagnostic=plan.get('diagnostic',False),status=outcome(adjusted),notes=' | '.join(notes),issues=' | '.join(dict.fromkeys(problems))))
    with (d/'review.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys())
        w.writeheader();w.writerows(rows)
    errors=[(r['case'],r['issues']) for r in rows if r['issues']]
    print(d.name,'completed',len(rows),'read-only variations',sum(bool(r['notes']) for r in rows),'issues',len(errors),collections.Counter(errors))
    print('Replays',dict(collections.Counter(r['status'] for r in rows)))
    return sum(r['status']=='unexpected' for r in rows)
if __name__=='__main__':sys.exit(int(bool(sum(check(Path(d)) for d in sys.argv[1:]))))
