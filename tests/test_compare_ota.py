import contextlib
import importlib.util
import io
import itertools
import json
import math
import re
import runpy
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, context, trials, tune

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("compare_ota", ROOT / "scripts/compare-ota.py")
ota = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ota)

IMAGE = dict(tag="image:1", id="sha256:abc", digests=[], versions={})
FILES = context.inputs(ROOT / "tasks/analog/ota")
SPACE = tune.parse(FILES | {tune.SPACE: json.dumps(dict(parameters=ota.SPACE))})
NAMES = ["guided", "one-at-a-time", "built-in", "built-in"]


def drive(steps, answer):
    """The candidates of one search, given a function that ranks their sizes."""
    files, seen = next(steps), []
    for index in range(ota.BUDGET):
        seen.append(ota.sizes(files, FILES, SPACE))
        if index < ota.BUDGET - 1:
            files = steps.send(answer(seen[-1]))
    return seen


class CompareTest(unittest.TestCase):
    """The evaluator is a made-up function of the sizes here. No number below is a measurement."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.out = self.folder / "out"
        self.seen, self.lock = [], threading.Lock()
        self.enterContext(patch.object(ota.benchmark, "toolchain", return_value=IMAGE))
        self.enterContext(patch.object(cli, "evaluate", side_effect=self.evaluate))
        # Any path to the user's own results or accounts is a failure.
        self.enterContext(patch.object(cli, "record", side_effect=AssertionError("wrote history")))
        self.enterContext(patch.object(cli.providers, "invoke", side_effect=AssertionError("called a model")))

    def metrics(self, w, l, mirror):
        fom = 1000 - abs(w - 30) - 50 * abs(l - 0.9) - abs(mirror - 9)
        return self.worst({name: self.row(fom + i) for i, name in enumerate(sorted(ota.CORNERS))})

    def row(self, fom, vdd_ua=27.0, input_ua=1.0, **more):
        """One corner in which power, bandwidth and FOM follow from the currents."""
        row = dict(output_v=0.9, bias_v=0.8, vdd_ua=vdd_ua, input_ua=input_ua, gain_db=42.0, pm_deg=80.0,
                   power_uw=1.8 * vdd_ua + 0.9 * input_ua, ugb_mhz=fom * (vdd_ua + input_ua) / 2000, fom=fom)  # fmt: skip
        return {**row, **more}

    def worst(self, corners):
        return dict({k: pick(r[k] for r in corners.values()) for k, pick in ota.WORST.items()},
                    illegal_lines=0, gate_area_um2=100, corners=corners)  # fmt: skip

    def evaluate(self, task, *, runs):
        files = context.inputs(task["dir"])
        values = tuple(tune.read(files, SPACE).values())
        with self.lock:
            self.seen.append((values, task["image_id"], runs))
            number = len(self.seen)
        metrics = self.metrics(*values)
        judged = cli.judge(task, metrics) if metrics else cli.invalid_result("tools failed")
        return dict(run_id=str(number), duration_s=0.1, metrics=metrics, **judged)

    def main(self, *args):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = ota.main(["--out", str(self.out), "--seeds", "3", "4", *args])
        return code, json.loads((self.out / "results.json").read_text())

    def test_every_search_gets_the_same_trials_evaluator_and_start(self):
        code, data = self.main()
        self.assertEqual((code, data["state"], data["model_calls"], data["issues"]), (0, "COMPLETE", 0, []))
        self.assertEqual([s["search"] for s in data["searches"]], NAMES)
        self.assertEqual([s["seed"] for s in data["searches"]], [None, None, 3, 4])
        for found in data["searches"]:
            self.assertEqual([r["trial"] for r in found["trials"]], [1, 2, 3, 4])
            self.assertTrue(found["comparable"])
        # One real evaluation for each trial, also when two searches choose the same sizes.
        self.assertEqual(len(self.seen), 4 * 4 + 2)
        self.assertEqual({image for _, image, _ in self.seen}, {"sha256:abc"})
        self.assertTrue(all(runs.is_relative_to(self.out) for *_, runs in self.seen))
        kept = {tuple(sorted((p.relative_to(t / "task").as_posix(), p.read_text())
                             for p in (t / "task/eval").iterdir()))
                for t in (r.parent for r in self.out.rglob("result.json"))}  # fmt: skip
        self.assertEqual(kept, {tuple(sorted((n, t) for n, t in FILES.items() if n.startswith("eval/")))})

    def test_inputs_values_and_provenance_are_saved(self):
        _, data = self.main()
        self.assertEqual(data["toolchain"]["id"], "sha256:abc")
        self.assertEqual((data["seeds"], data["trials_per_search"]), ([3, 4], 4))
        self.assertIn("eval/run.py", data["task_sha256"])
        self.assertEqual(data["constraints"], cli.load_task("ota")["constraints"])
        for row in (r for s in data["searches"] for r in s["trials"]):
            design = self.out / row["folder"] / "task/design/ota.spice"
            self.assertEqual(ota.benchmark.sha(design), row["design_sha256"])
            saved = tune.read({**FILES, "design/ota.spice": design.read_text()}, SPACE)
            self.assertEqual(saved, row["values"])
            self.assertEqual(set(row["metrics"]["corners"]), ota.CORNERS)
        # A result that people share must not name the computer or its user.
        self.assertNotIn(str(Path.home()), (self.out / "results.json").read_text())

    def test_side_by_side_and_one_by_one_give_the_same_trials(self):
        def trial_list(folder, workers):
            self.out = self.folder / folder
            _, data = self.main("--workers", workers)
            return [[(r["values"], r["score"]) for r in s["trials"]] for s in data["searches"]]

        self.assertEqual(trial_list("a", "1"), trial_list("b", str(cli.WORKERS)))

    def test_a_missed_limit_is_measured_but_never_chosen(self):
        real = self.metrics

        def metrics(w, l, mirror):
            # The best score of all, below the gain limit.
            if w != 40:
                return real(w, l, mirror)
            return self.worst({name: self.row(9999.0, gain_db=39.0) for name in ota.CORNERS})

        with patch.object(self, "metrics", side_effect=metrics):
            code, data = self.main()
        found = data["searches"][0]
        self.assertEqual((code, found["feasible"], found["infeasible"], found["comparable"]), (0, 2, 2, True))
        self.assertEqual(found["best_trial"], 1)  # Trials 1 and 3 are left, and 1 scores higher here.
        self.assertIn("violates min 40", found["trials"][1]["failed"][0])
        # The next step of the search does not build on it either.
        self.assertNotEqual(data["searches"][1]["trials"][1]["values"]["input_w"], 40)

    def test_nothing_feasible_leaves_no_best(self):
        rows = [dict(trial=i, status="infeasible", rank=[0, -1], score=9, duration_s=1) for i in range(1, 5)]
        found = ota.summarize(rows, 5)
        self.assertEqual((found["comparable"], found["best_score"], found["improved"]), (True, None, False))

    def test_a_trial_without_a_measurement_fails_the_run(self):
        def nan_text(m):
            m["fom"] = "906"

        def no_corner(m):
            del m["corners"]["tt_125"]

        def corner_text(m):
            m["corners"]["ff_27"]["gain_db"] = "42"

        def flag(m):
            m["gain_db"] = True

        def not_worst(m):
            m["fom"] += 50

        def missing(m):
            del m["power_uw"]

        def invented_fom(m):
            for row in (m, *m["corners"].values()):
                row["fom"] += 50

        def invented_power(m):
            for row in (m, *m["corners"].values()):
                row["power_uw"] /= 2

        def no_current(m):
            del m["corners"]["ss_27"]["vdd_ua"]

        real = self.metrics
        for index, break_it in enumerate((nan_text, no_corner, corner_text, flag, not_worst, missing,
                                         invented_fom, invented_power, no_current, dict.clear)):
            with self.subTest(break_it.__name__):
                self.out = self.folder / str(index)

                def metrics(w, l, mirror, break_it=break_it):
                    found = real(w, l, mirror)
                    if (w, l, mirror) == (40, 0.8, 8):  # Only the last guided trial.
                        break_it(found)
                    return found

                with patch.object(self, "metrics", side_effect=metrics):
                    code, data = self.main()
                found = data["searches"][0]
                self.assertEqual((code, data["state"], found["unmeasured"]), (1, "FAILED", 1))
                self.assertEqual((found["comparable"], found["best_score"]), (False, None))
                self.assertEqual(found["trials"][3]["rank"], [-1, 0])
                self.assertIn("guided trial 4 was not measured", data["issues"][0])
                self.assertIn("Do not compare", (self.out / "REPORT.md").read_text())

    def test_a_poor_circuit_with_consistent_numbers_is_still_a_measurement(self):
        poor = [dict(gain_db=-3.0), dict(pm_deg=-20.0), dict(output_v=0.01)]
        rows = [self.row(0.0), self.row(1.0, vdd_ua=900.0), *(self.row(500.0, **p) for p in poor)]
        for row in rows:
            with self.subTest(row=row):
                metrics = self.worst(dict.fromkeys(ota.CORNERS, row))
                result = dict(metrics=metrics, **cli.judge(cli.load_task("ota"), metrics))
                self.assertIsNone(ota.unmeasured(result))
                self.assertIn(ota.state(result), ("infeasible", "feasible"))
        self.assertEqual(ota.state(result), "feasible")  # Only the output level is odd, and no limit covers it.

    def test_a_supplied_circuit_that_fails_stops_the_run(self):
        with patch.object(self, "metrics", return_value={}):
            code, data = self.main()
        self.assertEqual((code, data["state"], data["searches"], len(self.seen)), (1, "FAILED", [], 1))

    def test_missing_tools_stop_before_any_trial(self):
        with patch.object(ota.benchmark, "toolchain", side_effect=ValueError("Start Docker")):
            code, data = self.main()
        self.assertEqual((code, data["state"], self.seen), (1, "FAILED", []))
        self.assertIn("Start Docker", data["issues"][0])

    def test_an_evaluator_that_changes_its_answer_is_flagged(self):
        real = self.metrics

        def metrics(*sizes):
            return dict(real(*sizes), gate_area_um2=len(self.seen))

        with patch.object(self, "metrics", side_effect=metrics):
            code, data = self.main("--workers", "1")
        self.assertEqual((code, data["issues"]), (1, ["The same sizes gave different metrics"]))

    def test_an_interrupt_keeps_the_finished_trials(self):
        # A shell can start background jobs with Ctrl-C switched off.
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        real = self.metrics

        def metrics(*sizes):
            if len(self.seen) == 4:
                # As Ctrl-C does: the main thread hears it while a container is still running.
                signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)
                time.sleep(0.5)
            return real(*sizes)

        with patch.object(self, "metrics", side_effect=metrics):
            code, data = self.main("--workers", "1")
        self.assertEqual((code, data["state"], len(data["searches"][0]["trials"])), (130, "STOPPED", 2))
        self.assertEqual(len(self.seen), 4)

    def test_the_folder_must_be_new_and_outside_the_sources(self):
        self.out.mkdir()
        for out in (self.out, ROOT / "tasks/analog/ota/out"):
            self.out = out
            with self.subTest(out=out.name), self.assertRaises(SystemExit):
                self.main()
        self.assertFalse((ROOT / "tasks/analog/ota/out").exists())
        self.out = self.folder / "seeds"
        with self.assertRaises(SystemExit):
            self.main("--seeds", "1", "1")
        self.assertEqual(self.seen, [])


class SearchTest(unittest.TestCase):
    def test_the_space_holds_the_supplied_and_every_guided_design(self):
        self.assertEqual(ota.sizes(FILES, FILES, SPACE), dict(input_w=20, input_l=1, mirror_w=8))
        with tempfile.TemporaryDirectory() as folder:
            found = drive(ota.guided(FILES, Path(folder)), lambda values: [1, 0])
        self.assertEqual([tuple(v.values()) for v in found], list(trials.SIZING))

    def test_the_space_stays_inside_the_limits_of_the_task(self):
        # spec.md: W 1-48 and L 0.5-2 on a 0.005 um grid.
        self.assertRegex(re.sub(r"\s+", " ", FILES["spec.md"]), "0.005 µm grid, W 1–48 and L 0.5–2")
        for row in SPACE:
            self.assertEqual((row["min"], row["max"], row["step"]),
                             ((1, 48) if row["key"] == "w" else (0.5, 2)) + (0.005,))  # fmt: skip

    def test_a_candidate_may_change_only_the_shared_sizes(self):
        text = FILES["design/ota.spice"]
        for old, new in (("w=4  l=1", "w=6  l=1"), ("w=20 l=1", "w=60 l=1"), ("w=8  l=2", "w=8  l=1")):
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, "more than the three"):
                ota.sizes({**FILES, "design/ota.spice": text.replace(old, new)}, FILES, SPACE)
        with self.assertRaisesRegex(ValueError, "more than the three"):
            ota.sizes({**FILES, "eval/tb.spice": "* easier"}, FILES, SPACE)

    def test_one_at_a_time_spends_every_trial_whatever_it_finds(self):
        for answers in itertools.product((True, False), repeat=ota.BUDGET):
            with self.subTest(answers=answers):
                rank, replies = itertools.count(1), iter(answers)
                found = drive(ota.one_at_a_time(FILES, SPACE, [1, 0]),
                              lambda _, rank=rank, replies=replies: [1, next(rank) if next(replies) else -1])  # fmt: skip
                self.assertEqual(len({tuple(v.values()) for v in found}), ota.BUDGET)

    def test_one_at_a_time_doubles_then_halves_then_moves_on(self):
        found = drive(ota.one_at_a_time(FILES, SPACE, [1, 0]), lambda v: [1, 1 if v["input_w"] == 40 else -1])
        self.assertEqual([tuple(v.values()) for v in found], [(40, 1, 8), (40, 2, 8), (40, 0.5, 8), (40, 1, 16)])

    def test_the_built_in_search_repeats_with_its_seed_and_uses_what_it_learns(self):
        def near(target):
            return lambda v: [1, -abs(math.log(v["input_w"] / target))]

        def go(seed, target=20):
            return drive(ota.built_in(FILES, SPACE, [1, -9], seed), near(target))

        self.assertEqual(go(3), go(3))
        self.assertNotEqual(go(3), go(4))
        # The sweep ignores the ranks. The trials after it do not.
        self.assertEqual(go(3, 2)[: ota.EXPLORE], go(3, 40)[: ota.EXPLORE])
        self.assertTrue(any(go(s, 2)[ota.EXPLORE :] != go(s, 40)[ota.EXPLORE :] for s in range(5)))


# Unity-gain bandwidth in MHz, VDD current in uA and gain in dB at the worst corner of each published
# design, copied from a run in the reference image. The other corners below are made up from them.
MEASURED = {
    (20, 1, 8): (12.4204, 29.6035, 43.3752),
    (32, 1, 8): (13.1285, 29.7898, 43.2037),
    (40, 1, 6): (13.3021, 29.8564, 42.8215),
    (32, 0.8, 6): (13.2579, 29.8175, 41.7737),
    (40, 0.8, 8): (13.5418, 29.8866, 41.861),
    (40, 1, 8): (13.3786, 29.8591, 43.0904),
    (40, 2, 8): (12.4299, 29.7131, 44.9911),
    (40, 0.5, 8): (13.6839, 29.9146, 38.3028),
    (40, 1, 16): (13.2979, 29.8633, 43.1717),
    (3.795, 0.565, 11.05): (9.06479, 27.9834, 41.5883),
    (1.44, 0.9, 23.965): (4.50225, 24.0465, 38.1589),
    (15.84, 1.005, 7.295): (11.9473, 29.4775, 43.403),
    (22.945, 0.965, 7.91): (12.7036, 29.672, 43.1653),
    (11.655, 0.64, 41.72): (11.5073, 29.3948, 41.4386),
    (4.43, 1.02, 1.885): (1.8333, 26.9124, 31.9712),
    (15.78, 1, 7.62): (11.953, 29.4768, 43.4065),
    (21.52, 1.05, 6.575): (12.4396, 29.6258, 43.3271),
    (5.845, 0.74, 2.7): (6.01041, 28.0608, 39.6177),
    (2.22, 1.17, 5.855): (5.19673, 25.2234, 39.4266),
    (13.385, 1.125, 10.05): (11.3321, 29.3435, 43.5864),
    (21.71, 0.965, 8.42): (12.6157, 29.6489, 43.1973),
}
ORDER = ["tt_125", "tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40"]
REFERENCE = json.loads(ota.benchmark.REFERENCE.read_text())
CHAIN = dict(tag="image:1", id="sha256:" + "a" * 64, digests=[REFERENCE["image"]], platform=REFERENCE["platform"],
             versions=dict.fromkeys(ota.TOOLS, "1.0"), trial_cpus=4, trial_memory_gib=8)  # fmt: skip


def evaluator(scale=1.0):
    """Leaves the same files as the real evaluator: a log, a testbench for each corner and metrics.json."""
    numbers = itertools.count()

    def evaluate(task, *, runs):
        files = context.inputs(task["dir"])
        w, l, mirror = values = tuple(tune.read(files, SPACE).values())
        ugb, vdd, gain = MEASURED[values]
        run_id = f"20261230-010203-{next(numbers):06x}"
        raw = runs / "ota" / run_id
        raw.mkdir(parents=True)
        log, corners = "[INFO] made up\n", {}
        for index, corner in enumerate(ORDER):
            process, temp = corner.split("_")
            deck = files["eval/tb.spice"].replace("@CORNER@", process).replace("@TEMP@", temp)
            (raw / f"tb_0_{corner}_0_1.8.spice").write_text(deck)
            shown = dict(idd=f"{vdd / 1e6:.5E}", iin="-0", vbias="0.76", vout_dc="0.897",
                         gain_db=f"{gain + index / 5:.6g}", ugb=f"{ugb * scale * (1 + index / 50) * 1e6:.5E}",
                         phase_dc_rad="0.000133207", phase_rad="-1.70565")  # fmt: skip
            log += f"--- {process} {temp}C\nNo. of Data Rows : 1\n"
            log += "".join(f"METRIC {k} {v}\n" for k, v in shown.items()) + "\n"
            idd, hz = float(shown["idd"]), float(shown["ugb"])
            corners[corner] = dict(
                output_v=0.897, bias_v=0.76, vdd_ua=idd * 1e6, input_ua=0.0, power_uw=idd * 1.8 * 1e6,
                gain_db=float(shown["gain_db"]), ugb_mhz=hz / 1e6, pm_deg=180 + math.degrees(-1.70565),
                fom=hz / 1e6 * 2 / (idd * 1e3),
            )  # fmt: skip
        metrics = dict(illegal_lines=0, gate_area_um2=math.fsum((2, 4, w * l, w * l, mirror * 2, mirror * 2)),
                       corners=corners,
                       **{k: pick(r[k] for r in corners.values()) for k, pick in ota.WORST.items()})  # fmt: skip
        (raw / "log.txt").write_text(log)
        (raw / "metrics.json").write_text(json.dumps(metrics))
        return dict(run_id=run_id, image_id=task["image_id"], duration_s=22.4, metrics=metrics,
                    **cli.judge(task, metrics))  # fmt: skip

    return evaluate


def make_run(out, scale=1.0, *args):
    """A finished run of the real script around the made-up evaluator."""
    with (patch.object(ota.benchmark, "toolchain", return_value=CHAIN),
          patch.object(cli, "evaluate", side_effect=evaluator(scale)),
          contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO())):  # fmt: skip
        code = ota.main(["--out", str(out), "--workers", "1", *args])
    data = json.loads((out / "results.json").read_text())
    data["duration_s"] = 498.0  # The evaluator above only claims to take its time.
    ota.benchmark.write(out / "results.json", data)
    return code


class VerifyTest(unittest.TestCase):
    """What a saved run must hold before a release may quote it."""

    @classmethod
    def setUpClass(cls):
        cls.home = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.saved = cls.home / "saved"
        assert make_run(cls.saved) == 0

    def setUp(self):
        # Reading a run back may not start a tool, whatever is wrong with the run.
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("started a program")))
        self.enterContext(patch.object(cli, "evaluate", side_effect=AssertionError("measured again")))
        self.count = itertools.count()

    def copy(self):
        out = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "run"
        shutil.copytree(self.saved, out)
        return out, json.loads((out / "results.json").read_text())

    def raw(self, out, name):
        return next((out / name / "runs/ota").iterdir())

    def store(self, out, data):
        ota.benchmark.write(out / "results.json", data)
        (out / "REPORT.md").write_text(ota.report(data))

    def refuse(self, out, data=None, message=""):
        data = json.loads((out / "results.json").read_text()) if data is None else data
        with self.assertRaisesRegex(ValueError, message):
            ota.verify_sizing(out, data, CHAIN["id"])

    def forge(self, change, names=None):
        """Change the metrics of some trials and repair every hash, score and total that depends on them."""
        out, data = self.copy()
        rows = [data["baseline"], data["baseline_again"], *(r for s in data["searches"] for r in s["trials"])]
        for row in rows:
            if names and row["folder"] not in names:
                continue
            change(row["metrics"])
            path = self.raw(out, row["folder"]) / "metrics.json"
            path.write_text(json.dumps(row["metrics"]))
            row.update(cli.judge(cli.load_task("ota"), row["metrics"]))
            row["status"] = ota.state(row)
            row["evidence"]["metrics.json"] = ota.benchmark.sha(path)
            own = ("trial", "values", "status", "folder", "design_sha256")
            ota.benchmark.write(out / row["folder"] / "result.json", {k: v for k, v in row.items() if k not in own})
        for found in data["searches"]:
            found.update(ota.summarize(found["trials"], data["baseline"]["score"]))
        data["built_in_over_seeds"] = ota.over_seeds(data["searches"])
        self.store(out, data)
        return out

    def test_a_complete_run_passes_as_the_release_check_calls_it_and_stays_untouched(self):
        out, data = self.copy()
        before = {p: p.read_bytes() for p in out.rglob("*") if p.is_file()}
        self.assertIsNone(ota.verify_sizing(out, data, CHAIN["id"]))
        script = runpy.run_path(str(ROOT / "scripts/compare-ota.py"))
        self.assertIsNone(script["verify_sizing"](out, data, CHAIN["id"]))
        self.assertEqual({p: p.read_bytes() for p in out.rglob("*") if p.is_file()}, before)
        self.assertEqual([s["infeasible"] for s in data["searches"]], [0, 1, 1, 1, 2])

    def test_lost_evidence_is_refused(self):
        trials_kept = ("baseline", "baseline-again", "guided/trial-1", "one-at-a-time/trial-3", "built-in-seed-2/trial-2")
        lost = [f"{name}/{part}" for name in trials_kept for part in ("runs", "result.json", "task")]
        lost += ["results.json", "REPORT.md", "guided", "guided/proposal-2", "built-in-seed-1/trial-4"]
        out, data = self.copy()
        lost = [out / name for name in lost]
        lost += [self.raw(out, trial) / name for trial in trials_kept
                 for name in ("log.txt", "metrics.json", "tb_0_tt_-40_0_1.8.spice")]  # fmt: skip
        aside = out.parent / "aside"
        for path in lost:
            path.rename(aside)
            with self.subTest(lost=path.relative_to(out)):
                self.refuse(out, data)
            aside.rename(path)
        ota.verify_sizing(out, data, CHAIN["id"])  # Only the lost file was wrong each time.

    def test_changed_raw_files_are_refused(self):
        for name in ("log.txt", "metrics.json", "tb_0_ss_27_0_1.8.spice"):
            out, data = self.copy()
            path = self.raw(out, "built-in-seed-0/trial-2") / name
            path.write_text(path.read_text() + "\n")
            with self.subTest(name=name):
                self.refuse(out, data)
        for name in ("task/design/ota.spice", "task/eval/run.py", "task/task.toml"):
            out, data = self.copy()
            path = out / "guided/trial-4" / name
            path.write_text(path.read_text() + "\n")
            with self.subTest(name=name):
                self.refuse(out, data, "not the ones this search proposes")

    def test_a_report_that_differs_from_the_evidence_is_refused(self):
        def put(*path):
            *path, key, value = path

            def change(data):
                for step in path:
                    data = data[step]
                data[key] = value
            return change

        first = ("searches", 0, "trials", 3)
        cases = [
            put("state", "FAILED"), put("issues", ["x"]), put("model_calls", 1), put("model_calls", False),
            put("schema", 2), put("silico", "0"), put("experiment", "other"), put("seeds", [0, 1]),
            put("trials_per_search", 5), put("built_in_sweep_trials", 4), put("constraints", []), put("space", []),
            put("objective", "direction", "minimize"), put("task_sha256", "spec.md", "0"),
            put("source_sha256", "harness/tune.py", "0"), put("note", "extra"), put("started", "yesterday"),
            put("started", "2026-12-30T00:44:32"), put("host", {}), put("workers", 0), put("workers", True),
            put("duration_s", 100.0), put("duration_s", 1e7), put("duration_s", "498"), put("duration_s", None),
            put("toolchain", "id", "sha256:" + "b" * 64), put("toolchain", "digests", []),
            put("toolchain", "platform", "linux/s390x"), put("toolchain", "versions", "ngspice", ""),
            put("toolchain", "trial_cpus", 64), put("toolchain", {}),
            put("baseline", "score", 900.0), put("baseline", None), put("baseline_again", {}),
            put("built_in_over_seeds", "median", 900.0), put("built_in_over_seeds", None),
            put(*first, "score", 950.0), put(*first, "rank", [1, 950.0]), put(*first, "passed", 1),
            put(*first, "metrics", "fom", 950.0), put(*first, "metrics", "corners", "ss_27", "fom", 950.0),
            put(*first, "metrics", "corners", {}), put(*first, "failed", ["x"]), put(*first, "duration_s", 1.0),
            put(*first, "status", "infeasible"), put(*first, "folder", "../elsewhere"), put(*first, "trial", 3),
            put(*first, "values", "input_w", 41.0), put(*first, "design_sha256", "0"), put(*first, "snapshot", "0"),
            put(*first, "evidence", {}), put(*first, "run_id", "../../x"), put(*first, "image_id", "sha256:0"),
            put("searches", 1, "infeasible", 0), put("searches", 1, "trials", 2, "status", "feasible"),
            put("searches", 1, "trials", 2, "failed", []), put("searches", 2, "seed", 1), put("searches", []),
            put("searches", 0, "best_score", 950.0), put("searches", 0, "best_trial", 1),
            put("searches", 0, "evaluator_s", 1.0), put("searches", 0, "change_pct", 80.0),
            lambda d: d["searches"][3]["trials"].pop(), lambda d: d["searches"].pop(),
            lambda d: d["searches"].reverse(), lambda d: d.pop("baseline_again"), lambda d: d.pop("host"),
        ]  # fmt: skip
        out, clean = self.copy()
        for index, change in enumerate(cases):
            data = json.loads(json.dumps(clean))
            change(data)
            with self.subTest(case=index):
                self.refuse(out, data, "results.json is not the report")
                with contextlib.suppress(Exception):  # A broken report may have no summary at all.
                    (out / "REPORT.md").write_text(ota.report(data))
                ota.benchmark.write(out / "results.json", data)
                self.refuse(out, data)
        self.store(out, clean)
        ota.verify_sizing(out, clean, CHAIN["id"])
        for data in ([], None, "x", 1, {}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ota.verify_sizing(out, data, CHAIN["id"])
        for image in ("sha256:" + "b" * 64, "", None):
            with self.subTest(image=image), self.assertRaises(ValueError):
                ota.verify_sizing(out, clean, image)
        (out / "REPORT.md").write_text(ota.report(clean).replace("906.21", "996.21"))
        self.refuse(out, clean, "REPORT.md does not match")

    def test_consistent_hashes_do_not_hide_inconsistent_measurements(self):
        def everywhere(**factors):
            def change(m):
                for row in (m, *m["corners"].values()):
                    row.update({k: row[k] * f for k, f in factors.items() if k in row})
            return change

        def rounded(m):
            m["fom"] = round(m["fom"], 4)

        def better_corner(m):
            m["fom"] = sorted(r["fom"] for r in m["corners"].values())[1]

        def lost_corner(m):
            del m["corners"]["tt_-40"]

        def area(m):
            m["gate_area_um2"] -= 5

        def illegal(m):
            m["illegal_lines"] = -1

        arithmetic, printed = "power or FOM does not follow", "is not the value in the log"
        for change, message in (
            (everywhere(fom=1.01), arithmetic), (everywhere(power_uw=0.9), arithmetic),
            (everywhere(ugb_mhz=1.01), arithmetic), (everywhere(ugb_mhz=1.01, fom=1.01), printed),
            (everywhere(gain_db=1.01), printed), (everywhere(pm_deg=1.01), printed),
            (rounded, "not the worst"), (better_corner, "not the worst"), (lost_corner, "seven corners"),
            (area, "gate area"), (illegal, "gate area or metrics"),
        ):  # fmt: skip
            for names in (None, ["one-at-a-time/trial-3"]):
                with self.subTest(message=message, names=names):
                    self.refuse(self.forge(change, names), message=message)

    def test_one_measurement_cannot_stand_in_for_another(self):
        out, data = self.copy()
        shutil.rmtree(out / "baseline-again")
        shutil.copytree(out / "baseline", out / "baseline-again")
        data["baseline_again"] = dict(data["baseline"], folder="baseline-again")
        self.store(out, data)
        self.refuse(out, data, "stands in for two")

    def test_extra_trials_and_links_are_refused(self):
        for name in ("built-in-seed-3", "guided/trial-5", "guided/trial-1/runs/ota/20261230-010203-ffffff"):
            out, data = self.copy()
            (out / name).mkdir()
            with self.subTest(extra=name):
                self.refuse(out, data, "Unexpected or missing files")
        for name in ("results.json", "REPORT.md", "guided", "guided/trial-1", "guided/trial-1/runs", "baseline/result.json"):
            out, data = self.copy()
            (out / name).rename(out.parent / "moved")
            (out / name).symlink_to(out.parent / "moved")
            with self.subTest(link=name):
                self.refuse(out, data, "linked")

    def test_other_scores_are_a_valid_run_but_not_the_published_one(self):
        out = self.home / "other"
        self.assertEqual(make_run(out, 1.002), 0)
        self.refuse(out, message="Not the published result")
        # A run with other seeds completes too. It only is not the reference comparison.
        out = self.home / "seeds"
        self.assertEqual(make_run(out, 1.0, "--seeds", "2"), 0)
        self.refuse(out, message="published seeds")

    def test_the_published_page_may_not_drift_from_the_evidence(self):
        page = ota.PUBLISHED.read_text(encoding="utf-8")
        path = self.home / ota.PUBLISHED.name
        out, data = self.copy()
        for old, new in (("| 906.2121 | +8.00% |", "| 916.2121 | +9.19% |"), ("+8.00%", "+9.00%"),
                         ("| Built-in, seed 2 | 851.0063 | +1.42% | 2 |", "| Built-in, seed 2 | 851.0063 | +1.42% | 1 |"),
                         ("38.30 dB", "39.30 dB"), ("to 102 µm²", "to 90 µm²"), ("| Guided | 906", "| Best | 906")):  # fmt: skip
            self.assertEqual(page.count(old), 1, old)
            path.write_text(page.replace(old, new), encoding="utf-8")
            with self.subTest(new=new), patch.object(ota, "PUBLISHED", path):
                self.refuse(out, data)


if __name__ == "__main__":
    unittest.main()
