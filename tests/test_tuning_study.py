"""Controls for the paired sizing study. All ngspice lines in these tests are synthetic."""

import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, context, tune
from scripts import benchmark, tuning_study as study, verify_tuning as proof


def plain(obj):
    return json.loads(json.dumps(obj))


class StudyTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_draws_are_independent_of_fitness_and_use_the_declared_space(self):
        files = context.inputs(cli.load_task("ota5t")["dir"])
        space = tune.parse(files)
        start = tune.read(files, space)
        a = study.Uniform(space, start, [1, 0], seed=2)
        b = study.Uniform(space, start, [1, 0], seed=2)
        first = a.ask(3)
        self.assertEqual(first, b.ask(3))
        randoms = random.Random(2)
        self.assertEqual(first[0], {p["name"]: tune.from_unit(p, randoms.random()) for p in space})
        a.tell([(p, [1, 1]) for p in first])
        b.tell([(p, [0, -1]) for p in first])
        self.assertNotEqual(a.best, b.best)
        self.assertEqual(a.ask(21), b.ask(21))

    def test_summing_instances_keeps_the_half_unit_rounding(self):
        parameters = dict(w1=15.5, l1=1.6, w3=6.6, l3=3.6, w5=5.85, l5=0.75)
        self.assertEqual(proof.device_area("ota5t", parameters), 104.507)
        for task, expected in (("ldo", 104), ("ota5t", 44), ("miller", 447.4)):
            files = context.inputs(cli.load_task(task)["dir"])
            self.assertEqual(proof.device_area(task, tune.read(files, tune.parse(files))), expected)

    def test_incomplete_measurements_are_never_scores(self):
        raw = self.home / "raw"
        for text in ("timeout", "exit 1\nMETRIC gain_db 55", "exit 0\nMETRIC gain_db 50\nMETRIC gain_db 60"):
            raw.write_text(text)
            with self.assertRaises(ValueError):
                proof.raw(raw)
        raw.write_text("exit 0\nMETRIC gain_db 50\nMETRIC ugb failed\nMETRIC idd nan\n")
        self.assertEqual(proof.raw(raw), dict(gain_db=50))
        self.assertNotIn("fom", proof.amplifier(cli.load_task("ota5t"), proof.raw(raw)))
        self.assertNotIn("slew_vus", proof.amplifier(cli.load_task("miller"), dict(low=0.8, high=1, slew_rise=5e6, slew_fall=4e6)))
        self.assertNotIn("pm_deg", proof.regulator(dict(ph0_hi=1, ph0_lo=0, ph_hi=-1, ph_lo=-1)))
        self.assertNotIn("step_mv", proof.regulator(dict(vmin=1, vmax=1.2, vstart=1.2, vend=1.01)))
        self.assertEqual(proof.regulator(dict(iq_hi=22e-6, iq_lo=18e-6, noise_hi=1e-6, noise_lo=2e-6)),
                         dict(iq_ua=22, noise_uv=2))

    def test_score_direction_missing_pairs_and_intervals(self):
        def case(a, b, name="ldo"):
            runs = [dict(method=m, seed=i, score=v, passed=0, incomplete=0, improved=False)
                    for m, scores in (("tune", a), ("random", b)) for i, v in enumerate(scores)]
            return study.summary(cli.load_task(name), dict(starter={"passed": False}, runs=runs))
        # Lower current is better, a higher amplifier score is better.
        data = case([10] * 10, range(5, 15))
        self.assertEqual([data[k] for k in ("tune_wins", "ties", "random_wins")], [4, 1, 5])
        self.assertEqual(data["median_interval"], [-4, 3])
        self.assertEqual(data["median_difference"], -0.5)
        self.assertEqual(data["full_range"], [-5, 4])
        self.assertEqual(case([10], [5], "miller")["tune_wins"], 1)
        data = case([None, 2, None], [None, None, 1])
        self.assertEqual([data[k] for k in ("tune_wins", "ties", "random_wins")], [1, 1, 1])
        self.assertNotIn("median_interval", data)
        self.assertEqual(data["tune"]["median"], 2)
        for seeds in ([1, 0], [-1], [1, 1], [], [False], [10]):
            with self.subTest(seeds=seeds), self.assertRaisesRegex(ValueError, "seeds"):
                study.plan(["ldo"], seeds)

    @staticmethod
    def evaluation(task, *, runs):
        key = cli.new_run_id()
        directory = runs / task["name"] / key
        directory.mkdir(parents=True)
        (directory / "log.txt").write_text("Synthetic simulation\n")
        files = context.inputs(task["dir"])
        values = tune.read(files, tune.parse(files))
        metrics = dict(area_um2=proof.device_area("ota5t", values), illegal_lines=0, gain_db=40.0,
                       ugb_mhz=8.0, power_uw=21.6, pm_deg=88.3268, fom=666.6667)
        stats = {k: v for k, v in metrics.items() if k not in ("area_um2", "illegal_lines")}
        metrics["corners"] = {}
        for case in proof.CORNERS:
            (directory / f"tb_{case}.spice").write_text("Fixed deck")
            (directory / f"tb_{case}.measures").write_text(
                "exit 0\nMETRIC idd 1.2e-5\nMETRIC ugb 8e6\nMETRIC phase_rad -1.6\nMETRIC gain_db 40\n"
            )
            metrics["corners"][case] = stats
        benchmark.write(directory / "metrics.json", metrics)
        return dict(image_id=task["image_id"], run_id=key, metrics=metrics, **cli.judge(task, metrics))

    def test_offline_verification_rebuilds_every_proposal_and_checks_every_corner(self):
        ref = json.loads(benchmark.REFERENCE.read_text())
        tools = dict(id="sha256:" + "1" * 64, digests=[ref["image"]], platform=ref["platform"],
                     versions={"open_pdks": "test", "ngspice": "test"}, trial_cpus=4, trial_memory_gib=8)
        out = self.home / "experiment"
        with (patch.object(benchmark, "toolchain", return_value=tools),
              patch.object(cli, "evaluate", side_effect=self.evaluation) as evaluate,
              contextlib.redirect_stdout(io.StringIO())):
            study.execute(out, ["ota5t"], [1])
            self.assertEqual(evaluate.call_count, 49)
        with patch.object(cli, "evaluate", side_effect=AssertionError("verification ran a tool")):
            report = study.verify(out)
            data = report["experiments"]["ota5t"]
            self.assertEqual([r["method"] for r in data["runs"]], ["random", "tune"])
            self.assertEqual(report["comparison"]["ota5t"]["ties"], 1)
            clone = plain(report)
            clone["experiments"]["ota5t"]["runs"][1]["trials"][7]["metrics_sha256"] = "0" * 64
            self.assertNotEqual(study.decisions(clone), study.decisions(report))
            target = out / "raw" / "ota5t" / data["runs"][0]["trials"][3]["run_id"] / "tb_ss_27.measures"
            content = target.read_text()
            target.write_text(content.replace("gain_db 40", "gain_db 30"))
            with self.assertRaisesRegex(ValueError, "raw readings"):
                study.verify(out)
            target.write_text(content)
            trace = out / "traces/ota5t-1-random.json"
            edited = study.read(trace)
            edited["trials"][0]["values"]["w1"] = 1
            benchmark.write(trace, edited)
            with self.assertRaisesRegex(ValueError, "trace changed"):
                study.verify(out)
            benchmark.write(trace, data["runs"][0])
            with self.assertRaisesRegex(ValueError, "Missing sizing"):
                study.measure(out, report["plan"], tools, None)
            wrong = plain(report["experiments"])
            wrong["ota5t"]["runs"][0] = None
            with self.assertRaisesRegex(ValueError, "Incomplete search"):
                study.measure(out, report["plan"], tools, wrong)
            data["runs"].pop()
            benchmark.write(out / "report.json", report)
            (out / "SHA256SUMS").write_text(benchmark.sha(out / "report.json") + "  report.json\n")
            with self.assertRaisesRegex(ValueError, "Incomplete sizing"):
                study.verify(out)
