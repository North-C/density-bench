"""Read generated inputs with the pinned upstream. Never provision or run a sandbox."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from bench_core.bench_cli import load_config
from bench_core.payload.replay_payload import load_pool

ROOT = Path(__file__).resolve().parents[1]


class ReplayConfigTest(unittest.TestCase):
    def test_template_and_first_action_survive_scenario_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp)
            trace = lab / "case.replay.json"
            action = "ln -sfn /example /testbed"
            trace.write_text(json.dumps({"trajectory": [{"action": action}, {"action": "submit"}]}))
            mapping = lab / "templates.json"
            mapping.write_text(json.dumps({trace.name: "tpl-example"}))
            subprocess.run([
                sys.executable, str(ROOT / "docs/tools/make_density_config.py"),
                "--lab", tmp, "--trajectory-dir", tmp, "--manifest", str(mapping),
                "--name", "check", "--count", "2", "--api-url", "https://cube.invalid",
                "--create-batch", "8", "--monitor",
            ], check=True, env={k: v for k, v in os.environ.items() if k != "CUBE_API_KEY"},
               stdout=subprocess.DEVNULL)
            config, _ = load_config(lab / "configs/check.yaml")
            config.validate()
            self.assertEqual(config.create_batch_size, 2)
            self.assertEqual(config.create_batch_interval_sec, 1)
            self.assertEqual(config.monitor.enabled, "true")
            self.assertEqual(config.workflow_config.replay_mode, "exec_only")
            self.assertEqual(config.workflow_config.replay_workdir_bootstrap_steps, 0)
            (item,) = load_pool(config)
            self.assertEqual(item.template, "tpl-example")
            self.assertEqual([step.action for step in item.steps], [action])
