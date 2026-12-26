"""Validate the three Java replay environments. Run from an extracted local data directory."""
import csv
import hashlib
import json
import math
import statistics as stats
import sys
from datetime import datetime, timedelta, timezone
from itertools import combinations, permutations
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ARMS = ("native", "container", "sandbox")
ORDERS = (ARMS, *permutations(ARMS))  # One unmeasured warmup, then all six orders.
# Trace SHA-256 values from suite/traces.sha256. Step numbers are one-based.
CASES = {
    "jdbc": ("microsoft__mssql-jdbc-1838", "/mssql-jdbc", 56, {34}, {35, 38, 39, 40, 44},
             "3628b5d150953189404ce6731d62d59fe9b8529156409477083436b4ffdf6cac"),
    "refine": ("openrefine__openrefine-6161", "/OpenRefine", 49, {41, 42}, {43, 44},
               "786b8d6b0e60f8199194800cd92079dc2cb5cf646aac546f1edad814a6ae1a30"),
}
TIMES = ("command_s", "maven_s", "other_s", "external_s", "outer_sum_s",
         "setup_s", "postcheck_s", "cleanup_s", "lifecycle_s")
METRICS = TIMES + ("external_minus_internal_s", "maven_outer_s", "other_outer_s", "java_s", "short_s")
DIGESTS = ("clock_sha256", "workspace_sha256", "git_status_sha256", "jar_sha256", "m2_sha256",
           "settings_sha256", "core_sha256", "env_sha256")


def load(path):
    return json.loads(path.read_text())


def fields(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)


def csvout(name, rows):
    keys = dict.fromkeys(k for row in rows for k in row)
    with (ROOT / name).open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=list(keys))
        writer.writeheader()
        writer.writerows(rows)


def local(t):
    return datetime.fromtimestamp(t, timezone(timedelta(hours=8))).isoformat(timespec="milliseconds")


def busy(a, b, prefix="cpu"):
    total = b[prefix + "_total"] - a[prefix + "_total"]
    return round(100 * (1 - (b[prefix + "_idle"] - a[prefix + "_idle"]) / total), 3)


def placement_checks(d, tag, r, plan, check, snapshots):
    """Verify host-side placement independently of the in-guest virtual node."""
    policy, arm = tag["policy"], tag["environment"]
    guest = arm == "sandbox"
    mems, cpus = "0-3", "0-383"
    check(policy == "quota" and plan["allowed_mems"] == mems and plan["cpus"] == cpus, "placement plan")
    for got in (r["placement_start"], r["placement_end"]):
        check(got["cpus"] == cpus and got["mems"] == mems and got["quota_us"] == 200000
              and got["period_us"] == 100000, "host effective masks and CPU limit")
        if guest:
            check(got["vcpu0"] == got["vcpu1"] == cpus, "vCPU affinity")
    if arm == "container":
        rt = load(d / "runtime.json")
        h = rt["settings"]
        check(h["Runtime"] == "runc" and h["NetworkMode"] == "none" and
              h["Memory"] == h["MemorySwap"] == 2**32 and not h["CpusetMems"] and
              not h["CpusetCpus"] and h["CpuQuota"] == 200000 and h["CpuPeriod"] == 100000,
              "container runtime settings")
        ref = f"verified-{tag['case']}"
        check(rt == load(ROOT / "evidence" / ref / arm / "runtime.json"), "container runtime drift")
    previous = r["start_epoch"]
    captures = ["prepared", "finished"]
    if not tag["rep"]:
        captures.insert(1, "maven")
    if guest:
        proof = load(d / "restore-proof.json")
        markers = (d / "before-vmm.txt").read_text().splitlines()
        entries = proof["pre_exec"]
        check(proof["mode"] == policy and proof["before_vm_verified"] and not proof["allow_internet_access"]
              and proof["resources"] == {"cpu": "2000m", "mem": "4096Mi"}
              and entries and markers[:len(entries)] == entries, "restore proof")
        expected = "default"
        for marker in entries:
            flag, epoch, *attrs = marker.split()
            check(flag == "entry" and attrs == [cpus, mems, expected]
                  and previous < float(epoch) < proof["created_at"], "pre-launch NUMA policy")
        previous = proof["created_at"]
        captures.insert(0, "restored")
    for capture in captures:
        s = load(d / f"numa-{capture}.json")
        role = "VMM" if guest else "java" if capture == "maven" else "worker"
        check(s["capture"] == capture and s["process"] == role and not s["issues"]
              and previous < s["timestamp"] < r["end_epoch"], "snapshot identity")
        previous = s["timestamp"]
        check(s["policy"] == policy and s["mems_allowed"] == s["cpuset_mems"] == s["effective_mems"] == mems
              and s["cpus_allowed"] == s["cpuset_cpus"] == s["effective_cpus"] == cpus
              and s["cpu"]["quota_us"] == 200000 and s["cpu"]["period_us"] == 100000, "host CPU and memory masks")
        modes = set(s["policy_vmas"])
        check(modes == {"default"}, "memory policy")
        if guest:
            check(s["vcpu_mems"] == {"vcpu0": mems, "vcpu1": mems} and expected in modes,
                  "host vCPU node range and VMM policy")
        row = dict(**tag, capture=capture, process=role, timestamp=s["timestamp"], cpus=cpus, mems=mems,
                   memory_policy=" ".join(sorted(modes)), page_sizes_kb=" ".join(map(str, s["kernel_page_sizes_kb"])))
        # Without CPU affinity N0 is just one of four candidate nodes.
        for i in range(4):
            key = f"N{i}"
            row[key] = sum(g.get(key, 0) for g in s["pages"].values())
            check(row[key] == sum(g.get(key, 0) for g in s["policy_pages"].values()), "node totals")
        row["total_pages"] = sum(row[f"N{i}"] for i in range(4))
        check(row["total_pages"] > 0, "empty process page data")
        snapshots.append(row)


def analyze(policy, case, inputs, runs, steps, host, snapshots):
    base = ROOT / "raw" / policy / case
    plan, ref = load(base / "plan.json"), load(base / "reference.json")
    key, workdir, count, maven, java, trace_sha = CASES[case]
    cpu_list = plan["cpus"]
    if (plan["period_us"] != 100000 or plan["quota_us"] != 200000
            or plan["uid"] != 53049 or plan["gid"] != 50700
            or any(hashlib.sha256((ROOT / f).read_bytes()).hexdigest() != digest
                   for f, digest in plan["files"].items())):
        raise ValueError(f"{base}: CPU topology, user or replay code drift")
    if not (plan["mode"] == "measure" and plan["case"] == case and plan["policy"] == policy
            and plan["arch"] == "aarch64" and plan["memory_bytes"] == 2**32
            and cpu_list == "0-383" and plan["delay_scale"] == 0 and plan["storage"] == "tmpfs"
            and plan["trace_sha256"] == trace_sha and ref["instance_id"] == key
            and plan["steps"] == ref["steps"] == len(ref["codes"]) == len(ref["pipelines"]) == count
            and plan["source_sha256"] == ref["source_sha256"] and plan["image_sha256"] == ref["image"]
            and plan["reference_sha256"] == hashlib.sha256((base / "reference.json").read_bytes()).hexdigest()
            and not ref["errors"]):
        raise ValueError(f"{base}: plan or reference mismatch")

    results = {(rep, arm): load(base / f"{arm}-{rep}" / "result.json")
               for rep, arms in enumerate(ORDERS) for arm in arms}
    expected = list(results)
    actual = sorted(results, key=lambda k: results[k]["start_epoch"])
    previous = 0
    for order, (rep, arm) in enumerate(actual, 1):
        d = base / f"{arm}-{rep}"
        r = results[rep, arm]
        phase = "measure" if rep else "warmup"
        sequence = [env for n, env in actual if n == rep]
        tag = dict(policy=policy, case=case, order=order, environment=arm, rep=rep, phase=phase,
                   position=sequence.index(arm) + 1, first_environment=sequence[0], sequence=" ".join(sequence))

        def check(ok, message):
            if not ok:
                raise ValueError(f"{policy}/{case}/{d.name}: {message}")

        check(expected[order - 1] == (rep, arm), "unexpected execution order")
        check(previous < r["start_epoch"] < r["end_epoch"], "overlap or invalid boundaries")
        previous = r["end_epoch"]
        check((r["environment"], r["rep"], r["phase"]) == (arm, rep, phase), "run identity")
        check(r.get("policy", policy) == policy and r["instance_id"] == key
              and r["source_sha256"] == ref["source_sha256"] and r["image"] == ref["image"]
              and r["storage"] == "tmpfs" and r["delay_scale"] == 0, "input drift")
        check(r["valid"] and not r["errors"] and not r.get("notes"), f"runner rejected replay: {r['errors']}")
        raw = [json.loads(line) for line in (d / "steps.jsonl").read_text().splitlines()]
        check([x["step"] for x in raw] == list(range(1, count + 1)) and r["steps"] == count, "steps")
        check(r["codes"] == [x["exit_code"] for x in raw] == ref["codes"], "exit codes")
        check(r["pipelines"] == [x["pipeline"] for x in raw] == ref["pipelines"], "pipelines")
        for x in raw:
            i = x["step"]
            code, pipe = ref["codes"][i - 1], ref["pipelines"][i - 1]
            match = x["exit_code"] == code and x["pipeline"] == pipe and not x["timeout"]
            check(match and 0 < x["seconds"] <= x["outer_s"], f"step {i}")
            kind = "maven" if i in maven else "java" if i in java else "short"
            steps.append(dict(**tag, step=i, kind=kind, seconds=x["seconds"], outer_s=x["outer_s"],
                              outer_minus_inner_s=x["outer_s"] - x["seconds"], exit_code=x["exit_code"],
                              expected_exit=code, pipeline=" ".join(map(str, x["pipeline"])),
                              expected_pipeline=" ".join(map(str, pipe)), matched=match, timeout=x["timeout"],
                              stdout_bytes=x["stdout_bytes"], stderr_bytes=x["stderr_bytes"]))

        before, after = (fields(d / f"{name}.txt") for name in ("before", "after"))
        # Compare replay inputs within each project, including across policies. Host cgroup
        # paths, visible memory and kernel release legitimately differ between environments.
        attrs = {k: before[k] for k in (*DIGESTS, "head", "identity", "jar_count", "java_release",
                 "maven_jdk_release", "maven_version", "maven_runtime", "java_toolchain", "python", "shell")}
        attrs.update({k: v for k, v in before.items() if k.startswith(("default_", "maven_")) or k == "mavenrc"})
        attrs.update({k: plan[k] for k in ("cpus", "source_sha256", "image_sha256", "reference_sha256")})
        attrs.update(classes=after["classes"], runtime_jars=after.get("runtime_jars"))
        baseline = inputs.setdefault(case, attrs)
        changed = [k for k in baseline.keys() | attrs.keys() if baseline.get(k) != attrs.get(k)]
        check(not changed, f"input or output mismatch: {changed}")
        check(all(len(before[k]) == 64 for k in DIGESTS) and before["settings_sha256"] == plan["settings_sha256"]
              and before["first_artifacts"] == "0" and before["git_status_sha256"] == hashlib.sha256(b"").hexdigest(),
              "initial workspace")
        for audit in (before, after):
            check(audit["mem_limit"] == str(2**32) and audit["head"] == before["head"]
                  and audit["identity"] == before["identity"] and audit["clock_sha256"] == before["clock_sha256"]
                  and audit["cpu_max"] == "200000 100000"
                  and audit["allowed"] == ("0-1" if arm == "sandbox" else cpu_list), "resources or revision")
            check(all(audit["mount_" + path] == "tmpfs" for path in (workdir, "/tmp", "/root/.m2")), "mount")
            check(audit.get("oom_kill", "0") == "0", "OOM event")
            if arm == "sandbox":
                check(audit["cpu_max"] == "200000 100000" and audit["oom_kill"] == "0", "guest quota")
            check(audit["allowed_mems"] == ("0" if arm == "sandbox" else plan["allowed_mems"]), "visible NUMA nodes")
        placement_checks(d, tag, r, plan, check, snapshots)
        if arm == "native":
            check(r["memory_failcnt"] == r["pid_limit_hits"] == 0, "native resource limit")
        check(all(r.get(k, 0) == 0 for k in ("memory_failcnt", "pid_limit_hits", "oom_kill")), "resource limit")
        for k in ("patch_sha256", "artifact_sha256"):
            check(r[k] == after[k] == ref[k], k)
        check(0 < r["classes"] == int(after["classes"]) and (case != "jdbc" or r["classes"] == 421)
              and after["targetfs"] == r["targetfs"] == "tmpfs", "compiler output")
        if case == "refine":
            check(before["first_runtime_jars"] == "0" and 0 < r["runtime_jars"] == int(after["runtime_jars"])
                  and after["libfs"] == "tmpfs", "runtime libraries")

        mon = load(d / "host.json")
        start, end = load(d / "bounds.json")
        quiet = load(d / "quiet.json")
        check(len(mon) == r["monitor_count"] > 0 and r["other_max"] == 0
              and all(x["other"] == 0 and x["live"] == int(arm == "sandbox")
                      and x["quota_us"] == 200000 and x["period_us"] == 100000
                      and x["cpus"] == cpu_list and x["mems"] == "0-3" for x in mon), "host interference")
        check(r["swap_delta"] == 0 and all(x[k] == start[k] for x in [*mon, end]
              for k in ("pswpin", "pswpout")), "swap")
        host.extend(dict(**tag, **sample) for sample in mon)
        row = dict(**tag, valid=True, start_epoch=r["start_epoch"], end_epoch=r["end_epoch"],
                   start_sgt=local(r["start_epoch"]), end_sgt=local(r["end_epoch"]), storage=r["storage"],
                   cpus=cpu_list, steps=len(raw), delay_scale=r["delay_scale"], head=before["head"],
                   jar_count=before["jar_count"], nonzero_steps=sum(x["exit_code"] != 0 for x in raw),
                   expected_nonzero_steps=sum(code != 0 for code in ref["codes"]), monitor_samples=len(mon),
                   other_sandboxes=r["other_max"], swap_delta=r["swap_delta"], classes=r["classes"],
                   target_fs=r["targetfs"], runtime_jars=after.get("runtime_jars"), lib_fs=after.get("libfs"),
                   patch_sha256=r["patch_sha256"], artifact_sha256=r["artifact_sha256"],
                   preceding_host_busy_pct=busy(*quiet), host_busy_pct=busy(start, end))
        begin, finish = r["placement_start"], r["placement_end"]
        series = [begin, *mon, finish]
        for k in ("cpu_ns", "nr_periods", "nr_throttled"):
            check(all(a[k] <= b[k] for a, b in zip(series, series[1:])), "counter reset " + k)
        counters = {k:finish[k]-begin[k] for k in ("cpu_ns", "nr_periods", "nr_throttled", "throttled_time")}
        check(counters["cpu_ns"] > 0 and counters["nr_periods"] > 0 and
              counters["throttled_time"] >= 0, "CPU accounting")
        for f in (r["freq_start"],r["freq_end"]):
            check(f["governors"] == ["performance"] and f["policies"] > 0, "governor")
        row.update(mems=begin["mems"],quota_us=begin["quota_us"],period_us=begin["period_us"],
                   host_cpu_s=counters["cpu_ns"] / 1e9,periods=counters["nr_periods"],
                   throttled_periods=counters["nr_throttled"],throttled_s=counters["throttled_time"]/1e9,
                   throttled_pct=100*counters["nr_throttled"]/counters["nr_periods"],
                   min_khz=min(f["min_khz"] for f in (r["freq_start"],r["freq_end"])),
                   max_khz=max(f["max_khz"] for f in (r["freq_start"],r["freq_end"])))
        check(all(math.isfinite(r[k]) and r[k] >= 0 for k in TIMES), "invalid duration")
        check(r["external_s"] >= r["outer_sum_s"] >= r["command_s"] > 0, "timer boundaries")
        check(r["lifecycle_s"] + 1e-6 >= r["setup_s"] + r["external_s"] + r["postcheck_s"]
              + r["cleanup_s"], "lifecycle boundaries")
        for metric, field, selected in (("outer_sum_s", "outer_s", raw), ("command_s", "seconds", raw),
                ("maven_s", "seconds", [x for x in raw if x["step"] in maven]),
                ("other_s", "seconds", [x for x in raw if x["step"] not in maven])):
            check(math.isclose(sum(x[field] for x in selected), r[metric], abs_tol=1e-7), metric)
        maven_outer = sum(x["outer_s"] for x in raw if x["step"] in maven)
        row.update({k: r[k] for k in TIMES})
        row.update(external_minus_internal_s=r["external_s"] - r["command_s"], maven_outer_s=maven_outer,
                   other_outer_s=r["outer_sum_s"] - maven_outer,
                   java_s=sum(x["seconds"] for x in raw if x["step"] in java),
                   short_s=sum(x["seconds"] for x in raw if x["step"] not in maven | java))
        runs.append(row)


def summarize(measured, group_by, axis, labels):
    """Compare independent group medians before rounding, not per-pair percentages."""
    groups = {}
    for row in measured:
        key = tuple(row[k] for k in group_by)
        buckets = groups.setdefault(key, {label: [] for label in labels})
        buckets[row[axis]].append(row)
    output = []
    for key, buckets in groups.items():
        for metric in METRICS:
            item = dict(zip(group_by, key), metric=metric)
            for label, samples in buckets.items():
                values = [row[metric] for row in samples]
                item[label + "_n"] = len(values)
                for name, func in (("median", stats.median), ("sd", stats.stdev), ("min", min),
                                   ("max", max), ("mean", stats.mean)):
                    item[label + "_" + name] = func(values)
            for baseline, compared in combinations(labels, 2):
                a, b = item[baseline + "_median"], item[compared + "_median"]
                prefix = f"{compared}_vs_{baseline}"
                item[prefix + "_delta_s"] = b - a
                item[prefix + "_pct"] = 100 * (b / a - 1) if a else None
            output.append(item)
    return output


def pairs(measured):
    groups = {}
    for row in measured:
        groups.setdefault((row["policy"], row["case"], row["rep"]), {})[row["environment"]] = row
    output = []
    for (policy, case, rep), group in groups.items():
        for baseline, compared in combinations(ARMS, 2):
            a, b = group[baseline], group[compared]
            item = dict(policy=policy, case=case, rep=rep, sequence=a["sequence"],
                        baseline=baseline, compared=compared, baseline_first=a["position"] < b["position"])
            for metric in METRICS:
                item["baseline_" + metric], item["compared_" + metric] = a[metric], b[metric]
                item["delta_" + metric] = b[metric] - a[metric]
            output.append(item)
    return output


def main():
    runs, steps, host, inputs, snapshots = [], [], [], {}, []
    for case in CASES:
        analyze("quota", case, inputs, runs, steps, host, snapshots)
    timelines = sorted((r["start_epoch"], r["end_epoch"]) for r in runs)
    if any(a[1] >= b[0] for a, b in zip(timelines, timelines[1:])):
        raise ValueError("Overlapping single-instance measurements across projects or policies")
    measured = [row for row in runs if row["phase"] == "measure"]
    summary = summarize(measured, ("policy", "case"), "environment", ARMS)
    csvout("runs.csv", runs)
    csvout("steps.csv", steps)
    csvout("host.csv", host)
    csvout("numa.csv", snapshots)
    csvout("pairs.csv", pairs(measured))
    csvout("summary.csv", summary)
    csvout("order_summary.csv", summarize(measured, ("policy", "case", "position"), "environment", ARMS))
    resources = []
    for case in CASES:
        for arm in ARMS:
            sub = [r for r in measured if r["case"] == case and r["environment"] == arm]
            row = dict(case=case, environment=arm, n=len(sub))
            for k in ("host_cpu_s","periods","throttled_periods","throttled_pct","throttled_s"):
                row[k+"_median"] = stats.median(r[k] for r in sub)
                row[k+"_min"] = min(r[k] for r in sub)
                row[k+"_max"] = max(r[k] for r in sub)
            resources.append(row)
    csvout("cpu.csv", resources)
    print(f"Checked {len(runs)} runs ({len(measured)} measured), {len(steps)} steps, {len(host)} host samples, {len(snapshots)} NUMA snapshots.")
    for item in summary:
        if item["metric"] in ("command_s", "external_s"):
            print(item["policy"], item["case"], item["metric"], *(item[arm + "_median"] for arm in ARMS))


if __name__ == "__main__":
    main()
