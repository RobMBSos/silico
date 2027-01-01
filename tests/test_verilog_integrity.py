"""A Verilog result may not pass with registers that no clock reaches, or with a part of its tests."""

import base64
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from harness import export_checks, verilog
from tests.test_exports import rtl_outputs, view_metrics
from tests.test_structured_verdicts import mapped, receipt, seal

BENCH = 'module tb; dut u(); initial begin $display("PASS"); $finish; end endmodule\n'
FLOP = "module ff(input c, input d, output reg q); always @(posedge c) q<=d; endmodule\n"
ADD = "module dut(input [3:0] a, b, output [4:0] s); assign s = a + b; endmodule\n"
CLEAN = dict(drc_errors=0, klayout_errors=0, lvs_errors=0, route_errors=0, antenna_errors=0, slew_errors=0, cap_errors=0, fanout_errors=0,
             setup_ns=1.0, hold_ns=0.1, gates="pass", gate_result=receipt(), finished=True, flow_errors=0)  # fmt: skip
LOOSE = ["Warning: There are 8 unclocked register/latch pins."]


def files(design, clock="", **more):
    return verilog.checked(dict(verilog.EMPTY, design=design, bench=BENCH, clock=clock, **more))


def tested(flops=1, loose=(), setup=1.0, **timing):
    coverage = dict(loops=0, generated=0, gated=0, unclocked=0)
    coverage.update(timing)
    return dict(step="", simulation=receipt(), gates=mapped(),
                synthesis=dict(cells=9, flops=flops, latches=[], area_um2=25.0),
                timing=dict(slow=dict(setup=setup, period=None if setup is None else 20.0 - setup if setup < 0 else 4.0),
                            typical=dict(setup=2., period=3.), loose=list(loose), **coverage))


class Folder(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name).resolve()


class ClockTest(unittest.TestCase):
    def clock(self, design, clock=""):
        return verilog.job(files(design, clock))["clock"]

    def test_a_clock_is_found_by_what_it_does(self):
        head = "module dut(input en, input phi, input d, output q);"
        for name, design in dict(
            rising=f"{head} reg r; always @(posedge phi) r<=d; endmodule",
            falling=f"{head} reg r; always @(negedge phi) r<=d; endmodule",
            system=f"{head} logic r; always_ff @(posedge phi or negedge en) if (!en) r<=0; else r<=d; endmodule",
            reset=f"{head} reg r; always @(posedge en, posedge phi) begin : b if (en) r<=0; else r<=d; end endmodule",
            dots=f"{FLOP}{head} ff f(.d(d), .c(phi), .q(q)); endmodule",
            place=f"{FLOP}{head} ff f(phi, d, q); endmodule",
            second=f"{FLOP}{head} wire w; ff f(1'b0, d, w), g(phi, d, q); endmodule",
            inverted=f"{FLOP}{head} ff f(.c(~phi), .d(d), .q(q)); endmodule",
            renamed=f"{FLOP}{head} wire w = !phi; wire x; assign x = w; ff f(.c(x), .d(d), .q(q)); endmodule",
            buffered=f"{FLOP}{head} wire w; buf b(w, phi); ff f(.c(w), .d(d), .q(q)); endmodule",
            deep=f"{FLOP}module mid #(parameter N=$clog2(8)) (input k, d, output q); ff #(.X(1)) f(.c(k),.d(d),.q(q)); endmodule {head} mid #(.N(2)) m(.k(phi),.d(d),.q(q)); endmodule",
            shorthand=f"module ff(input phi, input d, output reg q); always @(posedge phi) q<=d; endmodule {head} ff f(.phi, .d, .q); endmodule",
            star=f"module ff(input phi, input d, output reg q); always @(posedge phi) q<=d; endmodule {head} ff f(.*); endmodule",
            old=f"{FLOP}module dut(en, phi, d, q); input en; input phi, d; output q; ff f(phi, d, q); endmodule",
            range="module dut(input [$clog2(4)-1:0] a, phi, output reg q); always @(posedge phi) q<=a[0]; endmodule",
        ).items():
            with self.subTest(name):
                self.assertEqual(self.clock(design), "phi")

    def test_an_input_that_only_sounds_like_a_clock_comes_later(self):
        found = verilog.look(files("module dut(input clk_en, input phi, input d, output reg q); always @(posedge phi) if (clk_en) q<=d; endmodule"))
        self.assertEqual(found["clocks"], ["phi", "clk_en"])

    def test_a_named_clock_is_kept_or_refused(self):
        gated = f"{FLOP}module dut(input en, input phi, input d, output q); ff f(.c(phi & en), .d(d), .q(q)); endmodule"
        # The text does not say which of the two is the clock. The user can.
        self.assertEqual((self.clock(gated), self.clock(gated, "phi")), ("", "phi"))
        self.assertIn("phi", verilog.look(files(gated, "phi"))["clocks"])
        two = "module dut(input a, b, d, output reg q, r); always @(posedge a) q<=d; always @(posedge b) r<=d; endmodule"
        self.assertEqual((self.clock(two), self.clock(two, "b")), ("a", "b"))
        for wrong in ("ph", "q"):
            with self.assertRaisesRegex(ValueError, f"no input named {wrong}"):
                self.clock(two, wrong)
        self.assertEqual(verilog.safe_mark(files(two, "ph")), "")
        self.assertNotEqual(verilog.mark(files(two, "a")), verilog.mark(files(two, "b")))

    def test_a_circuit_without_registers_has_no_clock(self):
        found = verilog.look(files(ADD))
        self.assertEqual((found["clocks"], found["inputs"], self.clock(ADD)), ([], ["a", "b"], ""))
        # The arguments of a function are no inputs, and a module that uses itself does not hang.
        self.assertEqual(verilog.look(files("module dut(input a, output y); function f; input clk; f = clk; endfunction assign y = f(a); endmodule"))["clocks"], [])
        self.assertEqual(verilog.look(files("module dut(input a); b x(a); endmodule module b(input a); dut y(a); endmodule", top="dut"))["clocks"], [])


class TimingTest(Folder):
    def test_registers_without_a_clock_stay_open(self):
        clocked, bare = dict(job=dict(clock="clk")), dict(job=dict(clock=""))
        for found, info, want in (
            (tested(), clocked, "pass"), (tested(setup=-1), clocked, "slow"), (tested(flops=0), bare, "pass"), (tested(flops=0, setup=None), bare, "pass"),
            (tested(), bare, "timing"), (tested(loose=LOOSE), clocked, "timing"), (tested(loose=LOOSE, setup=-1), clocked, "timing"),
            (tested(unclocked=3), clocked, "timing"), (tested(loops=1), clocked, "timing"),
            (tested(generated=1), clocked, "timing"), (tested(gated=2), clocked, "timing"),
            ({**tested(), "synthesis": dict(cells=0, flops=0)}, bare, "timing"),
            ({**tested(flops=0), "synthesis": dict(flops=0, latches=["q"])}, bare, "timing"),
            # An output that is always 0 has no path. That is not a register without a clock.
            (tested(loose=["Warning: There is 1 unconstrained endpoint.", "  zero"]), clocked, "pass"),
        ):  # fmt: skip
            with self.subTest(found=found, info=info):
                self.assertEqual(verilog.verdict(found, info), want)

    def made(self, design, found, clock=""):
        draft = files(design, clock)
        home, path = self.work / "files", self.work / "files/runs/20261230-100000-abcdef"
        shutil.rmtree(home, ignore_errors=True)
        (path / "task/design").mkdir(parents=True)
        (path / "layout").mkdir()
        (path / "task/design/design.v").write_text(draft["design"])
        (path / "task/tb.v").write_text(draft["bench"])
        info = dict(job=verilog.job(draft), mark=verilog.mark(draft), began="2026-12-30T10:00:00", started="2026-12-30T10:00:00",
                    draft=draft, image="image:1", layout=True, container="x")  # fmt: skip
        recipe = path / "task/run.py"
        recipe.write_bytes((verilog.RECIPE / "run.py").read_bytes())
        info["recipe_sha256"] = verilog.fingerprint(recipe)
        verilog.save_info(path, info)
        found["test_mark"] = info["mark"]
        seal(found)
        (path / "result.json").write_text(json.dumps(found))
        (path / "task/before.json").write_text(json.dumps(found))
        (path / "task/job.json").write_text(json.dumps(verilog.layout_job(info["job"])))
        top = info["job"]["top"]
        layout = dict(CLEAN, area_um2=12000, width_um=120, height_um=100)
        if not info["job"]["clock"]:
            layout.update(setup_ns=None, hold_ns=None)
        metrics = {**{v: layout[k] for k, v in export_checks.SIGNOFF.items()},
                   **dict.fromkeys(export_checks.FLOW_COUNTS, 0), "design__die__bbox": "0 0 120 100",
                   "design__die__area": 12000.0}
        if not info["job"]["clock"]:
            metrics = {k: v for k, v in metrics.items() if not k.startswith("timing__")}
        hashes = {}
        outputs = rtl_outputs(info["job"], metrics)
        layout.update(view_metrics(info["job"], outputs))
        for name, data in outputs.items():
            output = path / "layout/runs/full/final" / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
            hashes[name] = verilog.fingerprint(output)
        layout.update(gds_sha256=hashes[f"gds/{top}.gds"], output_sha256=hashes)
        (path / "layout/result.json").write_text(json.dumps(seal(dict(found, layout=layout))))
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(verilog.export(home, path.name)))) as z:
            said = z.read("README.txt").decode()
        return home, path, draft, said

    def test_bad_settings_do_not_hide_history_or_reuse_an_old_pass(self):
        home, path, draft, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        verilog.keep(home, draft)
        later = path.with_name("20261230-100001-fedcba")
        shutil.copytree(path, later)
        meta = later / "info.json"
        original = meta.read_text()
        info = json.loads(original)
        self.assertEqual(verilog.standing(home)["verdict"], "pass")
        self.assertEqual(verilog.matching_test(home, verilog.mark(draft))[0], later)
        self.assertEqual(verilog.api("", home, dict(op="hdl-files", run=later.name)), draft)
        alterations = [
            "", "[]", '{"layout":true,' + original[1:], original[:-3],
            *(json.dumps({k: v for k, v in info.items() if k != key})
              for key in ("job", "mark", "layout", "recipe_sha256", "settings_sha256", "draft")),
            *(json.dumps({**info, **edit}) for edit in (
                dict(job={}), dict(job=dict(info["job"], top=None)), dict(job=dict(info["job"], mhz=True)),
                dict(image_id="another image"), dict(mark="0" * 64), dict(layout=1), dict(began="bad date"),
                dict(draft=dict(draft, design=ADD)), dict(optimize_corners=True))),
        ]
        for i, data in enumerate(alterations):
            with self.subTest(case=i):
                meta.write_text(data)
                page = verilog.read(home)
                self.assertEqual((page["run"]["state"], page["run"]["verdict"]), ("Failed", "incomplete"))
                broken, older = page["runs"]
                self.assertTrue(broken["unavailable"] and broken["record_changed"])
                self.assertEqual((older["id"], older["verdict"], older["layout"]), (path.name, "pass", "clean"))
                self.assertEqual(verilog.standing(home), {"verdict": "incomplete"})
                self.assertIsNone(verilog.matching_test(home, verilog.mark(draft))[0])
                with self.assertRaisesRegex(ValueError, "settings"):
                    verilog.export_files(home, later.name)
                with self.assertRaisesRegex(ValueError, "settings"):
                    verilog.api("", home, dict(op="hdl-files", run=later.name))
        with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), mock.patch.object(verilog.subprocess, "Popen") as run:
            with self.assertRaisesRegex(ValueError, "Test this version first"):
                verilog.start(home, draft, layout=True)
            run.assert_not_called()
        self.assertEqual(verilog.api("", home, dict(op="hdl-files", run=path.name)), draft)
        self.assertIn("layout/gds/dut.gds", verilog.export_files(home, path.name))
        meta.rename(later / "incomplete.json")
        self.assertTrue(verilog.read(home)["runs"][0]["unavailable"])
        meta.symlink_to(path / "info.json")
        self.assertTrue(verilog.read(home)["runs"][0]["unavailable"])

    def test_restore_checks_the_draft_even_if_its_settings_digest_is_updated(self):
        home, path, draft, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        info = verilog.run_info(path)
        verilog.save_info(path, dict(info, draft=dict(draft, bench=BENCH + "// edit")))
        with self.assertRaisesRegex(ValueError, "changed test files"):
            verilog.api("", home, dict(op="hdl-files", run=path.name))

    def test_restore_checks_current_and_historical_files_when_two_runs_are_swapped(self):
        home, path, draft, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        info = verilog.run_info(path)
        other = dict(draft, bench=BENCH + "// other test")
        verilog.save_info(path, dict(info, draft=other, mark=verilog.mark(other)))
        with self.assertRaisesRegex(ValueError, "changed test files"):
            verilog.api("", home, dict(op="hdl-files", run=path.name))
        info.pop("recipe_sha256")
        info.pop("settings_sha256")
        (path / "info.json").write_text(json.dumps(dict(info, draft=other)))
        with self.assertRaisesRegex(ValueError, "changed test files"):
            verilog.api("", home, dict(op="hdl-files", run=path.name))
        (path / "info.json").write_text(json.dumps(info))
        self.assertEqual(verilog.api("", home, dict(op="hdl-files", run=path.name)), draft)

    def test_unreadable_draft_and_proposal_keep_history_and_the_original_bytes(self):
        home, path, draft, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        raw = b'{"design":"unfinished'
        (home / "draft.json").write_bytes(raw)
        (home / "proposal.json").write_bytes(b"{}")
        page = verilog.read(home)
        self.assertEqual(len(page["warnings"]), 2)
        self.assertIsNone(page["proposal"])
        self.assertEqual(page["draft"]["design"], "")
        self.assertFalse(page["mark"])
        self.assertEqual(page["runs"][0]["id"], path.name)
        self.assertEqual(verilog.standing(home), {"verdict": "incomplete"})
        self.assertEqual((home / "draft.json").read_bytes(), raw)
        files = verilog.api("", home, dict(op="hdl-files", run=path.name))
        self.assertEqual(files, draft)
        verilog.keep(home, files)
        backup, = home.glob("draft.unreadable.*.json")
        self.assertEqual(backup.read_bytes(), raw)
        self.assertEqual(verilog.read(home)["draft"], draft)

    def test_the_layout_and_the_export_stay_open_too(self):
        gated = f"{FLOP}module dut(input en, input phi, input d, output q); ff f(.c(phi & en), .d(d), .q(q)); endmodule"
        for found, clock in ((tested(), ""), (tested(loose=LOOSE), "phi"), (tested(unclocked=8), "phi"),
                             (tested(generated=8), "phi"), (tested(gated=8), "phi")):
            with self.subTest(clock=clock):
                home, path, draft, said = self.made(gated, found, clock)
                run = verilog.state(path)
                self.assertEqual(run["verdict"], "timing")
                self.assertIn("unclocked", run["open"])
                self.assertEqual((verilog.outline(path)["verdict"], verilog.outline(path)["layout"]), ("timing", "open"))
                self.assertIsNone(verilog.outline(path)["period_ns"])
                self.assertNotIn("Shortest period", said)
                self.assertIn("Timing is open", said)
                self.assertIn("still open", said)
                self.assertNotIn("every check is clean", said)
                with mock.patch.object(verilog.cli, "image_for", return_value="image:1"), mock.patch.object(verilog.subprocess, "Popen") as docker:
                    with self.assertRaisesRegex(ValueError, "leaves out some registers"):
                        verilog.start(home, draft, layout=True)
                docker.assert_not_called()

    def test_complete_timing_and_circuits_without_registers_stay_clean(self):
        for design, found, clock in ((ADD, tested(flops=0), ""), (FLOP.replace("ff", "dut"), tested(), "c")):
            _, path, _, said = self.made(design, found, clock)
            run = verilog.state(path)
            self.assertEqual((run["verdict"], run["open"], verilog.outline(path)["layout"]), ("pass", [], "clean"))
            self.assertFalse(run["historical"])
            self.assertIn("every check is clean", said)
            self.assertNotIn("Timing is open", said)

    def test_primary_verdict_uses_the_measured_layout_and_keeps_the_estimate(self):
        for earlier, change, expected in ((1.0, {"fanout_errors": 1}, "limits"),
                                          (1.0, {"setup_ns": -0.01}, "open"),
                                          (1.0, {"hold_ns": None}, "open"),
                                          (1.0, {"gates": "fail"}, "open"),
                                          (-2.0, {}, "pass")):
            with self.subTest(change=change):
                initial = tested(setup=earlier)
                _, path, _, _ = self.made(FLOP.replace("ff", "dut"), initial, "c")
                record = verilog.result(path / "layout")
                record["layout"].update(change)
                (path / "layout/result.json").write_text(json.dumps(seal(record)))
                reported, line = verilog.state(path), verilog.outline(path)
                for view in (reported, line):
                    self.assertEqual(view["verdict"], expected)
                    self.assertEqual(view["before_layout"], "slow" if earlier < 0 else "pass")
                self.assertEqual(bool(reported["open"]), expected != "pass")
                self.assertEqual(line["layout"], expected if expected != "pass" else "clean")
                self.assertEqual(line["period_ns"], 20.0 - earlier if earlier < 0 else 4.0)

    def test_changed_tests_cannot_be_shown_or_exported_without_a_finished_layout(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted):
                home, path, draft, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
                verilog.keep(home, draft)
                (path / "layout").rename(path / "unused")
                if not interrupted:
                    info = json.loads((path / "info.json").read_text())
                    verilog.save_info(path, dict(info, layout=False))
                    (path / "task/job.json").write_text(json.dumps(dict(info["job"], layout=False)))
                original = verilog.result(path)
                current = verilog.read(home)
                self.assertEqual(current["run"]["verdict"], "stopped" if interrupted else "pass")
                self.assertEqual(current["runs"][0]["area_um2"], 25)
                self.assertIn("README.txt", verilog.export_files(home, path.name))
                for edited in (dict(original, synthesis=dict(original["synthesis"], cells=999, area_um2=1.5)),
                               {k: v for k, v in original.items() if k != "test_sha256"}):
                    (path / "result.json").write_text(json.dumps(edited))
                    page = verilog.read(home)
                    self.assertIn("test_record", page["run"]["open"])
                    for row in (page["runs"][0], verilog.standing(home)):
                        self.assertTrue(row["record_changed"])
                        self.assertEqual(row["verdict"], "incomplete")
                        for key in ("testbench_checks", "area_um2", "period_ns", "margins"):
                            self.assertIsNone(row[key])
                    with self.assertRaisesRegex(ValueError, "changed test record"):
                        verilog.export_files(home, path.name)

    def test_modified_retry_metrics_are_not_offered_for_comparison(self):
        _, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        self.assertIsNotNone(verilog.outline(path)["margins"])
        record = verilog.result(path / "layout")
        record["layout"].update(setup_ns=99, power_w=1e-6)
        (path / "layout/result.json").write_text(json.dumps(record))
        line = verilog.outline(path)
        self.assertIn("layout_record", verilog.state(path)["open"])
        self.assertEqual((line["record_changed"], line["margins"], line["verdict"]), (True, None, "open"))

    def test_clockless_export_records_a_missed_io_budget(self):
        _, _, _, said = self.made(ADD, tested(flops=0, setup=-1))
        self.assertIn("input-to-output delay exceeded", said)
        self.assertNotIn("Shortest period", said)

    def test_requesting_a_layout_needs_a_result_from_that_stage(self):
        found = tested()
        _, path, _, _ = self.made(FLOP.replace("ff", "dut"), found, "c")
        (path / "layout/result.json").write_text(json.dumps(found))
        self.assertEqual(verilog.state(path)["verdict"], "stopped")
        self.assertEqual(verilog.outline(path)["verdict"], "stopped")

    def test_stale_outputs_or_a_changed_test_withdraw_the_pass_in_both_views(self):
        for name in ("layout/runs/full/final/nl/dut.nl.v", "layout/runs/full/final/gds/dut.gds",
                     "layout/runs/full/final/metrics.json", "task/tb.v", "task/design/design.v",
                     "task/job.json", "task/before.json", "result.json"):
            with self.subTest(file=name):
                home, path, _, _ = self.made(ADD, tested(flops=0))
                (path / name).write_text("{}")
                self.assertNotEqual(verilog.state(path).get("verdict"), "pass")
                history = verilog.outline(path)
                self.assertNotEqual(history["verdict"], "pass")
                self.assertNotEqual(history["layout"], "clean")
                if history["verdict"] in ("stopped", "incomplete"):
                    self.assertIsNone(history["period_ns"])
                with self.assertRaises(ValueError):
                    verilog.export(home, path.name)

    def test_history_can_reuse_a_parse_but_always_reads_the_bytes(self):
        home, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        root = path / "layout"
        found, job = verilog.result(root), verilog.run_info(path)["job"]
        wire = root / "runs/full/final/spef/nom/dut.nom.spef"
        with mock.patch.object(verilog, "CHECKED_LAYOUTS", set()), \
                mock.patch.object(export_checks, "rtl_artifacts", wraps=export_checks.rtl_artifacts) as parse:
            self.assertEqual(verilog.state(path)["verdict"], "pass")
            self.assertEqual(verilog.outline(path)["verdict"], "pass")
            self.assertEqual(parse.call_count, 1)
            verilog.check_output(root, job, found, rerun=True)
            self.assertEqual(parse.call_count, 2)
            verilog.export_files(home, path.name)
            self.assertEqual(parse.call_count, 3)
            changed = dict(found, layout=dict(found["layout"], spef_sum_pf={}))
            with self.assertRaisesRegex(ValueError, "layout file"):
                verilog.check_output(root, job, changed)
            stat = wire.stat()
            wire.write_bytes(wire.read_bytes().replace(b"2.5", b"2.6"))
            os.utime(wire, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertEqual(wire.stat().st_size, stat.st_size)
            self.assertIn("layout_record", verilog.state(path)["open"])
            self.assertTrue(verilog.outline(path)["record_changed"])

    def test_saved_design_uses_its_own_drawing_cache(self):
        home, path, draft, _ = self.made(ADD, tested(flops=0))
        verilog.keep(home, draft)
        cache = path / "layout/litho/version"
        cache.mkdir(parents=True)
        (cache / "picture.part").write_bytes(b"unfinished")
        verilog.copy(home, self.work / "saved")
        saved = self.work / "saved/runs" / path.name
        self.assertFalse((saved / "layout/litho").exists())
        self.assertEqual(verilog.state(saved)["verdict"], "pass")

    def test_unreadable_test_is_distinct_from_an_early_stop(self):
        _, path, _, _ = self.made(ADD, tested(flops=0))
        verilog.save_info(path, dict(verilog.run_info(path), layout=False))
        (path / "layout").rename(path / "unused")
        (path / "result.json").rename(path / "held")
        self.assertEqual(verilog.outline(path)["verdict"], "stopped")
        (path / "result.json").write_text("{")
        self.assertIn("test_record", verilog.state(path)["open"])
        self.assertTrue(verilog.outline(path)["record_changed"])
        self.assertEqual(verilog.outline(path)["verdict"], "incomplete")

    def test_a_bad_result_does_not_break_other_runs_or_offer_a_pass(self):
        home, path, _, _ = self.made(ADD, tested(flops=0))
        record = verilog.result(path / "layout")
        for key in ("simulation", "gates", "synthesis", "timing", "layout"):
            for bad in (True, [], "bad"):
                with self.subTest(key=key, bad=bad):
                    (path / "layout/result.json").write_text(json.dumps({**record, key: bad}))
                    self.assertNotEqual(verilog.read(home)["run"].get("verdict"), "pass")
                    self.assertEqual(verilog.outline(path)["verdict"], "incomplete")
                    self.assertIn("layout_record", verilog.state(path)["open"])
        (path / "result.json").write_text('{"timing":' + '[' * 2048 + ']' * 2048 + '}')
        self.assertEqual(verilog.read(home)["run"]["state"], "Failed")

    def test_a_layout_needs_its_hashes_and_the_selected_attempt_even_when_resealed(self):
        home, path, _, _ = self.made(ADD, tested(flops=0))
        good = verilog.result(path / "layout")
        picked = dict(good, attempt=2, repair="routing", first_layout=dict(good["layout"], drc_errors=2),
                      second_layout=good["layout"], chosen_attempt=2)
        report = path / "layout/result.json"
        report.write_text(json.dumps(seal(picked)))
        self.assertEqual(verilog.state(path)["verdict"], "pass")
        for bad in (dict(picked, chosen_attempt=1), dict(picked, chosen_attempt=True),
                    dict(picked, second_layout=dict(good["layout"], drc_errors=3)),
                    dict(good, layout=dict(good["layout"], gds_sha256=None)),
                    dict(good, layout=dict(good["layout"], output_sha256={}))):
            with self.subTest(keys=bad.keys()):
                report.write_text(json.dumps(seal(bad)))
                self.assertIn("layout_record", verilog.state(path)["open"])
                self.assertEqual(verilog.outline(path)["layout"], "open")
                if bad["layout"]["output_sha256"]:
                    self.assertNotIn(b"every check is clean", verilog.export_files(home, path.name)["README.txt"])
                else:
                    with self.assertRaisesRegex(ValueError, "changed build output"):
                        verilog.export_files(home, path.name)

    def test_an_electrical_violation_in_one_corner_blocks_a_resealed_clean_report(self):
        home, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        raw = path / "layout/runs/full/final/metrics.json"
        report = path / "layout/result.json"
        record = json.loads(report.read_text())
        metrics = json.loads(raw.read_text())
        metrics["design__max_cap_violation__count__corner:max_ss"] = 5
        raw.write_text(json.dumps(metrics))
        record["layout"]["output_sha256"]["metrics.json"] = verilog.fingerprint(raw)
        report.write_text(json.dumps(seal(record)))
        self.assertIn("layout_record", verilog.state(path)["open"])
        self.assertEqual(verilog.outline(path)["layout"], "open")
        with self.assertRaisesRegex(ValueError, "worst corner"):
            verilog.export_files(home, path.name)

    def test_the_run_list_and_export_check_probe_signals_against_the_routed_file(self):
        home, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        for saved in (path / "result.json", path / "task/before.json", path / "layout/result.json"):
            record = json.loads(saved.read_text())
            record["gates"]["output_test"]["trials"][0]["signal"] = "missing"
            saved.write_text(json.dumps(seal(record)))
        self.assertIn("layout_record", verilog.state(path)["open"])
        row = verilog.outline(path)
        self.assertEqual((row["verdict"], row["layout"], row["margins"]), ("open", "open", None))
        with self.assertRaisesRegex(ValueError, "routed ports"):
            verilog.export_files(home, path.name)

    def test_an_edited_routed_startup_does_not_diagnose_the_circuit(self):
        home, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        laid = verilog.result(path / "layout")
        made = laid["layout"]
        report = path / "layout/result.json"
        made["gates_start"] = "known"
        for resealed in (False, True):
            report.write_text(json.dumps(seal(laid) if resealed else laid))
            state = verilog.state(path)
            self.assertEqual(state["before_layout"], "pass")
            self.assertEqual(state["verdict"], "open")
            self.assertEqual(verilog.outline(path)["verdict"], "open")
            self.assertEqual("layout_record" in state["open"], not resealed)
            self.assertNotIn(b"failed from an unknown start", verilog.export_files(home, path.name)["README.txt"])
        made["gate_result"]["start"] = "known"
        report.write_text(json.dumps(seal(laid)))
        self.assertEqual(verilog.state(path)["verdict"], "reset")
        self.assertIn(b"routed gates failed from an unknown start", verilog.export_files(home, path.name)["README.txt"])
        (path / "layout/runs/full/final/metrics.json").write_text("changed")
        self.assertEqual(verilog.state(path)["verdict"], "open")

    def test_the_saved_files_say_how_the_gates_passed(self):
        found = tested()
        found["gates"]["start"] = "known"
        found["gates"]["unknown"] = ["FAIL at startup"]
        _, path, _, said = self.made(FLOP.replace("ff", "dut"), found, "c")
        self.assertIn("started at 0, and again at 1", said)
        self.assertNotIn("Incomplete simulation record", said)
        self.assertNotIn("On the gates: pass", said)
        self.assertNotIn("every check is clean", said)
        self.assertEqual(verilog.outline(path)["layout"], "open")
        self.assertEqual(verilog.state(path)["verdict"], "reset")
        self.assertEqual(verilog.brief(found)["gates"]["verdict"], "reset")
        self.assertEqual(verilog.brief(found)["gates"]["output"], ["FAIL at startup"])
        self.assertIn("gates", verilog.clean_layout({**CLEAN, "gates_start": "known"}))

    def test_a_legacy_pass_does_not_hide_the_original_startup_failure(self):
        home, path, _, _ = self.made(FLOP.replace("ff", "dut"), tested(), "c")
        info = json.loads((path / "info.json").read_text())
        info.pop("recipe_sha256")
        info.pop("settings_sha256")
        info["layout"] = False
        (path / "info.json").write_text(json.dumps(info))
        (path / "layout").rename(path / "previous-layout")
        old = dict(simulation=dict(verdict="pass", lines=["PASS: 4"]),
                   gates=dict(verdict="pass", start="known", unknown=["FAIL at startup"]))
        (path / "result.json").write_text(json.dumps(old))
        self.assertTrue(verilog.state(path)["historical"])
        self.assertEqual(verilog.outline(path)["verdict"], "reset")
        text = verilog.export_files(home, path.name)["README.txt"].decode()
        self.assertIn("Historical result", text)
        self.assertIn("started at 0, and again at 1", text)
        self.assertNotIn("On the gates: pass", text)

    def test_a_layout_cannot_make_an_incomplete_test_clean(self):
        for key, bad in (("simulation", {"verdict": "silent"}), ("gates", {"verdict": "reset"}),
                         ("gates", {"verdict": "pass", "startup": {"0": "pass"}}),
                         ("synthesis", {"cells": 0}), ("synthesis", {"cells": True})):
            found = {**tested(), key: bad, "layout": CLEAN}
            self.assertEqual(verilog.still_open(found, {"clock": "c"}), [key])
            self.assertNotEqual(verilog.verdict(found, {"job": {"clock": "c"}}), "pass")

    def test_a_missing_stage_or_coverage_count_is_not_a_measured_zero(self):
        info = dict(job={"clock": "c"}, recipe_sha256=verilog.fingerprint(verilog.RECIPE / "run.py"))
        for stage, keys in (("synthesis", ["cells", "flops", "latches", "area_um2"]),
                            ("timing", ["unclocked", "loops", "generated", "gated", "slow", "typical"]),
                            ("gates", ["startup"])):
            for key in keys:
                with self.subTest(stage=stage, key=key):
                    found = dict(tested(), layout=CLEAN)
                    del found[stage][key]
                    self.assertNotIn(verilog.verdict(found, info), ("slow", "pass"))
                    self.assertIn(stage, verilog.still_open(found, info["job"]))
        for step in ("synthesis", "layout"):
            self.assertIn("interrupted", verilog.still_open(dict(tested(), step=step, layout=CLEAN), info["job"]))

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_an_unknown_register_can_hide_a_missing_reset_from_ordinary_inequality(self):
        from examples.rtl.run import build

        bench = """module tb;
          reg clk=0, rst=1, err=0; wire q;
          block dut(.clk(clk), .rst(rst), .q(q));
          always #5 clk=~clk;
          initial begin
            #20 rst=0;
            repeat(40) begin #10; if(q != 1'b0) err=1; #10; end
            if(err) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 40/40");
            $finish;
          end
        endmodule"""
        for kit in ("sky130A", "ihp-sg13g2"):
            for label, init, reset in [("missing", "", ""), ("initial", "initial q=1;", ""),
                                       ("present", "", "if (rst) q<=1; else")]:
                design = f"module block(input clk, rst, output reg q); {init} always @(posedge clk) {reset} q<=~q; endmodule"
                draft = verilog.checked(dict(verilog.EMPTY, top="block", design=design, bench=bench, clock="clk", kit=kit))
                with self.subTest(kit=kit, reset=label), contextlib.redirect_stdout(io.StringIO()):
                    run = build(self.work / (kit + label), draft)
                    self.assertEqual(run["result"]["simulation"]["verdict"], "pass")
                    self.assertEqual(run["verdict"], "pass" if reset else "gates")
                    starts = run["result"]["gates"]["startup"]
                    if reset:
                        self.assertEqual(starts, {"0": "pass", "1": "pass"})
                    else:
                        self.assertIn("fail", starts.values())

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_synthesis_refuses_driver_faults_even_if_the_bench_does_not_notice(self):
        from examples.rtl.run import build

        bench = """module automatic tb;
          reg clk=0, rst=1, a=0, b=0, err=0; wire [1:0] q;
          block dut(.clk(clk), .rst(rst), .a(a), .b(b), .q(q));
          always #5 clk=~clk;
          initial begin
            #20 rst=0;
            repeat(40) begin
              #10; if(q[0] !== a) err=1;
              a=~a; b=~b;
            end
            if(err) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 40/40");
            $finish;
          end
        endmodule"""
        first = "always @(posedge clk) if (rst) q[0]<=0; else q[0]<=a;"
        more = "always @(posedge clk) if (rst) q[1]<=0; else q[1]<=b;"
        wire = "reg r; always @(posedge clk) if (rst) r<=0; else r<=a; assign q[0]=r; assign q[1]=1'b0;"
        for kit in ("sky130A", "ihp-sg13g2"):
            for name, body, problem in (("skipped", first, "no driver"),
                                        ("two", first + more + first.replace("<=a", "<=b"), "conflicting drivers"),
                                        ("input_and_constant", wire + "assign q[1]=b;", "conflicting drivers"),
                                        ("opposite", wire + "assign q[1]=1'b1;", "conflicting drivers"),
                                        ("inverted", wire + "assign q[1]=~b;", "conflicting drivers"),
                                        ("single", wire, ""),
                                        ("correct", first + more, "")):
                port = "output" if body.startswith(wire) else "output reg"
                design = f"module block(input clk,rst,a,b,{port} [1:0] q); {body} endmodule"
                # The driver-fault controls ignore bit 1. Good controls must also detect a flipped bit 1.
                active_bench = bench if problem else bench.replace("q[0] !== a", "q !== {1'b0,a}" if name == "single" else "q !== {b,a}")
                draft = verilog.checked(dict(verilog.EMPTY, top="block", design=design, bench=active_bench, clock="clk", kit=kit))
                with self.subTest(kit=kit, kind=name), contextlib.redirect_stdout(io.StringIO()):
                    run = build(self.work / (kit + name), draft)
                    self.assertEqual(run["result"]["simulation"]["verdict"], "pass")
                    self.assertEqual(run["verdict"], "stopped" if problem else "pass")
                    if problem:
                        self.assertEqual(run["result"]["stopped"]["step"], "synthesis")
                        self.assertIn(problem, run["result"]["stopped"]["text"])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_sta_can_see_a_bypass_and_miss_the_divided_path(self):
        from examples.rtl.run import build

        design = """module block(input phi, rst_n, a, bypass, output reg q);
          reg div;
          always @(posedge phi or negedge rst_n) if (!rst_n) div <= 0; else div <= !div;
          wire t = bypass ? phi : div;
          always @(posedge t) q <= a;
        endmodule"""
        bench = """module tb;
          reg phi=0, rst_n=1, a=1, bypass=1; wire q;
          block dut(.phi(phi),.rst_n(rst_n),.a(a),.bypass(bypass),.q(q));
          always #5 phi=~phi;
          initial begin
            #1 rst_n=0; #20 rst_n=1; #15 bypass=0; #80;
            if(q !== 1'b1) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 1/1");
            $finish;
          end
        endmodule"""
        nested = """module block(input phi, rst_n, a, bypass, output q);
          (* keep_hierarchy = "yes" *) inner flip(phi,rst_n,a,bypass,q);
        endmodule
        (* keep_hierarchy *) """ + design.replace("module block", "module inner")
        for kit in ("sky130A", "ihp-sg13g2"):
            for name, source in [("flat", design), ("nested", nested)]:
                draft = verilog.checked(dict(verilog.EMPTY, top="block", design=source, bench=bench, clock="phi", kit=kit))
                with self.subTest(kit=kit, hierarchy=name), contextlib.redirect_stdout(io.StringIO()):
                    directory = self.work / (kit + name)
                    run = build(directory, draft)
                    self.assertEqual((run["verdict"], run["result"]["timing"]["generated"]), ("timing", 1))
                    self.assertEqual(run["result"]["gates"]["verdict"], "pass")
                    with self.assertRaisesRegex(ValueError, "leaves out"):
                        verilog.start(directory, draft, layout=True)


class RecipeTest(Folder):
    def setUp(self):
        super().setUp()
        self.task, self.out = self.work / "task", self.work / "out"
        self.task.mkdir()
        self.out.mkdir()
        (self.task / "job.json").write_text(json.dumps(verilog.job(files(FLOP.replace("ff", "dut")))))
        (self.task / "design.v").write_text(FLOP.replace("ff", "dut"))
        spec = importlib.util.spec_from_file_location("rtl_integrity", verilog.RECIPE / "run.py")
        self.recipe = importlib.util.module_from_spec(spec)
        with mock.patch.dict(os.environ, SILICO_TASK=str(self.task), SILICO_OUT=str(self.out)), mock.patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(self.recipe)

    def finish_simulation(self, cells):
        flow = self.recipe
        design = "module dut(input a, output y); assign y=a; endmodule"
        (self.task / "design").mkdir()
        (self.task / "design/design.v").write_text(design)
        (self.task / "tb.v").write_text(BENCH)
        (self.out / "structure.json").write_text(json.dumps({"modules": {flow.TOP: {}}}))
        with (mock.patch.object(flow, "lint", return_value=([], [])),
              mock.patch.object(flow, "simulate", return_value=("pass", receipt()["lines"])),
              mock.patch.object(flow, "waves", return_value=None),
              mock.patch.object(flow, "synthesize", return_value=dict(cells=cells, flops=0, latches=[], area_um2=cells)),
              mock.patch.object(flow, "gates", return_value=receipt()), mock.patch.object(flow, "check_startup"),
              mock.patch.object(flow, "check_bench", return_value=mapped()),
              mock.patch.object(flow, "narrowed_outputs", return_value=("checked", [])),
              mock.patch.object(flow, "clock_coverage", return_value={}),
              mock.patch.object(flow, "timing", side_effect=flow.Stop("timing", "STA failed"))):
            if cells:
                with self.assertRaises(flow.Stop):
                    flow.main()
                flow.save(stopped=dict(step="timing", text="STA failed"), step="")
            else:
                flow.main()
        result = flow.read_result(self.out / "result.json")
        info = dict(job=flow.JOB, mark=result["test_mark"], recipe_sha256=verilog.fingerprint(verilog.RECIPE / "run.py"))
        self.assertTrue(flow.matches_test(result, info["mark"]))
        self.assertEqual(flow.test_count(result), 4)
        return result, info

    def test_a_wire_only_design_records_the_test_even_without_timing(self):
        result, info = self.finish_simulation(0)
        self.assertEqual(verilog.before_layout(result, info), "timing")

    def test_a_timing_tool_failure_keeps_the_receipt_but_blocks_layout(self):
        result, info = self.finish_simulation(3)
        self.assertEqual(verilog.before_layout(result, info), "stopped")

    def test_a_long_clock_path_uses_the_closest_slack_within_report_precision(self):
        flow = self.recipe
        (self.out / "netlist.v").write_text("module dut(input a, output y); endmodule\n")
        report = ("METRIC setup 7749.2243\nBEGIN path\n"
                  "Startpoint: other (input port)\nEndpoint: z (output port)\n 7749.2250 slack (MET)\n"
                  "Startpoint: a (input port)\nEndpoint: y (output port)\n 7749.2241 slack (MET)\n"
                  "END path\nBEGIN setup\nEND setup\nMETRIC period 2250.7755\n")
        with mock.patch.object(flow, "liberty", return_value="cells.lib"), mock.patch.object(flow, "run") as run:
            run.return_value = (0, report)
            self.assertEqual([p["name"] for p in flow.timing()["path"]["ends"]], ["a", "y"])
            run.return_value = (0, report.replace("METRIC setup 7749.2243", "METRIC setup 7749.2143"))
            self.assertEqual(flow.timing()["path"]["ends"], [])

    def test_sta_needs_complete_reports_and_a_finite_measurement(self):
        complete = "METRIC setup -0.00001\nBEGIN path\nEND path\nBEGIN setup\nEND setup\nMETRIC period 20.001\n"
        with mock.patch.object(self.recipe, "liberty", return_value="cells.lib"), mock.patch.object(self.recipe, "run") as run:
            run.return_value = (0, complete)
            self.assertLess(self.recipe.timing()["slow"]["setup"], 0)
            for bad in (complete.replace("BEGIN path", ""), complete.replace("END setup", ""),
                        complete + "METRIC period 19\n", complete.replace("20.001", "1e309"),
                        complete.replace("-0.00001", "nan")):
                run.return_value = (0, bad)
                with self.assertRaises(self.recipe.Stop):
                    self.recipe.timing()

    @unittest.skipUnless(shutil.which("tclsh"), "requires Tcl")
    def test_period_search_must_bound_the_path_before_reporting_a_frequency(self):
        # Execute the generated search in Tcl. This one input-to-output path
        # has 60% of the clock left after the two I/O margins.
        commands = """
foreach name {read_liberty read_verilog link_design set_input_delay set_output_delay check_setup report_checks} {
    proc $name args {}
}
proc create_clock args { global p; set p [lindex $args 3] }
proc get_ports name { return $name }
proc all_inputs args { return a }
proc all_outputs args { return y }
namespace eval sta {}
proc sta::worst_slack args { global p delay; return [expr {$delay < 0 ? 1e30 : 0.6*$p - $delay}] }
"""
        def sta(*args):
            script = commands + f"set delay {delay}\n" + Path(args[-1]).read_text()
            done = subprocess.run(["tclsh"], input=script, text=True, capture_output=True, timeout=10)
            self.assertEqual(done.stderr, "")
            return done.returncode, done.stdout

        with mock.patch.multiple(self.recipe, run=sta, liberty=lambda _: "test.lib", PERIOD=10000):
            for delay in (900, 5, 800000, -1):
                row = self.recipe.timing()["slow"]
                if delay in (900, 5):
                    self.assertGreaterEqual(0.6 * row["period"], delay)
                    self.assertAlmostEqual(row["period"], delay / 0.6, delta=0.001)
                else:
                    self.assertIsNone(row["period"])

    def check(self, want, *texts):
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(self.recipe.judged(text), want)

    def test_diagnostics_and_incomplete_summaries_outweigh_pass_counts(self):
        for separator in (" - ", " / ", ". ", " & ", " = ", " -> ", " {"):
            for field in ("ERR", "ERR at 40", "MISMATCHES", "ERRORS", "FAILURES"):
                self.check("fail", f"PASS: 10{separator}{field}" + ("}" if separator.endswith("{") else ""))
            self.check("silent", f"PASS: 10{separator}0 errors" + ("}" if separator.endswith("{") else ""))
        for field in ("ERR at 40", "MISMATCHES", "MISCOMPARE at 15", "ERR @255", "ERR#3"):
            self.check("fail", f"40 ns {field}\nPASS", f"40ns {field}\nPASS", f"Test 3 {field}\nPASS",
                       f"PASS: 10 - {field}", f"PASS: 10/10 {field}", f"SILICO_RESULT PASS 4/4\n40 ns {field}")
        self.check("fail", "255 PASS, 0 FAIL, 256 TOTAL", "Expected 10 tests, ran 9\nPASS",
                   "mismatched=1\nPASS", "error_flag=1\nPASS", "Test 0 failed\nPASS", "0 ns ERR at 0\nPASS")
        self.check("silent", "PASS: 255, FAIL: 0, SKIP: 1", "PASS: done, skips=2", "PASS: 10, skipped=x",
                   "num_tests=0\nPASS", "total_checks=0\nPASS", "PASS expected")
        self.check("silent", "256 PASS, 0 FAIL, 256 TOTAL", "PASS: 256, FAIL: 0, SKIP: 0",
                   "0 failed, 10 passed", "TESTS=256 PASS=256 FAIL=0 SKIP=0", "PASSED without error",
                   "0 errors\nPASS", "40 ns errors=0\nPASS", "PASS: 10 - 0 errors")
        self.check("fail", "0 FAIL\n1 PASS", "0 error\nPASS", "0 failure\nPASS", "0 MISMATCH\nPASS",
                   "0 FAIL, a=0 b=0\nPASS: 255", "255 PASS, 1 ERR", "256 TOTAL, 255 PASS, 0 FAIL",
                   "PASS 255 FAIL 0 TOTAL 256", "255 passed, 0 failed (256 total)", "cycle 0 ERR\nPASS",
                   "s=1, expected 30\nPASS", "15+15=1 (should be 30)\nPASS")
        self.check("silent", "PASS: 255, skip_count=1", "PASS: 255, SKIPPED 1")
        self.check("silent", "s=30, expected 30\nPASS", "15+15=30 (should be 30)\nPASS")
        for field in ("FAIL vector 0", "FAIL vector=0", "FAILED test 0", "ERROR case 0",
                      "ERR vector 0", "MISMATCH word 0", "FAIL 0", "ERR 0"):
            self.check("fail", f"{field}\nPASS: 255", f"{field}\nSILICO_RESULT PASS 255/255")
        self.check("silent", "failed_tests=0\nPASS", "PASS: 256, FAIL: 0", "FAIL=0\nPASS")

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_one_wrong_sum_cannot_hide_behind_255_successes(self):
        # A real counterexample at 15 + 15. Each bench also runs on the correct adder.
        design = self.task / "design.v"
        for diagnostic, summary, verdict in (
            ('$display("%0t ns ERR at %0d", $time, i);', '"PASS: %0d", ok', "fail"),
            ('$display("MISCOMPARE at %0d", i);', '"PASS: %0d", ok', "fail"),
            ('$display("ERR @%0d", i);', '"PASS: %0d", ok', "fail"),
            ("skip=skip+1;", '"PASS: %0d, FAIL: 0, SKIP: %0d", ok, skip', "silent"),
            ("", '"%0d PASS, 0 FAIL, 256 TOTAL", ok', "fail"),
            ("skip=skip+1;", '"TESTS=256 PASS=%0d FAIL=%0d SKIP=0", ok, skip', "fail"),
            ('$display("%0d FAIL", i);', '"PASS: %0d", ok', "fail"),
            ('$display("FAIL vector %0d", i);', '"PASS: %0d", ok', "fail"),
        ):
            (self.task / "tb.v").write_text(f"""module tb;
              reg [3:0] a,b; wire [4:0] s; integer i,ok=0,skip=0; dut u(a,b,s);
              initial begin
                for(i=0;i<256;i=i+1) begin
                  {{a,b}}=i; #1;
                  if(s === {{1'b0,a}} + {{1'b0,b}}) ok=ok+1; else begin {diagnostic} end
                end
                $display({summary}); $finish;
              end endmodule\n""")
            for expr, want in (("a+b", "silent"), ("(a==15 && b==15) ? 5'd0 : a+b", verdict),
                               ("(a==0 && b==0) ? 5'd1 : a+b", verdict)):
                design.write_text(f"module dut(input [3:0] a,b, output [4:0] s); assign s={expr}; endmodule\n")
                with self.subTest(diagnostic=diagnostic, summary=summary, expr=expr), contextlib.redirect_stdout(io.StringIO()):
                    actual, lines = self.recipe.simulate("sum", [design])
                    self.assertIn("256" if expr == "a+b" else "255", lines[-1])
                    self.assertEqual(actual, want)

    def test_a_clock_mux_cannot_hide_a_divider_from_the_coverage_check(self):
        def gate(kind, port, out, **pins):
            return dict(type=kind, connections={key: [signal] for key, signal in {**pins, port: out}.items()},
                        port_directions={**dict.fromkeys(pins, "input"), port: "output"})

        cells = dict(div=gate("$_DFF_P_", "Q", 5, C=2, D=6), invert=gate("$_NOT_", "Y", 6, A=5),
                     select=gate("$_MUX_", "Y", 7, A=6, B=2, S=3), invclk=gate("$_NOT_", "Y", 8, A=2),
                     one=gate("$_DFF_N_", "Q", 9, C=7, D=10), two=gate("$_SDFFE_PP0P_", "Q", 11, C=7, E=8, D=9),
                     ok=gate("$_DFFE_PP_", "Q", 12, C=8, E=5, D=6), other=gate("$_DFF_P_", "Q", 13, C=4, D=11))
        module = dict(cells=cells, ports={self.recipe.CLOCK: dict(bits=[2])})
        self.assertEqual(self.recipe.clock_coverage(module), dict(generated=2, gated=1))
        cells["invert"]["connections"]["A"] = [7]  # the loop should terminate and remain uncovered
        self.assertEqual(self.recipe.clock_coverage(module), dict(generated=0, gated=3))

    def test_bits_of_a_clock_bus_can_be_different_clocks(self):
        ff = lambda bit: dict(type="$_DFF_P_", connections=dict(C=[bit], D=[4], Q=[bit+4]),
                              port_directions=dict(C="input", D="input", Q="output"))
        module = dict(cells=dict(a=ff(2), b=ff(3)), ports={self.recipe.CLOCK: dict(bits=[2, 3])})
        self.assertEqual(self.recipe.clock_coverage(module), dict(generated=0, gated=2))

    def test_zero_tests_or_conflicting_counts_cannot_prove_a_pass(self):
        self.check("silent", "PASS: 0, FAIL: 0", "PASS=0 FAIL=0", "PASSED: 0 FAILED: 0")
        self.check("fail", "PASS\nerrorCount: 37", "PASS\nfailCount=2", "PASS\nmiscompares: 3",
                   "PASS\nerrors | 3", "PASS = x", "PASS\nexpected 8 got 6", "got 0xf expected 14\nPASS",
                   "PASS\nTests passed: 3\nTests total: 40", "PASS\nIncorrect output at 40")
        self.check("silent", "PASS\nerrorCount=0", "PASS\nexpected 8 got 0x8",
                   "PASS\nTests passed: 3\nTests total: 3", "PASS: 2 FAIL: 0")

    def test_a_failure_field_can_share_a_line_with_the_verdict(self):
        for field in ("err = 3", "failed_tests=2", "ERR at 40", "MISMATCHES", "errors = x"):
            self.check("fail", field, f"{field}\nPASS", f"PASS\n{field}", f"[40 ns] {field}\nPASS",
                       f"@40ns {field}\nPASS", f"t=40.5 ns {field}\nPASS", f"tb: {field}\nPASS",
                       f"PASS {field}", f"PASS ({field})", f"PASS: 10 {field}", f"PASS: 10, {field}", f"{field}, PASS: 10",
                       f"PASS: 10, FAIL: 0; {field}", f"{field}\nSILICO_RESULT PASS 10/10")
        self.check("silent", "PASS: 10, FAIL: 0", "PASS: 10, failed_tests=0", "PASS: 10, 0 mismatches",
                   "PASS: no mismatches", "PASS: the circuit rejects mismatches", "PASS: errors detected and corrected")
        self.check("fail", "PASS: 10, FAIL: 1", "PASS: 10, FAIL: x")

    def test_explicit_summary_must_be_single_nonzero_and_consistent(self):
        good = "SILICO_RESULT PASS 40/40"
        self.check("pass", good)
        self.check("fail", "progress\n" + good + "\nerrors=0")
        self.check("fail", "SILICO_RESULT PASS 0/0", "SILICO_RESULT PASS 3/40", "SILICO_RESULT PASS",
                   "SILICO_RESULT FAIL 40/40\nPASS", good + "\n" + good, "errors=3\n" + good)

    def test_common_summary_counters_and_verbose_totals(self):
        self.assertIn("tb", verilog.modules("module automatic tb; endmodule"))
        self.assertIn("dut", verilog.modules("module static dut; endmodule"))
        for last in ("PASS", "SILICO_RESULT PASS 40/40"):
            self.check("fail", *(line + "\n" + last for line in
                       ("nErrors=2", "testErrors=2", "totalErrors=2", "testsFailed=2", "Got 5 exp 6",
                        "expected 8'h0f, received 8'h1f", "PASS_COUNT=39 TEST_COUNT=40")))
        self.check("fail", "11 passed out of 12", "11 tests passed out of 12", "Tests passed: 11 (of 12)")
        self.check("silent", "nErrors=0\nPASS", "PASS: no errors", "PASS: no failures", "No error detected\nPASS",
                   "12 passed out of 12", "12 tests passed out of 12", "Tests passed: 12 (of 12)",
                   "PASS_COUNT=40 TEST_COUNT=40\nPASS")
        self.check("silent", "PASS_COUNT=0 TEST_COUNT=0\nPASS")

    def test_pass_needs_a_result_and_a_nonempty_suite(self):
        self.check("silent", "PASS checks=0", "PASS: errors=0 checks=0", "PASS tests=0",
                   "ALL PASS (checks=0)", "WRAPPER PASS checks=0 known=0")
        self.check("silent", "Test: 0 PASS\nTest: 1 PASS", "PASS skipped checks=0", "PASS pending tests=0")
        self.check("silent", "PASS: 0 checks", "PASS (0 checks)", "All 0 tests passed", "Tests run: 0\nPASS",
                   "Low pass filter testbench", "Band pass filter test done", "first pass complete", "pass through data = 5")
        self.check("fail", "Number of tests: 10\nNumber passed: 9", "Passed tests: 9\nTotal tests: 10",
                   "PASS count: 9 / 10", "expected 0f got 1f\nPASS", "PASS\nErrors: 0/0")
        self.check("silent", "5 PASS, 0 FAIL", "5 passed 0 failed", "Errors: 0 of 256 vectors\nPASS",
                   "PASS\nERRORS: 32'd0", "PASS\nErrors: 0 / 256")

    def test_bench_cannot_claim_success_after_missing_files_or_a_mismatch(self):
        self.check("fail", "PASS\nWARNING: invalid file descriptor (0x0) given to $feof.",
                   "WARNING: $readmemh: Unable to open vectors.hex for reading.\nSILICO_RESULT PASS 40/40",
                   "PASS\nWARNING: Not enough words in the file", "PASS\nexpected=1 actual=0",
                   "PASS\nexpected 8'h0f, got 8'h1f", "PASS\nactual=4'b11xz expected=4'b1100",
                   "PASS\nexpected 0 got X", "PASS\nexpected 32'd15, actual 8'b1000_1111")
        self.check("silent", "PASS\nexpected 8'h0f, got 15", "actual 4'b1010 expected 4'ha\nPASS")

    def test_startup_can_only_block_a_pass_and_does_not_replace_the_mapped_run(self):
        for verdict in ("fail", "silent", "compile", "inactive"):
            original = {"verdict": verdict, "lines": ["original"]}
            with mock.patch.object(self.recipe, "simulate") as simulate:
                self.assertEqual(self.recipe.check_startup(original), original)
                simulate.assert_not_called()
        original = receipt()
        with mock.patch.object(self.recipe, "simulate", side_effect=[("pass", original["lines"]), ("fail", ["FAIL"])]) as simulate:
            result = self.recipe.check_startup(original)
        self.assertEqual(result["verdict"], "fail")
        self.assertEqual(result["startup"], {"0": "pass", "1": "fail"})
        self.assertEqual(result["mapped"], "pass")
        self.assertEqual(original["verdict"], "pass")
        self.assertEqual(simulate.call_count, 2)
        with mock.patch.object(self.recipe, "simulate", return_value=("endless", ["event"] * 50)):
            result = self.recipe.check_startup(original)
        brief = verilog.brief({"gates": result})["gates"]
        self.assertIn("endless", brief["output"][0])
        self.assertNotIn("reset", brief["output"][0])
        self.assertEqual(brief["startup"], {"0": "endless"})
        self.assertEqual(len(brief["output"]), 20)

    def test_a_part_of_the_tests_is_no_pass(self):
        self.check("fail", "Tests run: 4, passed: 3", "tests=4 pass=3", "Tests: 4, 3 passed",
                   "4 checks executed; passed=3", "tests=4000000000 pass=1", "Tests run: 5\nPassed: 4")
        self.check("silent", "0/0 passed", "tests=0 pass=0", "[1/4000000000] PASS")
        self.check("silent", "Tests run: 4, passed: 4", "tests=3 pass=3", "Tests: 4, 4 passed")
        self.check(
            "fail", "4/5 tests passed", "3 of 4 tests passed", "Passed 3 of 4", "Tests passed: 7 of 9", "PASS: 4 of 5", "PASS\n4 out of 5 checks passed", "PASS (3/4)",
            "Suite A: 4/5 passed\nSuite B: 5/5 passed", "80% of tests passed", "PASSED: 99.5 %", "9 tests, 7 passed", "Total: 9  Passed: 7", "Passed: 7, total: 9",
            "PASS\nTests:   3 /  4 passed", "1/5 passed\n2/5 passed",
        )  # fmt: skip
        self.check(
            "silent", "Test 1 of 5 passed", "[1/3] PASS reset\n[2/3] PASS write", "1 test passed, 2 tests not run", "PASS\nskipped: 2", "0 of 9 passed",
            "PASS\nTest 2 did not pass", "PASS\nnot all of the tests passed", "PASS: no", "passed: 0", "None passed",
        )  # fmt: skip
        self.check(
            "silent", "PASS: 5 of 5", "5/5 tests passed", "All 12 tests passed", "100% passed", "8 checks, 8 passed", "Total: 9  Passed: 9", "Tests passed: 9 of 9",
            "[1/3] PASS reset\n[2/3] PASS write\n[3/3] PASS read", "Test 0 of 2: PASS\nTest 1 of 2: PASS", "1/3 passed\n2/3 passed\n3/3 passed",
            "Test 1 of 5: PASS\nAll tests passed", "PASS: 1/2 rate works", "PASS: 250 frames arrived intact and 419 were dropped. Reset erased 2 more.",
        )  # fmt: skip

    def test_a_pass_does_not_hide_what_went_wrong(self):
        self.check("fail", "12 vectors OK, 2 BAD\nPASS", "PASS\nBAD: q=1 want 0", "PASS\nbad=1")
        self.check("silent", "PASS\nbad=0", "PASS\nBAD: 0", "12 vectors OK, 0 BAD\nPASS")
        self.check(
            "fail", "PASS write\nTIMEOUT waiting for done", "PASS\nSimulation timed out", "PASS\ntimeout waiting for ready", "passed: 3, TIMEOUT", "PASS\n[1200] watchdog timeout!",
            "PASS: test 1\nTest 2: WRONG, got 3 expected 4", "PASS\nwrong value: got 1, expected 0", "PASS\nwrong = 2", "PASS\n3 wrong", "PASS\nINCORRECT",
            "PASS\nErrors found: 3", "PASS\nerror count: 3", "PASS\nnum_errors = 3", "PASS\nerrors=          3", "PASS\nErrors detected 2", "PASS\n2 mismatched words",
            "PASS\nTest 2 did not finish", "PASS\nsimulation aborted", "PASS\nnot ok 2", "PASS\nTEST_FAILED", "PASS\nTEST FAILS", "PASS\nErrors were found", "5 passed, 1 failed",
            "PASS\nTest 0 failed", "PASS\nFAILED: 0, expected 1", "PASS\nerror count: 10",
        )  # fmt: skip
        self.check("silent", "Expected PASS, got nothing", "The bench will print PASS", "Pass 1: loading", "PASS criteria: all bytes match")

    def test_legacy_success_messages_alone_are_unchecked(self):
        self.check(
            "silent", "PASS", "TB PASS", "Test PASSED.", "WRAPPER PASS checks=40 known=38", "PASS: 0 errors", "PASS\nErrors found: 0", "PASS\nerror count: 0", "errors=          0 PASS",
            "PASS: a timeout is flagged", "Test 3: timeout: PASS", "Testing timeout\nPASS", "timeouts: 0\nPASS", "PASS\nno timeout", "TIMEOUT = 1000\nPASS",
            "PASS: wrong parity is rejected", "wrong=0 PASS", "0 wrong\nPASS", "PASS: bad frames are not passed on", "PASS: errors detected and corrected", "PASS\nNo errors found",
            "5 passed, 0 failed", "Tests passed: 5\nTests failed: 0", "Passed: 5  Failed: 0", "expected to pass\nPASS", "PASS\nslave did not finish early, as expected",
            "PASS: the core did not finish early",
        )  # fmt: skip

    def test_the_report_keeps_the_number_of_registers_left_out(self):
        pins = "".join(f"  _{i}_/CLK\n" for i in range(40))

        def run(*cmd, **_):
            setup = f"Warning: There are 2 unconstrained endpoints.\n{pins}Warning: There are 40 unclocked register/latch pins.\nWarning: There is 1 combinational loop in the design.\n"
            return 0, f"METRIC setup 1.0\nBEGIN path\nEND path\nBEGIN setup\n{setup}END setup\nMETRIC period 2.0\n"

        with mock.patch.multiple(self.recipe, run=run, liberty=lambda corner: corner):
            found = self.recipe.timing()
        # The list for the page is cut before it gets there.
        self.assertFalse([x for x in found["loose"] if "unclocked" in x])
        self.assertEqual((found["unclocked"], found["loops"]), (40, 1))
        self.assertEqual(verilog.verdict({**tested(), "timing": found}, dict(job=dict(clock="c"))), "timing")

    def test_a_tool_out_of_time_is_no_result(self):
        with mock.patch.multiple(self.recipe, run=lambda *_, **__: (None, "METRIC setup 1.0\nMETRIC period 2.0\n"), liberty=lambda corner: corner):
            self.assertEqual(self.recipe.simulate("sim", [])[0], "compile")
            for step in (lambda: self.recipe.synthesize([]), self.recipe.timing):
                with self.assertRaises(self.recipe.Stop):
                    step()

    def test_timeout_stops_the_process_group_and_reports_both_streams(self):
        with mock.patch.object(self.recipe.subprocess, "Popen") as launch, \
                mock.patch.object(self.recipe.os, "killpg") as stop, contextlib.redirect_stdout(io.StringIO()):
            tool = launch.return_value.__enter__.return_value
            tool.pid = 5026
            tool.communicate.side_effect = [self.recipe.subprocess.TimeoutExpired("layout", 4), ("running\n", "error")]
            self.assertEqual(self.recipe.run("layout", timeout=4), (None, "running\nerror"))
            self.assertTrue(launch.call_args.kwargs["start_new_session"])
            stop.assert_called_once_with(5026, self.recipe.SIGKILL)

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_a_disabled_instance_cannot_count_as_testing_the_circuit(self):
        for disabled in ("\n`ifdef OMITTED\n dut u();\n`endif\n", "if (0) begin dut u(); end"):
            (self.task / "tb.v").write_text(BENCH.replace("dut u();", disabled))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.recipe.simulate("sim", [self.task / "design.v"])[0], "inactive")

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_an_implicit_wire_or_unconnected_input_stops_the_bench(self):
        for pins in ("1'b0,1'b0,typo", "1'b0,,out"):
            (self.task / "tb.v").write_text(f'module tb; wire out; dut u({pins}); initial $display("PASS"); endmodule\n')
            with self.subTest(pins=pins), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.recipe.simulate("sim", [self.task / "design.v"])[0], "wiring")

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_a_printed_pass_count_cannot_hide_a_later_diagnostic(self):
        for field, want in (("ERR at 40", "fail"), ("MISMATCHES", "fail"), ("FAIL: 0", "silent")):
            bench = f"""module tb; dut u(1'b0, 1'b0, );
              initial begin
                $write("PASS: %0d, ", 10);
                $display("{field}");
                $finish;
              end
            endmodule"""
            (self.task / "tb.v").write_text(bench)
            with self.subTest(field=field), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.recipe.simulate("sim", [self.task / "design.v"]), (want, [f"PASS: 10, {field}"]))

    @unittest.skipUnless(shutil.which("iverilog"), "needs Icarus Verilog")
    def test_a_partial_testbench_fails_when_it_runs(self):
        for said, want in (('"%0d/%0d tests passed", 4, 5', "fail"), ('"%0d/%0d tests passed", 5, 5', "silent"), ('"PASS\\nerrors=%d", n', "fail")):
            (self.task / "tb.v").write_text(f"module tb; integer n = 3; dut u(1'b0, 1'b0, ); initial begin $display({said}); $finish; end endmodule\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(self.recipe.simulate("sim", [self.task / "design.v"])[0], want)


if __name__ == "__main__":
    unittest.main()
