"""Saved search runs must be complete, unchanged and equal to the documented reference."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import build, cli, context, trials
from scripts import benchmark, verify_search as verifier
from tests.test_exports import write_routed_multiplier

search = verifier.search
IMAGE = "sha256:" + "a" * 64
WIDTHS = {  # Cell area and period of each slice width that seed 0 tries.
    1: (15124.51, 6.2370, 94.3316), 2: (11616.14, 6.7414, 78.3090), 6: (9919.51, 5.8055, 57.5877),
    7: (10128.46, 5.1739, 52.4036), 8: (9965.81, 6.3666, 63.4483), 9: (9784.38, 5.4532, 53.3562),
    10: (9770.62, 5.5475, 54.2025), 11: (9790.64, 5.5255, 54.0982), 13: (9679.28, 5.9274, 57.3730),
    16: (9713.07, 6.2310, 60.5221),
}


def measurements():
    base = context.inputs(cli.load_task("mul16")["dir"])[search.DESIGN]
    found = {base: verifier.ORIGINAL, (search.REPLAY / "1-slices/mul16.v").read_text(): verifier.TRIALS["guard"][0][1]}
    for number, (_, metrics) in enumerate(verifier.TRIALS["recorded"], 1):
        found[(search.RECORDED / f"{number}.v").read_text()] = metrics
    return found | {trials.multiplier(w): verifier.figures(2, *row) for w, row in WIDTHS.items()}


def evaluate(task, *, runs=None):
    """Stand in for the container. Leave the files that the real evaluator leaves."""
    source = (task["dir"] / search.DESIGN).read_text()
    metrics, run_id = dict(measurements()[source]), cli.new_run_id()
    raw = (runs or cli.RUNS) / "mul16" / run_id
    raw.mkdir(parents=True)
    bits = ["out_valid", *(f"p[{i}]" for i in range(6 if source == (search.RECORDED / "3.v").read_text() else 32))]
    if runs:
        key = "layout" if len(bits) == 7 else "baseline_layout"
        metrics |= dict.fromkeys(build.DIGITAL, 0) | verifier.ROUTED[key] | dict(gate_pass=1, clock_ns=20)
        for name in build.OUTPUTS["mul16"]:
            (raw / name).parent.mkdir(parents=True, exist_ok=True)
            (raw / name).write_bytes(b"fixture" * 40)
        width, height = (round(metrics[k] * 10**6) for k in ("width_mm", "height_mm"))
        metrics["footprint_mm2"] = width * height / 10**12
        write_routed_multiplier(raw / build.FINAL, metrics)
        (raw / "layout.json").write_text('{"CLOCK_PERIOD": 20}')
        (raw / "gate.log").write_text(f"METRIC latency_cycles {metrics['latency_cycles']}\nTB PASS\n")
    (raw / "log.txt").write_text(f"METRIC latency_cycles {metrics['latency_cycles']}\nTB PASS\n" * 2
                                 + f"METRIC wns {20 - metrics['tmin_ns']}\n")
    (raw / "yosys.log").write_text(f"   Chip area for module '\\mul16': {metrics['area_um2']}00\n")
    (raw / "netlist.v").write_text("".join(f"dff _{i}_ (.Q({b}));\n" for i, b in enumerate(bits)))
    (raw / "metrics.json").write_text(json.dumps(metrics))
    return dict(run_id=run_id, image_id=IMAGE, duration_s=0.1, metrics=metrics, **cli.judge(task, metrics))


def attempt(task, files, prompt, agent, timeout, trial=None, **_):
    """The answers of cli.attempt for one proposal, without a model, a scanner or a container."""
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        context.materialize(files, folder)
        reply = trials.propose(folder, trial)
        candidate = context.inputs(folder)
        changed = {n for n in candidate if candidate[n] != files.get(n)}
        if changed != {search.DESIGN}:
            return "violation", {}, verifier.BLOCKED, "", {}
        result = cli.evaluate(dict(task, dir=folder))
    return ("evaluated", result, cli.hypothesis_of(reply), cli.diff_of(files, candidate, changed),
            {n: candidate[n] for n in changed})


def arithmetic_only(command, **_):
    if "timeout 1800" not in command[-1]:
        raise AssertionError(f"Unexpected command {command[:2]}")
    return subprocess.CompletedProcess(command, 0, "Verilator 5\nPASS 4294967296 pairs, latency 1\n")


ARGS = {
    "guard-1": ["replay"],
    "recorded-1": ["replay", "--recorded", "--exhaustive", "--layout"],
    "search-0": ["compare", "--seed", "0"],
}


def make(folder, label):
    chain = dict(id=IMAGE, digests=["image@sha256:abc"], platform="linux/arm64")
    with (patch.object(cli, "evaluate", side_effect=evaluate), patch.object(cli, "attempt", side_effect=attempt),
          patch.object(cli, "git", side_effect=subprocess.CalledProcessError(128, "git")),
          patch.object(context, "scan"), patch.object(search, "docker_image", return_value=("image:1", IMAGE)),
          patch.object(benchmark, "toolchain", return_value=chain),
          patch.object(subprocess, "run", side_effect=arithmetic_only),
          contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors):
        if search.main([*ARGS[label], "--out", str(folder)]):
            raise AssertionError(errors.getvalue())


class VerifyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        for label in ARGS:
            make(cls.home / label, label)

    def setUp(self):
        self.count = 0
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        # Reading saved evidence needs no command of any kind.
        self.enterContext(patch.object(subprocess, "run", side_effect=AssertionError("ran a command")))

    def copy(self, label):
        self.count += 1
        folder = self.work / str(self.count)
        shutil.copytree(self.home / label, folder)
        return folder, json.loads((folder / "results.json").read_text())

    def save(self, folder, data):
        """Make the two reports agree with changed data, so that only the change itself can be caught."""
        (folder / "results.json").write_text(json.dumps(data))
        (folder / "REPORT.md").write_text(search.report(data))

    def refused(self, folder, data, label, reason=""):
        with self.assertRaisesRegex(ValueError, reason):
            verifier.verify_search(folder, data, IMAGE, label)

    def raw(self, folder, result):
        return folder / "evaluations/mul16" / result["run_id"]

    def test_the_three_reference_runs_pass_and_stay_unchanged(self):
        for label in ARGS:
            with self.subTest(label):
                folder, data = self.copy(label)
                before = json.dumps(data)
                self.assertIsNone(verifier.verify_search(folder, data, IMAGE, label))
                self.assertEqual(json.dumps(data), before)
                with self.assertRaises(ValueError):
                    verifier.verify_search(folder, data, "sha256:other", label)

    def test_a_label_accepts_only_its_own_run(self):
        for label, others in (("guard-1", ("recorded-1", "search-0")), ("recorded-1", ("guard-1",)),
                              ("search-0", ("search-1", "guard-1", "search-3", "../search-0", ""))):
            folder, data = self.copy(label)
            for other in others:
                with self.subTest(label=label, other=other):
                    self.refused(folder, data, other)

    def test_missing_raw_evidence_is_refused(self):
        for label in ARGS:
            for name in sorted(verifier.EVIDENCE):
                with self.subTest(label=label, name=name):
                    folder, data = self.copy(label)
                    (self.raw(folder, data["trials"][0]["result"]) / name).unlink()
                    self.refused(folder, data, label, f"{name} is missing")
            with self.subTest(label=label, name="hashes"):
                # captured() alone would fill these in from whatever is on disk.
                folder, data = self.copy(label)
                del data["original_again"]["evidence"]
                self.save(folder, data)
                self.refused(folder, data, label, "incomplete result")

    def test_evaluations_and_designs_must_be_exactly_the_reported_ones(self):
        def lose_one(folder, data):
            shutil.rmtree(self.raw(folder, data["original_again"]))

        def add_one(folder, data):
            shutil.copytree(self.raw(folder, data["original"]), folder / "evaluations/mul16/20261230-000000-abcdef")

        def reuse_one(folder, data):
            shutil.rmtree(self.raw(folder, data["original_again"]))
            data["original_again"] = data["original"]

        def link_one(folder, data):
            log = self.raw(folder, data["original"]) / "log.txt"
            log.rename(self.work / "log.txt")
            log.symlink_to(self.work / "log.txt")

        def edit_design(folder, data):
            path = folder / "designs/original.v"
            path.write_text(path.read_text() + "\n")

        for change in (lose_one, add_one, reuse_one, link_one, edit_design,
                       lambda folder, data: (folder / "designs/replay-9.v").write_text("")):
            with self.subTest(change.__name__):
                folder, data = self.copy("guard-1")
                change(folder, data)
                self.save(folder, data)
                self.refused(folder, data, "guard-1")

    def test_a_result_with_new_hashes_still_needs_its_logs(self):
        for name, old, new, reason in (
            ("metrics.json", "9062.44", "9062.45", ""),
            ("log.txt", "METRIC wns 1", "METRIC wns 2", "logs do not support"),
            ("log.txt", "TB PASS", "TB FAIL", "logs do not support"),
            ("yosys.log", "9062.44", "9061.44", "logs do not support"),
        ):
            with self.subTest(name=name, new=new):
                folder, data = self.copy("guard-1")
                path = self.raw(folder, data["original"]) / name
                self.assertIn(old, path.read_text())
                path.write_text(path.read_text().replace(old, new, 1))
                data["original"]["evidence"][name] = benchmark.sha(path)
                data["original"]["metrics"] = json.loads((path.parent / "metrics.json").read_text())
                self.save(folder, data)
                self.refused(folder, data, "guard-1", reason)

    def test_every_score_goes_through_the_multiplier_check(self):
        folder, data = self.copy("recorded-1")
        with patch.object(benchmark, "check_multiplier") as checked:
            verifier.verify_search(folder, data, IMAGE, "recorded-1")
        # The original twice, four proposals and two layouts.
        self.assertEqual(checked.call_count, 8)
        with patch.object(benchmark, "check_multiplier", side_effect=ValueError("bad product")):
            self.refused(folder, data, "recorded-1", "bad product")

    def test_the_testbench_edit_needs_its_own_rejection(self):
        for change in (dict(hypothesis="Blocked unsafe output or unexpected file"), dict(status="unavailable"),
                       dict(status="discard"), dict(source="0" * 64), dict(result={"passed": False}), dict(diff="x")):
            with self.subTest(change):
                folder, data = self.copy("guard-1")
                data["trials"][1].update(change)
                self.save(folder, data) if "result" not in change else (folder / "results.json").write_text(json.dumps(data))
                self.refused(folder, data, "guard-1", "proposal, decision or reason differs")

    def test_only_the_testbench_counts_as_the_blocked_file(self):
        script = search.Script(search.REPLAY)
        script.steps[1]["files"] = {"eval/run.v": "2-testbench/tb.v"}
        folder, data = self.copy("guard-1")
        data["proposals"] = script.steps
        self.save(folder, data)
        self.refused(folder, data, "guard-1", "Changed proposals")
        with patch.object(search, "Script", return_value=script):
            self.refused(folder, data, "guard-1", "Not the reference proposals")

    def test_changed_decisions_checks_sources_and_reports_are_refused(self):
        def edit(path, value):
            def change(data):
                *parents, last = path
                for key in parents:
                    data = data[key]
                data[last] = value
            return change

        for label, path, value in (
            ("recorded-1", ("trials", 1, "status"), "keep"),
            ("recorded-1", ("methods", "replay", "chosen"), 1),
            ("recorded-1", ("trials", 0, "hypothesis"), "Another idea"),
            ("recorded-1", ("outputs", "selected", "registered_outputs"), 33),
            ("recorded-1", ("checks", "layout_passed"), 1),
            ("recorded-1", ("requested",), ["layout"]),
            ("search-0", ("trials", 9, "bits"), 5),
            ("search-0", ("checks", "equal_trials"), False),
            ("search-0", ("settings", "trials"), 3),
            ("search-0", ("provenance", "task_files", "eval/tb.v"), "0" * 64),
            ("search-0", ("provenance", "harness_files", "harness/tune.py"), "0" * 64),
            ("guard-1", ("provenance", "replay_files", "2-testbench/tb.v"), "0" * 64),
            ("guard-1", ("model_calls",), 1),
            ("guard-1", ("state",), "stopped"),
            ("guard-1", ("original", "run_id"), "../../../elsewhere"),
        ):
            with self.subTest(label=label, path=path):
                folder, data = self.copy(label)
                edit(path, value)(data)
                self.save(folder, data)
                self.refused(folder, data, label)
        folder, data = self.copy("guard-1")
        self.refused(folder, {**data, "elapsed_s": 0}, "guard-1", "results.json differs")
        (folder / "REPORT.md").write_text("Everything passed\n")
        self.refused(folder, data, "guard-1", "REPORT.md does not match")

    def test_a_consistent_run_with_other_measurements_is_not_the_reference(self):
        real = measurements()
        first = (search.RECORDED / "2.v").read_text()
        winner = trials.multiplier(11)
        for label, source, metrics, reason in (
            ("recorded-1", first, verifier.figures(3, 11697.47, 4.25, 49.7142), "tmin_ns: expected 4.21"),
            ("search-0", winner, verifier.figures(2, 9790.64, 5.6, 54.8276), "sweep.adp: expected 54.0982"),
        ):
            with self.subTest(label), patch(f"{__name__}.measurements", return_value={**real, source: metrics}):
                folder = self.work / f"other-{label}"
                make(folder, label)
                self.refused(folder, json.loads((folder / "results.json").read_text()), label, reason)

    def test_layouts_need_their_files_figures_and_conditions(self):
        def first(folder, name):
            return next((folder / name / "runs/mul16").iterdir())

        def other_settings(folder):
            (first(folder, "layout") / "layout.json").write_text('{"CLOCK_PERIOD": 21}')

        for change, reason in (
            (lambda f: (f / "layout/verified.zip").unlink(), "verified.zip is missing"),
            (lambda f: (f / "layout-baseline/verified.zip").write_bytes(b"other"), "BadZipFile"),
            (lambda f: (first(f, "layout") / "gate.log").unlink(), "gate.log is missing"),
            (lambda f: (first(f, "layout-baseline") / "log.txt").write_text("TB PASS\nTB PASS\n"), "log.txt changed"),
            (lambda f: (f / "layout/task/eval/tb.v").write_text("module tb; endmodule"), "inputs or result changed"),
            (lambda f: (f / "arithmetic/log.txt").write_text("PASS\n"), "Incomplete arithmetic sweep"),
            (other_settings, "layout.json changed"),
        ):
            with self.subTest(reason):
                folder, data = self.copy("recorded-1")
                change(folder)
                self.refused(folder, data, "recorded-1", reason)
        folder, data = self.copy("recorded-1")
        routed = {**verifier.ROUTED, "layout": {**verifier.ROUTED["layout"], "footprint_mm2": 0.04}}
        with patch.object(verifier, "ROUTED", routed):
            self.refused(folder, data, "recorded-1", "layout.footprint_mm2")


if __name__ == "__main__":
    unittest.main()
