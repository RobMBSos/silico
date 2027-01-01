"""Small manufactured reports exercise the release gates without running Docker."""

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import build, cli, context
from scripts import benchmark
from tests.test_exports import write_routed_multiplier
from tests.test_verify_ota import write_evidence


class BenchmarkTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.out = self.root / "experiment"
        self.ref = json.loads(benchmark.REFERENCE.read_text())
        self.image = dict(id="sha256:" + "a" * 64, digests=[self.ref["image"]], platform=self.ref["platform"])
        self.enterContext(patch.object(benchmark, "toolchain", return_value=self.image))
        self.enterContext(patch.object(cli, "evaluate", side_effect=self.evaluate))
        self.enterContext(patch.object(cli.providers, "invoke", side_effect=AssertionError("model called")))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.count = 0
        self.edit = lambda m: None

    def evaluate(self, task, *, runs):
        self.count += 1
        self.assertTrue(runs.is_relative_to(self.out))
        self.assertEqual(task["image_id"], self.image["id"])
        name = task["name"]
        files = context.inputs(task["dir"])
        design = context.digest({k: v for k, v in files.items() if k.startswith("design/")})
        expected = next(row["metrics"] for row in self.ref[name] if row["design"] == design)
        metrics = copy.deepcopy(expected)
        run_id = cli.new_run_id()
        work = runs / name / run_id
        work.mkdir(parents=True)
        if task.get("implementation"):
            if name == "ota" and design != self.ref["ota"][4]["design"]:
                i = next(i for i, t in enumerate(self.ref["ota"]) if t["design"] == design)
                metrics["pre_layout"] = {k: metrics[k] for k in ("corners", *benchmark.WORST)}
                metrics.update(copy.deepcopy(self.ref["ota_comparisons"][str(i)]))
            else:
                metrics.update(copy.deepcopy(self.ref["layout"][name]))
            for filename in build.OUTPUTS[name]:
                path = work / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture" * 40)
        self.edit(metrics)
        (work / "metrics.json").write_text(json.dumps(metrics))
        log = ""
        if name == "mul16":
            (work / "yosys.log").write_text(f"Chip area for module 'mul16': {metrics['area_um2']}\n")
            (work / "netlist.v").write_text("module mul16; endmodule\n")
            simulated = f"METRIC latency_cycles {metrics['latency_cycles']}\nTB PASS\n"
            log = simulated * 2 + f"METRIC wns {20 - metrics['tmin_ns']}\n"
            if task.get("implementation"):
                width, height = (round(metrics[k] * 10**6) for k in ("width_mm", "height_mm"))
                metrics["footprint_mm2"] = width * height / 10**12
                write_routed_multiplier(work / build.FINAL, metrics)
                (work / "layout.json").write_text('{"CLOCK_PERIOD":20}')
                (work / "gate.log").write_text(simulated)
        if name == "ota":
            write_evidence(work, files, metrics)
        else:
            (work / "log.txt").write_text(log)
        return dict(run_id=run_id, duration_s=1, metrics=metrics, image_id=self.image["id"], **cli.judge(task, metrics))

    def run_it(self, *args):
        return benchmark.main(["--out", str(self.out), *args])

    def check(self):
        return benchmark.main(["--verify", str(self.out)])

    def test_both_recipes_and_all_layout_outputs_can_be_verified_offline(self):
        self.assertEqual(self.run_it("--layout", "--repeat", "2", "--require-reference"), 0, self.errors.getvalue())
        report = json.loads((self.out / "report.json").read_text())
        self.assertEqual(len(report["runs"]), 4)
        self.assertEqual(self.count, 24)
        for row in report["runs"]:
            self.assertEqual(row["selected"], 4)
            self.assertEqual(len(row["layout"]["archive"]["gds_sha256"]), 64)
            self.assertEqual(row["trials"][-1]["status"], "keep")
        with patch.object(benchmark, "toolchain", side_effect=AssertionError("called Docker")):
            self.assertEqual(self.check(), 0)
        self.assertEqual(self.count, 24)
        (self.out / "run-2/ota/layout/verified.zip").write_bytes(b"missing")
        self.assertEqual(self.check(), 1)

    def test_all_ota_layouts_retain_the_preselected_winner_and_recheck_each_drawing(self):
        self.assertEqual(self.run_it("--task", "ota", "--all-ota-layouts", "--require-reference"), 0, self.errors.getvalue())
        self.assertEqual(self.count, 10)
        report = json.loads((self.out / "report.json").read_text())
        run = report["runs"][0]
        self.assertEqual(run["selected"], 4)
        self.assertEqual(set(run["comparisons"]), {"0", "1", "2", "3"})
        self.assertGreater(run["comparisons"]["3"]["metrics"]["fom"], run["comparisons"]["2"]["metrics"]["fom"])
        self.assertEqual(run["trials"][3]["status"], "discard")
        self.assertIn("1189.5", (self.out / "report.md").read_text())
        self.assertEqual(self.check(), 0)
        ref = self.ref
        bad = copy.deepcopy(report)
        bad["runs"][0]["comparisons"].pop("2")
        with self.assertRaisesRegex(ValueError, "comparison"):
            benchmark.verify(self.out, bad, ref)
        bad = copy.deepcopy(report)
        bad["runs"][0]["comparisons"]["1"] = run["layout"]
        with self.assertRaises(ValueError):
            benchmark.verify(self.out, bad, ref)
        path = self.out / "run-1/ota/layout-0/runs/ota" / run["comparisons"]["0"]["run_id"] / "ota.gds"
        path.write_bytes(b"edited")
        self.assertEqual(self.check(), 1)

    def test_invalid_claims_and_changed_evidence(self):
        self.assertEqual(self.run_it("--task", "mul16"), 0)
        file = self.out / "report.json"
        original = json.loads(file.read_text())
        variants = [
            lambda d: d.update(repetitions=2),
            lambda d: d["runs"][0].update(selected=2),
            lambda d: d["runs"][0]["trials"][1].update(score=0),
            lambda d: d["runs"][0]["trials"][3].update(status="discard"),
            lambda d: d["runs"][0]["trials"][4].update(run_id="../elsewhere"),
            lambda d: d["runs"][0]["trials"].pop(),
            lambda d: d.update(state="running"),
            lambda d: d.update(seeds={}),
            lambda d: d.update(relative_tolerance=1),
            lambda d: d["runs"][0].update(constraints=[]),
            lambda d: d["runs"][0].update(evaluator="changed"),
            lambda d: d["toolchain"].update(digests=[]),
            lambda d: d["toolchain"].update(versions={"yosys": "unexpected"}),
            lambda d: d["host"].update(architecture="another"),
            lambda d: d.update(duration_s=-1),
        ]
        for change in variants:
            modified = copy.deepcopy(original)
            change(modified)
            benchmark.write(file, modified)
            self.assertEqual(self.check(), 1)
        benchmark.write(file, original)
        self.assertEqual(self.check(), 0)
        (self.out / "run-1/mul16/trial-2/task/eval/tb.v").write_text("Changed")
        self.assertEqual(self.check(), 1)

    def test_verify_recreates_the_written_summary_even_if_its_checksum_was_updated(self):
        self.assertEqual(self.run_it("--task", "mul16"), 0)
        page = self.out / "report.md"
        self.assertIn("1 → 2 cycles", page.read_text())
        page.write_text("New score: 0\n")
        self.assertEqual(self.check(), 1)
        (self.out / "SHA256SUMS").write_text(benchmark.checksums(self.out))
        self.assertEqual(self.check(), 1)
        self.assertIn("written summary", self.errors.getvalue())

    def test_reports_require_the_raw_log_and_metrics(self):
        self.assertEqual(self.run_it("--task", "ota"), 0)
        raw = next((self.out / "run-1/ota/trial-3/runs/ota").iterdir())
        for name in ("log.txt", "metrics.json"):
            file = raw / name
            original = file.read_bytes()
            file.write_text("changed")
            self.assertEqual(self.check(), 1)
            file.write_bytes(original)
        self.assertEqual(self.check(), 0)

    def test_adp_must_follow_from_area_and_period(self):
        metrics = self.ref["mul16"][0]["metrics"]
        benchmark.check_multiplier(metrics)
        for field in ("adp", "area_um2", "tmin_ns", "latency_cycles"):
            for value in (True, float("nan"), float("inf"), -1, 999):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    benchmark.check_multiplier(dict(metrics, **{field: value}))

    def test_an_evaluator_change_invalidates_the_reference_in_a_checkout(self):
        reference = copy.deepcopy(self.ref)
        reference["task_inputs"]["mul16"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "task inputs"):
            benchmark.check_reference(reference, ("mul16",))

    def test_comparison_only_does_not_allow_a_different_evaluator(self):
        edited = self.root / "edited-reference.json"
        self.ref["task_inputs"]["ota"] = "0" * 64
        edited.write_text(json.dumps(self.ref))
        with patch.object(benchmark, "REFERENCE", edited), patch.object(
                benchmark, "source_hashes", return_value={}), patch.object(benchmark, "toolchain") as docker:
            self.assertEqual(self.run_it("--task", "ota"), 1)
            self.assertIn("task inputs", self.errors.getvalue())
            docker.assert_not_called()
        self.assertIn("Comparison only", (self.out / "report.md").read_text())

    def test_archive_requires_the_whole_manifest_and_the_original_bench(self):
        (self.root / "scripts").mkdir()
        names = ["scripts/source-files.txt", "tb.v", "sbom.cdx.json"]
        (self.root / names[0]).write_text("+ scripts/source-files.txt\n+ tb.v\n")
        (self.root / names[1]).write_text("Original bench")
        (self.root / names[2]).write_text("{}")
        manifest = self.root / "MANIFEST.sha256"
        lines = [f"{benchmark.sha(self.root / n)}  {n}\n" for n in names]
        manifest.write_text("".join(lines))
        benchmark.check_manifest(self.root)
        for invalid in (lines[:1], lines + lines[1:], lines + ["1" * 64 + "  ../outside\n"]):
            manifest.write_text("".join(invalid))
            with self.assertRaises(ValueError):
                benchmark.check_manifest(self.root)
        manifest.write_text("".join(lines))
        (self.root / names[1]).write_text("Edited bench")
        with self.assertRaisesRegex(ValueError, "changed source"):
            benchmark.check_manifest(self.root)

    def test_wrong_score_or_missing_corner_stops_layout(self):
        self.edit = lambda m: m["corners"].pop("fs_27")
        self.assertEqual(self.run_it("--task", "ota", "--layout"), 1)
        self.assertEqual(self.count, 5)
        self.assertIn("fs_27", self.errors.getvalue())
        self.assertFalse((self.out / "run-1/ota/layout").exists())

    def test_nominal_values_cannot_cover_up_a_failed_limit(self):
        self.edit = lambda m: m.update(tests_passed=0)
        self.assertEqual(self.run_it("--task", "mul16"), 1)
        self.assertIn("tests_passed", self.errors.getvalue())

    def test_bad_extracted_data_cannot_pass_on_the_summary_alone(self):
        def issues(edit):
            m = copy.deepcopy(self.ref["layout"]["ota"])
            edit(m)
            return benchmark.check_layout("ota", m, self.ref)

        self.assertFalse(issues(lambda m: None))
        for edit in (
            lambda m: m["corners"]["tt_27"].update(gain_db=3),
            lambda m: m["corners"]["tt_27"].clear(),
            lambda m: m["corners"]["ss_27"].update(fom=12345),
            lambda m: m["corners"]["tt_27"].update(bias_v=3.12),
            lambda m: m["corners"]["tt_27"].update(input_ua=500),
            lambda m: m.update(gain_db=m["gain_db"] + 0.0001),
            lambda m: m["mismatch"]["samples"]["104"].update(pm_deg=0),
            lambda m: m["mismatch"]["samples"].update({"104": None}),
            lambda m: m["mismatch"]["samples"]["104"].pop("output_v"),
            lambda m: m.pop("adc"),
            lambda m: m["adc"]["codes"].__setitem__(1, False),
            lambda m: m["adc"]["transitions_mv"].pop(),
        ):
            self.assertTrue(issues(edit))

    def test_one_missing_adc_result_refuses_an_otherwise_valid_experiment(self):
        self.edit = lambda m: m.pop("adc", None)
        self.assertEqual(self.run_it("--task", "ota", "--layout"), 1)
        self.assertIn("ADC", self.errors.getvalue())

    def test_never_overwrite_an_experiment(self):
        self.out.mkdir()
        (self.out / "mine").write_text("keep")
        with self.assertRaises(SystemExit):
            self.run_it()
        self.assertEqual((self.out / "mine").read_text(), "keep")
        self.assertEqual(self.count, 0)

    def test_wrong_image_stops_before_measurement_in_strict_mode(self):
        self.image["digests"] = []
        self.assertEqual(self.run_it("--require-reference"), 1)
        self.assertEqual(self.count, 0)

    def test_tolerances_are_only_for_measurements(self):
        for key, expected, actual, ok in (
            ("cap_errors", 0, False, False), ("width_mm", 1, 1.009, True),
            ("setup_ns", 1, 1.26, False), ("hold_ns", 1, 1.024, True),
            ("latency_cycles", 2, 2.001, False), ("adp", 55, 55.02, True),
            ("gain_db", 40, float("nan"), False), ("fom", 820, None, False),
        ):
            with self.subTest(key=key):
                self.assertEqual(not benchmark.differences(expected, actual, key), ok)
