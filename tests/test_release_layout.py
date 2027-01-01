"""What a layout result may claim: no pass without its checks, no files of another run, and an RTL example that proves its test."""

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from harness import build, context, export_checks, studio, verilog
from tests.test_exports import complete_metrics
from tests.test_structured_verdicts import mapped, receipt, seal

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/rtl/frame_guard"
CLEAN = dict(drc_errors=0, klayout_errors=0, lvs_errors=0, route_errors=0, antenna_errors=0, slew_errors=0, cap_errors=0, fanout_errors=0,
             setup_ns=1.0, hold_ns=0.1, gates="pass", gate_result=receipt(671), finished=True, flow_errors=0)  # fmt: skip
TEST_DRAFT = dict(verilog.SAMPLE, expected_checks=671)
TESTED = dict(step="", test_mark=verilog.mark(TEST_DRAFT), simulation=receipt(671), gates=mapped(671),
              synthesis=dict(cells=500, flops=19, area_um2=745, latches=[]),
              timing=dict(slow=dict(setup=1.0, period=4.0), typical=dict(setup=2., period=3.), unclocked=0, generated=0, gated=0, loops=0))
seal(TESTED)
METRICS = {
    "magic__drc_error__count": 0, "klayout__drc_error__count": 0, "design__lvs_error__count": 0, "route__drc_errors": 0,
    "route__antenna_violation__count": 0, "design__max_slew_violation__count": 0, "design__max_cap_violation__count": 0, "design__max_fanout_violation__count": 0,
    "timing__setup__ws": 2.0, "timing__hold__ws": 0.1, "design__die__area": 100.0, "power__total": 0.001, "design__die__bbox": "0.0 0.0 10.0 10.0",
}  # fmt: skip


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


runner = load(ROOT / "examples/rtl/run.py", "rtl_example")


class Folder(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()


class VerdictTest(Folder):
    def test_downloading_the_same_run_later_preserves_the_archive_digest(self):
        home, path, _ = self.made(TESTED, layout=dict(TESTED, layout=CLEAN))
        with mock.patch("time.time", return_value=1750000000):
            first = base64.b64decode(verilog.export(home, path.name))
        with mock.patch("time.time", return_value=1780000000):
            self.assertEqual(first, base64.b64decode(verilog.export(home, path.name)))
        with zipfile.ZipFile(io.BytesIO(first)) as z:
            self.assertTrue(all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in z.infolist()))
            self.assertEqual(z.read("layout/gds/spi_regs.gds"), b"shapes")

    def made(self, found, layout=None, **more):
        """One run on disk, as a test and perhaps a layout left it."""
        files = verilog.checked(TEST_DRAFT)
        home, path = self.work / "files", self.work / "files/runs/20261230-100000-abcdef"
        (path / "task/design").mkdir(parents=True)
        (path / "task/design/design.v").write_text(files["design"])
        (path / "task/tb.v").write_text(files["bench"])
        info = dict(job=verilog.job(files), mark=verilog.mark(files), began="2026-12-30T10:00:00", started="2026-12-30T10:00:00",
                    draft=files, image="image:1", layout=layout is not None, container="old-one")  # fmt: skip
        verilog.save_info(path, {**info, **more})
        settings = (verilog.layout_job(info["job"], more.get("optimize_corners", False)) if layout is not None
                    else dict(info["job"], layout=False))
        (path / "task/job.json").write_text(json.dumps(settings))
        (path / "result.json").write_text(json.dumps(found))
        if layout is not None:
            final = path / "layout/runs/full/final/gds"
            final.mkdir(parents=True)
            (final / "spi_regs.gds").write_bytes(b"shapes")
            (path / "layout/result.json").write_text(json.dumps(layout))
        verilog.keep(home, files)
        return home, path, files

    def test_a_test_cut_short_is_no_pass(self):
        found = {**TESTED, "step": "timing"}
        found.pop("timing")
        home, path, files = self.made(found)
        self.assertEqual(verilog.verdict(found, None), "stopped")
        self.assertEqual(verilog.standing(home)["verdict"], "stopped")
        self.assertEqual(verilog.state(path)["state"], "Failed")
        with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), mock.patch.object(verilog.subprocess, "Popen") as docker:
            with self.assertRaisesRegex(ValueError, "Test this version first"):
                verilog.start(home, files, layout=True)
        docker.assert_not_called()

    def test_a_kill_during_timing_keeps_only_the_sealed_simulations(self):
        found = dict(TESTED, step="timing")
        found.pop("timing")
        seal(found)
        recipe = verilog.RECIPE / "run.py"
        home, path, _ = self.made(found, recipe_sha256=verilog.fingerprint(recipe))
        (path / "task/run.py").write_bytes(recipe.read_bytes())
        with mock.patch.object(verilog, "alive", return_value=True):
            self.assertEqual(verilog.state(path)["state"], "Running")
        status = verilog.state(path)
        self.assertEqual((status["state"], status["verdict"], status["testbench_checks"]), ("Done", "stopped", 671))
        self.assertEqual(verilog.outline(path)["verdict"], "stopped")
        exported = verilog.export_files(home, path.name)
        self.assertIn(b"671 checks", exported["README.txt"])
        self.assertIn(b"Timing analysis stopped", exported["README.txt"])
        self.assertNotIn(b"Shortest period", exported["README.txt"])
        self.assertEqual(json.loads(exported["result.json"])["stopped"]["step"], "timing")
        self.assertEqual(json.loads((path / "result.json").read_bytes()), found)
        found["gates"] = dict(verdict="fail", reason="output_test", lines=["Missed one output"])
        (path / "result.json").write_text(json.dumps(seal(found)))
        self.assertEqual(verilog.state(path)["verdict"], "gates")

    def test_every_check_has_to_have_run(self):
        self.assertEqual((verilog.clean_layout(CLEAN), verilog.layout_state(CLEAN)), ([], "clean"))
        for key in (*verilog.CHECKS, "setup_ns", "hold_ns"):
            for made in ({**CLEAN, key: None}, {k: v for k, v in CLEAN.items() if k != key}):
                with self.subTest(key=key):
                    self.assertIn(key, verilog.clean_layout(made))
                    # Also for slow signals and load: over a limit is mild, not measured is not.
                    self.assertEqual(verilog.layout_state(made), "open")
        # A circuit without a clock has no slack to report, and a negative one still counts.
        still = {**CLEAN, "setup_ns": None, "hold_ns": None}
        self.assertEqual(verilog.layout_state(still, clocked=False), "clean")
        self.assertEqual(verilog.layout_state({**still, "setup_ns": -1}, clocked=False), "open")

    def test_a_flow_that_ended_with_an_error_is_not_clean(self):
        self.assertEqual(verilog.clean_layout({**CLEAN, "finished": False}), ["flow_errors"])
        self.assertEqual(verilog.layout_state({**CLEAN, "finished": False, "slew_errors": 2}), "open")
        self.assertEqual(verilog.clean_layout({**CLEAN, "flow_errors": 3}), ["flow_errors"])
        # A late signal explains the error by itself, and the page can say by how much it misses.
        self.assertEqual(verilog.clean_layout({**CLEAN, "finished": False, "setup_ns": -0.5}), ["setup_ns"])
        # Old reports without a flow status cannot substantiate a clean result.
        self.assertEqual(verilog.layout_state({k: v for k, v in CLEAN.items() if k not in ("finished", "flow_errors")}), "open")

    def test_a_layout_uses_the_tools_of_its_test(self):
        home, _, files = self.made(TESTED)
        with mock.patch.object(verilog.cli, "image_for", return_value="image:2"), mock.patch.object(verilog.subprocess, "Popen") as docker:
            with self.assertRaisesRegex(ValueError, "Test this version first"):
                verilog.start(home, files, layout=True)
        docker.assert_not_called()

    def test_a_forgotten_container_cannot_write_into_a_new_layout(self):
        home, path, files = self.made(TESTED, layout={**TESTED, "step": "layout"})
        path = path.rename(path.with_name("20010101-000000-aaaaaa"))
        prior_gds = path / "layout/runs/full/final/gds/spi_regs.gds"
        # A truncated report need not mean the physical files are gone.
        (path / "layout/result.json").write_text('{"layout":')
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info = path / "info.json"
        verilog.save_info(path, dict(json.loads(info.read_text()), image_id="sha256:test", recipe_sha256=verilog.fingerprint(recipe)))
        process = mock.Mock(**{"poll.return_value": 0})
        account = ["--user", "1001:1002", "-e", "HOME=/tmp"]
        with (
            mock.patch.object(verilog.cli, "image_for", return_value="image:1"),
            mock.patch.object(verilog.cli, "image_id", return_value="sha256:test"),
            mock.patch.object(verilog.cli, "run_as", return_value=account),
            mock.patch.object(verilog.subprocess, "Popen", return_value=process) as docker,
            mock.patch.object(verilog.subprocess, "run") as tool,
            mock.patch.object(verilog, "ACTIVE", {}),
        ):
            verilog.start(home, files, layout=True)
            self.assertEqual(tool.call_args[0][0], ["docker", "kill", "old-one"])
            orphan = path
            self.assertEqual(prior_gds.read_bytes(), b"shapes")
            path, = [p for p in verilog.runs(home) if p != orphan]
            self.assertIn(f"{path / 'layout'}:/out", docker.call_args.args[0])
            self.assertEqual(list((path / "layout").iterdir()), [])
            self.assertIn("--network", docker.call_args[0][0])
            self.assertIn("sha256:test", docker.call_args[0][0])
            self.assertIn("/task/run.py", docker.call_args[0][0][-1])
            # A finished layout has no container left.
            (path / "layout/result.json").write_text(json.dumps({**TESTED, "layout": CLEAN}))
            (path / "waves.json").write_text('{"signals": []}')
            (path / "typical.lib").write_text("cell widths")
            (path / "layout/places.json").write_text('{"old": true}')
            (path / "layout/keep.txt").write_text("completed")
            last = (path / "info.json").read_bytes()
            tool.reset_mock()
            verilog.start(home, files, layout=True, optimize_corners=True)
            tool.assert_not_called()
            self.assertEqual(docker.call_count, 2)
            for launch in docker.call_args_list:
                command = launch.args[0]
                start = command.index("--user")
                self.assertEqual(command[start : start + len(account)], account)
                self.assertLess(start, command.index("--entrypoint"))
            retry, = [p for p in verilog.runs(home) if p not in (path, orphan)]
            self.assertEqual((path / "info.json").read_bytes(), last)
            self.assertEqual((path / "layout/keep.txt").read_text(), "completed")
            again = json.loads((retry / "info.json").read_text())
            self.assertEqual(again["tested_run"], orphan.name)
            self.assertEqual(again["previous_layout"], path.name)
            self.assertIs(again["optimize_corners"], True)
            self.assertIs(json.loads((retry / "task/job.json").read_text())["optimize_corners"], True)
            self.assertIn("optimizer", verilog.still_open({**TESTED, "layout": CLEAN}, again["job"], True))
            self.assertEqual(verilog.result(retry), TESTED)
            self.assertEqual(verilog.waves(home, retry.name), {"signals": []})
            self.assertEqual((retry / "typical.lib").read_text(), "cell widths")
            self.assertNotEqual((retry / "typical.lib").stat().st_ino, (path / "typical.lib").stat().st_ino)
            self.assertFalse((retry / "layout/places.json").exists())
            self.assertEqual(list((retry / "layout").iterdir()), [])
            self.assertIn(f"{retry / 'layout'}:/out", docker.call_args[0][0])
        self.assertTrue(json.loads((path / "task/job.json").read_text())["layout"])
        self.assertEqual((path / "task/run.py").read_bytes(), (verilog.RECIPE / "run.py").read_bytes())

    def test_silent_bench_and_missing_clock_results_cannot_advance(self):
        home, path, files = self.made(TESTED)
        with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), mock.patch.object(verilog.subprocess, "Popen") as docker:
            for bad, why in [({"simulation": {"verdict": "silent"}}, "unchecked"), ({"timing": {}}, "timing"),
                             ({"timing": {"slow": {"period": 2, "setup": False}}}, "timing")]:
                (path / "result.json").write_text(json.dumps({**TESTED, **bad}))
                self.assertEqual(verilog.state(path)["verdict"], why)
                with self.assertRaisesRegex(ValueError, "Test this version"):
                    verilog.start(home, files, layout=True)
            docker.assert_not_called()
        for field in ("setup_ns", "hold_ns", "cap_errors", "antenna_errors"):
            for value in (float("nan"), False, "0"):
                self.assertEqual(verilog.layout_state({**CLEAN, field: value}), "open")

    def test_reject_changed_design_bench_or_recipe(self):
        home, path, files = self.made(TESTED)
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info = path / "info.json"
        verilog.save_info(path, dict(json.loads(info.read_text()), image_id="sha256:test", recipe_sha256=verilog.fingerprint(recipe)))
        with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), mock.patch.object(verilog.subprocess, "Popen") as docker:
            for target in (recipe, path / "task/design/design.v", path / "task/tb.v"):
                original = target.read_bytes()
                target.write_bytes(original + b"\n")
                with self.assertRaisesRegex(ValueError, "changed"):
                    verilog.start(home, files, layout=True)
                with self.assertRaisesRegex(ValueError, "changed"):
                    verilog.export(home, path.name)
                target.write_bytes(original)
            with mock.patch.object(verilog.cli, "image_id", return_value="sha256:new"), self.assertRaisesRegex(ValueError, "Test this version"):
                verilog.start(home, files, layout=True)
            docker.assert_not_called()

    def unpack(self, home, path):
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(verilog.export(home, path.name)))) as z:
            return {name: z.read(name) for name in z.namelist()}

    def test_the_saved_file_is_the_measured_one(self):
        shapes = hashlib.sha256(b"shapes").hexdigest()
        home, path, _ = self.made(TESTED, layout={**TESTED, "layout": {**CLEAN, "gds_sha256": shapes}})
        (path / "task/run.py").write_text("# the recipe of that day\n")
        files = self.unpack(home, path)
        self.assertEqual(files["layout/gds/spi_regs.gds"], b"shapes")
        self.assertEqual(files["run.py"], b"# the recipe of that day\n")
        sums = dict(reversed(line.split("  ", 1)) for line in files["SHA256SUMS"].decode().splitlines())
        self.assertEqual(sums, {k: hashlib.sha256(v).hexdigest() for k, v in files.items() if k != "SHA256SUMS"})
        said = files["README.txt"].decode()
        self.assertIn("Historical result only", said)
        self.assertNotIn("every check is clean", said)
        self.assertTrue(verilog.state(path)["historical"])
        self.assertTrue(verilog.outline(path)["historical"])
        self.assertIn("cp job-layout.json task/job.json", said)
        self.assertIn("not the approval of a factory", said)
        self.assertTrue(json.loads(files["job-layout.json"])["layout"])
        # Other shapes than the ones that were checked, or none, are not given out under that result.
        gds = path / "layout/runs/full/final/gds/spi_regs.gds"
        gds.write_bytes(b"others")
        with self.assertRaisesRegex(ValueError, "changed"):
            verilog.export(home, path.name)
        gds.unlink()
        with self.assertRaisesRegex(ValueError, "changed"):
            verilog.export(home, path.name)

    def test_files_of_an_unfinished_layout_are_not_given_out(self):
        home, path, _ = self.made(TESTED, layout={**TESTED, "step": "layout"})
        files = self.unpack(home, path)
        self.assertFalse([name for name in files if name.startswith("layout/")])
        self.assertIn("There is no layout in this file", files["README.txt"].decode())
        self.assertIn("did not keep its recipe", files["README.txt"].decode())
        self.assertIn("layout stopped before verification", files["README.txt"].decode())
        self.assertEqual(json.loads(files["result.json"])["stopped"]["step"], "layout")
        self.assertEqual(verilog.standing(home)["verdict"], "stopped")
        # Also when an earlier result is still there while a new layout runs.
        (path / "layout/result.json").write_text(json.dumps({**TESTED, "layout": CLEAN}))
        with mock.patch.object(verilog, "ACTIVE", {path: mock.Mock(**{"poll.return_value": None})}):
            self.assertFalse([name for name in self.unpack(home, path) if name.startswith("layout/")])

    def test_netlist_extraction_and_report_must_still_match_the_layout(self):
        outputs = {"gds/spi_regs.gds": b"shapes", "nl/spi_regs.nl.v": b"gates",
                   "spef/nom/spi_regs.nom.spef": b"wires", "metrics.json": b"{}"}
        hashes = {k: hashlib.sha256(v).hexdigest() for k, v in outputs.items()}
        home, path, _ = self.made(TESTED, layout={**TESTED, "layout": {**CLEAN, "output_sha256": hashes}})
        final = path / "layout/runs/full/final"
        for name, value in outputs.items():
            file = final / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(value)
        self.assertEqual(self.unpack(home, path)["layout/nl/spi_regs.nl.v"], b"gates")
        for name, value in outputs.items():
            (final / name).write_bytes(value + b"changed")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "changed"):
                verilog.export(home, path.name)
            (final / name).write_bytes(value)
        (final / "nl/other.v").write_text("extra")
        with self.assertRaisesRegex(ValueError, "changed"):
            verilog.export(home, path.name)

    def test_a_file_too_large_to_save_is_named(self):
        home, path, _ = self.made(TESTED, layout={**TESTED, "layout": CLEAN})
        with mock.patch.object(verilog, "PART", 3):
            files = self.unpack(home, path)
        self.assertNotIn("layout/gds/spi_regs.gds", files)
        self.assertIn("left out: gds/spi_regs.gds", files["README.txt"].decode())

    def test_only_regular_layout_files_are_exported(self):
        digest = hashlib.sha256(b"shapes").hexdigest()
        made = dict(CLEAN, gds_sha256=digest, output_sha256={"gds/spi_regs.gds": digest})
        home, path, _ = self.made(TESTED, layout=dict(TESTED, layout=made))
        final = path / "layout/runs/full/final"
        other = self.work / "other"
        other.mkdir()
        private = other / "report"
        private.write_bytes(b"fixture")
        (final / "metrics.json").symlink_to(private)
        (final / "render").symlink_to(other, target_is_directory=True)
        (final / "gds/other").symlink_to(other, target_is_directory=True)
        (final / "gds/link").hardlink_to(private)
        files = self.unpack(home, path)
        self.assertEqual([name for name in files if name.startswith("layout/")], ["layout/gds/spi_regs.gds"])
        # A link must not stand in for a measured file, even with identical bytes.
        original = (final / "gds").rename(other / "moved")
        (final / "gds").symlink_to(original, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "changed build output"):
            self.unpack(home, path)

    def test_metrics_and_nested_files_share_the_strict_export_limit(self):
        home, path, _ = self.made(TESTED, layout=dict(TESTED, layout=CLEAN))
        final = path / "layout/runs/full/final"
        (final / "metrics.json").write_bytes(b" " * 7)
        (final / "sdf/slow").mkdir(parents=True)
        (final / "sdf/slow/a").write_bytes(b"123456")
        (final / "sdf/slow/b").write_bytes(b"1234567")
        with mock.patch.object(verilog, "PART", 7):
            files = self.unpack(home, path)
        self.assertEqual(files["layout/sdf/slow/a"], b"123456")
        for name in ("metrics.json", "sdf/slow/b"):
            self.assertNotIn("layout/" + name, files)
            self.assertIn("left out: " + name, files["README.txt"].decode())


class RecipeTest(Folder):
    def setUp(self):
        super().setUp()
        task, self.out = self.work / "task", self.work / "out"
        (task / "design").mkdir(parents=True)
        self.out.mkdir()
        files = runner.draft()
        (task / "job.json").write_text(json.dumps(verilog.job(files)))
        (task / "design/design.v").write_text(files["design"])
        (task / "tb.v").write_text(files["bench"])
        with mock.patch.dict(os.environ, SILICO_TASK=str(task), SILICO_OUT=str(self.out)):
            self.recipe = load(verilog.RECIPE / "run.py", "rtl_recipe")
        self.recipe.FOUND.update(TESTED)

    def test_what_a_testbench_says(self):
        for text, want in (
            ("PASS: 3 reads", "silent"), ("All 12 tests passed", "silent"), ("errors=0 PASS", "silent"), ("PASS: 0 errors", "silent"),
            ("PASS\nfailures: 0", "silent"), ("PASS: framing errors are flagged", "silent"), ("done", "silent"), ("", "silent"),
            ("FAIL at 3", "fail"), ("PASS\nFAIL", "fail"), ("ERROR: tb.v:3", "fail"), ("PASS\n3 errors", "fail"),
            ("PASS\nerrors = 2", "fail"), ("PASS\nfailures: 12", "fail"), ("Tests did not pass", "silent"), ("0 tests passed", "silent"),
            ("PASSED: 0 of 9", "silent"), ("0/9 passed", "silent"), ("low-pass filter ready", "silent"), ("BYPASS on", "silent"),
        ):  # fmt: skip
            with self.subTest(text=text):
                self.assertEqual(self.recipe.judged(text), want)

    def flow(self, code=0, gds=True, resolved=None, omit="", **metrics):
        """LibreLane without LibreLane: the files that it leaves."""

        def run(*cmd, **_):
            self.assertEqual(cmd[0], "librelane")
            final = self.out / "runs/full/final"
            for kind in ("gds", "nl"):
                (final / kind).mkdir(parents=True)
            (final.parent / "resolved.json").write_text(json.dumps({"OUTPUT_CAP_LOAD": 33.442, **(resolved or {})}))
            raw = complete_metrics(self.recipe.JOB, {**dict.fromkeys(self.recipe.OTHERS, 0), **METRICS})
            (final / "metrics.json").write_text(json.dumps({**raw, "route__net": 1, **metrics}))
            for paths, data in ((self.recipe.wire_views, "*SPEF\n*C_UNIT 1 PF\n*D_NET net 0.25\n"),
                                (self.recipe.delay_views, "    (INTERCONNECT a b (0.25:0.25:0.25))\n")):
                for name in paths("frame_guard", self.recipe.JOB["kit"]):
                    if name != omit:
                        (final / name).parent.mkdir(parents=True, exist_ok=True)
                        (final / name).write_text(data)
            (final / "nl/frame_guard.nl.v").write_text("")
            if gds:
                (final / "gds/frame_guard.gds").write_bytes(b"shapes")
            return code, ""

        return mock.patch.multiple(self.recipe, run=run, gates=lambda *_: receipt(671))

    def place(self, *args, **more):
        shutil.rmtree(self.out / "runs", ignore_errors=True)
        with self.flow(*args, **more):
            return self.recipe.place([], 40)

    def test_retry_uses_the_measured_placer_and_resizer_corners(self):
        opts = verilog.corner_settings(True)
        with mock.patch.dict(self.recipe.JOB, optimize_corners=True):
            self.assertEqual(self.place(resolved=opts)["optimizer"], opts)
            for key in opts:
                with self.subTest(key=key), self.assertRaisesRegex(self.recipe.Stop, "timing corners"):
                    self.place(resolved={**opts, key: opts[key][:-1]})
        for job in ({"kit": "ihp-sg13g2", "clock": "clk"}, {"kit": "sky130A", "clock": ""}):
            with self.assertRaisesRegex(ValueError, "clocked SKY130"):
                verilog.layout_job(job, True)

    def test_what_a_layout_reports(self):
        self.assertEqual(self.recipe.OTHERS, export_checks.FLOW_COUNTS)
        made = self.place()
        wires = self.recipe.wire_views("frame_guard", self.recipe.JOB["kit"])
        delays = self.recipe.delay_views("frame_guard", self.recipe.JOB["kit"])
        self.assertEqual(set(made["output_sha256"]),
                         {"metrics.json", "nl/frame_guard.nl.v", "gds/frame_guard.gds", *wires, *delays})
        self.assertEqual(made["spef_sum_pf"], dict.fromkeys(wires.values(), 0.25))
        totals = {"interconnect": 0.75, "cell": 0.0, "checks": 0.0}
        self.assertEqual(made["sdf_sum_ns"], dict.fromkeys(delays.values(), totals))
        self.assertEqual(made["output_load_ff"], 33.442)
        self.assertIn("OUTPUT_CAP_LOAD", self.place(resolved={"OUTPUT_CAP_LOAD": None})["unmeasured"])
        for missing in (next(iter(wires)), next(iter(delays))):
            incomplete = self.place(omit=missing)
            self.assertIn(missing, incomplete["unmeasured"])
            self.assertGreater(incomplete["flow_errors"], 0)
        self.assertEqual(made["gds_sha256"], made["output_sha256"]["gds/frame_guard.gds"])
        self.assertEqual(verilog.layout_state(made), "clean")
        self.assertEqual(made["gds_sha256"], hashlib.sha256(b"shapes").hexdigest())
        for key in self.recipe.OTHERS:
            with self.subTest(key=key):
                self.assertEqual(verilog.clean_layout(self.place(**{key: 2})), ["flow_errors"])
                self.assertEqual(self.place(**{key: None})["unmeasured"], [key])
        self.assertEqual(verilog.clean_layout(self.place(code=2)), ["flow_errors"])
        self.assertEqual(verilog.clean_layout(self.place(gds=False)), ["flow_errors"])
        for value in (None, "0", float("inf"), True):
            with self.subTest(value=value):
                self.assertIn("klayout_errors", verilog.clean_layout(self.place(klayout__drc_error__count=value)))

    def test_timing_counts_include_each_corner_and_register_subset_only_once(self):
        metrics = {**dict.fromkeys(self.recipe.OTHERS, 0), **METRICS,
                   "timing__setup_vio__count": 17, "timing__setup__ws": -2.5,
                   "timing__setup_r2r_vio__count": 3, "timing__setup_r2r__ws": -0.5}
        for corner, count, slack in (("slow", 9, -2.5), ("fast", 8, -2.1), ("nom", 0, 0.3)):
            metrics["timing__setup_vio__count__corner:" + corner] = count
            metrics["timing__setup__ws__corner:" + corner] = slack
        self.assertEqual(self.recipe.flow_checks(metrics, True), ([], 17))
        self.assertEqual(export_checks.flow_counts(metrics, clean=False), 17)
        export_checks.timing_agrees(metrics)
        for key, value in (("timing__setup_vio__count", 0), ("timing__setup_r2r_vio__count", 18),
                           ("timing__setup__ws", -2.1), ("timing__setup__ws__corner:nom", -1.0),
                           ("timing__setup__ws__corner:nom", float("inf")), ("timing__hold__ws", float("inf")),
                           ("timing__setup_vio__count__corner:nom", None)):
            alternate = {**metrics, key: value}
            with self.subTest(key=key):
                self.assertTrue(self.recipe.flow_checks(alternate, True)[0])
                with self.assertRaises(ValueError):
                    export_checks.timing_agrees(alternate)

    def test_electrical_checks_report_the_worst_corner_instead_of_adding_pins(self):
        for kind in ("slew", "cap", "fanout"):
            key = f"design__max_{kind}_violation__count"
            metrics = dict.fromkeys(self.recipe.OTHERS, 0)
            for other in ("slew", "cap", "fanout"):
                base = f"design__max_{other}_violation__count"
                metrics.update({base: 2, base + "__corner:nom_tt": 1, base + "__corner:max_ss": 2,
                                base + "__corner:min_ff": 2})
            label = kind + "_typical"
            self.assertEqual(self.recipe.flow_checks(metrics, True), ([], 0))
            export_checks.electrical_corners({label: 1}, metrics)
            partial = {k: v for k, v in metrics.items() if k != key + "__corner:min_ff"}
            self.assertEqual(self.recipe.flow_checks(partial, True), ([key], 1))
            with self.assertRaisesRegex(ValueError, "different corners"):
                export_checks.electrical_corners({label: 1}, partial)
            for value in (0, 5, True, 2.0):
                with self.subTest(key=key, total=value):
                    change = {**metrics, key: value}
                    self.assertEqual(self.recipe.flow_checks(change, True), ([key], 1))
                    with self.assertRaisesRegex(ValueError, "worst corner"):
                        export_checks.electrical_corners({label: 1}, change)
            for value in (-1, None, False, "0", 3):
                with self.subTest(key=key, corner=value):
                    change = {**metrics, key + "__corner:max_ss": value}
                    self.assertEqual(self.recipe.flow_checks(change, True), ([key], 1))
                    with self.assertRaisesRegex(ValueError, "worst corner"):
                        export_checks.electrical_corners({label: 1}, change)
            for value in (0, True, 2):
                with self.assertRaisesRegex(ValueError, "typical corner"):
                    export_checks.electrical_corners({label: value}, metrics)

    def test_an_optional_power_estimate_must_be_real_and_nonnegative(self):
        metrics = dict.fromkeys(self.recipe.OTHERS, 0)
        for value in (None, 0, 0.0003):
            self.assertEqual(self.recipe.flow_checks(dict(metrics, power__total=value), True), ([], 0))
            self.assertEqual(verilog.layout_state(dict(CLEAN, power_w=value)), "clean")
        for value in (-1, float("nan"), float("inf"), False, "0.001", 1e12):
            with self.subTest(power=value):
                self.assertEqual(self.recipe.flow_checks(dict(metrics, power__total=value), True), (["power__total"], 1))
                self.assertIn("power_w", verilog.clean_layout(dict(CLEAN, power_w=value)))
                self.assertEqual(verilog.layout_state(dict(CLEAN, power_w=value)), "open")

    def test_output_hashes_ignore_links_and_out_of_scope_files(self):
        final = self.out / "runs/full/final"
        self.assertEqual(self.recipe.output_hashes(final), {})
        other = self.work / "other"
        other.mkdir()
        private = other / "report"
        private.write_bytes(b"fixture")
        (final / "nl").mkdir(parents=True)
        (final / "nl/ok").write_bytes(b"regular")
        (final / "nl/dangling").symlink_to(other / "absent")
        (final / "nl/hard").hardlink_to(private)
        (final / "nl/nested").symlink_to(other, target_is_directory=True)
        (final / "gds").symlink_to(other, target_is_directory=True)
        (final / "metrics.json").symlink_to(private)
        (final / "unused").write_bytes(b"ignore")
        (final / "nl/large").write_bytes(b"12345678")
        with mock.patch.object(self.recipe, "OUTPUT_LIMIT", 8):
            self.assertEqual(self.recipe.output_hashes(final), {"nl/ok": hashlib.sha256(b"regular").hexdigest()})
        full = final.parent.rename(other / "full")
        final.parent.symlink_to(full, target_is_directory=True)
        self.assertEqual(self.recipe.output_hashes(final), {})

    def test_only_the_selected_run_supplies_the_export_after_repair(self):
        recipe = self.recipe
        (recipe.TASK / "before.json").write_text(json.dumps(seal(dict(TESTED, test_mark=verilog.mark(runner.draft())))))
        for repair, winner in (("better", 2), ("worse", 1), ("missing metrics", 1)):
            out = self.work / repair
            out.mkdir()
            attempts = []

            def place(*_):
                final = out / "runs/full/final"
                number = len(attempts) + 1
                contents = {f"{kind}/corner/file": f"{number} {kind}".encode()
                            for kind in ("gds", "lef", "nl", "pnl", "sdc", "sdf", "spef", "render")}
                contents["metrics.json"] = json.dumps({"attempt": number}).encode()
                for name, value in contents.items():
                    target = final / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(value)
                attempts.append({k: hashlib.sha256(v).hexdigest() for k, v in contents.items()})
                if number == 2 and repair == "missing metrics":
                    raise recipe.Stop("layout", "Missing metrics")
                return dict(CLEAN, cap_errors=1 if number == 1 else 0,
                            hold_ns=-1 if number == 2 and repair == "worse" else 1,
                            output_sha256={"metrics.json": attempts[-1]["metrics.json"]})

            with self.subTest(repair=repair), mock.patch.multiple(recipe, OUT=out, FOUND={}, place=place), \
                    mock.patch.dict(recipe.JOB, layout=True), mock.patch.object(recipe, "output_hashes", wraps=recipe.output_hashes) as capture:
                recipe.main()
                capture.assert_called_once_with(out / "runs/full/final")
                saved = json.loads((out / "result.json").read_text())
                self.assertEqual(saved["chosen_attempt"], winner)
                self.assertEqual(saved["layout"]["output_sha256"], attempts[winner - 1])
                self.assertEqual(saved["layout"], saved["first_layout" if winner == 1 else "second_layout"])

    def test_layout_parser_failure_names_signed_ports_only_with_matching_evidence(self):
        full = self.out / "runs/full"
        net = full / "06-yosys-synthesis/frame_guard.nl.v"
        net.parent.mkdir(parents=True)
        log = full / "error.log"
        log.write_text("Error: 171 /out/runs/full/06-yosys-synthesis/frame_guard.nl.v line 2, syntax error\n")
        for declaration in ("output signed [7:0] q;", "input signed [1:0] a;", "wire signed [3:0] data;"):
            net.write_text(f"module frame_guard (a, q);\n  {declaration}\n")
            with mock.patch.object(self.recipe, "run", return_value=(1, "other error")):
                with self.assertRaisesRegex(self.recipe.Stop, "signed declaration"):
                    self.recipe.place([], 40)
        net.write_text("output signed [3:0] data;\noutput [3:0] q;\n")
        self.assertIsNone(self.recipe.signed_port_error())
        net.rename(self.work / "private.v")
        net.symlink_to(self.work / "private.v")
        self.assertIsNone(self.recipe.signed_port_error())

    def test_absent_or_changed_measurements_cannot_be_saved_as_clean(self):
        recipe = self.recipe
        with self.flow(), mock.patch.object(recipe, "output_hashes", side_effect=OSError("unreadable")):
            with self.assertRaisesRegex(recipe.Stop, "Could not read"):
                recipe.layout([])
        self.assertIsNone(recipe.LAYOUT_DEADLINE)
        final = self.out / "runs/full/final"
        linked = (final / "metrics.json").rename(self.work / "report")
        (final / "metrics.json").symlink_to(linked)
        with mock.patch.object(recipe, "run", return_value=(0, "")), self.assertRaisesRegex(recipe.Stop, "metrics"):
            recipe.place([], 40)
        with mock.patch.object(recipe, "layout_attempts", return_value=dict(CLEAN, output_sha256={"metrics.json": "old"})):
            with self.assertRaisesRegex(recipe.Stop, "measured files changed"):
                recipe.layout([])

    def test_gate_simulation_and_capture_must_use_the_same_netlist(self):
        def gates(_, source):
            (self.out / "runs/full/final/nl/frame_guard.nl.v").write_text("different")
            self.assertEqual(source.read_bytes(), b"")
            return receipt(671)

        with self.flow(), mock.patch.object(self.recipe, "gates", gates):
            with self.assertRaisesRegex(self.recipe.Stop, "measured files changed"):
                self.recipe.layout([])

    def test_the_better_of_two_layouts_stays(self):
        first = dict(route_errors=0, drc_errors=2, klayout_errors=0, lvs_errors=0)
        # The second try has fewer errors only because one check did not run.
        for second, stays in (({**first, "drc_errors": None}, "first"), ({**first, "drc_errors": 3}, "first"), ({**first, "drc_errors": 0}, "second")):
            shutil.rmtree(self.out / "runs", ignore_errors=True)
            tries = [("first", first), ("second", second)]

            def place(*_, tries=tries):
                name, made = tries.pop(0)
                (self.out / "runs/full").mkdir(parents=True)
                (self.out / "runs/full/name").write_text(name)
                return made

            with mock.patch.object(self.recipe, "place", place):
                made = self.recipe.layout([])
            self.assertEqual((made, (self.out / "runs/full/name").read_text()), (first if stays == "first" else second, stays))

    def test_late_routing_and_clock_repairs_leave_the_first_result_intact(self):
        for key in ("route_errors", "cap_errors"):
            first = {**CLEAN, key: 1}
            with mock.patch.object(self.recipe, "place", return_value=first) as place, \
                    mock.patch.object(self.recipe.time, "monotonic", side_effect=[100, 1600]):
                self.assertEqual(self.recipe.layout([]), first)
                self.assertEqual(place.call_count, 1)
                self.assertIsNone(self.recipe.LAYOUT_DEADLINE)

    def test_a_repair_uses_the_remaining_budget_and_keeps_the_first_files_on_timeout(self):
        def placement(*args):
            if not (self.out / "runs/first").exists():
                (self.out / "runs/full").mkdir(parents=True)
                (self.out / "runs/full/first.txt").write_text("first")
                return {**CLEAN, "cap_errors": 1}
            self.recipe.run("librelane", timeout=3000)
            self.recipe.run("vvp", timeout=90)

        with mock.patch.object(self.recipe, "place", side_effect=placement), \
                mock.patch.object(self.recipe.time, "monotonic", side_effect=[0, 1390, 1390, 3301]), \
                mock.patch.object(self.recipe.subprocess, "Popen") as call, \
                contextlib.redirect_stdout(io.StringIO()):
            tool = call.return_value.__enter__.return_value
            tool.communicate.return_value = ("", "")
            tool.returncode = 0
            self.assertEqual(self.recipe.layout([])["cap_errors"], 1)
            tool.communicate.assert_called_once_with(timeout=1910)
            self.assertIn("time limit", self.recipe.FOUND["repair_error"])
            self.assertEqual((self.out / "runs/full/first.txt").read_text(), "first")
            self.assertIsNone(self.recipe.LAYOUT_DEADLINE)

    def test_routing_and_clock_repairs_share_a_single_retry(self):
        first = {**CLEAN, "route_errors": 1, "fanout_errors": 1}
        self.assertEqual(self.recipe.repair_reason(first, False), "routing")
        self.assertEqual(self.recipe.repair_reason(first, True), "routing_clock")
        (self.out / "runs/full").mkdir(parents=True)
        with mock.patch.object(self.recipe, "FOUND", dict(TESTED)), mock.patch.object(
                self.recipe, "place", side_effect=[first, CLEAN]) as run:
            self.assertEqual(self.recipe.layout([]), CLEAN)
            self.assertEqual(run.call_args_list, [mock.call([], 40), mock.call([], 32, 50)])
            self.assertEqual(self.recipe.FOUND["repair"], "routing_clock")
            self.assertEqual(self.recipe.FOUND["chosen_attempt"], 2)

    def test_clock_repair_is_measured_and_cannot_trade_a_limit_for_missing_data(self):
        first = {**CLEAN, "cap_errors": 1, "fanout_errors": 1}
        for retry, picked in ((CLEAN, 2), ({**CLEAN, "setup_ns": -0.5}, 1), ({**CLEAN, "lvs_errors": None}, 1),
                              ({**CLEAN, "gates": "fail"}, 1), (self.recipe.Stop("layout", "interrupted"), 1)):
            with self.subTest(retry=retry):
                attempts = [first, retry]

                def place(*args):
                    target = self.out / "runs/full"
                    target.mkdir(parents=True)
                    (target / "label").write_text("1" if len(attempts) == 2 else "2")
                    current = attempts.pop(0)
                    if isinstance(current, Exception):
                        raise current
                    return current

                self.out = self.work / f"case-{len(list(self.work.iterdir()))}"
                self.out.mkdir()
                with mock.patch.object(self.recipe, "OUT", self.out), mock.patch.object(self.recipe, "FOUND", dict(TESTED)), \
                        mock.patch.object(self.recipe, "place", side_effect=place) as run:
                    result = self.recipe.layout([])
                    self.assertEqual(run.call_args.args, ([], 40, 50))
                    self.assertEqual(self.recipe.FOUND["first_layout"], first)
                    self.assertEqual(self.recipe.FOUND["chosen_attempt"], picked)
                self.assertEqual((self.out / "runs/full/label").read_text(), str(picked))
                self.assertEqual(result, CLEAN if picked == 2 else first)

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_the_recipe_simulates_the_example(self):
        with contextlib.redirect_stdout(io.StringIO()):
            verdict, lines = self.recipe.simulate("sim", [self.recipe.TASK / "design/design.v"], waves=True)
        self.assertEqual(verdict, "pass", lines)
        self.assertTrue(self.recipe.waves()["signals"])


class ExampleTest(Folder):
    def test_explicit_and_default_clocks_identify_the_same_design(self):
        default = runner.draft()
        explicit = runner.draft(mhz=50.0)
        self.assertEqual(verilog.mark(explicit), verilog.mark(default))
        self.assertEqual(json.dumps(verilog.job(explicit)), json.dumps(verilog.job(default)))
        fractional = runner.draft(mhz=50.00001)
        self.assertEqual(fractional["mhz"], 50.00001)
        self.assertNotEqual(verilog.mark(fractional), verilog.mark(default))

    def test_archive_checksums_cannot_replace_the_measured_netlist_hash(self):
        files = {name: b"fixture" for name in ("design.v", "tb.v", "job.json", "README.txt", "result.json", "run.py")}
        name = "nl/frame_guard.nl.v"
        files["layout/" + name] = b"measured"
        layout = {"output_sha256": {name: hashlib.sha256(b"measured").hexdigest()}}
        run = dict(recipe_sha256=hashlib.sha256(files["run.py"]).hexdigest(), result=dict(layout=layout))

        def archive():
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                for path, data in files.items():
                    z.writestr(path, data)
                z.writestr("SHA256SUMS", "".join(f"{hashlib.sha256(v).hexdigest()}  {k}\n" for k, v in files.items()))
            return buf.getvalue()

        self.assertEqual(runner.check_export(archive(), run)["checked_files"], len(files))
        files["layout/" + name] = b"other"
        with self.assertRaisesRegex(ValueError, "changed layout"):
            runner.check_export(archive(), run)

    def test_explicit_module_names_cannot_silently_change(self):
        for field in ("top", "tb", "clock"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                verilog.job({**runner.draft(), field: "another_module"})

    def example(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return runner.main(["--home", str(self.work / "examples"), *args])

    def test_no_tools_or_unexpected_results_are_not_successful_negative_controls(self):
        root = self.work / "examples"
        previous = root / "frame_guard-wrong-sky130A"
        previous.mkdir(parents=True)
        (previous / "summary.json").write_text('{"accepted": true}')
        with mock.patch.object(runner, "build", side_effect=ValueError("No Docker")):
            self.assertEqual(self.example("--wrong"), 2)
        self.assertTrue(json.loads((previous / "summary.json").read_text())["accepted"])
        incomplete = json.loads(next(root.glob("frame_guard-wrong-sky130A-*/summary.json")).read_text())
        self.assertEqual((incomplete["state"], incomplete["accepted"], incomplete["error"]), ("Incomplete", False, "No Docker"))
        run = dict(id="x", job=dict(clock="clk"), state="Done", verdict="pass", result=TESTED, seconds=1)
        with mock.patch.object(runner, "build", return_value=run), mock.patch.object(runner, "verified_export", return_value={}):
            self.assertEqual(self.example("--wrong"), 2)
            for verdict, line in (("fail", "FAIL: time limit"), ("fail", "FAIL: 1 checks"),
                                  ("endless", runner.FAULT), ("compile", runner.FAULT)):
                run.update(verdict="fails", result=dict(simulation=dict(verdict=verdict, lines=[line])))
                self.assertEqual(self.example("--wrong"), 2)
            run.update(verdict="fails", result=dict(simulation=dict(verdict="fail", lines=["FAIL at 1"] * 10 + [runner.FAULT, runner.FAILURE])))
            self.assertEqual(self.example("--wrong"), 1)
        with mock.patch.object(runner, "build", side_effect=subprocess.TimeoutExpired("docker", 10)):
            self.assertEqual(self.example("--wrong"), 2)

    def test_summary_does_not_hide_unconstrained_clocks_or_initial_state(self):
        data = dict(gates={"start": "known"}, timing={"loose": ["unclocked"]})
        said = runner.summary(dict(id="x", job=dict(clock="clk"), state="Done", result=data, seconds=1))
        self.assertEqual((said["gates_start"], said["loose"]), ("known", ["unclocked"]))
        data["gates"] = {"startup": {"0": "pass", "1": "fail"}}
        said = runner.summary(dict(id="x", job=dict(clock="clk"), state="Done", result=data, seconds=1))
        self.assertEqual(said["startup"], {"0": "pass", "1": "fail"})
        self.assertNotIn("gates_start", said)

    def test_invalid_export_is_an_incomplete_run(self):
        run = dict(id="x", job=dict(clock="clk"), state="Done", verdict="pass", result=TESTED, seconds=1)
        with mock.patch.object(runner, "build", return_value=run), mock.patch.object(verilog, "export", return_value=""):
            self.assertEqual(self.example(), 2)
        result = json.loads(next(self.work.glob("examples/*/summary.json")).read_text())
        self.assertEqual((result["state"], result["accepted"]), ("Incomplete", False))

    def test_studio_takes_the_example(self):
        files = runner.draft()
        self.assertEqual(verilog.job(files), dict(top="frame_guard", clock="clk", bench="frame_guard_tb", mhz=50,
                                                 period_ns=20.0, kit="sky130A", expected_checks=671))
        for path in sorted(EXAMPLE.glob("*.v")):
            self.assertIn("SPDX-License-Identifier: Apache-2.0", path.read_text().splitlines()[0])

    def test_frame_exercise_never_replaces_the_users_verilog(self):
        def action(op, **args):
            return studio.verilog_files("", self.work, dict(op="hdl-" + op, **args))

        with mock.patch.object(studio, "HOME", self.work):
            action("save", draft=verilog.SAMPLE)
            before = action("read")
            for wrong in (True, False):
                files = verilog.frame_example(wrong)
                action("save", draft=files, exercise=True)
                loaded = action("read", exercise=True)
                self.assertEqual(loaded["draft"], files)
                self.assertIs(loaded["faulty_example"], wrong)
                self.assertIs(loaded["correct_example"], not wrong)
                for edits, recognized in ((dict(mhz=40), True), (dict(design=files["design"] + "\n// edited"), False)):
                    record = action("look", draft={**files, **edits}, exercise=True)
                    self.assertIs(record["correct_example"], recognized and not wrong)
                    self.assertIs(record["faulty_example"], recognized and wrong)
                self.assertEqual(action("read"), before)
            action("save", draft=verilog.SAMPLE, exercise=True)
            self.assertFalse(action("read", exercise=True)["faulty_example"])
            for op in ("review", "ask", "decide"):
                with self.assertRaisesRegex(ValueError, "without a model"):
                    action(op, exercise=True)
            for value in ("../verilog", 1, None):
                with self.assertRaises(ValueError):
                    action("read", exercise=value)
            with self.assertRaises(ValueError):
                studio.verilog_files("test", self.work, dict(op="hdl-read", exercise=True))

    def test_examples_are_local_and_match_the_cli(self):
        def sample(**args):
            return verilog.api("", self.work, dict(op="hdl-sample", **args))

        self.assertEqual(sample(), verilog.SAMPLE)
        for key, wrong in (("frame-wrong", True), ("frame", False)):
            loaded = sample(example=key)
            self.assertEqual(loaded, runner.draft(wrong))
            self.assertEqual(loaded["design"], (EXAMPLE / ("frame_guard_wrong.v" if wrong else "frame_guard.v")).read_text())
            self.assertEqual(loaded["bench"], (EXAMPLE / "frame_guard_tb.v").read_text())
        with self.assertRaisesRegex(ValueError, "Choose a Verilog example"):
            sample(example="../unlisted")
        self.assertFalse((self.work / "draft.json").exists())

    def test_the_wrong_version_has_one_mistake(self):
        """Without comments, the two files differ in the one line that takes a damaged frame back."""
        right, wrong = ([" ".join(x.split("//")[0].split()) for x in (EXAMPLE / f"{n}.v").read_text().splitlines()] for n in ("frame_guard", "frame_guard_wrong"))
        right, wrong = ([x for x in lines if x] for lines in (right, wrong))
        self.assertEqual([right.pop(right.index("wr <= commit;")), right], ["wr <= commit;", wrong])

    def simulate(self, design):
        (self.work / "design.v").write_text(design)
        target = self.work / "sim"
        subprocess.run(["iverilog", "-g2012", "-s", "frame_guard_tb", "-o", target, EXAMPLE / "frame_guard_tb.v", self.work / "design.v"],
                       check=True, capture_output=True, timeout=60)  # fmt: skip
        return subprocess.run(["vvp", "-n", target], check=True, capture_output=True, text=True, timeout=60).stdout

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_the_testbench_tells_right_from_wrong(self):
        right = (EXAMPLE / "frame_guard.v").read_text()
        said = self.simulate(right)
        self.assertIn(runner.SUCCESS, said)
        self.assertNotIn("FAIL", said)
        self.assertEqual(self.simulate(right), said)
        wrong = self.simulate((EXAMPLE / "frame_guard_wrong.v").read_text())
        self.assertIn("FAIL", wrong)
        self.assertNotIn("PASS", wrong)
        # One small mistake at a time. Each of them has to be seen.
        for old, new in (
            ("8'h07", "8'h31"), ("check == 8'h00", "1'b1"), ("holding && !skip && check", "!skip && check"), ("holding && !skip && check", "holding && check"),
            ("commit == rd;", "1'b1;"), ("commit == rd;", "1'b0;"), ("if (giveup) skip <= 1;", "if (giveup) skip <= 0;"), ("dropped != 8'hFF", "1'b1"),
            ("{in_last, held}", "{1'b0, held}"), ("rd != commit", "rd != wr"), ("crc <= 0; holding <= 0; skip <= 0;\n", "holding <= 0; skip <= 0;\n"),
            ("holding <= 0; skip <= 0;\n", "holding <= 0;\n"), ("wr[3:0] == rd[3:0] && wr[4] != rd[4]", "1'b0"), ("if (out_valid && out_ready)", "if (out_ready)"),
        ):  # fmt: skip
            with self.subTest(old=old, new=new):
                self.assertEqual(right.count(old), 1)
                said = self.simulate(right.replace(old, new))
                self.assertIn("FAIL", said)
                self.assertNotIn("PASS", said)

    def test_the_runner_accepts_only_a_good_run(self):
        good = dict(id="x", job=dict(clock="clk"), state="Done", verdict="pass", result={**TESTED, "layout": CLEAN}, open=[], seconds=1.0)
        self.assertTrue(runner.accepted(good) and runner.accepted(good, layout=True))
        for missing in (None, ["optimizer"], ["unclocked"]):
            self.assertFalse(runner.accepted({**good, "open": missing}, layout=True))
        self.assertFalse(runner.accepted({**good, "result": {**TESTED, "layout": {**CLEAN, "slew_errors": 2}}}, layout=True))
        for bad in (dict(state="Failed"), dict(verdict="slow"), dict(verdict="stopped"), dict(result=TESTED), dict(result={**TESTED, "layout": {**CLEAN, "lvs_errors": None}})):
            self.assertFalse(runner.accepted({**good, **bad}, layout=True), bad)
        self.assertEqual(runner.summary(good)["layout"], CLEAN)


class PackageTest(Folder):
    def package(self, name, **more):
        folder = self.work / name
        context.materialize(context.inputs(build.cli.load_task(name)["dir"]), folder / "task")
        out = folder / "out"
        for path in build.OUTPUTS[name]:
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_text("measured " + path)
        info = dict(task=name, image="image:1", snapshot=context.digest(context.inputs(folder / "task")), limits=[], passed=True, **more)
        # These placeholder outputs exercise packaging only. The readback
        # tests in test_exports use routed data and check the approval step.
        build.write_archive(folder, out, info, folder / "candidate.zip")
        with zipfile.ZipFile(folder / "candidate.zip") as z:
            return info, {n: z.read(n) for n in z.namelist()}

    def test_every_file_has_its_hash(self):
        for name in ("mul16", "ota", "mzi"):
            with self.subTest(name=name):
                info, files = self.package(name)
                manifest = json.loads(files.pop("manifest.json"))
                self.assertEqual(manifest["hashes"], {n: hashlib.sha256(data).hexdigest() for n, data in files.items()})
                self.assertIn("README.txt", manifest["hashes"])
                self.assertNotIn("archive", info)

    def test_the_readme_repeats_the_measurement(self):
        """The same folders, working folder and command as cli.evaluate."""
        for name in ("mul16", "mzi"):
            said = self.package(name)[1]["README.txt"].decode()
            command = said[said.index("  docker run") :].split("\n\n")[0].replace("\\\n", " ")
            words = shlex.split(command)
            self.assertEqual(words[words.index("-w") + 1], "/out")
            self.assertEqual(words[-3:], ["image:1", "-lc", build.cli.load_task(name)["eval"]["cmd"]])
            self.assertIn("$PWD/out:/out", words)
            self.assertIn("out/metrics.json", said)

    def test_a_passing_export_still_shows_failed_mismatch_samples(self):
        _, files = self.package("ota", metrics={"mismatch": {"passed": 0, "count": 8}})
        text = files["README.txt"].decode()
        self.assertIn("0 of 8 samples passed", text)
        self.assertIn("sample_pass_pct", text)
        self.assertIn("does not predict production yield", text)
        self.assertNotIn("passed its checks", text)


if __name__ == "__main__":
    unittest.main()
