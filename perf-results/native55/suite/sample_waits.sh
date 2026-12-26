#!/usr/bin/env bash
# Optional, read-only sampler for dedicated benchmark UIDs on the local host.
set -eu
[[ -f "$1/plan.json" ]]
d=$1
echo 'epoch,blocked,rename,xfs_buf,step1_unfinished'
while test ! -s "$d/summary.json";do
 t=$(date +%s)
 ctr=$(ps -eo uid=,stat=,wchan:30=|awk '$1>=53000 && $1<53384 && $2~/^D/{n++;if($3=="lock_rename")r++;if($3=="xfs_buf_lock")x++;}END{print n+0","r+0","x+0}')
 first=$(find "$d" -mindepth 3 -maxdepth 3 -name steps.jsonl -empty 2>/dev/null|wc -l)
 echo "$t,$ctr,$first"
 sleep 10
done
