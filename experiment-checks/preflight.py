"""Compare one Markdown experiment card to a live Linux host over read-only SSH."""
import argparse
import json
import re
import subprocess
from pathlib import Path

# The probe is the same script that run scripts call on the host.
PROBE = Path(__file__).with_name("env_snapshot.py")
# Every card must state these, even if the host cannot expose them.
REQUIRED = {"model", "online", "kernel", "scaling_governor", "scaling_min_freq", "scaling_max_freq",
            "boost", "policy_boost", "prefetch", "rcu_expedited", "rcu_normal"}


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate card field")
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("card", type=Path)
    parser.add_argument("host", help="configured SSH destination")
    args = parser.parse_args()
    try:
        blocks = re.findall(r"^```json\n(.*?)^```[ \t]*$", args.card.read_text(), re.M | re.S)
        if len(blocks) != 1:
            raise ValueError("expected one fenced json block")
        expected = json.loads(blocks[0], object_pairs_hook=unique)
        if not isinstance(expected, dict) or not all(isinstance(v, str) and v.strip() for v in expected.values()):
            raise ValueError("use non-empty strings for all expectations")
        target = expected.pop("target", None)
        if not target or target in ("待填", "待取证"):
            raise ValueError("missing target SSH alias")
        if args.host != target:
            print("FAIL target: SSH alias differs from card")
            return 1
        source = expected.pop("prefetch_source", "待取证")
        digest = expected.pop("machine_id_sha256", "")
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("missing or invalid trusted machine_id_sha256")
        result = subprocess.run(
            ["ssh", "-T", "-oBatchMode=yes", "-oStrictHostKeyChecking=yes",
             "-oConnectTimeout=8", "--", args.host, "python3 -IB - --machine-id-sha256 " + digest],
            input=PROBE.read_text(), text=True, capture_output=True, timeout=30)
        if result.returncode == 10:
            print("FAIL machine_id_sha256: host identity missing or mismatched")
            return 1
        # Exit 1 means the snapshot has gaps, which are reported per field below.
        if result.returncode not in (0, 1):
            raise ValueError(f"SSH or probe failed (exit {result.returncode}): {result.stderr[-300:]}")
        actual = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))

    print("PASS target and machine_id_sha256")
    print(actual["time"], "policies", actual["policies"], "scaling_cur_freq (kHz)", actual["scaling_cur_freq"])
    failed = False
    for name in sorted(REQUIRED | expected.keys()):
        want, got = expected.get(name), actual.get(name)
        if want in ("待填", "待取证"):
            ok = False
        elif name == "model":
            ok = bool(want and (got == want or got.startswith(want + " ")))
        elif name == "prefetch" and got is None and source not in ("待填", "待取证"):
            ok, got = bool(want), "not exposed by the OS, manual evidence: " + source
        elif name == "prefetch":
            ok = bool(want and got and all(v == want for v in got.values()))
        else:
            ok = bool(want and (got == want or got == [want]))
        print("PASS" if ok else "FAIL", name, "expected", want, "observed", got)
        failed |= not ok
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
