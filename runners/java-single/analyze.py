"""Recheck a completed Java experiment and summarize command time in seconds."""
import argparse
import csv
import hashlib
import json
import math
import statistics

import experiment
from experiment import ROOT, check_replay


def summarize(work, commit):
    raw = work / "raw"
    inputs = {"git_commit": commit,
              "preflight_sha256": hashlib.sha256((work / "preflight.json").read_bytes()).hexdigest()}
    rows = []
    for case, spec in check_replay.JAVA_CASES.items():
        inputs["workload"] = spec
        batch = experiment.require_stage(raw, "measure", case, inputs)
        plan = json.loads((batch / "plan.json").read_text())
        inputs.update({k: plan[k] for k in experiment.SHARED})
        locked = ("configured_sha256", "template", "image_sha256", "reference_sha256", "trace_sha256")
        experiment.require_previous(raw, "measure", case, inputs | {k: plan[k] for k in locked})
        for env in experiment.ENVIRONMENTS:
            samples = []
            for rep in range(len(experiment.ORDERS)):
                path = batch / f"{env}-{rep}"
                phase = "measure" if rep else "warmup"
                record = experiment.verify_run(path, phase, spec, env, rep)
                seconds = sum(json.loads(line)["seconds"]
                              for line in (path / "steps.jsonl").read_text().splitlines())
                if not math.isclose(record["command_s"], seconds, rel_tol=1e-12):
                    raise ValueError(f"{path}: command total disagrees with steps")
                if rep:
                    # Keep the recorded total across Python versions with different float summation.
                    samples.append(record["command_s"])
            rows.append(dict(case=case, environment=env, n=len(samples),
                             median_s=statistics.median(samples), sd_s=statistics.stdev(samples)))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment")
    args = parser.parse_args()
    work = experiment.directory(ROOT, args.experiment)
    rows = summarize(work, experiment.revision(ROOT))
    output = work / "results" / "summary.csv"
    output.parent.mkdir(mode=0o700, exist_ok=True)
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(output)


if __name__ == "__main__":
    main()
