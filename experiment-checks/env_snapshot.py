"""在测试机上只读采集环境设置，供运行脚本在每批开始前和结束后各调用一次。

开始前：python3 -IB env_snapshot.py --out before.json
结束后：python3 -IB env_snapshot.py --out after.json --against before.json
实例级：加 --pid <实例进程号>，另记该进程的 CPU 配额、内存上限和可调度范围。
系统读不到的项目用 --manual prefetch="Enabled，来源与查看时间" 补充，记录会注明是人工填写。

退出码：0 齐全且前后一致；1 缺项或前后不一致，不得开跑或采信该批数据；2 参数错误；10 机器身份不符。
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

CPU = Path("/sys/devices/system/cpu")
# 只作记录，不参与前后一致检查。
VOLATILE = {"time", "scaling_cur_freq", "loadavg", "mem_available_kib"}


def read(path):
    try:
        return Path(path).read_text().strip() or None
    except OSError:
        return None


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest() if text else None


def machine():
    info = subprocess.check_output(["lscpu"], env=dict(os.environ, LC_ALL="C"), text=True)
    fields = dict(line.split(":", 1) for line in info.splitlines() if ":" in line)
    online = read(CPU / "online")
    policies = set()
    for part in online.split(","):
        limits = part.split("-")
        for n in range(int(limits[0]), int(limits[-1]) + 1):
            policies.add((CPU / f"cpu{n}/cpufreq").resolve())
    data = {
        "time": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "machine_id_sha256": digest(read("/etc/machine-id")),
        "boot_id_sha256": digest(read("/proc/sys/kernel/random/boot_id")),
        "model": fields.get("BIOS Model name", fields.get("Model name", "")).strip() or None,
        "online": online,
        "kernel": os.uname().release,
        "cmdline_sha256": digest(read("/proc/cmdline")),
        "policies": len(policies),
        "boost": read(CPU / "cpufreq/boost"),
        "rcu_expedited": read("/sys/kernel/rcu_expedited"),
        "rcu_normal": read("/sys/kernel/rcu_normal"),
        "transparent_hugepage": read("/sys/kernel/mm/transparent_hugepage/enabled"),
        "numa_balancing": read("/proc/sys/kernel/numa_balancing"),
        "swappiness": read("/proc/sys/vm/swappiness"),
        "loadavg": read("/proc/loadavg"),
        "mem_available_kib": int(re.search(r"MemAvailable:\s+(\d+)", read("/proc/meminfo")).group(1)),
    }
    for name in ("scaling_driver", "scaling_governor", "scaling_min_freq", "scaling_max_freq",
                 "scaling_cur_freq", "boost"):
        values = sorted({read(p / name) for p in policies}, key=str)
        # 任一 CPU 读不到即算缺项。
        data["policy_boost" if name == "boost" else name] = None if None in values else values
    attrs = Path("/sys/class/firmware-attributes").glob("*/attributes/*/current_value")
    data["prefetch"] = {p.parent.name: read(p) for p in attrs if "prefetch" in p.parent.name.lower()} or None
    return data


def instance(pid):
    """读取进程所在控制组的限额，兼容 cgroup v1 与 v2。"""
    status = dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines())
    groups = {}
    for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
        _, names, path = line.split(":", 2)
        groups.update(dict.fromkeys(names.split(","), path))
    if "cpu" in groups:
        cpu = Path("/sys/fs/cgroup/cpu" + groups["cpu"])
        quota = [read(cpu / "cpu.cfs_quota_us"), read(cpu / "cpu.cfs_period_us")]
        memory = read("/sys/fs/cgroup/memory" + groups.get("memory", "") + "/memory.limit_in_bytes")
    else:
        root = Path("/sys/fs/cgroup" + groups[""])
        quota, memory = (read(root / "cpu.max") or "").split() or [None], read(root / "memory.max")
    return {
        "cpu_quota_period_us": None if None in quota else quota,
        "memory_limit_bytes": memory,
        "cpus_allowed": status["Cpus_allowed_list"].strip(),
        "mems_allowed": status["Mems_allowed_list"].strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--machine-id-sha256", help="与实际机器不符时立即退出，不读取其他设置")
    parser.add_argument("--pid", type=int)
    parser.add_argument("--manual", action="append", default=[], metavar="项目=值，来源")
    parser.add_argument("--against", type=Path, help="开始前保存的记录")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.machine_id_sha256 and digest(read("/etc/machine-id")) != args.machine_id_sha256:
        return 10

    data = machine()
    if args.pid:
        data.update(instance(args.pid))
    manual = {}
    for item in args.manual:
        name, _, value = item.partition("=")
        if not value.strip() or name not in data or data[name] is not None:
            parser.error(f"--manual 只能补充系统读不到的项目：{item}")
        manual[name] = value.strip()

    problems = [f"缺项 {k}" for k, v in data.items() if v is None and k not in manual]
    data["manual"] = manual
    if args.against:
        before = json.loads(args.against.read_text())
        problems += [f"前后不一致 {k}: {before.get(k)} -> {data.get(k)}"
                     for k in sorted((before.keys() | data.keys()) - VOLATILE) if before.get(k) != data.get(k)]
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        with args.out.open("x") as f:
            f.write(text)
    else:
        print(text, end="")
    for line in problems:
        print(line, file=sys.stderr)
    return int(bool(problems))


if __name__ == "__main__":
    raise SystemExit(main())
