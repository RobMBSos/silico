"""Only the three pinned sources are run directly with the host's Icarus Verilog."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, doctor, rtl_demo, studio


class DemoTest(unittest.TestCase):
    def test_recorded_layout_describes_the_bundled_circuit(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("unexpected command")):
            sample = studio.api({"op": "frame-sample"})
        self.assertIs(sample["recorded"], True)
        self.assertEqual(sample["sources"], {n: h for n, h in rtl_demo.HASHES.items() if "wrong" not in n})
        self.assertEqual(sample["job"]["kit"], "sky130A")
        self.assertEqual(sample["job"]["mhz"], 50)
        self.assertGreater(sample["layout"]["power_w"], sample["before_power_w"])
        self.assertGreater(sample["layout"]["setup_ns"], 0)
        self.assertGreater(sample["layout"]["hold_ns"], 0)
        mapping = sample["placement"]
        self.assertAlmostEqual(sum(g["share"] for g in mapping["groups"]), 1, places=3)
        public = {g["name"]: g["cells"] for g in mapping["groups"] if g["name"]}
        self.assertEqual(public, {"mem": 144, "crc": 8, "held": 8})
        for g in mapping["groups"]:
            self.assertEqual(len(g["boxes"]), 3 * g["cells"])
            for x, y, width in zip(*[iter(g["boxes"])] * 3, strict=True):
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertGreater(width, 0)
                self.assertLessEqual(x + width, mapping["width"] + 0.02)
                self.assertLessEqual(y + mapping["row"], mapping["height"] + 0.02)

    def test_lightweight_and_full_toolchains_are_independent(self):
        with (
            patch.object(doctor, "identity", side_effect=AssertionError("Git checked")),
            patch.object(doctor, "scanner_ready", side_effect=AssertionError("Scanner checked")),
            patch.object(doctor, "ask", return_value=None),
            patch.object(rtl_demo, "available", return_value=True),
        ):
            status = studio.api({"op": "doctor", "verilog": True, "task": "ota"})
        self.assertTrue(status["icarus"])
        self.assertEqual([(k, v) for k, v, _ in status["eda"]], [("Docker", False), ("EDA image", False)])
        self.assertIn("install tools", status["eda"][1][2])

    def test_bench_drafts_never_run_on_host(self):
        with patch.object(rtl_demo, "run", return_value={"runs": []}) as host:
            for field in ("files", "draft", "design", "path", "args", "tb", "command", "example"):
                with self.assertRaisesRegex(ValueError, "bundled example"):
                    studio.api({"op": "rtl-demo", field: "custom"})
            host.assert_not_called()
            self.assertEqual(studio.api({"op": "rtl-demo", "project": "any", "block": "any"}), {"runs": []})
            host.assert_called_once_with(cli.ROOT)

    def test_no_tool_does_not_report_a_simulation(self):
        for missing in ("iverilog", "vvp"):
            with (
                patch.object(shutil, "which", side_effect=lambda n: None if n == missing else n),
                patch.object(subprocess, "run", side_effect=AssertionError("unexpected command")),
                self.assertRaisesRegex(ValueError, "Install Icarus"),
            ):
                rtl_demo.run(cli.ROOT)

    def test_editing_one_example_prevents_running_any_of_them(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = Path("examples/rtl/frame_guard")
            shutil.copytree(cli.ROOT / path, root / path)
            for name in rtl_demo.HASHES:
                target = root / path / name
                original = target.read_bytes()
                target.write_bytes(original + b"\n")
                with (
                    patch.object(rtl_demo, "available", return_value=True),
                    patch.object(subprocess, "run", side_effect=AssertionError("unexpected command")),
                    self.assertRaisesRegex(ValueError, "has changed"),
                ):
                    rtl_demo.run(root)
                target.write_bytes(original)

    def test_compiler_failure_timeout_and_false_pass(self):
        failure = subprocess.CompletedProcess(["iverilog"], 1, "", "compilation error")
        for error, message in [(failure, "compilation error"), (subprocess.TimeoutExpired("iverilog", 30), "30 seconds")]:
            with (
                patch.object(rtl_demo, "available", return_value=True),
                patch.object(subprocess, "run", side_effect=[error]),
                self.assertRaisesRegex(ValueError, message),
            ):
                rtl_demo.run(cli.ROOT)

        def reply(output=""):
            return subprocess.CompletedProcess([], 0, output, "")

        fault = "FAIL at 0\n" * 10 + rtl_demo.FAULT + "\n" + rtl_demo.FAILURE
        for wrong, fixed in [
            ("PASS", rtl_demo.SUCCESS),
            (rtl_demo.FAULT, rtl_demo.SUCCESS),
            (fault, "FAIL at 0\n" + rtl_demo.SUCCESS),
            (fault, "PASS"),
            (fault, "SILICO_RESULT PASS 670/670"),
            (fault, "SILICO_RESULT PASS 671/671\nSILICO_RESULT FAIL"),
            (fault, ""),
        ]:
            with (
                patch.object(rtl_demo, "available", return_value=True),
                patch.object(subprocess, "run", side_effect=[reply(), reply(), reply(wrong), reply(), reply(fixed)]),
                self.assertRaisesRegex(ValueError, "did not reproduce"),
            ):
                rtl_demo.run(cli.ROOT)

    @unittest.skipUnless(rtl_demo.available(), "needs Icarus Verilog")
    def test_from_source_with_no_site_packages_or_config(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"PATH": os.environ["PATH"], "HOME": home, "LANG": "C.UTF-8"}
            if "LD_LIBRARY_PATH" in os.environ:
                env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]
            for lang in ("en", "es"):
                measured = subprocess.run(
                    [sys.executable, "-B", "-S", "-m", "harness", "--lang", lang, "demo", "--json"],
                    cwd=cli.ROOT, env=env, capture_output=True, text=True, timeout=60,
                )
                self.assertEqual(measured.returncode, 0, measured.stderr)
                report = json.loads(measured.stdout)
                self.assertEqual(report["stage"], "RTL simulation")
                self.assertEqual(report["model_calls"], 0)
                self.assertEqual(report["sources"], rtl_demo.HASHES)
                self.assertEqual([r["observed"] for r in report["runs"]], [rtl_demo.FAULT, rtl_demo.SUCCESS])
                self.assertTrue(report["runs"][0]["first_message"].startswith("FAIL at "))
                bad, good = (r["result"] for r in report["runs"])
                self.assertEqual((bad["verdict"], bad["reason"]), ("fail", "testbench"))
                self.assertEqual((good["protocol"], good["verdict"], good["checks"]), ("SILICO_RESULT/1", "pass", 671))
