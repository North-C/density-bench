#!/usr/bin/env bash
# Run from the prepared benchmark root. Never replace a completed directory.
set -euo pipefail
unset PYTHONOPTIMIZE
name=${1:?series name}
preflight=${2:?384-slot diagnostic directory under results}
[[ $name =~ ^[a-zA-Z0-9_-]+$ && $preflight =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
scale=${3:?choose 0 or 1}
[[ $scale == 0 || $scale == 1 ]] || exit 2
test ! -e STOP
exec 8>>series.lock
flock -n 8
# Run exactly one full trial after the single-round resource check.
python3 -B suite/check_trial.py "results/$preflight"
upper=$(python3 -B - "results/$preflight" <<'PY'
import csv,json,sys
from pathlib import Path
d=Path(sys.argv[1])
s=json.load((d/'summary.json').open())
p=json.load((d/'plan.json').open())
assert p['diagnostic'] and p['delay_scale']==0 and p['rounds']==1 and len(p['slots'])==384
assert s['completed']==384 and s['all_slots_overlap'] and s['steps']==31770
assert not s['fatal'] and s['completed']==s['expected']
# Revalidate legacy preflights without changing their original summary.
rows=list(csv.DictReader((d/'review.csv').open()))
assert len(rows)==384 and all(r['status'] in ('matched','known_timeout','known_sigpipe') for r in rows)
assert not any(int(r['outer_timeouts']) for r in csv.DictReader((d/'runs.csv').open()))
assert not any(int(r['memory_failcnt']) or int(r['pid_limit_hits']) for r in csv.DictReader((d/'runs.csv').open()))
print(p['upper'])
PY
)
mkdir -m700 "results/$name"
dir="results/$name"
sha256sum suite/*.{py,sh,cjs,xml,txt,sha256} prep/configured/*.json reference/*.json >"$dir/inputs.sha256"
test ! -e STOP
sha256sum --quiet -c "$dir/inputs.sha256"
phase=warmup
out="$dir/delay${scale}_warmup"
echo "$(date -Is) BEGIN $out"
rc=0
python3 -Bu suite/fleet.py "$out" --slots 384 --rounds 2 --delay-scale "$scale" --phase "$phase" --upper "$upper" >"$out.log" 2>&1 || rc=$?
test -s "$out/summary.json" || { tail -10 "$out.log";exit 1; }
python3 -B suite/summarize.py "$out"
# check_trial.py takes the reference from the prepared workspace.
python3 -B suite/check_trial.py "$out"
test "$rc" = 0
python3 -B - "$out" <<'PY'
import csv,json,sys
from pathlib import Path
d=Path(sys.argv[1])
s=json.loads((d/'summary.json').read_text())
assert s['valid'] and not s['unexpected'] and s['matched']+s['known_timeout']+s['known_sigpipe']==768 and s['steps']==63540
assert not any(int(r['memory_failcnt']) or int(r['pid_limit_hits']) for r in csv.DictReader((d/'runs.csv').open()))
PY
echo "$(date -Is) END $out"
echo "$(date -Is) COMPLETE"
