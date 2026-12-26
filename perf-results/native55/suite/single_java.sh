#!/usr/bin/env bash
# Same worker and private filesystems as the mixed trial. Exactly one active slot.
set -euo pipefail
unset PYTHONOPTIMIZE
export PIDS_LIMIT=1024
name=${1:?give the result series a new name}
scale=${2:-1}
[[ $# -le 2 && $name =~ ^[a-zA-Z0-9_-]+$ && ( $scale == 0 || $scale == 1 ) ]] || exit 2
test ! -e STOP
exec 8>>series.lock
flock -n 8
dir=results/$name
mkdir -m700 "$dir"
cases=(microsoft__mssql-jdbc-1838 openrefine__openrefine-6161)
{
    sha256sum suite/*.{py,sh,cjs,xml,txt,sha256}
    for k in "${cases[@]}"; do
        sha256sum "prep/configured/$k.json" "reference/$k.json" "suite/traces/$k.json"
        d=bases/$k
        sha256sum "$d"/{bin/bash,etc/profile,etc/profile.d/*.sh,root/.profile,root/.bashrc,root/.m2/settings.xml,opt/java/openjdk/release,usr/share/maven/bin/mvn}
        if [[ $k == microsoft__mssql-jdbc-1838 ]]; then
            sha256sum "$d"/{etc/mavenrc,opt/bisheng-jdk-21/release}
        fi
    done
} >"$dir/inputs.sha256"
for rep in 0 1 2 3 4 5; do
    phase=measure
    if [[ $rep == 0 ]];then phase=warmup;fi
    for k in "${cases[@]}"; do
        test ! -e STOP
        sha256sum --quiet -c "$dir/inputs.sha256"
        out="$dir/$k-r$rep"
        echo "$(date -Is) START $phase $out"
        rc=0
        python3 -Bu suite/fleet.py "$out" --slots 1 --rounds 1 --case "$k" \
            --upper tmpfs --delay-scale "$scale" --phase "$phase" >"$out.log" 2>&1 || rc=$?
        if (( rc )); then tail -12 "$out.log";exit "$rc";fi
        python3 -B suite/summarize.py "$out"
        python3 -B suite/check_trial.py "$out"
        python3 -B - "$out" "$k" "$scale" "$phase" <<'PY'
import csv,json,sys
from pathlib import Path
d=Path(sys.argv[1])
key,scale,phase=sys.argv[2:]
plan=json.loads((d/'plan.json').read_text())
summary=json.loads((d/'summary.json').read_text())
trace=json.loads(Path('suite/traces',key+'.json').read_text())['steps']
run,=csv.DictReader((d/'runs.csv').open())
review,=csv.DictReader((d/'review.csv').open())
steps=list(csv.DictReader((d/'steps.csv').open()))
assert plan['phase']==phase and plan['upper']=='tmpfs' and plan['delay_scale']==int(scale)
assert summary['valid'] and summary['matched']==summary['completed']==summary['expected']==1
assert summary['failed']==0 and summary['include_in_stats']==(phase=='measure')
assert review['status']=='matched' and run['case']==key and run['upper']=='tmpfs'
assert not int(run['memory_failcnt']) and not int(run['pid_limit_hits'])
assert len(trace)==len(steps)==summary['steps']
for i,(src,row) in enumerate(zip(trace,steps),1):
    assert int(row['step'])==i and row['timeout']=='False'
    assert abs(float(row['delay_s'])-src['delay_time']*int(scale))<1e-5
    assert float(row['slept_s'])+1e-5>=float(row['delay_s'])
    if '&& mvn ' in src['action']:assert row['pipeline']=='0 0'
print('checked',key,phase,run['cpus'],run['command_s'],run['wall_s'],flush=True)
PY
        echo "$(date -Is) END $out"
    done
done
sha256sum --quiet -c "$dir/inputs.sha256"
echo "$(date -Is) COMPLETE"
