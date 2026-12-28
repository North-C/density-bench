"""Check a real upstream export without replaying commands or contacting a host."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from bench_core.observability.trajectory_export import export_trajectories

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "docs/tools"))
from verify_density_run import audit


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.series = self.root / "test_lifecycle_series.jsonl"
        (self.root / "report.txt").touch()
        summary = dict(paths={"report": "report.txt"}, replay_mode="exec_only", total_count=2,
                       throughput=dict(total=2, succeeded=2, failed=0, total_steps=2))
        (self.root / "test_run_summary.json").write_text(json.dumps(summary))
        self.events = []
        for slot, tid in enumerate(("first", "second"), 1):
            trace = dict(instance_id=tid, trajectory=[{"action": "grep missing file"}])
            (self.root / f"{tid}.replay.json").write_text(json.dumps(trace))
            self.events.append(dict(event="step", sandbox_index=slot, round_id=0, trajectory_id=tid,
                                    step_index=0, action_type="shell", exit_code=1, timed_out=False,
                                    slice_failed=False, exec_sec=0.2, slice_total_sec=0.2))

    def verify(self, change=None):
        self.series.write_text("".join(json.dumps(e) + "\n" for e in self.events))
        export_trajectories(self.series, self.root)
        if change:
            change()
        return audit(self.root, 2, 2, self.root, False, 0)

    def test_nonzero_exit_can_be_complete_but_does_not_prove_equivalence(self):
        result = self.verify()
        self.assertTrue(result["quality_gate_passed"], result["errors"])
        self.assertFalse(result["workload_equivalence_verified"])

    def test_missing_timeout_flag_is_not_false(self):
        del self.events[0]["timed_out"]
        self.assertFalse(self.verify()["data_complete"])

    def test_duplicate_slot_under_different_trajectory(self):
        self.events[1]["sandbox_index"] = 1
        self.assertFalse(self.verify()["data_complete"])

    def test_substitution_with_same_count(self):
        def substitute():
            self.series.write_text((json.dumps(self.events[0]) + "\n") * 2)
        self.assertFalse(self.verify(substitute)["quality_gate_passed"])

    def test_timeout_fails_quality(self):
        self.events[1].update(timed_out=True, exit_code=124)
        result = self.verify()
        self.assertTrue(result["data_complete"])
        self.assertFalse(result["quality_gate_passed"])
