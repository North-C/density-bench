"""Offline adapter tests; Docker and CubeMaster are mocked, not benchmark runs."""
import contextlib
import copy
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import build_template as b


class BuildTemplateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.args = SimpleNamespace(
            arch="x86", build_dir=self.tmp.name, dry_run=False,
            cube_url="http://cube.test:9966", registry_http=True,
            writable_layer_size="10G", cpu=2000, memory=4096,
            cube_node=["node-1"], http_timeout=1, template_timeout=1,
            poll_interval=0.001, smoke_timeout=0.001,
            envd_image=b.ENVD_IMAGE_DEFAULT, testbed_alias=True,
        )
        self.case = copy.deepcopy(b.load_cases(
            b.MANIFEST_DEFAULT, {"go", "ts", "java"}, 2100, "x86", "registry.test/swe"
        )[0])
        self.digest = self.case["local_ref"].rsplit(":", 1)[0] + "@sha256:" + "a" * 64
        self.inspect = subprocess.CompletedProcess([], 0, json.dumps([self.digest]), "")

    def call_main(self, *args):
        with patch("sys.argv", ["build_template.py", *args]), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return b.main()

    def test_manifest_selects_same_55_on_both_architectures(self):
        selections = []
        for arch in b.ARCH_MAP:
            cases = b.load_cases(b.MANIFEST_DEFAULT, {"go", "ts", "java"}, 2100, arch, "local/swe")
            self.assertEqual(len(cases), 55)
            self.assertTrue(all((Path(b.MANIFEST_DEFAULT).parent / "replays" / c["replay_file"]).is_file() for c in cases))
            selections.append({c["instance_id"] for c in cases})
        self.assertEqual(*selections)

    def test_cube_dry_run_has_no_external_calls_or_fake_template_mapping(self):
        output = Path(self.tmp.name) / "templates.json"
        output.write_text('{"keep": "tpl-existing"}')
        with patch.object(b.subprocess, "run", side_effect=AssertionError("external command")), patch.object(b, "cube_http", side_effect=AssertionError("HTTP")):
            rc = self.call_main(
                "--provider", "cubesandbox", "--dry-run", "--arch", "x86",
                "--instance", self.case["instance_id"], "--registry", "registry.test/swe",
                "--cube-url", self.args.cube_url, "--build-dir", self.tmp.name,
                "--json-out", str(output),
            )
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(output.read_text()), {"keep": "tpl-existing"})
        dockerfile = b.cube_case_dir(self.case, self.args) / "Dockerfile"
        self.assertTrue(dockerfile.is_file())

    def test_cube_request_resources_and_http_probe(self):
        payload = b.cube_request(self.case, self.args)
        self.assertTrue(payload["source_image_ref"].startswith("http://registry.test/"))
        self.assertEqual(payload["distribution_scope"], ["node-1"])
        self.assertEqual(payload["exposed_ports"], [49983])
        self.assertEqual(payload["container_overrides"]["resources"], {"cpu": "2000m", "mem": "4096Mi"})
        self.assertEqual(payload["container_overrides"]["probe"]["probe_handler"]["http_get"], {"port": 49983, "path": "/health"})
        # Cubelet defaults an omitted threshold to 1, aborting on the first
        # startup timeout. This must match cubemastercli's readiness contract.
        self.assertEqual(payload["container_overrides"]["probe"]["failure_threshold"], 60)
        self.assertNotIn("command", payload["container_overrides"])

    def test_ready_polls_and_records_real_id_then_resumes_same_job(self):
        pending = {"job_id": "job-1", "template_id": "tpl-real", "status": "PENDING"}
        ready = dict(pending, status="READY")
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http", side_effect=[{"job": pending}, {"job": ready}, {"status": "READY"}]) as http:
            self.assertEqual(b.do_cube_template(self.case, self.args), 0)
        self.assertEqual(self.case["template_id"], "tpl-real")
        self.assertEqual(http.call_args_list[0].args[3]["source_image_ref"], "http://" + self.digest)
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http", side_effect=[{"job": ready}, {"status": "READY"}]) as http:
            self.assertEqual(b.do_cube_template(self.case, self.args), 0)
        self.assertTrue(all(call.args[1] == "GET" for call in http.call_args_list))

    def test_changed_target_cannot_reuse_saved_job(self):
        state = dict(cube_url="http://different:9966", request={}, job_id="old")
        b.save_json(state, b.cube_case_dir(self.case, self.args) / "job.json")
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http") as http:
            with self.assertRaisesRegex(RuntimeError, "another target/request"):
                b.do_cube_template(self.case, self.args)
        http.assert_not_called()

    def test_failed_job_is_persisted_without_template_mapping(self):
        job = {"job_id": "job-fail", "template_id": "tpl-fail", "status": "FAILED", "phase": "BUILDING"}
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http", return_value={"job": job}):
            with self.assertRaisesRegex(RuntimeError, "FAILED"):
                b.do_cube_template(self.case, self.args)
        self.assertNotIn("template_id", self.case)
        state = json.loads((b.cube_case_dir(self.case, self.args) / "job.json").read_text())
        self.assertEqual(state["job_id"], "job-fail")

    def test_timeout_preserves_job_for_resume(self):
        self.args.template_timeout = 0
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http", return_value={"job": {"job_id": "job-slow", "status": "RUNNING"}}):
            with self.assertRaisesRegex(RuntimeError, "remains on server"):
                b.do_cube_template(self.case, self.args)
        self.assertTrue((b.cube_case_dir(self.case, self.args) / "job.json").is_file())

    def test_deleted_template_is_not_ready_just_because_job_was_ready(self):
        responses = [{"job": {"job_id": "job-old", "template_id": "tpl-old", "status": "READY"}}, {"status": "DELETED"}]
        with patch.object(b.subprocess, "run", return_value=self.inspect), patch.object(b, "cube_http", side_effect=responses):
            with self.assertRaisesRegex(RuntimeError, "not READY"):
                b.do_cube_template(self.case, self.args)
        self.assertNotIn("template_id", self.case)

    def test_unpushed_image_fails_before_http(self):
        with patch.object(b.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "null")), patch.object(b, "cube_http") as http:
            with self.assertRaisesRegex(RuntimeError, "push phase first"):
                b.do_cube_template(self.case, self.args)
        http.assert_not_called()

    def test_http_200_with_error_ret_is_failure_and_key_redacted(self):
        response = io.BytesIO(b'{"ret":{"ret_code":500,"ret_msg":"secret-test-value"}}')
        with patch.dict(b.os.environ, {"CUBE_API_KEY": "secret-test-value"}), patch.object(b.request, "urlopen", return_value=response) as urlopen:
            with self.assertRaisesRegex(RuntimeError, "<redacted>") as caught:
                b.cube_http(self.args, "GET", "/cube/template")
        self.assertNotIn("secret-test-value", str(caught.exception))
        self.assertEqual(urlopen.call_args.args[0].get_header("X-api-key"), "secret-test-value")

    def test_smoke_removes_only_its_container_when_health_fails(self):
        cid = "a" * 64
        self.args.smoke_timeout = 0
        with patch.object(b, "arch_ok", return_value=True), patch.object(b.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, cid)) as run:
            with self.assertRaisesRegex(RuntimeError, "health"):
                b.do_cube_smoke(self.case, self.args)
        self.assertEqual(run.call_args.args[0], ["docker", "rm", "-f", cid])

    def test_failed_pull_returns_failure_and_never_runs_later_phases(self):
        with patch.object(b, "do_pull", return_value=1), patch.object(b, "do_cube_build") as build:
            rc = self.call_main("--provider", "cubesandbox", "--arch", "x86", "--phase", "pull,build",
                                "--instance", self.case["instance_id"])
        self.assertEqual(rc, 1)
        build.assert_not_called()

    def test_invalid_phase_rejected(self):
        with self.assertRaises(SystemExit) as exc:
            self.call_main("--provider", "cubesandbox", "--phase", "aenv")
        self.assertEqual(exc.exception.code, 2)

    def test_only_ready_cases_enter_mapping_when_some_jobs_fail(self):
        cases = b.load_cases(b.MANIFEST_DEFAULT, {"go", "ts", "java"}, 2100, "x86", "registry.test/swe")[:2]
        output = Path(self.tmp.name) / "templates.json"

        def create(case, args):
            if case["instance_id"] == cases[0]["instance_id"]:
                case["template_id"] = "tpl-ready"
                return 0
            return 1

        with patch.object(b, "do_cube_template", side_effect=create):
            rc = self.call_main(
                "--provider", "cubesandbox", "--arch", "x86", "--phase", "cube",
                "--instance", cases[0]["instance_id"], "--instance", cases[1]["instance_id"],
                "--registry", "registry.test/swe", "--cube-url", self.args.cube_url,
                "--json-out", str(output),
            )
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(output.read_text()), {cases[0]["replay_file"]: "tpl-ready"})

    def build_command(self, testbed_alias):
        self.args.dry_run = True
        self.args.envd_image = b.ENVD_IMAGE_DEFAULT
        self.args.testbed_alias = testbed_alias
        self.args.verbose = False
        with patch.object(b, "run", return_value=0) as run:
            self.assertEqual(b.do_cube_build(self.case, self.args), 0)
        return run.call_args.args[0]

    def test_build_is_offline_and_adds_no_packages_or_init(self):
        cmd = self.build_command(True)
        self.assertEqual(cmd[cmd.index("--network") + 1], "none")
        self.assertIn("REPLAY_WORKDIR=" + self.case["workdir"], cmd)
        dockerfile = (b.cube_case_dir(self.case, self.args) / "Dockerfile").read_text()
        for absent in ("apt-get", "/usr/bin/tini", "sudo", "PROXY"):
            self.assertNotIn(absent, dockerfile)
        self.assertIn('ENTRYPOINT ["/usr/local/bin/cube-entrypoint.sh"]', dockerfile)

    def test_testbed_alias_can_be_disabled(self):
        self.assertIn("REPLAY_WORKDIR=", self.build_command(False))

    def test_smoke_probes_from_donor_and_requires_running_container(self):
        cid = "c" * 64
        self.args.smoke_timeout = 30
        self.args.testbed_alias = False
        self.args.envd_image = b.ENVD_IMAGE_DEFAULT
        results = [subprocess.CompletedProcess([], 0, cid), subprocess.CompletedProcess([], 0),
                   subprocess.CompletedProcess([], 0, "204"), subprocess.CompletedProcess([], 0),
                   subprocess.CompletedProcess([], 0, "false\n"), subprocess.CompletedProcess([], 0)]
        with patch.object(b, "arch_ok", return_value=True), patch.object(b.subprocess, "run", side_effect=results) as run:
            with self.assertRaisesRegex(RuntimeError, "exited"):
                b.do_cube_smoke(self.case, self.args)
        probe = run.call_args_list[2].args[0]
        self.assertIn("container:" + cid, probe)
        self.assertEqual(probe[probe.index("--entrypoint") + 2], b.ENVD_IMAGE_DEFAULT)
        self.assertNotIn("/testbed", run.call_args_list[3].args[0][4])
        self.assertEqual(run.call_args.args[0], ["docker", "rm", "-f", cid])

    def test_http_missing_ret_is_rejected(self):
        with patch.object(b.request, "urlopen", return_value=io.BytesIO(b'{"ret":null}')):
            with self.assertRaisesRegex(RuntimeError, "missing success"):
                b.cube_http(self.args, "GET", "/cube/template")

    def test_default_aenv_listing_retains_original_name_mapping(self):
        output = Path(self.tmp.name) / "aenv.json"
        with patch.object(b.subprocess, "run", side_effect=AssertionError("external command")):
            rc = self.call_main("--list", "--arch", "x86", "--instance", self.case["instance_id"],
                                "--json-out", str(output))
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(output.read_text()), {self.case["replay_file"]: self.case["tpl"]})

    def test_smoke_cleans_up_when_container_cannot_start(self):
        cid = "b" * 64
        results = [subprocess.CompletedProcess([], 0, cid),
                   subprocess.CalledProcessError(1, ["docker", "start", cid]),
                   subprocess.CompletedProcess([], 0)]
        with patch.object(b, "arch_ok", return_value=True), patch.object(b.subprocess, "run", side_effect=results) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                b.do_cube_smoke(self.case, self.args)
        self.assertEqual(run.call_args.args[0], ["docker", "rm", "-f", cid])

    def test_local_digest_does_not_prove_image_was_pushed(self):
        results = [self.inspect, subprocess.CalledProcessError(1, ["docker", "manifest", "inspect"])]
        with patch.object(b.subprocess, "run", side_effect=results), patch.object(b, "cube_http") as http:
            with self.assertRaises(subprocess.CalledProcessError):
                b.do_cube_template(self.case, self.args)
        http.assert_not_called()


if __name__ == "__main__":
    unittest.main()
