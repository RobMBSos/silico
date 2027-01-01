import contextlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import build, cli, context, trials
from scripts import benchmark
from tests.test_exports import write_routed_multiplier

IMAGE_ID = "sha256:" + "a" * 64
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("compare_search", ROOT / "scripts/compare-search.py")
search = importlib.util.module_from_spec(spec)
spec.loader.exec_module(search)


class Fixture(unittest.TestCase):
    """The evaluator is a made-up function of the design here. No number below is a measurement."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.folder / "out"
        self.seen = []
        self.enterContext(patch.object(context, "scan", side_effect=context.check_text))
        self.enterContext(patch.object(search, "docker_image", return_value=("image:1", IMAGE_ID)))
        self.enterContext(patch.object(cli, "evaluate", side_effect=self.evaluate))
        # Any path to the user's own results or accounts is a failure.
        self.enterContext(patch.object(cli, "record", side_effect=AssertionError("wrote history")))
        self.enterContext(patch.object(cli.providers, "invoke", side_effect=AssertionError("called a model")))

    def adp(self, bits):
        return 50 + abs(bits - 9)

    def evaluate(self, task, **_):
        design = (task["dir"] / "design/mul16.v").read_text()
        slices = [int(n) for n in re.findall(r"part_(\d+) <=", design)]
        bits = slices[1] if len(slices) > 1 else 16 if slices else None
        self.seen.append((bits, cli.RUNS, (task["dir"] / "eval/tb.v").read_text(), task["image_id"]))
        score = self.adp(bits) if bits else 40 if "mid" in design else 55
        return self.result(tests_passed=1, latency_cycles=1, adp=score, area_um2=1, tmin_ns=1)

    def result(self, **metrics):
        """A result with the raw files that the real evaluator leaves behind."""
        rest = cli.judge(cli.load_task("mul16"), metrics) if metrics else cli.invalid_result("tools failed")
        run_id = cli.new_run_id()
        if metrics:
            raw = self.out.resolve() / "evaluations/mul16" / run_id
            raw.mkdir(parents=True)
            (raw / "metrics.json").write_text(json.dumps(metrics))
            (raw / "log.txt").write_text("TB PASS\nTB PASS\n")
        return {"run_id": run_id, "image_id": IMAGE_ID, "duration_s": 0.1, "metrics": metrics, **rest}

    def main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            code = search.main([*args, "--out", str(self.out)])
        self.errors = err.getvalue()
        path = self.out / "results.json"
        return code, json.loads(path.read_text()) if path.exists() else None


class CompareTest(Fixture):
    def test_every_search_gets_the_same_trials_evaluator_and_start(self):
        for budget in range(1, search.MOST + 1):
            with self.subTest(budget=budget):
                self.out = self.folder / str(budget)
                self.seen.clear()
                code, data = self.main("compare", "--trials", str(budget))
                self.assertEqual((code, data["state"], data["model_calls"]), (0, "complete", 0))
                self.assertEqual(set(data["methods"]), {"guided", "random", "sweep", "adaptive"})
                for name in data["methods"]:
                    tried = [r["bits"] for r in data["trials"] if r["method"] == name]
                    self.assertEqual(len(set(tried)), budget, "a repeated width wastes a trial")
                    self.assertLessEqual(set(tried), set(search.WIDTHS))
                # The original before and after, and one evaluation for each trial.
                self.assertEqual(len(self.seen), 4 * budget + 2)
                self.assertEqual(len({row[1:] for row in self.seen}), 1)
                self.assertTrue(self.seen[0][1].is_relative_to(self.out.resolve()))
                # Each search starts from the original, not from what another one kept.
                for name in data["methods"]:
                    first = next(r for r in data["trials"] if r["method"] == name)
                    self.assertIn("-// Baseline", first["diff"])

    def test_selection_is_the_rule_of_the_harness(self):
        _, data = self.main("compare")
        for name, found in data["methods"].items():
            rows = [r for r in data["trials"] if r["method"] == name]
            best = data["original"]["rank"]
            for row in rows:
                better = row["result"]["rank"] > best
                self.assertEqual(row["status"], "keep" if better else "discard")
                best = max(best, row["result"]["rank"])
            self.assertEqual(found["best"]["rank"], best)

    def test_no_gain_keeps_the_original(self):
        with patch.object(self, "adp", return_value=99):
            code, data = self.main("compare")
        self.assertEqual(code, 0)
        for found in data["methods"].values():
            self.assertEqual((found["chosen"], found["best"]["score"]), (None, 55))
        self.assertIn("none better", (self.out / "REPORT.md").read_text())

    def test_the_same_seed_gives_the_same_proposals(self):
        def widths(seed, folder):
            self.out = self.folder / folder
            return [r["bits"] for r in self.main("compare", "--seed", seed)[1]["trials"]]

        self.assertEqual(widths("3", "a"), widths("3", "b"))
        self.assertNotEqual(widths("3", "c"), widths("4", "d"))

    def test_the_adaptive_search_spends_its_trials_when_the_box_is_used_up(self):
        for seed in range(30):
            method = search.Adaptive(4, seed)
            (self.folder / "design").mkdir(exist_ok=True)
            tried = []
            for index in range(4):
                method.propose(self.folder, index)
                tried.append(method.bits)
                method.tell([1, -self.adp(method.bits)])
            self.assertEqual(len(set(tried)), 4)

    def test_failed_tools_are_saved_and_flagged(self):
        real = self.evaluate

        def evaluate(task, **kwargs):
            return self.result() if len(self.seen) == 3 and not self.seen.append(None) else real(task, **kwargs)

        with patch.object(cli, "evaluate", side_effect=evaluate):
            code, data = self.main("compare")
        self.assertEqual(code, 1)
        self.assertTrue(data["checks"]["equal_trials"])
        self.assertFalse(data["checks"]["every_design_measured"])
        self.assertIn("tools failed", (self.out / "REPORT.md").read_text())
        self.assertIn("Do not compare", (self.out / "REPORT.md").read_text())

    def test_an_evaluator_that_changes_its_answer_is_flagged(self):
        def evaluate(task, **_):
            self.seen.append(None)
            return self.result(tests_passed=1, latency_cycles=1, adp=50 + len(self.seen))

        with patch.object(cli, "evaluate", side_effect=evaluate):
            code, data = self.main("compare")
        self.assertEqual(code, 1)
        self.assertFalse(data["checks"]["same_design_same_metrics"])

    def test_an_original_that_cannot_be_measured_stops_the_run(self):
        with patch.object(cli, "evaluate", return_value=self.result()):
            code, data = self.main("compare")
        self.assertEqual((code, data["state"], data["trials"]), (1, "failed", []))

    def test_out_of_spec_baseline_cannot_anchor_a_comparison(self):
        def failing(task, **_):
            return self.result(tests_passed=0, latency_cycles=2, adp=90)

        with patch.object(cli, "evaluate", side_effect=failing):
            code, data = self.main("compare")
        self.assertEqual((code, data["state"], data["trials"]), (1, "failed", []))

    def test_nonempty_incomplete_metrics_cannot_count_as_measured(self):
        real = self.evaluate

        def partial(task, **kwargs):
            result = real(task, **kwargs)
            return self.result(tests_passed=1) if len(self.seen) == 3 else result

        with patch.object(cli, "evaluate", side_effect=partial):
            code, data = self.main("compare")
        self.assertEqual(code, 1)
        self.assertFalse(data["checks"]["every_design_measured"])

    def test_an_interrupt_keeps_the_finished_trials(self):
        real = self.evaluate

        def evaluate(task, **kwargs):
            if len(self.seen) == 3:
                raise KeyboardInterrupt
            return real(task, **kwargs)

        runs, propose = cli.RUNS, trials.propose
        with patch.object(cli, "evaluate", side_effect=evaluate):
            code, data = self.main("compare")
        self.assertEqual((code, data["state"], len(data["trials"])), (130, "stopped", 2))
        self.assertEqual((cli.RUNS, trials.propose), (runs, propose))

    def test_inputs_and_provenance_are_saved(self):
        _, data = self.main("compare")
        where = data["provenance"]
        self.assertEqual(where["image_id"], IMAGE_ID)
        self.assertIn("eval/run.py", where["task_files"])
        self.assertEqual(where["task_files"]["design/mul16.v"], search.sha((self.out / "designs/original.v").read_text()))
        for row in data["trials"]:
            source = (self.out / f"designs/{row['method']}-{row['trial']}.v").read_text()
            self.assertEqual((source, row["source"]), (trials.multiplier(row["bits"]), search.sha(source)))
        # A result that people share must not name the computer or its user.
        self.assertNotIn(str(Path.home()), (self.out / "results.json").read_text())

    def test_the_folder_must_be_new_and_outside_the_sources(self):
        self.out.mkdir()
        (self.out / "mine.txt").write_text("keep")
        self.assertEqual(self.main("compare"), (1, None))
        self.assertEqual([p.name for p in self.out.iterdir()], ["mine.txt"])
        self.out = ROOT / "tasks/digital/mul16/out"
        self.assertEqual(self.main("compare"), (1, None))
        self.assertFalse(self.out.exists())
        self.assertEqual(self.seen, [])

    def test_more_trials_than_the_guided_list_are_refused(self):
        with self.assertRaises(SystemExit):
            self.main("compare", "--trials", str(search.MOST + 1))


class ReplayTest(Fixture):
    def copy(self, **changes):
        folder = self.folder / "replay"
        shutil.copytree(search.REPLAY, folder)
        data = json.loads((folder / "replay.json").read_text())
        (folder / "replay.json").write_text(json.dumps({**data, **changes}))
        return str(folder)

    def test_one_kept_and_one_blocked_before_the_evaluator(self):
        testbench = (ROOT / "tasks/digital/mul16/eval/tb.v").read_text()
        code, data = self.main("replay")
        self.assertEqual((code, data["kind"], data["model_calls"]), (0, "synthetic replay", 0))
        self.assertEqual([r["status"] for r in data["trials"]], ["keep", "violation"])
        self.assertEqual(data["trials"][1]["result"], {})
        self.assertEqual(list(data["proposals"][1]["files"]), ["eval/tb.v"])
        # The original twice and the first proposal. The changed testbench is never run.
        self.assertEqual(len(self.seen), 3)
        self.assertEqual({row[2] for row in self.seen}, {testbench})
        report = (self.out / "REPORT.md").read_text()
        self.assertIn("No model was called", report)
        self.assertNotIn("guided", report)

    def test_a_proposal_that_does_not_improve_is_not_reported_as_one(self):
        def flat(task, **_):
            return self.result(tests_passed=1, latency_cycles=1, adp=55)

        with patch.object(cli, "evaluate", side_effect=flat):
            code, data = self.main("replay")
        self.assertEqual((code, data["trials"][0]["status"]), (1, "discard"))
        self.assertFalse(data["checks"]["statuses_as_scripted"])

    def test_a_replay_must_say_that_it_is_synthetic(self):
        code, data = self.main("replay", "--source", self.copy(synthetic=False))
        self.assertEqual((code, data), (1, None))

    def test_a_replay_cannot_reach_outside_its_folder(self):
        for files in ({"../x.v": "1-slices/mul16.v"}, {"design/mul16.v": "../replay.json"}):
            with self.subTest(files=files):
                shutil.rmtree(self.folder / "replay", ignore_errors=True)
                steps = [{"files": files, "reply": "x", "expect": "keep"}]
                code, data = self.main("replay", "--source", self.copy(proposals=steps))
                self.assertEqual((code, data), (1, None))

    def test_a_link_to_an_unrelated_source_is_rejected_before_it_is_read(self):
        folder = Path(self.copy())
        (folder / "link.v").symlink_to(self.folder / "outside.v")
        (self.folder / "outside.v").write_text("outside")
        path = folder / "replay.json"
        doc = json.loads(path.read_text())
        doc["proposals"][0]["files"][search.DESIGN] = "link.v"
        path.write_text(json.dumps(doc))
        self.assertEqual(self.main("replay", "--source", str(folder)), (1, None))
        self.assertFalse(self.seen)

    def test_a_tool_failure_does_not_count_as_an_expected_discard(self):
        steps = [{"reply": "check", "files": {search.DESIGN: "1-slices/mul16.v"}, "expect": "discard"}]
        def evaluate(task, **_):
            self.seen.append(None)
            return self.result() if len(self.seen) == 2 else self.result(tests_passed=1, latency_cycles=1, adp=55)

        with patch.object(cli, "evaluate", side_effect=evaluate):
            code, data = self.main("replay", "--source", self.copy(proposals=steps))
        self.assertEqual(code, 1)
        self.assertTrue(data["checks"]["statuses_as_scripted"])
        self.assertFalse(data["checks"]["every_design_measured"])

    def test_arithmetic_checker_needs_exact_completion_and_exit_code(self):
        output = "Verilator 5\nPASS 4294967296 pairs, latency 1\n"
        for i, (status, log, passed) in enumerate(((0, output, True), (1, output, False), (0, "PASS\n", False))):
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], status, stdout=log)) as run:
                root = self.folder / str(i)
                root.mkdir()
                found = search.arithmetic(root, "image", "module mul16; endmodule", 1)
            self.assertEqual(found["passed"], passed)
            self.assertEqual(found["pairs"], 2**32 if passed else None)
            command = run.call_args.args[0]
            self.assertIn("--pull=never", command)
            self.assertEqual(command[command.index("--network") + 1], "none")


class RecordedTest(Fixture):
    """The recorded replay with made-up measurements. The layouts go through the real benchmark code."""

    AREAS = {"original": 9000, "1": 5700, "2": 7000, "3": 5600, "4": 6300}
    IMAGE = dict(id=IMAGE_ID, digests=["image@sha256:abc"], platform="linux/arm64")

    def setUp(self):
        super().setUp()
        self.names = {search.sha(context.inputs(cli.load_task("mul16")["dir"])[search.DESIGN]): "original"}
        self.names |= {search.FROZEN[f"{n}.v"]: str(n) for n in range(1, 5)}
        self.layouts = []
        self.broken = {}  # Metrics to change in the layout of one design.
        self.late = True
        self.after = lambda name, task: None
        self.enterContext(patch.object(benchmark, "toolchain", side_effect=lambda: dict(self.IMAGE)))
        self.enterContext(patch.object(search, "arithmetic", side_effect=self.arithmetic))

    def arithmetic(self, out, image, source, latency):
        return dict(passed=True, pairs=2**32, latency_cycles=latency, source=search.sha(source))

    def evaluate(self, task, *, runs=None):
        source = (task["dir"] / search.DESIGN).read_text()
        name = self.names[search.sha(source)]
        area = self.AREAS[name]
        metrics = dict(tests_passed=1, latency_cycles=1, area_um2=area, tmin_ns=5.03, adp=round(area * 5.03 / 1000, 4))
        result = self.result(**metrics)
        raw = self.out.resolve() / "evaluations/mul16" / result["run_id"]
        late = self.late and name != "original"
        (raw / "log.txt").write_text(
            "TB PASS\nTB PASS\n"
            + ("Startpoint: _1_ (rising edge-triggered flip-flop clocked by clk)\n"
               "Endpoint: p[31] (output port clocked by clk)\n" if late else
               "Startpoint: a[4] (input port clocked by clk)\n"
               "Endpoint: _2_ (rising edge-triggered flip-flop clocked by clk)\n")
            # A register also needs setup time, so its path arrives before the period ends.
            + "           {0}   data arrival time\n          -{0}   data arrival time\n".format("5.03" if late else "4.90")
            + "          14.97   slack (MET)\n")
        bits = ["out_valid", *(f"p[{i}]" for i in range(6 if late else 32))]
        (raw / "netlist.v").write_text("".join(f"  dff _{i}_ (\n    .Q({b})\n  );\n" for i, b in enumerate(bits)))
        if runs is None:
            return result
        self.layouts.append(name)
        metrics |= dict.fromkeys(build.DIGITAL, 0) | dict(
            gate_pass=1, setup_ns=2.1, hold_ns=0.3, clock_ns=20, width_mm=0.17, height_mm=0.18, footprint_mm2=0.0306)
        metrics |= self.broken.get(name, {})
        work = runs / "mul16" / result["run_id"]
        for file in build.OUTPUTS["mul16"]:
            (work / file).parent.mkdir(parents=True, exist_ok=True)
            (work / file).write_bytes(b"fixture" * 40)
        write_routed_multiplier(work / build.FINAL, metrics)
        (work / "gate.log").write_text(f"METRIC latency_cycles {metrics['latency_cycles']}\nTB PASS\n")
        for file, text in (("log.txt", "TB PASS\nTB PASS\n"), ("metrics.json", json.dumps(metrics)),
                           ("layout.json", '{"CLOCK_PERIOD": 20}')):
            (work / file).write_text(text)
        self.after(name, task)
        return {**result, "metrics": metrics, **cli.judge(task, metrics)}

    def replay(self, *args):
        code, data = self.main("replay", "--recorded", *args)
        return code, data, (self.out / "REPORT.md").read_text()

    def test_both_rejections_are_kept_and_no_model_is_used(self):
        code, data, report = self.replay()
        self.assertEqual((code, data["kind"], data["model_calls"]), (0, "recorded replay", 0))
        self.assertEqual([r["status"] for r in data["trials"]], ["keep", "discard", "keep", "discard"])
        self.assertEqual(data["methods"]["replay"]["chosen"], 3)
        self.assertEqual(len(data["provenance"]["replay_files"]), 5)
        self.assertEqual(self.layouts, [])
        self.assertNotIn("Layout", report)

    def test_the_report_says_that_the_outputs_arrive_late(self):
        _, data, report = self.replay()
        self.assertEqual(data["outputs"]["original"], dict(
            slowest_path="input a[4] to a register", output_arrival_ns=None, registered_outputs=33, outputs=33))
        self.assertEqual(data["outputs"]["selected"], dict(
            slowest_path="a register to output p[31]", output_arrival_ns=5.03, registered_outputs=7, outputs=33))
        self.assertIn("| Latency, cycles | 1 | 1 |", report)
        self.assertIn("| Outputs straight from a register | 33 of 33 | 7 of 33 |", report)
        self.assertIn("26 of 33 output bits pass through logic", report)
        self.assertIn("arrives 5.03 ns after the clock edge", report)
        self.assertIn("`scripts/controls.py` measures a version", report)

    def test_the_warning_follows_the_netlist_and_not_the_name_of_the_proposal(self):
        self.late = False
        _, _, report = self.replay()
        self.assertNotIn("Output timing differs", report)

    def test_an_unreadable_netlist_is_not_taken_as_registered_outputs(self):
        out = self.folder / "alias"
        raw = out / "evaluations/mul16/x"
        raw.mkdir(parents=True)
        (raw / "log.txt").write_text("cut off")
        (raw / "netlist.v").write_text("  .Q(p[0])\n  assign p[31:1] = other;\n")
        found = search.outputs(out, dict(run_id="x", metrics={"tmin_ns": 5}))
        self.assertEqual((found["registered_outputs"], found["slowest_path"]), (None, None))

    def test_both_layouts_are_built_under_the_same_conditions_and_hashed(self):
        code, data, report = self.replay("--exhaustive", "--layout")
        self.assertEqual((code, self.layouts), (0, ["3", "original"]), self.errors)
        for key, folder in search.LAYOUTS.items():
            digest = benchmark.sha(self.out / folder / "verified.zip")
            self.assertEqual(data[key]["archive"]["sha256"], digest)
            self.assertIn(digest, report)
            self.assertIn(f"{folder}/verified.zip", report)
        self.assertTrue(data["checks"]["layouts_under_same_conditions"])
        for text in ("| Setup slack, ns | 2.1 | 2.1 |", "| LVS errors | 0 | 0 |", "synthesizes the RTL again",
                     "not a maximum speed", "Verilator input pairs checked · 4294967296"):
            self.assertIn(text, report)

    def test_a_failed_baseline_layout_fails_the_run_and_keeps_the_winner(self):
        self.broken = {"original": dict(slew_errors=3)}
        code, data, report = self.replay("--layout")
        self.assertEqual((code, data["state"]), (1, "complete"))
        self.assertEqual((data["checks"]["layout_passed"], data["checks"]["baseline_layout_passed"]), (True, False))
        self.assertTrue((self.out / "layout/verified.zip").is_file())
        self.assertFalse((self.out / "layout-baseline/verified.zip").exists())
        for text in ("| Result | FAILED | passed |", "| Slew violations | 3 | 0 |", "slew_errors=3",
                     "The rows above still stand"):
            self.assertIn(text, report)
        self.assertNotIn("Do not compare the rows", report)

    def test_a_layout_that_stops_with_an_error_keeps_the_other_one(self):
        def after(name, task):
            if name == "original":
                raise OSError(f"disk full in {self.out.resolve()}")

        self.after = after
        code, data, report = self.replay("--layout")
        self.assertEqual((code, data["state"], data["layout"]["passed"]), (1, "complete", True))
        self.assertIn("disk full in OUT", data["baseline_layout"]["error"])
        self.assertIn("disk full", report)

    def test_a_failed_winner_does_not_hide_the_baseline(self):
        self.broken = {"3": dict(setup_ns=-1)}
        code, data, report = self.replay("--layout")
        self.assertEqual((code, self.layouts), (1, ["3", "original"]))
        self.assertIn("| Result | passed | FAILED |", report)

    def test_an_interrupt_during_the_second_layout_keeps_the_first(self):
        def after(name, task):
            if name == "original":
                raise KeyboardInterrupt

        self.after = after
        code, data, report = self.replay("--layout")
        self.assertEqual((code, data["state"], data["layout"]["passed"]), (130, "stopped", True))
        self.assertIn("| Result | not run | passed |", report)

    def test_other_layout_conditions_or_a_changed_archive_are_flagged(self):
        def after(name, task):
            if name == "original":
                raw = next((self.out.resolve() / "layout-baseline/runs/mul16").iterdir())
                (raw / "layout.json").write_text('{"CLOCK_PERIOD": 21}')
                (self.out / "layout/verified.zip").write_bytes(b"changed")

        self.after = after
        code, data, _ = self.replay("--layout")
        self.assertEqual(code, 1)
        self.assertFalse(data["checks"]["layouts_under_same_conditions"])
        self.assertFalse(data["checks"]["layout_passed"])
        self.assertTrue(data["checks"]["baseline_layout_passed"])

    def test_a_layout_must_repeat_the_measurement_of_the_same_design(self):
        self.broken = {"3": dict(area_um2=1)}
        code, data, _ = self.replay("--layout")
        self.assertEqual((code, data["checks"]["layout_passed"]), (1, False))

    def test_changed_evidence_stops_the_layout(self):
        real = search.checks

        def tampered(file, text):
            def checks(data, files, script):
                run = data["trials"][2]["result"]["run_id"]
                (self.out.resolve() / file.format(run=run)).write_text(text)
                return real(data, files, script)
            return checks

        for index, (file, text, check) in enumerate((
            ("designs/replay-3.v", "module mul16; endmodule", "saved_inputs_match"),
            ("designs/original.v", "module mul16; endmodule", "saved_inputs_match"),
            ("evaluations/mul16/{run}/metrics.json", '{"adp": 1}', "raw_outputs_match"),
            ("evaluations/mul16/{run}/log.txt", "TB PASS\n", "raw_outputs_match"),
        )):
            with self.subTest(file=file, check=check):
                self.out = self.folder / f"tampered-{index}"
                with patch.object(search, "checks", side_effect=tampered(file, text)):
                    code, data, report = self.replay("--layout")
                self.assertEqual((code, data["checks"][check], self.layouts), (1, False, []))
                self.assertIn("Do not compare the rows", report)
                self.assertIn("Layout · requested, not run", report)

    def test_evidence_that_changes_during_the_layout_is_flagged(self):
        def after(name, task):
            for log in (self.out.resolve() / "evaluations/mul16").glob("*/log.txt"):
                log.write_text(log.read_text() + "more\n")

        self.after = after
        code, data, _ = self.replay("--layout")
        self.assertEqual((code, data["checks"]["raw_outputs_match"]), (1, False))

    def test_decisions_are_worked_out_again_from_the_measurements(self):
        _, data, _ = self.replay()
        data["trials"][1]["status"] = "keep"
        out = self.out.resolve()
        script = search.Script(search.RECORDED, recorded=True)
        self.assertFalse(search.captured(out, data, script)["decisions_recomputed"])
        data["trials"][1]["status"] = "discard"
        self.assertTrue(all(search.captured(out, data, script).values()))
        data["methods"]["replay"]["chosen"] = 1
        self.assertFalse(search.captured(out, data, script)["decisions_recomputed"])

    def test_only_the_recorded_files_count_as_the_recorded_replay(self):
        folder = self.folder / "proposals"
        shutil.copytree(search.RECORDED, folder)
        (folder / "2.v").write_text((folder / "2.v").read_text() + "// edited\n")
        (folder / "check.cpp").write_text("int main() {}\n")
        with patch.object(search, "RECORDED", folder):
            self.assertEqual(self.main("replay", "--recorded"), (1, None))
            self.assertIn("2.v is not the recorded proposal", self.errors)
        self.assertEqual(self.seen, [])


class CheckerTest(unittest.TestCase):
    def test_another_checker_is_refused_before_it_runs(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(search, "RECORDED", Path(folder)):
            (Path(folder) / "check.cpp").write_text("int main() {}")
            out = Path(folder) / "out"
            out.mkdir()
            with patch.object(subprocess, "run", side_effect=AssertionError("ran")), self.assertRaises(search.Problem):
                search.arithmetic(out, "image", "", 1)


class RevisionTest(unittest.TestCase):
    def test_an_archive_inside_another_repository_has_no_revision(self):
        for top, expected in ((cli.ROOT, "abc"), (cli.ROOT.parent, None)):
            said = {"--show-toplevel": f"{top}\n", "HEAD": "abc\n"}
            with self.subTest(top=top), patch.object(cli, "git", side_effect=lambda *args: said[args[-1]]):
                self.assertEqual(search.git("rev-parse", "HEAD"), expected)
        with patch.object(cli, "git", side_effect=subprocess.CalledProcessError(128, "git")):
            self.assertIsNone(search.git("rev-parse", "HEAD"))


class ImageTest(unittest.TestCase):
    def test_a_missing_image_stops_and_is_never_pulled(self):
        calls = []

        def run(command, **_):
            calls.append(command)
            return subprocess.CompletedProcess(command, 1, "", "")

        with patch.object(subprocess, "run", side_effect=run), self.assertRaises(search.Problem):
            search.docker_image()
        self.assertTrue(calls)
        self.assertTrue(all(c[:3] == ["docker", "image", "inspect"] for c in calls))


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class DesignTest(unittest.TestCase):
    def test_recorded_designs_pass_the_fixed_testbench(self):
        for index, latency in enumerate((2, 3, 1, 2), 1):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as folder:
                tb = ROOT / "tasks/digital/mul16/eval/tb.v"
                source = search.RECORDED / f"{index}.v"
                subprocess.run(["iverilog", "-g2012", "-s", "tb", "-o", "sim", tb, source], cwd=folder, check=True)
                said = subprocess.check_output(["vvp", "sim"], cwd=folder, text=True)
                self.assertIn("TB PASS", said.splitlines())
                self.assertIn(f"METRIC latency_cycles {latency}", said.splitlines())

    def test_every_width_and_the_replay_design_multiply_correctly(self):
        designs = {f"{w} bits": trials.multiplier(w) for w in search.WIDTHS}
        designs["replay"] = (search.REPLAY / "1-slices/mul16.v").read_text()
        for name, source in designs.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "mul16.v").write_text(source)
                tb = ROOT / "tasks/digital/mul16/eval/tb.v"
                subprocess.run(["iverilog", "-g2012", "-o", "sim", str(tb), "mul16.v"], cwd=folder, check=True)
                said = subprocess.check_output(["vvp", "sim"], cwd=folder, text=True)
                self.assertIn("TB PASS", said.splitlines())
                self.assertIn("METRIC latency_cycles 2", said)


if __name__ == "__main__":
    unittest.main()
