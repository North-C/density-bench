"""Collect a non-destructive local reference and highlight unresolved cases."""
from pathlib import Path
import csv,json,shutil,sys
base=Path.cwd()
refs=base/'reference'
refs.mkdir(exist_ok=True)
keys=list(dict.fromkeys((base/'suite/slots.txt').read_text().splitlines()))
assert len(keys)==55
records=[]
for name in keys:
    cases=[base/'results'/run/name for run in sys.argv[1:]]
    d=next(d for d in cases if (d/'result.json').exists())
    r=json.loads((d/'result.json').read_text())
    text=(d/'audit.log').read_text(errors='replace')
    issues=r['errors'].copy()
    if (d/'pids.events').exists() and (d/'pids.events').read_text().split()[1]!='0':
        issues.append('pids.events')
    if 'Couldn\'t find any versions for' in text:issues.append('Yarn missing dependency')
    if 'URL.canParse is not a function' in text:issues.append('Corepack compatibility')
    if 'Network access disabled by the environment' in text:issues.append('Corepack offline')
    if 'go.mod requires go >=' in text:issues.append('Go version')
    steps=[json.loads(line) for line in (d/'steps.jsonl').read_text().splitlines()]
    r['stdout_sizes']=[s['stdout_bytes'] for s in steps]
    if name=='nats-io__nats-server-5783' and len(steps)>=89:r['step89_s']=steps[88]['seconds']
    r['errors']=issues
    if issues: print(name,issues[:5])
    (refs/(name+'.json')).write_text(json.dumps(r)+'\n')
    records.append(dict(case=name,language=r['language'],source=d.parent.name,steps=r['steps'],seconds=round(r['command_s'],5),
                        peak_MiB=round(r['peak_bytes']/1048576,1),patch_bytes=r['patch_bytes'],nonzero=sum(x!=0 for x in r['codes']),
                        issues=' | '.join(issues),sha256=r['patch_sha256']))
with (base/'results/calibration-summary.csv').open('w') as f:
    w=csv.DictWriter(f,fieldnames=records[0].keys());w.writeheader();w.writerows(records)
print('checked',len(records),'steps',sum(x['steps'] for x in records),'issues',sum(bool(x['issues']) for x in records))
