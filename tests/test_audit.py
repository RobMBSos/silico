import argparse
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import audit, cli

TASK = """\
pdk = "sky130A"

[eval]
cmd = "python3 /task/eval/run.py"
timeout_s = 60

[objective]
metric = "fom"
direction = "maximize"
"""

AUDIT = """\
[eval]
cmd = "python3 /audit/run.py"
timeout_s = 60

[[checks]]
metric = "slew_v_per_us"
min = 1
unit = "V/us"
label = "Slew rate"
why = "A starved amplifier distorts fast signals."

[[checks]]
metric = "noise_uvrms"
max = 60
unit = "uVrms"
label = "Input noise"
why = "Small signals are lost in the noise."

[[info]]
metric = "spot_nv"
label = "Noise density at 100 kHz"
"""

GOOD = {"slew_v_per_us": 8.25, "noise_uvrms": 45.7, "spot_nv": 50.3}


def call(task, as_json=False):
    """Run the audit command in-process and return (exit status, stdout)."""
    out = io.StringIO()
    status = None
    with contextlib.redirect_stdout(out):
        try:
            audit.cmd_audit(argparse.Namespace(task=task, json=as_json))
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


class AuditTest(unittest.TestCase):
    """The container is replaced by a function that writes the metrics a test names."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for name, value in (("ROOT", self.root), ("RUNS", self.root / "runs")):
            patcher = patch.object(cli, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write("tasks/analog/amp/task.toml", TASK)
        self.write("tasks/analog/bare/task.toml", TASK)
        self.config = self.write("audits/analog/amp/audit.toml", AUDIT)
        self.metrics = dict(GOOD)
        self.error = None
        self.calls = 0
        patcher = patch.object(audit, "container", self.container)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        return target

    def container(self, task, config, out, name):
        self.calls += 1
        (out / "log.txt").write_text("simulated\n")
        if self.metrics is not None:
            text = self.metrics
            if not isinstance(text, str):
                text = json.dumps(text)
            (out / "metrics.json").write_text(text)
        return self.error

    def test_table_shows_each_check_and_says_audits_are_advisory(self):
        status, text = call("amp")
        self.assertEqual(status, 0)
        lines = text.splitlines()
        self.assertEqual(lines[0].split(), ["CHECK", "VALUE", "BOUND", "RESULT"])
        self.assertRegex(lines[1], r"^Slew rate\s+8\.25 V/us\s+≥ 1 V/us\s+pass$")
        self.assertRegex(lines[2], r"^Input noise\s+45\.7 uVrms\s+≤ 60 uVrms\s+pass$")
        self.assertRegex(lines[3], r"^Noise density at 100 kHz\s+50\.3\s+-\s+info$")
        self.assertIn("2 of 2 checks pass", text)
        self.assertIn(
            "Audits are advisory. They do not change which design a run keeps.", text
        )
        self.assertNotIn("starved", text)

    def test_json_carries_the_whole_result(self):
        status, text = call("amp", as_json=True)
        self.assertEqual(status, 0)
        result = json.loads(text)
        self.assertEqual(result["task"], "amp")
        self.assertEqual(result["metrics"], GOOD)
        self.assertTrue(result["passed"])
        self.assertIsInstance(result["duration_s"], float)
        self.assertEqual(
            result["checks"][0],
            {
                "metric": "slew_v_per_us",
                "label": "Slew rate",
                "why": "A starved amplifier distorts fast signals.",
                "value": 8.25,
                "unit": "V/us",
                "bound": "≥ 1 V/us",
                "ok": True,
            },
        )
        self.assertEqual(result["info"][0]["value"], 50.3)
        out = self.root / "runs" / "amp" / f"audit-{result['run_id']}"
        self.assertEqual(result["log"], str(out / "log.txt"))
        self.assertTrue((out / "log.txt").is_file())

    def test_a_failing_check_fails_the_audit_and_says_why_it_matters(self):
        self.metrics["noise_uvrms"] = 75.0
        status, text = call("amp")
        self.assertEqual(status, 1)
        self.assertRegex(text, r"Input noise\s+75 uVrms\s+≤ 60 uVrms\s+FAIL")
        self.assertRegex(text, r"Slew rate\s+8\.25 V/us\s+≥ 1 V/us\s+pass")
        self.assertIn("Input noise: Small signals are lost in the noise.", text)
        self.assertIn("1 of 2 checks pass", text)
        self.assertIn("Audits are advisory", text)
        result = json.loads(call("amp", as_json=True)[1])
        self.assertFalse(result["passed"])
        self.assertEqual([c["ok"] for c in result["checks"]], [True, False])

    def test_a_value_on_the_bound_passes(self):
        self.metrics.update(slew_v_per_us=1, noise_uvrms=60.0)
        self.assertEqual(call("amp")[0], 0)

    def test_a_metric_that_was_not_measured_fails_its_check(self):
        del self.metrics["slew_v_per_us"]
        del self.metrics["spot_nv"]
        status, text = call("amp")
        self.assertEqual(status, 1)
        self.assertRegex(text, r"Slew rate\s+-\s+≥ 1 V/us\s+not measured")
        self.assertRegex(text, r"Noise density at 100 kHz\s+-\s+-\s+info")
        status, text = call("amp", as_json=True)
        self.assertEqual(status, 1)
        result = json.loads(text)
        self.assertIsNone(result["checks"][0]["value"])
        self.assertFalse(result["checks"][0]["ok"])
        self.assertTrue(result["checks"][1]["ok"])

    def test_metrics_must_be_a_flat_object_of_finite_numbers(self):
        for bad in (
            '{"slew_v_per_us": NaN, "noise_uvrms": 1}',
            '{"slew_v_per_us": Infinity, "noise_uvrms": 1}',
            '{"slew_v_per_us": "8", "noise_uvrms": 1}',
            '{"slew_v_per_us": true, "noise_uvrms": 1}',
            '{"slew_v_per_us": 8, "noise_uvrms": 1, "corners": {"tt": 1}}',
            "[1, 2]",
            "not json",
            None,
        ):
            with self.subTest(metrics=bad):
                self.metrics = bad
                status, text = call("amp", as_json=True)
                self.assertEqual(status, 1)
                result = json.loads(text)
                self.assertEqual(result["error"], "missing or invalid metrics.json")
                self.assertEqual(result["metrics"], {})
                self.assertEqual([c["ok"] for c in result["checks"]], [False, False])

    def test_a_container_error_is_reported_and_no_metric_is_trusted(self):
        self.error = "audit exited with status 1"
        status, text = call("amp")
        self.assertEqual(status, 1)
        self.assertIn("The audit did not finish: audit exited with status 1.", text)
        self.assertEqual(text.count("not measured"), 2)
        result = json.loads(call("amp", as_json=True)[1])
        self.assertEqual(result["metrics"], {})
        self.assertEqual(result["log_tail"], "simulated")

    def test_a_task_without_an_audit_names_the_tasks_that_have_one(self):
        self.write("audits/digital/adder/audit.toml", AUDIT)
        self.assertEqual(audit.available(), ["adder", "amp"])
        status, text = call("bare")
        self.assertEqual(status, "Task 'bare' has no audit. Tasks with one: adder, amp")
        self.assertEqual(text, "")
        self.assertEqual(self.calls, 0)
        with self.assertRaisesRegex(ValueError, "has no audit"):
            audit.run("bare")
        status, _ = call("missing")
        self.assertIn("unknown task 'missing'", status)

    def test_a_bad_audit_file_is_refused_before_anything_runs(self):
        cases = (
            ("[eval\n", "audit.toml"),
            (AUDIT.replace('cmd = "python3 /audit/run.py"\n', ""), "needs a cmd"),
            (AUDIT.replace("timeout_s = 60", "timeout_s = 0"), "positive timeout_s"),
            (AUDIT.replace("timeout_s = 60", 'timeout_s = "1m"'), "positive timeout_s"),
            (AUDIT.split("[[checks]]")[0], "at least one [[checks]] row"),
            (AUDIT.replace("min = 1\n", ""), "slew_v_per_us needs a min or a max"),
            (AUDIT.replace("min = 1\n", 'min = "1"\n'), "bounds must be finite"),
            (AUDIT.replace("min = 1\n", "min = nan\n"), "bounds must be finite"),
            (AUDIT.replace("min = 1\n", "min = 3\nmax = 2\n"), "min above max"),
            (AUDIT.replace('label = "Slew rate"\n', ""), "needs a label"),
            (AUDIT.replace('why = "Small signals', 'note = "Small'), "needs a why"),
            (AUDIT.replace('metric = "noise_uvrms"\n', ""), "needs a metric name"),
            (AUDIT.replace('"spot_nv"', '"spot_nv"\nmax = 3'), "takes no bound"),
            (AUDIT.replace('"spot_nv"', '"noise_uvrms"'), "listed twice"),
            (
                AUDIT.split("[[checks]]")[0] + '[checks]\nmetric = "x"\n',
                "list of tables",
            ),
        )
        for text, reason in cases:
            with self.subTest(reason=reason):
                self.config.write_text(text)
                with self.assertRaises(ValueError) as caught:
                    call("amp")
                self.assertIn("audits/analog/amp/audit.toml", str(caught.exception))
                self.assertIn(reason, str(caught.exception))
        self.assertEqual(self.calls, 0)
        self.assertFalse((self.root / "runs").exists())


class ContainerTest(unittest.TestCase):
    def test_missing_docker_gives_the_same_next_step_in_the_result_and_log(self):
        with tempfile.TemporaryDirectory() as work, patch.object(cli, "run_as", return_value=[]), \
                patch.object(cli, "image_for", return_value="image:1"), \
                patch.object(audit.subprocess, "run", side_effect=FileNotFoundError("docker")):
            out = Path(work)
            task = dict(name="amp", domain="analog", dir=out)
            error = audit.container(task, dict(eval=dict(cmd="true", timeout_s=5)), out, "chip-audit-x")
            self.assertIn("chip doctor", error)
            self.assertEqual((out / "log.txt").read_text().strip(), error)

    def test_the_audit_runs_in_the_same_sandbox_as_an_evaluation(self):
        with tempfile.TemporaryDirectory() as work:
            out = Path(work)
            task = {"name": "amp", "domain": "analog", "dir": Path("/repo/tasks/a/amp")}
            config = {"eval": {"cmd": "python3 /audit/run.py", "timeout_s": 5}}
            done = subprocess.CompletedProcess([], 0)
            with (
                patch.object(cli, "ROOT", Path("/repo")),
                patch.object(cli, "image_for", return_value="image:1"),
                # The timeout below belongs to the audit, not a Docker account probe.
                patch.object(cli, "run_as", return_value=[]),
                patch.object(audit.subprocess, "run", return_value=done) as spawned,
            ):
                self.assertIsNone(audit.container(task, config, out, "chip-audit-x"))
                cmd = spawned.call_args.args[0]
                self.assertEqual(spawned.call_args.kwargs["timeout"], 5)
                done.returncode = 3
                self.assertEqual(
                    audit.container(task, config, out, "chip-audit-x"),
                    "audit exited with status 3",
                )
                spawned.side_effect = [subprocess.TimeoutExpired("docker", 5), done]
                self.assertEqual(
                    audit.container(task, config, out, "chip-audit-x"),
                    "audit timed out",
                )
                self.assertEqual(
                    spawned.call_args.args[0], ["docker", "kill", "chip-audit-x"]
                )
            self.assertIn("TIMEOUT", (out / "log.txt").read_text())
        self.assertEqual(cmd[:3], ["docker", "run", "--rm"])
        self.assertEqual(cmd[cmd.index("--network") + 1], "none")
        mounts = [cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-v"]
        self.assertEqual(
            mounts,
            [
                "/repo/tasks/a/amp:/task:ro",
                "/repo/audits/analog/amp:/audit:ro",
                f"{out}:/out",
            ],
        )
        self.assertEqual(cmd[-3:], ["image:1", "-lc", "python3 /audit/run.py"])


class RepositoryTest(unittest.TestCase):
    """The audits shipped with the repository."""

    def test_every_audit_loads_and_belongs_to_a_task(self):
        self.assertLessEqual({"mul16", "ota"}, set(audit.available()))
        for name in audit.available():
            with self.subTest(task=name):
                task = cli.load_task(name)
                config = audit.load(task)
                self.assertTrue((audit.folder(task) / "run.py").is_file())
                self.assertEqual(config["eval"]["cmd"], "python3 /audit/run.py")
                script = (audit.folder(task) / "run.py").read_text()
                for row in [*config["checks"], *config["info"]]:
                    self.assertIn(f'"{row["metric"]}"', script)
                for check in config["checks"]:
                    self.assertTrue(check["why"].endswith("."))

    def test_a_task_without_an_audit_has_none(self):
        self.assertIsNone(audit.load(cli.load_task("mzi")))

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_mul16_is_timed_at_three_corners_in_the_container(self):
        with tempfile.TemporaryDirectory() as work:
            with patch.object(cli, "RUNS", Path(work) / "runs"):
                result = audit.run("mul16")
                log = Path(result["log"]).read_text()
                scored = cli.evaluate(cli.load_task("mul16"))
        self.assertNotIn("error", result, log[-2000:])
        metrics = result["metrics"]
        # Same synthesis and same library as the task, so the same typical period.
        self.assertEqual(metrics["tmin_tt_ns"], scored["metrics"]["tmin_ns"])
        self.assertEqual([c["value"] is None for c in result["checks"]], [False] * 2)
        # Slow silicon at low supply must come out slower than the typical library.
        self.assertGreater(metrics["tmin_slow_ns"], 1.3 * metrics["tmin_tt_ns"])
        self.assertAlmostEqual(
            metrics["setup_slack_slow_ns"], 20 - metrics["tmin_slow_ns"], places=3
        )
        self.assertLess(metrics["hold_slack_fast_ns"], 1.0)
        for corner in ("tt_025C_1v80", "ss_n40C_1v60", "ff_n40C_1v95"):
            self.assertIn(corner, log)


if __name__ == "__main__":
    unittest.main()
