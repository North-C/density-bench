"""Translate completed trials to run and step measurements without copying commands or guest logs."""
from pathlib import Path
from validate import outcome
import csv, sys, json, statistics as st, collections
def save(path, data):
    if not data:return
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys())
        w.writeheader(); w.writerows(data)
def summarize(d):
    summary=json.loads((d/'summary.json').read_text())
    plan=json.loads((d/'plan.json').read_text())
    rows=[]; times=[]
    for f in sorted(d.glob('s*-r*/result.json')):
        data=json.loads(f.read_text())
        k=data['instance_id']
        slot,rnd=map(int,f.parent.name[1:].split('-r'))
        src=plan['slots'][slot-1]
        assert k==src['case'] and slot==src['slot']
        meta=dict(slot=slot,round=rnd,case=k,language=data['language'],trial_valid=summary['valid'],
                  diagnostic=plan.get('diagnostic',False),phase=plan.get('phase','preflight'),include_in_stats=summary.get('include_in_stats',False),status=outcome(data))
        detail=[]
        for line in (f.parent/'steps.jsonl').read_text().splitlines():
            t=json.loads(line)
            t['pipeline']=' '.join(map(str,t['pipeline']))
            detail.append(dict(**meta,**t))
        assert len(detail)==data['steps'] and abs(sum(t['seconds'] for t in detail)-data['command_s'])<1e-4
        times.extend(detail)
        rows.append(dict(**meta,steps=data['steps'],upper=data.get('upper','disk'),memory_failcnt=data.get('memory_failcnt',''),cpus=data['cpu_pair'],command_s=round(data['command_s'],6),
             scheduled_s=round(data['scheduled_s'],6),slept_s=round(data['slept_s'],6),wall_s=round(data['wall_s'],6),
             job_s=round(data['job_sec'],6),peak_mib=round(data['peak_bytes']/2**20,2),start=data['start'],end=data['end'],
             bad_steps=sum(bool(t['exit_code']) for t in detail),outer_timeouts=sum(t['timeout'] for t in detail),
             inner_timeouts=sum(124 in [t['exit_code'], *map(int,t['pipeline'].split())] for t in detail),
             notes=' | '.join(data.get('notes',[])),
             sha256=data['patch_sha256'],patch_artifact=data['artifact_sha256'],source_sha256=data['source_sha256'],
             pid_limit_hits=data.get('pid_limit_hits',0),valid=summary['valid'] and outcome(data)=='matched',issues=' | '.join(data['errors'])))
    assert len(times)==summary['steps']
    save(d/'runs.csv',rows);save(d/'steps.csv',times)
    print(d.name,'valid',summary['valid'],'jobs',len(rows),'steps',len(times),'failures',summary['failed'],'wall',round(summary['wall_s'],2))
    for row in rows:
        if row['issues']:print(row['slot'],row['case'],row['issues'][:250])
for arg in sys.argv[1:]:summarize(Path(arg))
