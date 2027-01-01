"""The release command must refuse missing, stale or partial evidence."""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("release_check", ROOT / "scripts/release-check.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class InstalledTest(unittest.TestCase):
    def test_isolated_programs_cover_every_stage(self):
        steps = {args[0] for _, _, args in release.steps(3, True)}
        self.assertEqual(steps, release.check_installed.STAGES)

    def test_an_installation_must_match_the_workspace_and_every_package_file(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        root, package = home / "workspace", home / "installed/harness"
        root.mkdir()
        (package / "flows/verilog").mkdir(parents=True)
        bundle = package / "_source.zip"
        install = SimpleNamespace(BUNDLE=bundle, directory=lambda: root)
        (root / "MANIFEST.sha256").write_bytes(b"manifest")
        with zipfile.ZipFile(bundle, "x") as archive:
            archive.writestr("Silico/MANIFEST.sha256", b"manifest")
            for name in ("__init__.py", "cli.py", "flows/verilog/run.py"):
                archive.writestr("Silico/harness/" + name, b"source")
                (package / name).write_bytes(b"source")
        check = release.check_installed.engine
        self.assertEqual(check(root, install)["package_files"], 3)
        alias = home / "alias"
        alias.symlink_to(home / "installed", target_is_directory=True)
        sibling = SimpleNamespace(BUNDLE=alias / "harness/_source.zip", directory=lambda: root)
        self.assertEqual(check(root, sibling), check(root, install))
        self.assertTrue(release.check_installed.stamp(check(root, install), "scripts/benchmark.py").isascii())
        link = home / "alias.zip"
        link.symlink_to(bundle)
        with self.assertRaisesRegex(ValueError, "workspace"):
            check(root, SimpleNamespace(BUNDLE=link, directory=lambda: root))
        with self.assertRaisesRegex(ValueError, "workspace"):
            check(home, install)
        (root / "MANIFEST.sha256").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "manifest"):
            check(root, install)
        (root / "MANIFEST.sha256").write_bytes(b"manifest")
        (package / "cli.py").write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "package differs"):
            check(root, install)
        (package / "cli.py").write_bytes(b"source")
        (package / "extra.py").write_bytes(b"source")
        with self.assertRaisesRegex(ValueError, "file list"):
            check(root, install)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.home / "run"
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.errors = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.execute = self.enterContext(patch.object(release.subprocess, "run", side_effect=self.launch))
        self.enterContext(patch.object(release.verify_routes, "stage", return_value={}))
        self.enterContext(patch.object(release.check_usage, "stage", return_value={}))
        self.enterContext(patch.object(release, "saved_exports", return_value=[]))

    def launch(self, argv, **kwargs):
        self.assertEqual(kwargs["cwd"], release.ROOT)
        self.assertTrue(Path(kwargs["env"]["SILICO_PROFILE_DIR"]).is_dir())
        self.assertNotIn("--allow-remote", argv)
        self.assertIn("-B", argv)
        if "--require-reference" in argv:
            folder = Path(argv[-1])
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps({
                "repetitions": int(argv[argv.index("--repeat") + 1]), "toolchain": {"id": "image"},
                "all_ota_layouts": "--all-ota-layouts" in argv,
            }))
        return release.subprocess.CompletedProcess(argv, int("--wrong" in argv))

    def test_repeated_layouts_can_differ_only_in_dates(self):
        proof = dict(kind="task", name="ota", source_sha256="source", image_id="tools",
                     measurements_sha256="numbers", gds_sha256="one", gds_without_dates_sha256="same")
        record = dict(series="ota/layout", repeat=1, proof=proof)
        again = dict(record, repeat=2, proof=dict(proof, gds_sha256="two"))
        steps = [{"exports": [record, again]}]
        self.assertEqual(release.compare_exports(steps), {"ota/layout": proof})
        self.assertNotIn("comparison", proof)
        for key in ("gds_without_dates_sha256", "measurements_sha256", "source_sha256", "image_id"):
            with self.subTest(key=key), patch.dict(again["proof"], {key: "changed"}):
                with self.assertRaises(ValueError):
                    release.compare_exports(steps)

    def test_compare_verifies_both_directories_before_comparing(self):
        other = self.home / "other"
        args = ["--verify", str(self.out), "--compare", str(other)]
        counts = dict.fromkeys(("measurements", "decisions", "routed_checks", "gds", "spef", "netlists"), 1)
        with patch.object(release, "check_saved") as check, patch.object(release, "compare_release") as compare:
            compare.return_value = counts
            self.assertEqual(release.main(args), 0)
            self.assertEqual([call.args[0] for call in check.call_args_list], [self.out, other])
            compare.assert_called_once_with(self.out, other)
            check.side_effect = [None, ValueError("Second report changed")]
            self.assertEqual(release.main(args), 1)
            self.assertIn("Second report changed", self.errors.getvalue())
            self.assertEqual(compare.call_count, 1)
            with self.assertRaises(SystemExit):
                release.main(["--out", str(other), "--compare", str(self.out)])
        self.execute.assert_not_called()

    def test_raw_transcripts_include_each_inversion_in_both_phases(self):
        expected = release.frame_trials(120, 120)
        self.assertEqual(len(expected), 46)
        self.assertEqual(expected[-1], ("sim_output +silico_flip=18 +silico_after=30", "fail"))
        self.assertEqual(release.frame_trials(500, 120), expected)
        for args in ((True, 4), (120, True), (120, 0), (120, 121)):
            with self.assertRaises(ValueError):
                release.frame_trials(*args)
        path = self.home / "test.log"
        log = "".join("--- vvp -i -N /out/" + name + "\n"
                      + (release.rtl["SUCCESS"] if outcome == "pass" else release.rtl["FAILURE"])
                      + "\n/task/tb.v:270: $finish called at 10 (1ps)\n\n" for name, outcome in expected)
        path.write_text(log)
        release.frame_log(path, expected)
        for change in (log.replace("-N", "-n", 1), log.replace("-i ", "", 1), log.replace(" +silico_after=30", "", 1),
                       log.replace("SILICO_RESULT PASS", "ERROR\nSILICO_RESULT PASS", 1),
                       log.replace("SILICO_RESULT FAIL", "SILICO_RESULT PASS 671/671", 1),
                       log.split("--- vvp -i -N /out/sim_output +silico_flip=18 +silico_after")[0]):
            path.write_text(change)
            with self.assertRaises(ValueError):
                release.frame_log(path, expected)

    def test_raw_measurements_and_waveforms_are_indexed(self):
        names = ["test.log", "wave.vcd", "cells.lib", "drc.klayout.json", "timing/power.rpt", "lvs.log",
                 "magic.log", "final/gds/device.gds", "ota.gds", "typical.lib", "slow.lib"]
        for name in names:
            path = self.out / "trial" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)
        self.assertEqual(set(release.evidence(self.out)), {"trial/" + name for name in names})

    def test_three_repetitions_include_both_layouts_and_negative_controls(self):
        steps = list(release.steps(3, True))
        self.assertEqual(len(steps), 19)
        self.assertIn("--all-ota-layouts", steps[0][2])
        self.assertNotIn("--all-ota-layouts", next(release.steps(1, False))[2])
        self.assertIn(("registered", 0, ["scripts/registered.py", "--out", "registered"]), steps)
        self.assertIn(("controls", 0, ["scripts/controls.py", "--layout", "--exhaustive", "--out", "controls"]), steps)
        self.assertEqual([k for k, code, _ in steps if code], ["fault-1", "fault-2", "fault-3"])
        for name, _, args in steps:
            if name.startswith("recorded-"):
                self.assertTrue({"--layout", "--exhaustive", "--recorded"}.issubset(args))
            self.assertIn(args[-2], {"--out", "--home"})

    def test_installed_parent_checks_each_stage_and_verifies_without_the_venv(self):
        root = self.home / "source"
        root.mkdir()
        manifest = root / "MANIFEST.sha256"
        manifest.write_text("b" * 64 + "  harness/cli.py\n")
        engine = dict(mode="installed", package_files=1, manifest_sha256=release.benchmark.sha(manifest))

        def installed(argv, **kwargs):
            self.assertEqual(argv[1:5], ["-B", "-I", "scripts/check_installed.py", "--stage"])
            self.assertIn(argv[5], release.check_installed.STAGES)
            kwargs["stdout"].write((release.check_installed.stamp(engine, argv[5]) + "\n").encode())
            return self.launch(argv, **kwargs)

        self.execute.side_effect = installed
        with (patch.object(release, "ROOT", root), patch.object(release, "inspect", return_value="OK"),
              patch.object(release.check_installed, "engine", return_value=engine) as validate):
            self.assertEqual(release.main(["--repeat", "3", "--search", "--out", str(self.out)]), 0)
            validate.assert_called_once_with(root, release.installation)
            self.assertEqual(self.execute.call_count, 19)
            self.execute.reset_mock()
            self.assertEqual(release.main(["--verify", str(self.out)]), 0)
            self.execute.assert_not_called()
            validate.assert_called_once()
            report = release.read(self.out / "report.json")
            for bad in (dict(engine, package_files=True), dict(engine, manifest_sha256="a" * 64),
                        dict(engine, mode="unknown"), dict(mode="workspace")):
                with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "installation|installed package"):
                    release.verify(self.out, dict(report, engine=bad))
            log = self.out / "guided.log"
            log.write_text(release.check_installed.stamp(engine, "examples/rtl/run.py") + "\n")
            report["evidence"]["guided.log"] = release.benchmark.sha(log)
            with self.assertRaisesRegex(ValueError, "Missing installed package record for guided"):
                release.verify(self.out, report)

    def test_verify_is_offline_and_refuses_a_lost_step_or_changed_file(self):
        with patch.object(release, "inspect", return_value="OK"):
            self.assertEqual(release.main(["--repeat", "3", "--search", "--out", str(self.out)]), 0)
            self.execute.reset_mock()
            args = ["--verify", str(self.out)]
            self.assertEqual(release.main(args), 0)
            path = self.out / "report.json"
            original = release.read(path)
            for field, value in (("steps", original["steps"][:-1]), ("state", "RUNNING"), ("engine", {"mode": "installed"}),
                                 ("inputs", {}), ("model_calls", 1), ("evidence", {}), ("image_id", "other")):
                path.write_text(json.dumps({**original, field: value}))
                with self.subTest(field=field):
                    self.assertEqual(release.main(args), 1)
            release.benchmark.write(path, original)
            self.assertEqual(release.main(args), 0)
            (self.out / "frame-2.log").write_text("replaced evidence\n")
            self.assertEqual(release.main(args), 1)
            self.assertIn("Changed or missing evidence", self.errors.getvalue())
            self.execute.assert_not_called()

    def test_an_incomplete_negative_control_stops_before_layout(self):
        def missing(argv, **kwargs):
            if "--wrong" in argv:
                return release.subprocess.CompletedProcess(argv, 2)
            return self.launch(argv, **kwargs)

        with patch.object(release, "inspect", return_value="OK"):
            self.execute.side_effect = missing
            args = ["--out", str(self.out)]
            self.assertEqual(release.main(args), 1)
            data = release.read(self.out / "report.json")
            self.assertEqual(data["state"], "FAILED")
            self.assertEqual(data["steps"][-1]["exit"], 2)
            self.assertEqual(self.execute.call_count, 2)
            self.assertEqual(release.main(args), 1)
            self.assertEqual(self.execute.call_count, 2)
            self.assertEqual(data, release.read(self.out / "report.json"))

    def test_a_later_step_cannot_rewrite_an_earlier_log(self):
        def late_change(argv, **kwargs):
            if "--wrong" in argv:
                (self.out / "guided.log").write_text("Edited after this step finished")
            return self.launch(argv, **kwargs)

        with patch.object(release, "inspect", return_value="OK"):
            self.execute.side_effect = late_change
            self.assertEqual(release.main(["--out", str(self.out)]), 1)
            report = release.read(self.out / "report.json")
            self.assertEqual(report["state"], "FAILED")
            self.assertIn("Changed or missing evidence", report["error"])
            self.assertNotEqual(report["evidence"]["guided.log"], release.benchmark.sha(self.out / "guided.log"))

    def test_the_summary_cannot_disagree_with_the_run_even_if_rehashed(self):
        with patch.object(release, "inspect", return_value="OK"):
            self.assertEqual(release.main(["--out", str(self.out)]), 0)
            (self.out / "report.md").write_text("A different outcome")
            (self.out / "SHA256SUMS").write_text(release.benchmark.checksums(self.out))
            self.assertEqual(release.main(["--verify", str(self.out)]), 1)
            self.assertIn("summary changed", self.errors.getvalue())

    def test_a_status_without_the_expected_fault_is_refused(self):
        path = self.home / "frame_guard-wrong-sky130A"
        path.mkdir()
        (path / "frame_guard.zip").write_bytes(b"fixture")
        summary = dict(state="Done", wrong=True, layout_requested=False, image_id="image", accepted=False, startup=None,
                       archive={"sha256": release.benchmark.sha(path / "frame_guard.zip")}, verdict="fails")
        for reason in ("FAIL: 0 checks", "FAIL: compilation stopped", "PASS"):
            (path / "summary.json").write_text(json.dumps(dict(summary, simulation=[reason])))
            with self.assertRaisesRegex(ValueError, "60 failed"):
                release.frame(self.home, "image", True)

    def test_a_synthetic_replay_must_reject_the_attempt_to_edit_the_test(self):
        data = dict(state="complete", model_calls=0, checks=dict(valid_originals=True),
                    provenance=dict(image_id="image"), trials=[dict(status="keep"), dict(status="discard")])
        (self.home / "results.json").write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "edit was not blocked"):
            release.inspect(self.home, "guard-1", ".", "image")

    def test_studio_sample_tracks_evidence_and_decisions(self):
        sample = release.read(ROOT / "harness/sample-run.json")
        measured = release.read(ROOT / "harness/sample-run.json")["records"]
        release.check_recording(sample, measured)
        for field, value in (("status", "keep"), ("score", 54), ("passed", False), ("failed", ["fault"])):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "trial 2"):
                with patch.dict(sample["records"][2], {field: value}):
                    release.check_recording(sample, measured)
        with patch.dict(measured[2]["metrics"], dict(tmin_ns=2)), self.assertRaisesRegex(ValueError, "trial 2"):
            release.check_recording(sample, measured)

    def test_source_covers_guide_evaluator_and_frozen_files(self):
        inputs = release.source()
        for name in ("scripts/release-check.py", "harness/trials.py", "harness/sample-run.json",
                     "harness/frame-sample.json", "examples/rtl/frame_guard/frame_guard.v",
                     "harness/flows/verilog/run.py", "tasks/analog/ota/eval/tb.spice", "examples/proposals/3.v"):
            self.assertIn(name, inputs)


if __name__ == "__main__":
    unittest.main()
