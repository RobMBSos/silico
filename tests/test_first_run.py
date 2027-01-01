import base64
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import audit, cli, die, lab, mesh, rf, studies, workbench
from harness import studio as ui


class TrialTest(unittest.TestCase):
    def test_refinement_warnings_block_success(self):
        rows = [dict(values={"Q": n}, warning=False) for n in (15, 20, 20.1)]
        self.assertEqual(mesh.compare("openems", rows)["state"], "within tolerance")
        self.assertEqual(mesh.compare("openems", rows[:2])["state"], "incomplete")
        rows[1]["warning"] = True
        self.assertEqual(mesh.compare("openems", rows)["state"], "review required")
        rows[1].update(warning=False, values={"Q": 19})
        self.assertEqual(mesh.compare("openems", rows)["state"], "review required")

    def test_missing_metric_loses_to_failure(self):
        task = cli.load_task("mul16")
        fail = cli.judge(task, dict(adp=15, tests_passed=0, latency_cycles=25))
        partial = cli.judge(task, dict(adp=12, tests_passed=1))
        self.assertLess(partial["rank"], fail["rank"])

    def test_demo_cannot_read_private_projects(self):
        with self.assertRaises(ValueError):
            ui.api(dict(op="demo", project="red"))

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_export_and_demo(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(ui, "HOME", Path(work)),
            patch.object(ui, "PROCESS", None),
            patch.object(ui, "ACTIVE_JOB", None),
        ):
            ui.initialize()
            job_id = ui.api(dict(op="demo"))
            job = ui.workspace("") / "jobs" / job_id
            self.assertEqual(
                ui.PROCESS.wait(timeout=180), 0, (job / "runs/output.log").read_text()
            )
            result = ui.api(dict(op="runs", task="mul16"))["jobs"][0]
            self.assertEqual(result["checkpoint"], "Verified")
            records = result["records"]
            self.assertEqual(len(records), 5)
            self.assertTrue(all(r["passed"] and r["cost_usd"] == 0 for r in records))
            self.assertTrue(any(r["status"] == "keep" for r in records))
            self.assertTrue(any(r["status"] == "discard" for r in records))
            self.assertTrue(all(r["diff"] and r["elapsed_s"] for r in records[1:]))
            req = dict(op="best", id=job_id)
            source = job / "tasks/digital/mul16/design/mul16.v"
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(ui.api(req)))) as archive:
                self.assertLessEqual({"design/mul16.v", "task.toml", "spec.md", "eval/run.py", "README.txt", "REPORT.md", "results/measurements.json", "results/log.txt"}, set(archive.namelist()))
                self.assertFalse({"program.md", "selection.json"} & set(archive.namelist()))
                self.assertEqual(json.loads(archive.read("results/measurements.json"))["passed"], True)
                self.assertEqual(archive.read("design/mul16.v"), source.read_bytes())
            with self.assertRaises(ValueError):
                ui.api(dict(op="charge", id=job_id, index=1, amount=10))
            with self.assertRaises(ValueError):
                ui.api(dict(op="best", id="../private"))
            source.write_text("changed")
            with self.assertRaises(ValueError):
                ui.api(req)


class LinuxAccountTest(unittest.TestCase):
    """A first run from an account that is not user 1000, the user of the tool images."""

    INFO = {"OperatingSystem": "Ubuntu 24.04.3 LTS", "SecurityOptions": ["name=seccomp,profile=builtin"]}

    def commands(self, uid, system="linux"):
        """What each way of starting a tool asks of Docker, by name. Nothing is started."""
        seen = []

        def docker(command, **kwargs):
            if command[:2] == ["docker", "info"]:
                return subprocess.CompletedProcess(command, 0, stdout=json.dumps(self.INFO))
            seen.append(command)
            return subprocess.CompletedProcess(command, 1, stdout=b"", stderr=b"")

        task = cli.load_task("mul16")
        found = {}
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(cli.sys, "platform", system),
            patch.object(cli.os, "getuid", return_value=uid),
            patch.object(cli.os, "getgid", return_value=uid),
            patch.object(cli, "image_for", return_value="image:1"),
            patch.object(cli, "circuit_image", return_value="image:1"),
            patch.object(subprocess, "run", docker),
        ):
            out = Path(work)
            for name, start in (
                ("audit", lambda: audit.container(task, dict(eval=dict(cmd="true", timeout_s=5)), out, "a")),
                ("die", lambda: die.container(task, out, "a", "true", 5)),
                ("lab", lambda: lab.container(out, "passive")),
                ("sweep", lambda: rf.response("lna10", cli.load_task("lna10")["dir"], out, "image:1")),
                ("device", lambda: studies.spice("* empty", ["x"])),
                ("bench", lambda: workbench.container(out, "true")),
            ):
                seen.clear()
                try:
                    start()
                except ValueError:
                    pass  # The stand-in writes no result
                (found[name],) = seen
        return found

    def test_each_tool_runs_as_the_account_that_owns_the_folder(self):
        for name, command in self.commands(1001).items():
            with self.subTest(name=name):
                self.assertIn("--pull=never", command)
                at = command.index("--user")
                self.assertEqual(command[at : at + 4], ["--user", "1001:1001", "-e", "HOME=/tmp"])
                self.assertLess(at, command.index("--entrypoint"))

    def test_a_mac_and_user_1000_start_the_tools_as_before(self):
        for uid, system in ((501, "darwin"), (1000, "linux")):
            for name, command in self.commands(uid, system).items():
                with self.subTest(name=name, system=system):
                    self.assertIn("--pull=never", command)
                    self.assertNotIn("--user", command)
                    self.assertNotIn("HOME=/tmp", command)

    def test_the_setup_check_agrees(self):
        plain, rootless = "Ubuntu 24.04 [name=seccomp name=cgroupns]", "Ubuntu 24.04 [name=rootless name=cgroupns]"
        for system, engine, user, warned in (
            ("Linux", plain, 1000, None),
            ("Linux", plain, 1001, None),
            ("Linux", plain, 0, "this account is 0."),
            ("Linux", rootless, 1001, "with a rootless Docker"),
            ("Linux", "Debian 13 [name=seccomp name=userns]", 1000, "remaps user ids"),
            ("Linux", "", 1001, "this account is 1001."),
            ("Linux", "Docker Desktop [name=cgroupns]", 1001, None),
            ("Darwin", "Docker Desktop [name=cgroupns]", 501, None),
        ):
            with self.subTest(system=system, engine=engine, user=user), tempfile.TemporaryDirectory() as work:
                for name, body in dict(
                    uname=f"echo {system}", id=f"echo {user}", git="exit 0", uv="exit 0", gitleaks="echo 8.24.3",
                    docker=f"""case "$*" in
                        "info --format {{{{.NCPU}}}}"*) echo "8 16000000000" ;;
                        "info --format {{{{.OperatingSystem}}}}"*) echo "{engine}" ;;
                    esac""",
                ).items():  # fmt: skip
                    tool = Path(work, name)
                    tool.write_text(f"#!/bin/bash\n{body}\n")
                    tool.chmod(0o755)
                done = subprocess.run(
                    ["bash", str(cli.ROOT / "scripts/start.sh"), "--check"],
                    env=dict(PATH=f"{work}:/usr/bin:/bin", HOME=work), capture_output=True, text=True, timeout=60, check=False,
                )  # fmt: skip
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual("cannot write their results" in done.stdout, warned is not None, done.stdout)
                self.assertIn(warned or "Ready.", done.stdout)
