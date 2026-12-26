#!/usr/bin/env bash
# Extract the NATS replay's nc dependency from the signed Ubuntu Jammy archive.
# Usage: bash suite/preload_nc.sh "$PWD"
set -euo pipefail
export LC_ALL=C
root=$(realpath -e "${1:?pass the benchmark root}")
base=$root/bases/nats-io__nats-server-5783
bin=$base/usr/local/bin
case $(uname -m) in
    aarch64) arch=arm64; triplet=aarch64; machine=AArch64; mirror=https://ports.ubuntu.com/ubuntu-ports ;;
    x86_64) arch=amd64; triplet=x86_64; machine='Advanced Micro Devices X86-64'; mirror=https://archive.ubuntu.com/ubuntu ;;
    *) echo 'Unsupported CPU' >&2; exit 1 ;;
esac
indexes=("$base"/var/lib/apt/lists/*_dists_jammy_InRelease)
test "${#indexes[@]}" = 1
lists=${indexes[0]%_InRelease}
key=$base/usr/share/keyrings/ubuntu-archive-keyring.gpg
test "$(realpath -e "$bin")" = "$bin"
test -f "$base/usr/lib/$triplet-linux-gnu/libbsd.so.0"
test -f "$base/usr/lib/$triplet-linux-gnu/libmd.so.0"
test ! -L "$bin/nc"

tmp=$(mktemp -d "$root/prep/nc.XXXXXXXX")
trap 'rm -r -- "$tmp"' EXIT
gpgv --keyring "$key" --status-fd 1 "${lists}_InRelease" >"$tmp/status"
grep -F '[GNUPG:] VALIDSIG F6ECB3762474EDA9D21B7022871920D1991BC93C ' "$tmp/status"
lz4 -dc "${lists}_main_binary-${arch}_Packages.lz4" >"$tmp/Packages"
cd "$tmp"
awk -v path="main/binary-$arch/Packages" 'length($1)==64 && $3==path {print $1," Packages"}' \
    "${lists}_InRelease" | sha256sum --check -
awk -v RS='' '/^Package: netcat-openbsd\n/ {print}' Packages >record
grep -Fx "Architecture: $arch" record
grep -Fx 'Version: 1.218-4ubuntu1' record
path=pool/main/n/netcat-openbsd/netcat-openbsd_1.218-4ubuntu1_${arch}.deb
grep -Fx "Filename: $path" record
curl -fsSL --proto '=https' --max-time 90 --retry 2 "$mirror/$path" -o nc.deb
awk '$1=="SHA256:" {print $2," nc.deb"}' record | sha256sum --check -
ar p nc.deb data.tar.zst | zstd -dc | tar -xOf - ./bin/nc.openbsd > nc
readelf -h nc | grep -E "Machine: +$machine"
readelf -d nc | grep NEEDED
chmod 755 nc
if [[ -e "$bin/nc" ]]; then
    cmp nc "$bin/nc"
else
    ln nc "$bin/nc"
fi
sha256sum nc.deb "$bin/nc"
