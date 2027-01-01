import base64
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from harness import cli, die, fab, shuttle
from harness import studio as ui

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16


class Quiet(ui.Handler):
    def log_message(self, *args):
        pass


class Worker:
    """A stand-in for the worker process."""

    def __init__(self, *args, **kwargs):
        self.args = args[0] if args else []
        self.code = None

    def poll(self):
        return self.code

    def terminate(self):
        self.code = -15

    def wait(self, timeout=None):
        return self.code

    def kill(self):
        self.code = -9


class FabCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.runs = self.root / "runs"
        self.choices = fab.choices
        for target, name, value in (
            (cli, "RUNS", self.runs),
            (fab, "FAB", self.runs / "fab"),
            (fab, "ACTIVE", {}),
            # The forms read the downloaded templates. The tests must pass without them.
            (fab, "choices", lambda kind: {"ready": True}),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        folder = self.root / "tasks" / "demo"
        (folder / "design").mkdir(parents=True)
        (folder / "design" / "demo.v").write_text("module demo; endmodule\n")
        self.task = {"name": "demo", "dir": str(folder)}

    def begin(self, kind="die", options=None):
        with patch.object(subprocess, "Popen", Worker):
            return fab.start(kind, self.task, options)

    def pins(self, kind, task, out, plan):
        paths = [out / name for name in fab.pin_files(kind, plan)]
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(str(path.relative_to(out)).removeprefix("project/"))
        base = task["dir"] / "design"
        hashes = {p.relative_to(base).as_posix(): die.digest(p) for p in base.rglob("*")
                  if p.is_file() and p.name != ".DS_Store"}
        return dict(clock="clk", reset="rst_n", reset_active_low=True, registers=1,
                    function_checked=False, wrapper_checks=4000, generic_checks=4000, outputs_moved=1, outputs_still=[],
                    sources=hashes, source_sha256=die.fingerprint(hashes), generated=die.marks(out, *paths),
                    image_id="sha256:" + "6" * 64)

    def physical(self, kind, out, result):
        top, base = ("chip_top", "chip/final") if kind == "die" else ("tt_um_demo", "final")
        process = "gf180mcuD" if kind == "die" else "sky130A"
        result.update(process=process, clock_ns=20, image="private.example/eda:dev", routed_checks=4000)
        if kind == "die":
            result["clock_reference"] = "clk_PAD"
        config = dict(PDK=process, DESIGN_NAME=top, CLOCK_PERIOD=20, STD_CELL_LIBRARY=shuttle.CELLS[process],
                      meta=dict(librelane_version="3.1.0.dev6"))
        metrics = {key: 0 for _, key in die.CHECKS}
        metrics.update(design__instance__count__stdcell=42, timing__setup__ws=1.5, timing__hold__ws=0.1)
        metrics["timing__setup__ws__corner:nom"] = 1.5
        files = {
            "log.txt": "build",
            "routed.txt": "tb.txt",  # same bytes as pins(), even if the test later withholds tb.txt
            **({"pads.v": "module chip_core; endmodule"} if kind == "die" else {}),
            "pdk.txt": process + " " + "9" * 40 + "\n",
            "reports/resolved.json": json.dumps(config),
            f"{base}/sdc/{top}.sdc": "current_design " + top + (
                "\ncreate_clock -name clk_PAD -period 20.0000 [get_ports {clk_PAD}]\n"
                "set_propagated_clock [get_clocks {clk_PAD}]\n" if kind == "die" else ""),
            **{f"{base}/spef/{rc}/{top}.{rc}.spef": "parasites" for rc in ("min", "nom", "max")},
            f"{base}/metrics.json": json.dumps(metrics),
            f"{base}/nl/{top}.nl.v": f"module {top}(); endmodule",
            f"{base}/pnl/{top}.pnl.v": f"module {top}(); endmodule",
            "reports/timing-nom.rpt": "timing",
        }
        for _, _, name in die.REPORTS:
            if kind == "die" or name.endswith(".rpt"):
                files["reports/" + name] = "" if name == "overlap.magic.rpt" else "report"
        result.update(cells=42, setup_slack_ns=1.5, hold_slack_ns=0.1, reports=str(out / "reports"),
                      log=str(out / "log.txt"), folder=str(out), scope="pin comparison")
        if kind == "die":
            files["reports/timing-hold-nom.rpt"] = "hold paths"
            checks, notes = die.judge(metrics)
            result.update(checks=checks, notes=notes, pad_cells=None, core_utilization=None)
        else:
            files[f"{base}/lef/{top}.lef"] = "MACRO " + top
            files["precheck/results.xml"] = '<testsuite><testcase name="pins"/></testsuite>'
            files["precheck/log.txt"] = f"Precheck passed for /tmp/p/tt_submission/{top}.gds"
            result.update(top=top, checks=shuttle.judge(metrics), notes=[], utilization=None,
                          precheck=[{"name": "pins", "ok": True}], precheck_passed=True)
        for name, data in files.items():
            path = out / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)

    def finish(self, kind, result=None, error=None):
        """Run the worker's own code in this process with a stand-in for the step."""
        job = (fab.home(kind, self.task) / "latest").read_text()
        out = self.runs / "demo" / f"{kind}-20260102-030405-abcdef"

        def step(name, started=None, **options):
            out.mkdir(parents=True, exist_ok=True)
            started(out)
            if error:
                raise ValueError(error)
            if (result or {}).get("passed"):
                result.update(self.pins(kind, name, out, options.get("only_plan")))
            if kind == "shuttle" and (result or {}).get("passed"):
                project = out / "project"
                source = project / "src/demo.v"
                source.write_bytes((name["dir"] / "design/demo.v").read_bytes())
                (project / "test/tb.gtkw").write_text("private viewer settings")
                result.update(project=str(project), replay_passed=True)
            if (result or {}).get("passed") and not options.get("only_plan"):
                self.physical(kind, out, result)
                path = out / "demo.gds"
                path.write_bytes(b"layout")
                result.update(gds=str(path), gds_sha256=die.digest(path))
            return {"task": "demo", **options, **(result or {})}

        module = {"die": die, "shuttle": shuttle}[kind]
        # These fixture files stand in for the layout tools. The real reader
        # is exercised on full, internally consistent ZIPs in test_check_handoff.
        with (patch.object(module, "run", step), redirect_stdout(io.StringIO()),
              patch.object(fab, "check_package", side_effect=getattr(self, "package_error", None),
                           return_value=getattr(self, "package_review", {})) as verify,
              patch.object(fab.provenance, "local", return_value=fab.provenance.describe(None, "linux/arm64"))):
            payload = fab.work(kind, "demo", job)
        if "package_sha256" in payload:
            verify.assert_called_once_with(fab.home(kind, self.task) / job / "handoff.zip", payload["package_sha256"])
        fab.ACTIVE.clear()
        return payload, out


class StepsTest(unittest.TestCase):
    def test_each_example_offers_the_steps_its_design_can_take(self):
        names = sorted(
            p.parent.name for p in (cli.ROOT / "tasks").glob("*/*/task.toml")
        )
        offered = {name: fab.kinds(cli.load_task(name)) for name in names}
        self.assertEqual(offered["ota"], ["ring"])
        for name in ("crc32", "mul16", "popcount32"):
            self.assertEqual(offered[name], ["die", "shuttle"], name)
        # An installation may only have the three standard RF tasks.
        private = {"lna", "pa", "spdt"} & offered.keys()
        for name in ("lna10", "lna24", "pa10", "mzi", "wdm4", *sorted(private)):
            self.assertEqual(offered[name], [], name)

    def test_the_form_values_are_checked_before_a_worker_sees_them(self):
        self.assertEqual(
            fab.clean("die", {}),
            {"slot": die.DEFAULT_SLOT, "clock_ns": 40.0, "only_plan": False},
        )
        self.assertEqual(
            fab.clean("die", {"slot": "1x1", "clock_ns": 25, "plan": True}),
            {"slot": "1x1", "clock_ns": 25.0, "only_plan": True},
        )
        self.assertEqual(
            fab.clean("shuttle", {"pdk": "gf180mcuD", "tiles": "1x2", "top": ""}),
            {
                "pdk": "gf180mcuD",
                "tiles": "1x2",
                "top": None,
                "clock_ns": None,
                "only_plan": False,
            },
        )
        self.assertEqual(fab.clean("ring", {"slot": "anything"}), {})
        self.assertEqual(fab.clean("die", "not a form")["slot"], die.DEFAULT_SLOT)
        # "plan" must be exactly true, so a stray text value still means a full build.
        self.assertFalse(fab.clean("die", {"plan": "yes"})["only_plan"])
        for kind, bad in (
            ("die", {"slot": "../x"}),
            ("die", {"slot": ["1x1"]}),
            ("die", {"clock_ns": 0}),
            ("die", {"clock_ns": 5000}),
            ("die", {"clock_ns": "40"}),
            ("die", {"clock_ns": True}),
            ("shuttle", {"pdk": "tsmc"}),
            ("shuttle", {"tiles": "1x1; rm"}),
            ("shuttle", {"tiles": 2}),
            ("shuttle", {"top": "my_chip"}),
            ("shuttle", {"top": "tt_um_Bad Name"}),
            ("mask", {}),
        ):
            with self.subTest(kind=kind, bad=bad), self.assertRaises(ValueError):
                fab.clean(kind, bad)


class JobTest(FabCase):
    def test_a_design_that_cannot_take_a_step_is_refused(self):
        self.assertEqual(fab.kinds(self.task), ["die", "shuttle"])
        self.assertEqual(fab.status("die", self.task)["state"], "idle")
        for kind in ("ring", "mask"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                fab.status(kind, self.task)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.begin(kind)

    def test_a_started_step_is_followed_and_blocks_a_second_one(self):
        data = self.begin("die", {"slot": "1x1", "clock_ns": 30, "plan": True})
        self.assertEqual(data["state"], "running")
        self.assertTrue(data["busy"])
        self.assertRegex(data["job"], "^[a-f0-9]{12}$")
        folder = fab.latest("die", self.task)
        request = json.loads((folder / "request.json").read_text())
        self.assertEqual(
            request["options"], {"slot": "1x1", "clock_ns": 30.0, "only_plan": True}
        )
        self.assertEqual(request["digest"], fab.digest("die", self.task))
        worker = fab.ACTIVE["die-demo"]
        self.assertEqual(
            worker.args[-5:], ["-m", "harness.fab", "die", "demo", folder.name]
        )
        self.assertTrue(fab.busy())
        with self.assertRaisesRegex(ValueError, "already running"):
            self.begin("shuttle")
        with self.assertRaisesRegex(ValueError, "fabrication step is still running"):
            ui.check_busy()
        # Another section sees that something runs, and that it is not its own step.
        other = fab.status("shuttle", self.task)
        self.assertEqual((other["state"], other["busy"]), ("idle", True))
        self.assertEqual(other["active"], {"kind": "die", "task": "demo"})

    def test_a_die_can_be_built_from_the_design_a_run_kept(self):
        run = "20261213-093505-8f2663"
        kept = {"design/demo.v": "module demo; wire kept; endmodule\n"}
        own = Path(self.task["dir"]) / "design" / "demo.v"
        # Refused before anything is written: a bad id, an id without its design, a design that is not one.
        with self.assertRaisesRegex(ValueError, "kept by a run"):
            fab.clean("die", {"checkpoint": "../other"})
        with self.assertRaisesRegex(ValueError, "could not be read"):
            self.begin("die", {"checkpoint": run})
        for bad in ({"design/notes.txt": "x"}, {"../demo.v": "module demo; endmodule"}):
            with self.assertRaisesRegex(ValueError, "no Verilog"):
                fab.start("die", self.task, {"checkpoint": run}, bad)
        self.assertFalse((self.runs / "fab").exists())
        with patch.object(subprocess, "Popen", Worker):
            data = fab.start("die", self.task, {"checkpoint": run, "plan": True}, kept)
        self.assertEqual(data["options"]["checkpoint"], run)
        folder = fab.latest("die", self.task)
        copy = folder / "task"
        self.assertEqual(
            (copy / "design" / "demo.v").read_text(), kept["design/demo.v"]
        )
        # The task's own source is untouched, and the request records the design that is built.
        self.assertEqual(own.read_text(), "module demo; endmodule\n")
        request = json.loads((folder / "request.json").read_text())
        self.assertNotEqual(request["digest"], fab.digest("die", self.task))
        self.assertEqual(
            request["digest"], fab.digest("die", {"name": "demo", "dir": copy})
        )
        seen = []

        def step(task, started=None, **options):
            seen.append((task, options))
            out = self.runs / "demo" / "die-20260102-030405-abcdef"
            out.mkdir(parents=True)
            started(out)
            return self.pins("die", task, out, True)

        with (
            patch.object(die, "run", step),
            patch.object(cli, "load_task", lambda name: {"name": name, "dir": own}),
            redirect_stdout(io.StringIO()),
        ):
            fab.work("die", "demo", folder.name)
        fab.ACTIVE.clear()
        # The worker builds the copy, and the run's id is not passed on as a build option.
        self.assertEqual(seen[0][0], {"name": "demo", "dir": copy})
        self.assertEqual(
            seen[0][1], {"slot": die.DEFAULT_SLOT, "clock_ns": 40.0, "only_plan": True}
        )
        # Editing the source later does not make a die of a kept design out of date.
        own.write_text("module demo; wire edited; endmodule\n")
        done = fab.status("die", self.task)
        self.assertEqual((done["state"], done["outdated"]), ("done", False))
        self.assertEqual(done["options"]["checkpoint"], run)

    def test_progress_reads_the_build_log_once_the_worker_reports_its_folder(self):
        self.begin("die")
        folder = fab.latest("die", self.task)
        self.assertEqual(fab.status("die", self.task)["steps"], 0)
        out = self.runs / "demo" / "die-20260102-030405-abcdef"
        out.mkdir(parents=True)
        (out / "log.txt").write_text(
            "Running 'Yosys.Synthesis' at x\nstat\n\n"
            "[INFO] Final Plan\nRunning 'OpenROAD.Floorplan' at y\nplaced 12 cells\n"
        )
        (folder / "out.txt").write_text(str(out))
        data = fab.status("die", self.task)
        self.assertEqual((data["step"], data["steps"]), ("OpenROAD.Floorplan", 2))
        self.assertTrue(data["log"].endswith("placed 12 cells"))
        self.assertNotIn("Final P", data["log"])
        # A folder outside the runs folder is never read.
        outside = self.root / "elsewhere"
        outside.mkdir()
        (outside / "log.txt").write_text("Running 'Secret.Step'\n")
        (folder / "out.txt").write_text(str(outside))
        self.assertEqual(fab.status("die", self.task)["steps"], 0)

    def test_a_finished_step_shows_its_result_and_picture(self):
        self.begin("die", {"slot": "1x1"})
        picture = self.runs / "demo" / "die-20260102-030405-abcdef" / "chip.png"
        payload, out = self.finish("die", {"passed": True, "render": str(picture)})
        picture.write_bytes(PNG)
        self.assertEqual(payload["state"], "done")
        data = fab.status("die", self.task)
        self.assertEqual(data["state"], "done")
        self.assertFalse(data["busy"])
        self.assertIsNone(data["active"])
        self.assertFalse(data["outdated"])
        self.assertEqual(data["result"]["slot"], "1x1")
        self.assertEqual(data["options"]["slot"], "1x1")
        self.assertEqual(data["advice"], die.ADVICE)
        self.assertEqual(data["image"], f"/fab/die/demo/{data['job']}.png")
        self.assertEqual(fab.image(data["image"]), picture)
        # Editing the source marks the result as old without hiding it.
        Path(self.task["dir"], "design", "demo.v").write_text(
            "module demo2; endmodule\n"
        )
        self.assertTrue(fab.status("die", self.task)["outdated"])

    def test_missing_or_changed_layout_cannot_be_handed_off(self):
        for kind in ("die", "shuttle"):
            self.begin(kind)
            _, out = self.finish(kind, {"passed": True})
            path = out / "demo.gds"
            path.write_bytes(b"changed")
            for _ in range(2):
                data = fab.status(kind, self.task)
                self.assertTrue(data["outdated"])
                self.assertFalse(data["result"].get("passed"))
                self.assertNotIn("gds", data["result"])
                self.assertNotIn("advice", data)
                path.unlink(missing_ok=True)

    def test_a_plan_or_a_failing_build_gets_no_submission_advice(self):
        self.begin("shuttle", {"plan": True})
        self.finish("shuttle", {"passed": True})
        self.assertNotIn("advice", fab.status("shuttle", self.task))
        self.begin("shuttle")
        self.finish("shuttle", {"passed": False})
        data = fab.status("shuttle", self.task)
        self.assertNotIn("advice", data)
        self.assertNotIn("image", data)

    def test_nested_design_sources_are_hashed_preserved_and_checked_for_changes(self):
        header = Path(self.task["dir"]) / "design/parts/data.vh"
        header.parent.mkdir()
        header.write_text("parameter N = 8;")
        self.begin("shuttle")
        payload, _ = self.finish("shuttle", {"passed": True})
        self.assertEqual(payload["state"], "done")
        original = fab.status("shuttle", self.task)
        with zipfile.ZipFile(original["package"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(archive.read("design/parts/data.vh"), header.read_bytes())
            self.assertEqual(manifest["sources"]["parts/data.vh"], die.digest(header))
        header.write_text("parameter N = 9;")
        self.assertTrue(fab.status("shuttle", self.task)["outdated"])

    def test_project_and_replay_stay_tied_to_the_recorded_shuttle_result(self):
        self.begin("shuttle")
        payload, out = self.finish("shuttle", {"passed": True})
        self.assertEqual(payload["state"], "done")
        original = fab.status("shuttle", self.task)
        self.assertTrue(original["result"]["passed"])
        with zipfile.ZipFile(original["package"]) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            checks = json.loads(archive.read("reports/checks.json"))
            self.assertEqual(manifest["source_sha256"], checks["source_sha256"])
            self.assertEqual(manifest["file_sha256"], checks["sources"]["demo.v"])
            self.assertEqual(archive.read("project/test/test.py"), b"test/test.py")
            self.assertEqual(archive.read("project/docs/info.md"), b"docs/info.md")
            self.assertEqual(archive.read("reports/tb.v"), b"tb.v")
            self.assertEqual(archive.read("reports/build.json"), b"build.json")
            self.assertNotIn("project/test/tb.gtkw", archive.namelist())
            self.assertNotIn("test/tb.gtkw", checks["project_sha256"])
        for ignored in (".git/HEAD", ".DS_Store", "test/sim_build/sim.vvp", "test/results.xml", "test/tb.fst"):
            path = out / "project" / ignored
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("local")
        self.assertTrue(fab.status("shuttle", self.task)["result"]["passed"])
        for file in ("src/demo.v", "src/project.v", "test/test.py", "test/tb.v", "test/Makefile", "info.yaml", "docs/info.md"):
            with self.subTest(file=file):
                path = out / "project" / file
                before = path.read_bytes()
                path.write_bytes(before + b"\n")
                changed = fab.status("shuttle", self.task)
                self.assertEqual(changed["problem"], fab.PROJECT_CHANGED)
                self.assertFalse(changed["result"]["passed"])
                self.assertNotIn("advice", changed)
                self.assertNotIn("package", changed)
                path.write_bytes(before)
        self.assertTrue(fab.status("shuttle", self.task)["result"]["passed"])
        (out / "project/test/alias").symlink_to(out / "project/test/test.py")
        self.assertTrue(fab.status("shuttle", self.task)["outdated"])

    def test_saved_readback_includes_the_worst_limits_and_detects_a_changed_warning(self):
        self.package_review = {"extracted_nets": 837, "rc_views": ["nom"], "largest_excess": {
            "fanout": {"limit": 8, "value": 16, "pin": "clkbuf_0_clk/X", "corners": ["nom"]},
        }}
        self.begin("die")
        payload, _ = self.finish("die", {"passed": True})
        state = fab.status("die", self.task)
        self.assertEqual(state["result"]["package_review"], self.package_review)
        self.assertIn("package", state)
        payload["result"]["package_review"]["largest_excess"] = {}
        (fab.latest("die", self.task) / "result.json").write_text(json.dumps(payload))
        state = fab.status("die", self.task)
        self.assertFalse(state["result"]["passed"])
        self.assertNotIn("package", state)

    def test_incomplete_or_changed_die_evidence_never_shows_a_fresh_pass(self):
        self.begin("die")
        payload, out = self.finish("die", {"passed": True})
        folder = fab.latest("die", self.task)
        path = folder / "result.json"
        self.assertTrue(fab.status("die", self.task)["result"]["passed"])
        old = json.loads(path.read_bytes())
        old["result"].pop("clock_reference")
        old["result_sha256"] = fab.context.digest(old["result"])
        path.write_text(json.dumps(old))
        state = fab.status("die", self.task)
        self.assertTrue(state["outdated"])
        self.assertFalse(state["result"]["passed"])
        self.assertEqual(state["problem"], die.CLOCK_ERROR)
        self.assertNotIn("package", state)
        for field in ("pin_verdict", "result_sha256", "request_sha256", "package_sha256"):
            with self.subTest(field=field):
                path.write_text(json.dumps({k:v for k,v in payload.items() if k != field}))
                state = fab.status("die", self.task)
                self.assertFalse(state["result"]["passed"])
                self.assertNotIn("advice", state)
                self.assertNotIn("package", state)
        path.write_text(json.dumps(payload))
        (out / "chip/librelane/config.yaml").write_text("different")
        state = fab.status("die", self.task)
        self.assertEqual(state["problem"], fab.PINS_CHANGED)
        self.assertFalse(state["result"]["passed"])

    def test_the_pin_transcripts_are_handed_off_and_stay_tied_to_the_result(self):
        for kind, names in (("die", ["tb.txt"]), ("shuttle", ["tb.txt", "test.txt"])):
            for plan in (False, True):
                self.begin(kind, {"plan": plan})
                payload, out = self.finish(kind, {"passed": True, "duration_s": 1.0})
                self.assertEqual(payload["state"], "done", payload)
                state = fab.status(kind, self.task)
                self.assertTrue(state["result"]["passed"])
                if not plan:
                    with zipfile.ZipFile(state["package"]) as archive:
                        manifest = json.loads(archive.read("manifest.json"))
                        for name in names:
                            data = archive.read("reports/" + name)
                            self.assertEqual(data, (out / name).read_bytes())
                            mark = hashlib.sha256(data).hexdigest()
                            self.assertEqual(manifest["hashes"]["reports/" + name], mark)
                            self.assertEqual(payload["result"]["generated"][name], mark)
                for name in names:
                    path = out / name
                    before = path.read_bytes()
                    for change in (lambda: path.write_bytes(before + b"\n"), path.unlink):
                        with self.subTest(kind=kind, plan=plan, name=name, change=change):
                            change()
                            state = fab.status(kind, self.task)
                            self.assertEqual(state["problem"], fab.PINS_CHANGED)
                            self.assertFalse(state["result"]["passed"])
                            self.assertNotIn("advice", state)
                            self.assertNotIn("package", state)
                            path.write_bytes(before)
                    self.assertTrue(fab.status(kind, self.task)["result"]["passed"])

    def test_a_result_without_its_pin_transcripts_is_not_packed_or_shown_as_a_pass(self):
        for kind, names in (("die", ["tb.txt"]), ("shuttle", ["tb.txt", "test.txt"])):
            for name in names:
                with self.subTest(kind=kind, name=name):
                    self.begin(kind)
                    payload, _ = self.finish(kind, {"passed": True, "duration_s": 1.0})
                    path = fab.latest(kind, self.task) / "result.json"
                    # A result saved before the transcripts were recorded, otherwise consistent.
                    del payload["result"]["generated"][name]
                    payload["result_sha256"] = fab.context.digest(payload["result"])
                    path.write_text(json.dumps(payload))
                    state = fab.status(kind, self.task)
                    self.assertEqual(state["problem"], fab.OLD_PINS)
                    self.assertFalse(state["result"]["passed"])
                    self.assertNotIn("package", state)
                    self.begin(kind)
                    pins = self.pins

                    def lost(kind, task, out, plan):
                        found = pins(kind, task, out, plan)
                        (out / name).unlink()
                        return found

                    with patch.object(self, "pins", lost):
                        payload, _ = self.finish(kind, {"passed": True, "duration_s": 1.0})
                    self.assertEqual((payload["state"], payload["error"]), ("failed", fab.PINS_CHANGED))
                    self.assertFalse((fab.latest(kind, self.task) / "handoff.zip").exists())

    def test_digital_packages_pin_the_raw_physical_evidence_and_hide_local_folders(self):
        for kind in ("die", "shuttle"):
            self.begin(kind)
            payload, out = self.finish(kind, {"passed": True})
            state = fab.status(kind, self.task)
            self.assertEqual(payload["state"], "done", payload.get("error"))
            hashes = state["result"]["physical_sha256"]
            with zipfile.ZipFile(state["package"]) as archive:
                report = json.loads(archive.read("reports/checks.json"))
                manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(report["physical_sha256"], hashes)
                self.assertEqual(report["routed_checks"], 4000)
                self.assertEqual(hashes["routed.txt"], report["generated"]["tb.txt"])
                self.assertEqual("pads.v" in hashes, kind == "die")
                self.assertNotIn("image", report)
                self.assertEqual(report["pdk_revision"], "9" * 40)
                self.assertEqual(report["platform"], "linux/arm64")
                self.assertEqual(report["librelane_version"], "3.1.0.dev6")
                self.assertEqual(len([s for s in hashes if s.endswith(".spef")]), 3)
                self.assertEqual(any(s.endswith(".lef") for s in hashes), kind == "shuttle")
                self.assertNotIn(str(self.root), json.dumps([report, manifest]))
                self.assertNotIn("scope", manifest)
                self.assertEqual(archive.read(report["gds"]), b"layout")
                self.assertIn("reports/timing-nom.rpt", hashes)
                self.assertEqual("reports/timing-hold-nom.rpt" in hashes, kind == "die")
                self.assertIn("chip/final/metrics.json" if kind == "die" else "precheck/log.txt", hashes)
                for name, mark in hashes.items():
                    data = archive.read("reports/" + name)
                    self.assertEqual(hashlib.sha256(data).hexdigest(), mark)
            for name in hashes:
                with self.subTest(kind=kind, name=name):
                    path = out / name
                    data = path.read_bytes()
                    path.write_bytes(data + b"\n")
                    changed = fab.status(kind, self.task)
                    self.assertEqual(changed.get("problem"), fab.PHYSICAL_CHANGED)
                    self.assertFalse(changed["result"]["passed"])
                    self.assertNotIn("package", changed)
                    self.assertNotIn("advice", changed)
                    path.write_bytes(data)
            self.assertTrue(fab.status(kind, self.task)["result"]["passed"])
            path = out / "reports/timing-nom.rpt"
            path.rename(out / "elsewhere.rpt")
            self.assertEqual(fab.status(kind, self.task)["problem"], fab.PHYSICAL_CHANGED)
            path.symlink_to(out / "elsewhere.rpt")
            self.assertEqual(fab.status(kind, self.task)["problem"], fab.PHYSICAL_CHANGED)

    def test_the_independent_reader_can_withdraw_a_packaged_pass(self):
        """The approval and every link go, the measurements and the reason stay."""
        for kind in ("die", "shuttle"):
            for status, reason in (("refused", "The powered netlist is malformed."), ("timeout", fab.CHECKER_SLOW),
                                   ("unavailable", fab.CHECKER_MISSING)):
                with self.subTest(kind=kind, status=status):
                    self.package_error = fab.PackageCheck(status, reason)
                    self.begin(kind)
                    picture = self.runs / "demo" / f"{kind}-20260102-030405-abcdef" / "chip.png"
                    picture.parent.mkdir(parents=True, exist_ok=True)
                    picture.write_bytes(PNG)
                    payload, out = self.finish(kind, {"passed": True, "duration_s": 2400.0, "render": str(picture)})
                    self.assertEqual((payload["state"], payload["result"]["passed"]), ("done", False))
                    self.assertNotIn("package_sha256", payload)
                    data = fab.status(kind, self.task)
                    self.assertEqual(data["package_check"], {"status": status, "reason": reason})
                    self.assertFalse(data["outdated"], data.get("problem"))
                    built = data["result"]
                    self.assertFalse(built["passed"])
                    self.assertEqual((built["cells"], built["setup_slack_ns"], built["duration_s"]), (42, 1.5, 2400.0))
                    self.assertTrue(built["checks"] and all(check["ok"] for check in built["checks"]))
                    self.assertEqual(built["outputs_still"], [])
                    self.assertEqual(built["log"], str(out / "log.txt"))
                    for key in ("package", "package_sha256", "advice", "image"):
                        self.assertNotIn(key, data)
                    for key in ("gds", "project", "render"):
                        self.assertNotIn(key, built)
                    self.assertIsNone(fab.image(f"/fab/{kind}/demo/{data['job']}.png"))

    def test_an_unconfirmed_package_never_reads_as_a_pass_and_keeps_its_evidence_checked(self):
        for kind in ("die", "shuttle"):
            self.package_error = fab.PackageCheck("refused", "Too large: reports/log.txt")
            self.begin(kind)
            _, out = self.finish(kind, {"passed": True})
            path = fab.latest(kind, self.task) / "result.json"
            saved = path.read_text()
            # A record edited to claim the pass again still has a failed package check.
            forged = json.loads(saved)
            forged["result"]["passed"] = True
            forged.update(result_sha256=fab.context.digest(forged["result"]), package_sha256=die.digest(path.parent / "handoff.zip"))
            for check in (forged["package_check"], None):
                path.write_text(json.dumps(forged | {"package_check": check}))
                data = fab.status(kind, self.task)
                self.assertFalse(data["result"]["passed"])
                self.assertNotIn("package", data)
                self.assertNotIn("advice", data)
                self.assertNotIn("gds", data["result"])
            path.write_text(saved)
            self.assertFalse(fab.status(kind, self.task)["outdated"])
            report = out / "reports/timing-nom.rpt"
            report.write_text("changed")
            self.assertEqual(fab.status(kind, self.task)["problem"], fab.PHYSICAL_CHANGED)
            report.write_text("timing")
            (out / "demo.gds").write_bytes(b"changed")
            self.assertTrue(fab.status(kind, self.task)["outdated"])

    def test_the_package_check_says_why_it_failed_without_local_paths(self):
        root = self.root / "tree"
        script = root / "scripts/check_handoff.py"
        script.parent.mkdir(parents=True)
        script.write_text("")
        package, mark = self.root / "handoff.zip", "a" * 64
        good = {"ok": True, "sha256": mark, "sha256_expected": True}

        def outcome(returned=None, code=0, error=None):
            done = subprocess.CompletedProcess([], code, json.dumps(returned).encode() if returned else b"no", b"")
            with patch.object(cli, "ROOT", root), patch.object(subprocess, "run", side_effect=error, return_value=done):
                try:
                    return fab.check_package(package, mark)
                except fab.PackageCheck as failed:
                    self.assertNotIn(str(self.root), str(failed))
                    return failed.status, str(failed)

        self.assertEqual(outcome(good), {})
        self.assertEqual(outcome(good | {"extracted_nets": 17, "other": "ignored"}), {"extracted_nets": 17})
        self.assertEqual(outcome({"ok": False, "error": "Missing from the\npackage: a.rpt"}, 1),
                         ("refused", "Missing from the package: a.rpt"))
        silent = ("unavailable", fab.CHECKER_SILENT)
        for returned, code in ((None, 0), (None, 2), (good, 1), (good | {"sha256": "b" * 64}, 0), ([1], 0),
                               (good | {"sha256_expected": False}, 0), ({"ok": False, "error": ["x"]}, 1),
                               ({"ok": False, "error": f"Cannot read {package}"}, 1)):
            with self.subTest(returned=returned, code=code):
                self.assertEqual(outcome(returned, code), silent)
        self.assertEqual(outcome(error=subprocess.TimeoutExpired([str(package)], 180)), ("timeout", fab.CHECKER_SLOW))
        self.assertEqual(outcome(error=PermissionError(13, "denied", str(package))), ("unavailable", fab.CHECKER_FAILED))

    def test_the_reader_runs_under_a_linked_folder_but_not_through_a_link_of_its_own(self):
        real = self.root / "real"
        tree = real / "sources/tree"
        script = tree / "scripts/check_handoff.py"
        script.parent.mkdir(parents=True)
        script.write_text("import json, sys\n"
                          "print(json.dumps({'ok': True, 'sha256': sys.argv[3], 'sha256_expected': True}))\n")
        bundle = self.root / "bundle.zip"
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(script, "Silico/scripts/check_handoff.py")
        (self.root / "home").symlink_to(real)
        linked = self.root / "home/sources/tree"
        mark = "a" * 64

        def refused(root):
            with patch.object(cli, "ROOT", root), self.assertRaises(fab.PackageCheck) as caught:
                fab.check_package(self.root / "handoff.zip", mark)
            self.assertEqual((caught.exception.status, str(caught.exception)), ("unavailable", fab.CHECKER_MISSING))

        with patch.object(fab.installation, "BUNDLE", bundle):
            for root in (tree, linked):
                with patch.object(cli, "ROOT", root):
                    fab.check_package(self.root / "handoff.zip", mark)
            # The tree itself, its scripts folder and the script must each be the real one.
            (real / "sources/alias").symlink_to(tree)
            refused(self.root / "home/sources/alias")
            kept = script.read_text()
            script.write_text(kept + "# edited\n")
            refused(linked)
            script.rename(tree / "other.py")
            refused(linked)
            (tree / "other.py").write_text(kept)
            script.symlink_to(tree / "other.py")
            refused(linked)
            script.unlink()
            (tree / "other.py").rename(script)
            script.parent.rename(tree / "elsewhere")
            script.parent.symlink_to(tree / "elsewhere")
            refused(linked)
            script.parent.unlink()
            (tree / "elsewhere").rename(script.parent)
            with patch.object(cli, "ROOT", linked):
                fab.check_package(self.root / "handoff.zip", mark)
            bundle.write_bytes(b"damaged")
            refused(linked)

    def test_disagreeing_metrics_cannot_be_packed_as_a_pass(self):
        for kind in ("die", "shuttle"):
            self.begin(kind)
            write = self.physical

            def wrong(kind, out, result):
                write(kind, out, result)
                result["hold_slack_ns"] = 20

            with patch.object(self, "physical", wrong):
                payload, _ = self.finish(kind, {"passed": True})
            self.assertEqual((payload["state"], payload.get("error")), ("failed", fab.PHYSICAL_CHANGED))
            self.assertFalse((fab.latest(kind, self.task) / "handoff.zip").exists())

    def test_a_step_that_raises_is_reported_as_failed(self):
        self.begin("shuttle")
        payload, _ = self.finish("shuttle", error="Docker is not running.")
        self.assertEqual(payload["state"], "failed")
        data = fab.status("shuttle", self.task)
        self.assertEqual(
            (data["state"], data["error"]), ("failed", "Docker is not running.")
        )

    def test_stop_ends_the_worker_and_its_containers(self):
        self.begin("die")
        folder = fab.latest("die", self.task)
        out = self.runs / "demo" / "die-20260102-030405-abcdef"
        out.mkdir(parents=True)
        (folder / "out.txt").write_text(str(out))
        calls = []

        def docker(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0, "c0ffee\n", "")

        with patch.object(subprocess, "run", docker):
            data = fab.stop("die", self.task)
        self.assertEqual(data["state"], "stopped")
        self.assertFalse(data["busy"])
        self.assertEqual(
            calls,
            [
                ["docker", "ps", "-q", "--filter", "name=20260102-030405-abcdef"],
                ["docker", "kill", "c0ffee"],
            ],
        )
        with self.assertRaisesRegex(ValueError, "no longer running"):
            fab.stop("die", self.task)

    def test_a_step_left_behind_by_a_closed_studio_reads_as_interrupted(self):
        self.begin("die")
        fab.ACTIVE.clear()
        self.assertEqual(fab.status("die", self.task)["state"], "interrupted")

    def test_a_tampered_pointer_is_refused(self):
        self.begin("die")
        pointer = fab.home("die", self.task) / "latest"
        pointer.write_text("../../elsewhere")
        with self.assertRaisesRegex(ValueError, "Invalid run ID"):
            fab.status("die", self.task)
        pointer.unlink()
        pointer.symlink_to(self.root / "tasks")
        self.assertEqual(fab.status("die", self.task)["state"], "idle")

    def test_only_a_picture_inside_the_runs_folder_is_served(self):
        self.begin("die")
        outside = self.root / "secret.png"
        outside.write_bytes(PNG)
        _, out = self.finish("die", {"passed": True, "render": str(outside)})
        data = fab.status("die", self.task)
        self.assertNotIn("image", data)
        url = f"/fab/die/demo/{data['job']}.png"
        self.assertIsNone(fab.image(url))
        result = fab.latest("die", self.task) / "result.json"
        for name, make in (
            ("notes.txt", lambda path: path.write_bytes(PNG)),
            ("link.png", lambda path: path.symlink_to(outside)),
            ("missing.png", lambda path: None),
        ):
            with self.subTest(name=name):
                make(out / name)
                saved = {"state": "done", "result": {"render": str(out / name)}}
                result.write_text(json.dumps(saved))
                self.assertIsNone(fab.image(url))
        for bad in (
            "/fab/die/demo/../x.png",
            "/fab/die/demo/0123456789ab.png?x",
            "/fab/mask/demo/0123456789ab.png",
            "/fab/die/demo/0123456789ab.png",
            "/fab/die/Demo/0123456789ab.png",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(fab.image(bad))

    def test_a_missing_template_names_the_setup_command(self):
        def missing(*args, **kwargs):
            raise ValueError("The template is not there.")

        with (
            patch.object(fab, "choices", self.choices),
            patch.object(die, "template", missing),
        ):
            data = fab.status("die", self.task)
            self.assertEqual(
                data["choices"],
                {
                    "ready": False,
                    "setup": die.SETUP,
                    "package": "ring",
                    "why": "The template is not there.",
                },
            )
            with self.assertRaisesRegex(ValueError, "chip packages install ring"):
                self.begin("die")
        with patch.object(shuttle, "tools", missing):
            self.assertEqual(self.choices("shuttle")["setup"], shuttle.SETUP)
        self.assertEqual(self.choices("ring"), {"ready": True})


class StudioTest(FabCase):
    def setUp(self):
        super().setUp()
        home = patch.object(ui, "HOME", self.root / "home")
        home.start()
        self.addCleanup(home.stop)
        ui.initialize()

    def test_the_task_list_says_which_steps_each_design_offers(self):
        listed = ui.api(dict(op="state"))["tasks"]
        self.assertEqual(listed["mul16"]["fab"], ["die", "shuttle"])
        self.assertEqual(listed["ota"]["fab"], ["ring"])
        self.assertNotIn("fab", listed["lna10"])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_package_of_a_real_kept_ota(self):
        task = ui.tasks()["ota"]
        source = (
            (task["dir"] / "design/ota.spice").read_text().replace("w=20 ", "w=24 ")
        )
        with patch.object(subprocess, "Popen", Worker):
            data = fab.start(
                "ring",
                task,
                {"checkpoint": "20200101-000000-abcdef"},
                {"design/ota.spice": source},
            )
        fab.work("ring", "ota", data["job"])
        fab.ACTIVE.clear()
        done = fab.status("ring", task)
        self.assertTrue(done.get("result", {}).get("passed"), done)
        with zipfile.ZipFile(done["package"]) as archive:
            self.assertEqual(archive.read("design/ota.spice").decode(), source)
            self.assertIn("reports/extracted.spice", archive.namelist())
            for path, digest in json.loads(archive.read("manifest.json"))[
                "hashes"
            ].items():
                self.assertEqual(hashlib.sha256(archive.read(path)).hexdigest(), digest)
        Path(done["package"]).write_bytes(b"changed")
        self.assertTrue(fab.status("ring", task)["outdated"])

    def test_ring_uses_a_private_verified_checkpoint_and_checks_its_layout(self):
        ui.api(dict(op="create", name="Mine"))
        block = ui.api(dict(op="new-block", project="Mine", brief="OTA"))
        ui.api(dict(op="bind", project="Mine", key=block, bench="ota"))
        req = dict(project="Mine", block=block, task="ota", kind="ring")
        run = "20200101-000000-abcdef"
        job = ui.workspace(("Mine", block)) / "jobs" / run
        job.mkdir()
        (job / "selection.json").write_text('{"task":"ota"}')
        buf = io.BytesIO()
        source = (
            "* kept\n" + (ui.tasks()["ota"]["dir"] / "design/ota.spice").read_text()
        )
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("design/ota.spice", source)
        with (
            patch.object(
                ui, "verified_export", return_value=base64.b64encode(buf.getvalue())
            ) as export,
            patch.object(subprocess, "Popen", Worker),
        ):
            data = ui.api(dict(req, op="fab-start", options={"checkpoint": run}))
            export.assert_called_once_with(job)
        self.assertEqual(data["options"]["checkpoint"], run)

        def step(task, started):
            self.assertEqual((task["dir"] / "design/ota.spice").read_text(), source)
            out = self.runs / "ota" / "ring-one"
            out.mkdir(parents=True)
            started(out)
            path = out / "ota.gds"
            path.write_bytes(b"layout")
            return dict(
                task="ota", passed=True, gds=str(path), gds_sha256=die.digest(path)
            )

        with patch.object(fab.ring, "run", step):
            fab.work("ring", "ota", data["job"])
        fab.ACTIVE.clear()
        done = ui.api(dict(req, op="fab-status"))
        self.assertTrue(done["result"]["passed"])
        self.assertEqual(done["options"]["checkpoint"], run)
        self.assertEqual(done["digest"], hashlib.sha256(source.encode()).hexdigest())
        self.assertEqual(
            ui.api(dict(op="fab-status", task="ota", kind="ring"))["state"], "idle"
        )
        with zipfile.ZipFile(done["package"]) as z:
            self.assertEqual(z.read("design/ota.spice").decode(), source)
            self.assertIn("manifest.json", z.namelist())
        Path(done["result"]["gds"]).unlink()
        stale = ui.api(dict(req, op="fab-status"))
        self.assertTrue(stale["outdated"])
        self.assertFalse(stale["result"].get("passed"))
        self.assertNotIn("package", stale)

    def test_the_steps_answer_for_known_designs_only(self):
        idle = ui.api(dict(op="fab-status", kind="ring", task="ota", project=""))
        self.assertEqual((idle["state"], idle["busy"]), ("idle", False))
        for request, why in (
            (dict(kind="ring", task="ota", project="Mine"), "project"),
            (dict(kind="ring", task="nothing"), "Unknown design"),
            (dict(kind="ring", task="mul16"), "cannot take that step"),
            (dict(kind="die", task="lna10"), "cannot take that step"),
        ):
            for op in ("fab-status", "fab-start", "fab-stop"):
                with self.subTest(op=op, request=request):
                    with self.assertRaisesRegex(ValueError, why):
                        ui.api(dict(op=op, **request))

    def test_a_kept_design_must_exist(self):
        run = "20200101-000000-abcdef"
        for kind, task, why in (
            ("ring", "ota", "Invalid job"),
            ("die", "mul16", "Invalid job"),
        ):
            with (
                patch.object(fab, "start") as start,
                self.assertRaisesRegex(ValueError, why),
            ):
                ui.api(
                    dict(
                        op="fab-start",
                        kind=kind,
                        task=task,
                        options={"checkpoint": run},
                    )
                )
            start.assert_not_called()

    def test_a_step_waits_for_an_active_run(self):
        with (
            patch.object(ui, "PROCESS", Worker()),
            patch.object(fab, "start") as start,
            self.assertRaisesRegex(ValueError, "active run"),
        ):
            ui.api(dict(op="fab-start", kind="ring", task="ota"))
        start.assert_not_called()

    def test_the_page_can_load_every_file_it_names_and_a_result_picture(self):
        self.begin("die")
        picture = self.runs / "demo" / "die-20260102-030405-abcdef" / "chip.png"
        self.finish("die", {"passed": True, "render": str(picture)})
        picture.write_bytes(PNG)
        job = fab.latest("die", self.task).name
        page = Path(ui.__file__).with_name("studio.html").read_text()
        named = re.findall(r'<script src="([^"]+)"', page)
        named += re.findall(r'<link rel="stylesheet" href="([^"]+)"', page)
        self.assertIn("/fab.js", named)
        with ThreadingHTTPServer(("127.0.0.1", 0), Quiet) as server:
            server.viewer = "http://127.0.0.1:1"
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                for path in ["/", *named]:
                    with self.subTest(path=path):
                        with urllib.request.urlopen(base + path, timeout=10) as reply:
                            self.assertEqual(reply.status, 200)
                with urllib.request.urlopen(
                    f"{base}/fab/die/demo/{job}.png", timeout=10
                ) as reply:
                    self.assertEqual(reply.read(), PNG)
                    self.assertTrue(
                        reply.headers["Content-Type"].startswith("image/png")
                    )
                with self.assertRaises(urllib.error.HTTPError) as refused:
                    urllib.request.urlopen(
                        f"{base}/fab/die/demo/0123456789ab.png", timeout=10
                    )
                self.assertEqual(refused.exception.code, 404)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
