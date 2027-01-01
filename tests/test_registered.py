"""The registered study keeps its two failed layouts, and its offline check refuses anything but the recorded outcome."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import build, cli
from scripts import benchmark, registered
from tests.test_exports import write_routed_multiplier

IMAGE = "sha256:" + "a" * 64
FINAL = build.FINAL
STOPPED = "One or more deferred errors were encountered:\nSetup violations found in the following corners:\n* max_ss_100C_1v60\n"
PASS = "Verilator 5\nPASS 4294967296 pairs, latency 1\n"


def chain():
    known = registered.reference()
    return dict(tag="image:1", id=IMAGE, digests=[known["image"]], platform=known["platform"])


def evaluate(task, *, runs=None):
    """Stand in for the container. Leave the files that the real evaluator and layout tools leave."""
    source, routed = task["dir"] / registered.DESIGN, "implementation" in task
    digest = benchmark.sha(source)
    name = next((n for n, known in registered.CANDIDATES.items() if known == digest), "baseline")
    metrics, run_id = dict(registered.EXPECTED[name][routed]), cli.new_run_id()
    raw = runs / registered.TASK / run_id

    def save(path, text):
        (raw / path).parent.mkdir(parents=True, exist_ok=True)
        (raw / path).write_text(text)

    gate = f"METRIC latency_cycles {metrics['latency_cycles']}\nTB PASS\n"
    log = gate * 2 + f"METRIC wns {20 - metrics['tmin_ns']}\n"
    if routed:
        for path in build.OUTPUTS[registered.TASK]:
            save(path, "fixture" * 40)
        width, height = (round(metrics[k] * 10**6) for k in ("width_mm", "height_mm"))
        metrics["footprint_mm2"] = width * height / 10**12
        write_routed_multiplier(raw / FINAL, metrics)
        save("layout.json", json.dumps({"CLOCK_PERIOD": 20, "FP_CORE_UTIL": 40}))
        save("gate.log", gate)
        log += STOPPED if metrics["flow_errors"] else "Flow complete.\n"
    save("log.txt", log)
    save("yosys.log", f"   Chip area for module '\\mul16': {metrics['area_um2']}00\n")
    pins = ["out_valid", *(f"p[{i}]" for i in range(32))]
    save("netlist.v", "".join(f"sky130_fd_sc_hd__dfxtp_1 _{i}_ (.CLK(clk), .Q({p}));\n" for i, p in enumerate(pins)))
    save("metrics.json", json.dumps(metrics))
    result = dict(run_id=run_id, image_id=IMAGE, duration_s=0.1, metrics=metrics, **cli.judge(task, metrics))
    return result if result["passed"] else dict(result, log_tail=log)


def make(folder, *, evaluator=evaluate, sweep=PASS):
    """Run the command itself with the stand-in tools. Return its exit code and what it printed as an error."""
    def arithmetic_only(command, **_):
        if "timeout 1800" not in command[-1]:
            raise AssertionError(f"Unexpected command {command[:2]}")
        return subprocess.CompletedProcess(command, int(sweep != PASS), sweep)

    with (patch.object(cli, "evaluate", side_effect=evaluator), patch.object(benchmark, "toolchain", return_value=chain()),
          patch.object(subprocess, "run", side_effect=arithmetic_only),
          contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors):
        return registered.main(["--out", str(folder)]), errors.getvalue()


def read(folder):
    return json.loads((folder / "results.json").read_text())


class RegisteredTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve() / "study"
        code, errors = make(cls.home)
        if code:
            raise AssertionError(errors)

    def setUp(self):
        self.count = 0
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def copy(self):
        self.count += 1
        folder = self.work / str(self.count)
        shutil.copytree(self.home, folder)
        return folder, read(folder)

    def save(self, folder, data):
        """Make both reports agree with changed data, so that only the change itself can be caught."""
        (folder / "results.json").write_text(json.dumps(data))
        (folder / "REPORT.md").write_text(registered.report(data))

    def refused(self, folder, data, reason=""):
        # Reading saved evidence needs no command of any kind.
        with (patch.object(subprocess, "run", side_effect=AssertionError("ran a command")),
              self.assertRaisesRegex(ValueError, reason)):
            registered.verify_registered(folder, data, IMAGE)

    def raw(self, folder, name, data, key="layout"):
        home = folder / (f"layout-{name}" if key == "layout" else name)
        return home / "runs/mul16" / data["cases"][name][key]["run_id"]

    def rehash(self, folder, name, data, key="layout"):
        """What a careful editor would do after changing a raw file: update every hash that covers it."""
        run, raw = data["cases"][name][key], self.raw(folder, name, data, key)
        run["evidence"] = {n: benchmark.sha(raw / n) for n in run["evidence"]}
        if key == "layout":
            data["cases"][name]["exports"] = registered.exports(raw)
        saved = {k: v for k, v in run.items() if k != "archive"}
        (raw.parents[2] / "result.json").write_text(json.dumps(saved))
        self.save(folder, data)

    def test_the_whole_study_is_kept_and_verified_offline(self):
        folder, data = self.copy()
        before = json.dumps(data)
        with patch.object(subprocess, "run", side_effect=AssertionError("ran a command")):
            self.assertIsNone(registered.verify_registered(folder, data, IMAGE))
        self.assertEqual(json.dumps(data), before)
        self.assertEqual(list(data["cases"]), ["baseline", "1", "2", "3", "4"])
        self.assertEqual({n: r["layout"]["passed"] for n, r in data["cases"].items()},
                         {"baseline": True, "1": False, "2": False, "3": True, "4": True})
        self.assertEqual(data["chosen"], "3")
        self.assertTrue(all(data["checks"].values()))
        for name in registered.NAMES:
            self.assertEqual((folder / f"layout-{name}/verified.zip").exists(), name not in registered.REJECTED)
        text = (folder / "REPORT.md").read_text()
        for part in ("Second round", "earlier results", "setup_ns=-1.3488 violates min 0", "slew_errors=4 violates max 0",
                     "Design 2 has a lower ADP, 36.6143, but its layout was rejected", "4294967296"):
            self.assertIn(part, text)
        with self.assertRaisesRegex(ValueError, "Another tool image"):
            registered.verify_registered(folder, data, "sha256:" + "b" * 64)

    def test_only_the_design_differs_and_every_source_is_pinned(self):
        found = registered.cases()
        self.assertEqual(tuple(found), registered.NAMES)
        for files in found.values():
            self.assertEqual({**files, registered.DESIGN: ""}, {**found["baseline"], registered.DESIGN: ""})
        copy = self.work / "registered"
        shutil.copytree(registered.SOURCES, copy)
        with patch.object(registered, "SOURCES", copy):
            self.assertEqual(registered.cases(), found)
            (copy / "2.v").write_text((copy / "2.v").read_text() + "\n")
            with self.assertRaisesRegex(ValueError, "registered/2.v"):
                registered.cases()
            (copy / "2.v").rename(self.work / "elsewhere.v")
            (copy / "2.v").symlink_to(self.work / "elsewhere.v")
            with self.assertRaisesRegex(ValueError, "missing or a link"):
                registered.cases()

    def test_the_rule_takes_the_lowest_eligible_score_and_the_earlier_of_two_equals(self):
        def row(score, *, passed=True, routed=True, count=33, cycles=1):
            return dict(registered=count, result=dict(score=score, passed=passed),
                        layout=dict(passed=routed, metrics=dict(latency_cycles=cycles)))

        base = {"baseline": row(60)}
        for found, expected in (
            ({"1": row(50), "2": row(40), "3": row(45)}, "2"),
            ({"1": row(50), "2": row(40), "3": row(40)}, "2"),
            ({"1": row(50), "2": row(40, routed=False)}, "1"),
            ({"1": row(50), "2": row(40, count=7)}, "1"),
            ({"1": row(50), "2": row(40, cycles=2)}, "1"),
            ({"1": row(50), "2": row(None, passed=False)}, "1"),
            ({"1": row(60), "2": row(61)}, None),
        ):
            with self.subTest(found=found):
                self.assertEqual(registered.choose(base | found), expected)

    def test_missing_changed_or_linked_raw_files_are_refused(self):
        for name, key, path in (
            ("1", "result", "netlist.v"), ("2", "result", "yosys.log"), ("1", "layout", "log.txt"),
            ("1", "layout", "layout.json"), ("2", "layout", "gate.log"), ("1", "layout", FINAL + "metrics.json"),
            ("2", "layout", FINAL + "gds/mul16.gds"), ("3", "layout", FINAL + "spef/max/mul16.max.spef"),
        ):
            for change in ("lose", "edit", "link", "loop"):
                with self.subTest(name=name, path=path, change=change):
                    folder, data = self.copy()
                    file = self.raw(folder, name, data, key) / path
                    if change == "edit":
                        file.write_text(file.read_text() + "\n")
                    else:
                        file.rename(self.work / "moved")
                        if change != "lose":
                            file.symlink_to(self.work / "moved" if change == "link" else file)
                    self.refused(folder, data)

    def test_unreported_files_are_refused(self):
        def rejected_zip(folder, data):
            shutil.copyfile(folder / "layout-3/verified.zip", folder / "layout-1/verified.zip")

        def reported_zip(folder, data):
            rejected_zip(folder, data)
            data["cases"]["1"]["layout"]["archive"] = data["cases"]["3"]["layout"]["archive"]
            self.save(folder, data)

        def zip_before_layout(folder, data):
            shutil.copyfile(folder / "layout-3/verified.zip", folder / "3/verified.zip")
            data["cases"]["3"]["result"]["archive"] = data["cases"]["3"]["layout"]["archive"]
            self.save(folder, data)

        def extra_hash(folder, data):
            data["cases"]["2"]["result"]["evidence"]["sim"] = "0" * 64
            (folder / "2/result.json").write_text(json.dumps(data["cases"]["2"]["result"]))
            self.save(folder, data)

        def second_run(folder, data):
            shutil.copytree(self.raw(folder, "2", data), folder / "layout-2/runs/mul16/20261230-000000-abcdef")

        for change in (rejected_zip, reported_zip, zip_before_layout, extra_hash, second_run,
                       lambda folder, _: (folder / "layout-1/runs/ota").mkdir(), lambda folder, _: (folder / "5").mkdir(),
                       lambda folder, _: (folder / "arithmetic/other.log").write_text(""),
                       lambda folder, _: shutil.rmtree(folder / "layout-2")):
            with self.subTest(change.__name__):
                folder, data = self.copy()
                change(folder, data)
                self.refused(folder, data)

    def test_edited_evidence_with_new_hashes_still_disagrees(self):
        """Each edit leaves every hash consistent. Another file must contradict it."""
        for name, path, old, new, reason in (
            ("1", FINAL + "metrics.json", "-1.3488", "-0.5", "final layout report"),
            ("2", FINAL + "metrics.json", '"design__max_slew_violation__count": 4', '"design__max_slew_violation__count": 0',
             "final layout report"),
            ("1", FINAL + "def/mul16.def", "179645", "179646", "another size"),
            ("1", FINAL + "def/mul16.def", "MICRONS 1000", "MICRONS 2000", "no layout outline"),
            ("1", FINAL + "def/mul16.def", "DIEAREA", "DIEAREA ( 0 0 ) ( 9 9 ) ;\nDIEAREA", "no layout outline"),
            ("2", "log.txt", "Flow complete.", "deferred errors were encountered:\nLVS", "stopped for another reason"),
            ("1", "log.txt", STOPPED, "Killed\n", "stopped for another reason"),
            ("1", "log.txt", "Setup violations", "Hold violations", "stopped for another reason"),
            ("2", "log.txt", "Flow complete.\n", STOPPED, "stopped for another reason"),
            ("2", "gate.log", "TB PASS", "TB FAIL", "routed simulation"),
            ("2", "layout.json", '"FP_CORE_UTIL": 40', '"FP_CORE_UTIL": 30', "Layout settings differ"),
            ("2", "layout.json", '"CLOCK_PERIOD": 20', '"CLOCK_PERIOD": 25', "layout clock"),
            ("2", "netlist.v", "_0_", "_other_", "another design"),
        ):
            with self.subTest(name=name, path=path, new=new):
                folder, data = self.copy()
                file = self.raw(folder, name, data) / path
                text = file.read_text()
                self.assertEqual(text.count(old), 1)
                file.write_text(text.replace(old, new))
                self.rehash(folder, name, data)
                self.refused(folder, data, reason)

    def test_the_output_count_comes_from_the_netlist(self):
        folder, data = self.copy()
        file = self.raw(folder, "4", data, "result") / "netlist.v"
        file.write_text(file.read_text().replace("p[31]", "inner"))
        self.rehash(folder, "4", data, "result")
        self.refused(folder, data, "33 directly registered")
        data["cases"]["4"]["registered"] = 32
        self.save(folder, data)
        self.refused(folder, data, "33 directly registered")

    def test_a_consistent_study_with_another_outcome_is_kept_but_refused(self):
        """The evaluator itself reports something else. The run fails and still keeps all ten evaluations."""
        def other(name, **changes):
            before, after = registered.EXPECTED[name]
            shared = {k: v for k, v in changes.items() if k in before}
            return {**registered.EXPECTED, name: ({**before, **shared}, {**after, **changes})}

        real = registered.EXPECTED
        # Within every tolerance, but the layout run measured something else than the evaluation before it.
        before, after = real["4"]
        apart = {**real, "4": (before, {**after, "area_um2": 7718.4, "adp": round(7718.4 * after["tmin_ns"] / 1000, 4)})}
        for number, (measured, reason) in enumerate((
            (other("1", setup_ns=0.4, flow_errors=0), "layout-1: expected .* got a pass"),
            (other("1", slew_errors=2), "layout-1: expected"),
            (other("2", slew_errors=0, cap_errors=1), "layout-2: expected"),
            (other("2", slew_errors=5), "2 layout.slew_errors: expected 4, got 5"),
            (other("3", setup_ns=-0.1, flow_errors=1), "layout-3: expected a pass"),
            (other("4", area_um2=7000.0, adp=40.0568), "4 result.area_um2"),
            (other("baseline", hold_ns=2.0), "baseline layout.hold_ns"),
            (apart, "layout-4: another design"),
        )):
            with self.subTest(reason=reason):
                folder = self.work / f"other-{number}"

                def evaluator(task, *, runs=None, measured=measured):
                    with patch.object(registered, "EXPECTED", measured):
                        return evaluate(task, runs=runs)

                code, errors = make(folder, evaluator=evaluator)
                self.assertEqual(code, 1)
                self.assertRegex(errors, reason)
                data = read(folder)
                self.assertEqual(data["state"], "FAILED")
                self.assertEqual([n for n, row in data["cases"].items() if "layout" in row], list(registered.NAMES))
                self.assertIn("**FAILED**", (folder / "REPORT.md").read_text())
        self.assertIs(registered.EXPECTED, real)

    def test_a_failed_sweep_voids_the_study(self):
        folder = self.work / "sweep"
        code, _ = make(folder, sweep="Verilator 5\nMismatch at cycle 7\n")
        data = read(folder)
        self.assertEqual((code, data["state"], data["chosen"]), (1, "FAILED", "3"))
        self.assertIs(data["checks"]["all_products_correct"], False)
        self.refused(folder, data)
        for name, text in (("log.txt", "PASS\n"), ("mul16.v", "module mul16; endmodule\n"), ("check.cpp", "int main() {}\n")):
            with self.subTest(name):
                folder, data = self.copy()
                (folder / "arithmetic" / name).write_text(text)
                self.refused(folder, data, "arithmetic sweep")

    def test_a_crashed_evaluation_does_not_stop_the_others(self):
        def evaluator(task, *, runs=None):
            if benchmark.sha(task["dir"] / registered.DESIGN) != registered.CANDIDATES["2"]:
                return evaluate(task, runs=runs)
            run_id = cli.new_run_id()
            raw = runs / registered.TASK / run_id
            raw.mkdir(parents=True)
            (raw / "log.txt").write_text("Killed\n")
            return dict(run_id=run_id, image_id=IMAGE, duration_s=0.1, metrics={}, **cli.invalid_result("evaluator exited"))

        folder = self.work / "crashed"
        self.assertEqual(make(folder, evaluator=evaluator)[0], 1)
        data = read(folder)
        self.assertEqual((data["state"], data["chosen"], data["cases"]["2"]["registered"]), ("FAILED", "3", 0))
        self.assertTrue(data["cases"]["4"]["layout"]["passed"])
        self.assertIn("| 2 | 0 | — | — | — | — | — | **rejected** · evaluator exited |", (folder / "REPORT.md").read_text())

    def test_changed_reports_labels_and_decisions_are_refused(self):
        def edit(*path, value):
            def change(data):
                *parents, last = path
                for key in parents:
                    data = data[key]
                data[last] = value
            return change

        for change, reason in (
            (edit("chosen", value="4"), "chose another design"),
            (edit("chosen", value="2"), "chose another design"),
            (edit("study", value="First round"), "another study"),
            (edit("rule", value="Lowest ADP"), "another study"),
            (edit("model_calls", value=1), "Incomplete study"),
            (edit("state", value="FAILED"), "Incomplete study"),
            (edit("silico", value="0.0.1"), "Incomplete study"),
            (edit("toolchain", "digests", value=[]), "Another tool image"),
            (edit("toolchain", "platform", value="linux/amd64"), "Another tool image"),
            (edit("sources", "tasks/digital/mul16/eval/tb.v", value="0" * 64), "Sources have changed"),
            (edit("checks", "all_products_correct", value=1), "Checks differ"),
            (edit("note", value="x"), "Incomplete study"),
            (edit("cases", "4", "source", value="0" * 64), "incomplete case"),
            (edit("cases", "4", "registered", value=32), "33 directly registered"),
            (lambda data: data["cases"]["2"]["exports"].pop("gate.log"), "incomplete list of layout files"),
            (edit("cases", "2", "layout", "failed", value=[]), "result changed"),
            (edit("cases", "3", "layout", "archive", "gds_sha256", value="0" * 64), "verified.zip changed"),
            (edit("cases", "2", "layout", "run_id", value="../../../elsewhere"), "Invalid run ID"),
            (lambda data: data["cases"].pop("2"), "another study"),
            (lambda data: data["cases"]["1"].pop("exports"), "incomplete case"),
        ):
            with self.subTest(reason=reason):
                folder, data = self.copy()
                change(data)
                self.save(folder, data)
                self.refused(folder, data, reason)
        folder, data = self.copy()
        self.refused(folder, {**data, "seconds": -1}, "results.json differs")
        (folder / "REPORT.md").write_text("All five layouts passed\n")
        self.refused(folder, data, "REPORT.md does not match")
        link = self.work / "link"
        link.symlink_to(self.home)
        self.refused(link, read(self.home), "folder is a link")

    def test_another_image_or_an_existing_folder_starts_nothing(self):
        known = chain()
        for other in (dict(known, digests=["image@sha256:other"]), dict(known, platform="linux/amd64")):
            with (patch.object(benchmark, "toolchain", return_value=other), patch.object(cli, "evaluate") as evaluator,
                  contextlib.redirect_stderr(io.StringIO()) as errors):
                self.count += 1
                self.assertEqual(registered.main(["--out", str(self.work / f"image-{self.count}")]), 1)
            evaluator.assert_not_called()
            self.assertIn("This study needs", errors.getvalue())
        with patch.object(benchmark, "toolchain") as tools, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(registered.main(["--out", str(self.home)]), 1)
            with self.assertRaises(SystemExit):
                registered.main(["--out", str(registered.ROOT / "docs/registered")])
        tools.assert_not_called()
        self.assertFalse((registered.ROOT / "docs/registered").exists())


if __name__ == "__main__":
    unittest.main()
