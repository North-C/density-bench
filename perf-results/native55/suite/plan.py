"""List and check the immutable 1x work plan from local traces."""
import collections, csv, json
from pathlib import Path
suite=Path(__file__).resolve().parent
slots=(suite/'slots.txt').read_text().splitlines()
cases={key:json.loads((suite/f'traces/{key}.json').read_bytes()) for key in set(slots)}
assert len(slots)==384 and len(cases)==55
assert sorted(collections.Counter(slots).values())==[6]+[7]*54
assert collections.Counter(t['language'] for t in cases.values())=={'java':9,'go':31,'ts':15}
assert sum(len(t['steps']) for t in cases.values())==4543
assert sum(len(cases[k]['steps']) for k in slots)*2==63540
with (suite.parent/'slots.csv').open('w') as f:
    w=csv.writer(f)
    w.writerow(['slot','instance_id','language','rounds','steps_each','scheduled_wait_each_s','input_sha256'])
    for slot,key in enumerate(slots,1):
        t=cases[key]
        delay=sum(s['delay_time'] for s in t['steps'])
        w.writerow([slot,key,t['language'],2,len(t['steps']),round(delay,3),t['source_sha256']])
print('Locked 55 cases, 384 slots, 768 trajectories, 63540 commands.')
