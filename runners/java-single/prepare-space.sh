#!/bin/bash
# The host calls this inside its private mount namespace. The guest is disposable.
set -euo pipefail
umask 022
root=$1
kind=$2
project=$(cat "$root/runner/workdir")
[[ $project == /mssql-jdbc || $project == /OpenRefine ]] || exit 15
project=${project#/}
scratch=$root/java-memory
test ! -e "$scratch"
test ! -L "$scratch"
for sub in "$project" root tmp; do
  test -d "$root/$sub" && test ! -L "$root/$sub"
done
test "$(readlink "$root/testbed")"  = "/$project"
if [[ -z $root ]]; then
    # Root changes are confined to a newly created disposable guest or OCI rootfs.
    if [[ $kind == sandbox ]]; then
        test -f /runner/guest-only
        if [[ -r /sys/fs/cgroup/memory.max ]]; then
            test "$(cat /sys/fs/cgroup/memory.max)" = 4294967296
        else
            test "$(cat /sys/fs/cgroup/memory/memory.limit_in_bytes)" = 4294967296
        fi
    else
        test "$kind" = container && test -f /.dockerenv && test -d /seed/project || exit 22
    fi
    test ! -L /etc/passwd && test ! -L /etc/group
    ! grep -qE '^[^:]*:[^:]*:53049:' /etc/passwd || exit 20
    printf 'native55_53049:x:53049:50700::/root:/bin/bash\n' >> /etc/passwd
    if ! grep -qE '^[^:]*:[^:]*:50700:' /etc/group;then printf 'native55:x:50700:\n' >>/etc/group;fi
    chown 53049:50700 /
    chmod u+rwx /
fi
if [[ $kind == container ]];then
    src=/seed
else
    if [[ $root != "" ]]; then
        [[ $kind == native && $root == */.overlay.*/root && ! /proc/self/ns/mnt -ef /proc/1/ns/mnt ]] || exit 24
    fi
    test -d "$root/root/.m2" && test ! -L "$root/root/.m2"
    mkdir -m 700 "$scratch" "$scratch/project" "$scratch/home"
    mount --bind "$root/$project" "$scratch/project"
    mount --bind "$root/root" "$scratch/home"
    for sub in "$project" root tmp;do
        mount -t tmpfs -o size=2g,nodev,nosuid,mode=0755 tmpfs "$root/$sub"
    done
    src="$scratch"
fi
for sub in "$project" root tmp;do
    test "$(stat -f -c '%T' "$root/$sub")" = tmpfs
done
chmod 1777 "$root/tmp"
cp -a -- "$src/project/." "$root/$project/"
cp -a -- "$src/home/.m2" "$src/home/.profile" "$src/home/.bashrc" "$root/root/"
for sub in "$project" root; do
    chown -hR 53049:50700 "$root/$sub"
    chmod -R u+rwX,go-rwx "$root/$sub"
done
if [[ $kind == container ]]; then
    exec /usr/bin/setpriv --reuid=53049 --regid=50700 --clear-groups --no-new-privs /bin/bash /runner/native-loop.sh
else
    umount "$scratch/project"
    umount "$scratch/home"
    rmdir "$scratch/project" "$scratch/home" "$scratch"
fi
