#!/usr/bin/env bash
# One diagnostic on a private, file-backed filesystem. Never accepts a disk path.
set -euo pipefail
unset PYTHONOPTIMIZE
[[ $EUID == 0 && $# == 2 && ( $1 == ext4 || $1 == xfs ) && $2 =~ ^[a-zA-Z0-9_-]+$ ]] ||
    { echo 'Usage as root: bash suite/fs_probe.sh ext4|xfs NEW_RESULT_NAME' >&2; exit 2; }
base=$(pwd -P)
[[ $base =~ ^/[a-zA-Z0-9_./-]+$ && -d bases && -d reference && -d results && -d prep ]]
fs=$1
name=$2
out="$base/results/$name"
test ! -e STOP
test ! -e "$out"
[[ ! -L series.lock && ! -L fleet.lock ]]
exec 8>>series.lock 9>>fleet.lock
flock -n 8
flock -n 9
[[ -z $(compgen -G '/sys/fs/cgroup/memory/native55-*' || true) ]]
command -v "mkfs.$fs" >/dev/null
command -v losetup >/dev/null
test -c /dev/loop-control
# Fleet requires >=134.4 GiB free in the guest filesystem before starting.
python3 -B - <<'PY'
import shutil
import sys
sys.path.insert(0,'suite')
import fleet
start=fleet.sample()
if (start['sandbox_count'] or start['mem_available_gib']<768
        or shutil.disk_usage('.').free < 200*2**30):
    raise SystemExit('Need idle host, 768 GiB available RAM and 200 GiB free on data volume')
PY
umask 022
mkdir -m700 "$out"
temp=$(mktemp -d "$base/.fs-probe-XXXXXXXX")
img="$temp/private.img"
mnt="$temp/mount"
cleanup() {
    # This directory and file were created exclusively by this process.
    if [[ -e $img ]]; then
        if ! loops=$(losetup -j "$img") || [[ -n $loops ]]; then
            echo "Check loop attachment, keeping $img" >&2
            return 1
        fi
    fi
    rm -f -- "$img"
    rmdir -- "$mnt" "$temp"
}
mkdir -m700 "$mnt"
trap cleanup EXIT
fallocate -l 160G "$img"
[[ -f $img && ! -L $img && $(stat -c %h "$img") == 1 ]]
findmnt -T "$img" -o SOURCE,FSTYPE,OPTIONS >"$out/backing.txt"
if [[ $fs == ext4 ]]; then
    mkfs.ext4 -F -m 0 -E nodiscard,lazy_itable_init=0,lazy_journal_init=0 "$img" >"$out/mkfs.log" 2>&1
else
    mkfs.xfs -K "$img" >"$out/mkfs.log" 2>&1
fi
# The only mount visible inside the child is the temporary file's loop mount.
unshare --mount --propagation private /bin/bash -s -- "$base" "$img" "$mnt" "$fs" "$out" <<'INNER'
set -euo pipefail
base=$1 img=$2 mnt=$3 fs=$4 out=$5
mount -t "$fs" -o loop,nosuid,nodev "$img" "$mnt"
finish() {
    trap - EXIT INT TERM HUP
    if [[ -n ${pid:-} ]]; then
        kill -TERM "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
    fi
    if [[ -n ${sampler:-} ]]; then
        kill -TERM "$sampler" 2>/dev/null || true
        wait "$sampler" 2>/dev/null || true
    fi
    cd "$base"
    local err=0
    if [[ -d "$mnt/results/probe" ]]; then cp -a "$mnt/results/probe/." "$out/" || err=1;fi
    umount "$mnt" || err=1
    if (( err ));then exit 1;fi
}
trap finish EXIT
trap 'exit 130' INT TERM HUP
test "$(findmnt -n -o FSTYPE -T "$mnt")" = "$fs"
findmnt -T "$mnt" -o SOURCE,FSTYPE,OPTIONS >"$out/filesystem.txt"
cd "$mnt"
for item in bases prep reference suite STOP; do ln -s "$base/$item" "$item"; done
mkdir -m700 results
d=results/probe
python3 -Bu suite/fleet.py "$d" --diagnostic --slots 384 --delay-scale 0 --upper disk >"$out/fleet.log" 2>&1 &
pid=$!
for i in {1..30};do
    [[ -s $d/plan.json ]] && break
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
done
if [[ -s $d/plan.json ]];then
    (cd "$base"; exec bash suite/sample_waits.sh "$mnt/$d") >"$out/blocked.csv" 2>"$out/sampler.log" &
    sampler=$!
fi
rc=0
wait "$pid" || rc=$?
pid=''
test "$rc" = 1 && test -s "$d/summary.json" || exit 1
INNER
python3 -B suite/summarize.py "$out"
python3 -B suite/check_trial.py "$out"
