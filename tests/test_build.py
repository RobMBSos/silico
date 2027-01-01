import base64
import hashlib
import io
import json
import os
import runpy
import tempfile
import time
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import build, campaign, cli, studio, trials


class PhysicalTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        for key, value in (
            ("HOME", Path(work.name)),
            ("PROCESS", None),
            ("ACTIVE_JOB", None),
        ):
            p = patch.object(studio, key, value)
            p.start()
            self.addCleanup(p.stop)
        studio.initialize()

    def test_matched_topology(self):
        src = cli.load_task("ota")["dir"]
        sizes = runpy.run_path(str(src / "eval/layout.py"))["sizes"]
        text = (src / "design/ota.spice").read_text()
        self.assertEqual(sizes(text)["xm1"], (20, 1))
        for bad in (
            text.replace("w=20", "w=25", 1),
            text.replace("vinp  tail", "vinn  tail"),
            text.replace("w=20", "w=20.001"),
            text + "\n.include external",
        ):
            with self.assertRaises(ValueError):
                sizes(bad)

    def test_settings(self):
        data = dict(
            studio.PHYSICAL_DEMO,
            agents="claude,codex",
            temperatures=[60, 80],
            supply=1.7,
            priority="power_uw",
            research=dict(review=True, minutes=480, patience=6, target=45),
        )
        _, config, _, _, token = studio.prepare(data)
        task = tomllib.loads(build.config_for(config, "ota", dict(samples=3)))
        self.assertEqual(
            task["objective"], dict(metric="power_uw", direction="minimize")
        )
        self.assertEqual(task["conditions"]["temperatures"], [60, 80])
        self.assertEqual(task["conditions"]["extra_supply"], 1.7)
        digital = tomllib.loads(studio.prepare(dict(studio.DEMO, clock=17))[1])
        self.assertEqual(digital["implementation"]["clock"], 17)
        self.assertTrue(digital["implementation"]["layout"])
        self.assertEqual(task["research"]["minutes"], 480)
        self.assertNotEqual(token, studio.prepare(dict(data, priority="gain_db"))[-1])
        for bad in [
            dict(temperatures=[126]),
            dict(supply=1.9),
            dict(clock=20),
            dict(priority="other"),
            dict(agents="claude"),
            dict(research=dict(minutes=-1)),
            dict(research=dict(target=float("nan"))),
        ]:
            with self.assertRaises(ValueError):
                studio.prepare(data | bad)
        for task, opts in [
            ("mul16", dict(clock=0)),
            ("ota", dict(samples=True)),
            ("ota", dict(samples=101)),
            ("lna", {}),
        ]:
            with self.assertRaises(ValueError):
                build.config_for("", task, opts)
        # The OTA layout takes as many chips as the other pages offer.
        self.assertIn("samples=100", build.config_for("", "ota", dict(samples=100)))

    def test_gates(self):
        config = build.config_for(studio.prepare(studio.DEMO)[1], "mul16", {})
        task = tomllib.loads(config)
        metrics = dict.fromkeys(build.DIGITAL, 0) | dict(
            gate_pass=1,
            hold_ns=0.1,
            setup_ns=1,
            adp=2,
            tests_passed=1,
            latency_cycles=2,
        )
        self.assertTrue(cli.judge(task, metrics)["passed"])
        for k in metrics:
            self.assertFalse(
                cli.judge(task, {a: b for a, b in metrics.items() if a != k})["passed"]
            )
        for k in build.DIGITAL:
            self.assertFalse(cli.judge(task, metrics | {k: 1})["passed"])
        for bad in [dict(hold_ns=-0.1), dict(setup_ns=-1), dict(gate_pass=0)]:
            self.assertFalse(cli.judge(task, metrics | bad)["passed"])

    def test_stop(self):
        good = dict(passed=True, score=4)
        self.assertTrue(campaign.stop({}, time.monotonic() - 1, 0, good, "maximize"))
        self.assertTrue(campaign.stop(dict(patience=2), None, 2, good, "maximize"))
        self.assertTrue(campaign.stop(dict(target=4), None, 0, good, "minimize"))
        self.assertFalse(campaign.stop(dict(target=5), None, 0, good, "maximize"))
        self.assertFalse(
            campaign.stop(dict(target=5), None, 0, dict(good, passed=False), "minimize")
        )

    def test_progress_and_stop(self):
        builds = studio.HOME.resolve() / "builds"

        def made(name, **info):
            folder = builds / name
            out = folder / "runs/mzi/20260101-000000-abcdef"
            out.mkdir(parents=True)
            (folder / "task").mkdir()
            (folder / "task/task.toml").write_text("pdk = 'x'")
            (out / "mzi.gds").write_text("x")
            (out / "log.txt").write_text("[INFO] Final PATH\n\nlayout drawn\n")
            data = {"id": name, "task": "mzi", **info}
            (folder / "build.json").write_text(json.dumps(data))
            return folder, data

        for i, seconds in enumerate((30, 50, 40)):
            made(f"2026010{i + 1}-000000-aaaaaa", state="Passed", passed=True, duration_s=seconds)  # fmt: skip
        folder, info = made("20260109-000000-bbbbbb", state="Running")
        data = build.progress(builds, folder, info)
        # Nothing runs it any more: it says so instead of counting for ever.
        self.assertEqual(data["state"], "Interrupted")
        self.assertEqual(data["typical"], 40)
        self.assertEqual([s["finished"] for s in data["stages"]], [True, False, False, False])  # fmt: skip
        self.assertEqual(data["log"], "layout drawn")
        self.assertEqual(data["events"][0][1], "Starting the local tools")
        with self.assertRaises(ValueError):
            build.halt(folder, info)

        class Worker:
            ended = False

            def poll(self):
                return 0 if self.ended else None

            def terminate(self):
                self.ended = True

            def wait(self, timeout):
                return 0

        with (
            patch.object(studio, "PROCESS", Worker()),
            patch.object(studio, "ACTIVE_JOB", folder),
            patch.object(build.subprocess, "run") as docker,
        ):
            self.assertEqual(build.progress(builds, folder, info)["state"], "Running")
            self.assertTrue(build.halt(folder, info))
            self.assertIn("chip-20260101-000000-abcdef", docker.call_args[0][0])
        self.assertEqual(json.loads((folder / "build.json").read_text())["state"], "Stopped")  # fmt: skip

    def test_export_tampering(self):
        folder = studio.workspace("") / "builds" / "safe"
        folder.mkdir(parents=True)
        archive = folder / "verified.zip"
        archive.write_bytes(b"test")
        info = dict(task="ota", passed=True, archive=build.sha(archive))
        request = dict(op="build-export", task="ota", id="safe")
        (folder / "build.json").write_text(json.dumps(info))
        self.assertEqual(base64.b64decode(studio.api(request)), b"test")
        for bad in (dict(id="../private"), dict(task="mul16")):
            with self.assertRaises(ValueError):
                studio.api(request | bad)
        archive.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            studio.api(request)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_independent_approval_and_veto(self):
        for result in ("APPROVE", "REJECT"):
            for tool in ("claude", "codex"):
                path = studio.HOME / tool
                path.write_text(
                    """#!/bin/sh
case "$1" in
 auth) echo '{"loggedIn":true}'; exit 0 ;;
 login) exit 0 ;;
esac
cat >/dev/null
"""
                    + (
                        f"echo {result}\n"
                        if tool == "codex"
                        else "cat > design/mul16.v <<'RTL'\n"
                        + trials.multiplier(7)
                        + "RTL\necho 'HYPOTHESIS: split the sum'\n"
                    )
                )
                path.chmod(0o700)
            data = dict(
                studio.DEMO,
                agents="claude,codex",
                iters=5,
                research=dict(review=True, patience=1, target=53),
            )
            with patch.dict(
                os.environ, PATH=str(studio.HOME) + os.pathsep + os.environ["PATH"]
            ):
                studio.launch(data, studio.prepare(data)[-1])
                self.assertEqual(studio.PROCESS.wait(timeout=120), 0)
            job = studio.api(dict(op="runs", task="mul16"))["jobs"][0]
            self.assertEqual(len(job["records"]), 2)
            record = job["records"][-1]
            self.assertEqual(record["reviewer"], "codex")
            self.assertEqual(
                record["status"], "keep" if result == "APPROVE" else "veto"
            )
            self.assertIn(
                "Passing target reached"
                if result == "APPROVE"
                else "No further improvement",
                job["report"],
            )
            self.assertEqual(job["checkpoint"], "Verified")

    @unittest.skipUnless(
        os.getenv("TEST_PHYSICAL") == "1", "requires local EDA image and physical flows"
    )
    def test_local_build(self):
        for task in ("ota", "mul16"):
            data = dict(studio.DEMO, task=task, agents="local-check", iters=0)
            job = (
                studio.api(dict(op="demo"))
                if task == "mul16"
                else studio.launch(data, studio.prepare(data)[-1])
            )
            self.assertEqual(studio.PROCESS.wait(timeout=300), 0)
            key = studio.api(dict(op="build-start", task=task, id=job, samples=2))
            self.assertEqual(studio.PROCESS.wait(timeout=1200), 0)
            view = studio.api(dict(op="build-view", id=key, task=task))
            self.assertTrue(view["components"])
            self.assertFalse(view["markers"])
            raw = studio.api(dict(op="build-export", id=key, task=task))
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                self.assertTrue(manifest["passed"])
                self.assertEqual(manifest["state"], "Passed")
                self.assertEqual(
                    set(archive.namelist()), set(manifest["hashes"]) | {"manifest.json"}
                )
                for name, expected in manifest["hashes"].items():
                    self.assertEqual(
                        hashlib.sha256(archive.read(name)).hexdigest(), expected
                    )
                self.assertNotIn("program.md", archive.namelist())
