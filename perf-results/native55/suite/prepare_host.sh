#!/usr/bin/env bash
# Run as root in an empty dedicated workspace with suite/ and archive/arm64/.
set -euo pipefail
umask 022
unset PYTHONOPTIMIZE
test "$EUID" = 0
test "$(uname -m)" = aarch64 || { echo 'This input lock is ARM64 only' >&2; exit 2; }
[[ "$PWD" =~ ^/[a-zA-Z0-9_./-]+$ ]] || exit 2
# Resume interrupted network preparation only in a matching pre-measurement workspace.
test ! -e reference
test ! -e fleet.lock
test ! -e prep/done
if [[ -e prep || -e bases ]]; then
  test -d bases && test ! -L bases || exit 2
  test -d prep && test ! -L prep || exit 2
  sha256sum -c prep/inputs.sha256
else
  test ! -e results
  mkdir -m700 prep bases
  sha256sum archive/arm64/catalog.locked.json suite/traces.sha256 >prep/inputs.sha256
fi
test -z "$(getent group 50700 || true)"
test -z "$(getent passwd | awk -F: '$3 >= 52000 && $3<=53383 {print $3}')"
test -r /sys/fs/cgroup/memory/memory.limit_in_bytes
test -r /sys/fs/cgroup/pids/cgroup.procs
test -r /sys/fs/cgroup/cpuset/cpuset.cpus
test -f /usr/lib64/libpython3.11.so.1.0
(cd suite && sha256sum --quiet -c traces.sha256)
cp archive/arm64/catalog.locked.json prep/catalog.json
# Use the published images for the two cases which include offline datasets.
python3 - <<'PY'
from pathlib import Path
import json,subprocess
f=Path('prep/catalog.json')
d=json.loads(f.read_text())
for key,rep in [('microsoft__mssql-jdbc-1838','jdbc'),('openrefine__openrefine-6161','openrefine')]:
 x=d[key]
 x['image']='docker.io/xdlyqdocker/java-replay-'+rep+'@'+x['digest']
 subprocess.run(['docker','pull',x['image']],check=True)
f.write_text(json.dumps(d,sort_keys=True,indent=2)+'\n')
PY
curl -fsSL --retry 2 'https://github.com/opencontainers/umoci/releases/download/v0.6.0/umoci.linux.arm64' -o prep/umoci
echo '5cfd17f2e7a4bcf9ed67ea1b955ca893d200349b9ce6a3d3707dba415f458a1f  prep/umoci' | sha256sum -c -
chmod 700 prep/umoci
python3 -B suite/prepare.py extract --root "$PWD"
mkdir -p prep/jdk/11
jdk=bisheng-jdk-11.0.31-b13-linux-aarch64.tar.gz
curl -fsSL --retry 2 "https://repo.huaweicloud.com/kunpeng/archive/compiler/bisheng_jdk/$jdk" -o prep/jdk/$jdk
echo "58437b753a21ada65212c86a87a699e577be03a9af533db660a3a76a7d2a3e71  prep/jdk/$jdk"|sha256sum -c -
tar -xf "prep/jdk/$jdk" -C prep/jdk/11 --strip-components=1 --no-same-owner
if [[ -f archive/arm64/maven-inputs-arm64.tar.zst ]]; then
  echo 'e695fb63a8e9c3933570d042640ad76729a623df94a079bd00173f83df4c7ab5  archive/arm64/maven-inputs-arm64.tar.zst' | sha256sum -c -
  tar --zstd --no-same-owner -xf archive/arm64/maven-inputs-arm64.tar.zst
else
  python3 -B suite/preload_java.py --root "$PWD" --registry "${LOCAL_MAVEN_REGISTRY:?provide your preloaded registry or the cache archive}"
fi
bash suite/preload_nc.sh "$PWD"
mkdir -m 700 -p results
python3 -B suite/seed.py $(LC_ALL=C sort -u suite/slots.txt)
python3 -B suite/preload_yarn.py --root "$PWD"
python3 -B suite/preload_yarn.py --root "$PWD" --verify-only >prep/yarn-verified.json
touch prep/done
