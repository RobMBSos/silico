import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from harness import adc, assistant, baseband, cli, context, mixer, noise, radar, stages, story, studies


def vco(cap, tail, low, high, swing, dbc=None):
    """An option as the Assistant saves it, with a straight tuning curve."""
    rows = [[i * 0.15, low + (high - low) * i / 8, swing] for i in range(9)]
    inside = low <= 5.8 <= high
    readings = {"Minimum (GHz)": low, "Maximum (GHz)": high}
    if dbc is not None:
        readings[studies.NOISE] = dbc
    return {
        "name": "Version",
        "reason": "",
        "blocks": [],
        "values": {"target": 5.8, "cap": cap, "tail": tail},
        "result": {"rows": rows, "estimate": 1.2 * (5.8 - low) / (high - low) if inside else None},
        "test": {"readings": readings},
    }


def lna(gate, gain, noise_db, passed):
    values = {"gate": gate, "source": 0.2, "drain": 2.0, "input_w": 100, "cascode_w": 100}
    return {
        "name": "Version",
        "reason": "",
        "blocks": [],
        "values": values,
        "source": "* lna",
        "test": {"readings": {"s21_db": gain, "nf_db": noise_db}, "passed": passed, "failed": []},
    }


LNA = {
    "constraints": [{"metric": "illegal_lines", "max": 0}, {"metric": "s21_db", "min": 15}],
    "objective": {"metric": "nf_db", "direction": "minimize"},
}
PLAN = {"designs": {"vco": "osc", "lna": "amp"}, "specs": {"ghz": 5.8}}


class StoryTest(unittest.TestCase):
    stamp = "20261216"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "assistant").mkdir()
        self.count = 0

    def save(self, bench, *options, name="codex", **more):
        self.count += 1
        key = f"{self.stamp}-10000{self.count}-aaaaaaaa"
        report = {"id": key, "name": name, "bench": bench, "prompt": "Make it", "stage": "Complete"}
        report |= {"options": list(options), "next": "", **more}
        (self.root / "assistant" / f"{key}.json").write_text(json.dumps(report))
        return key

    def tell(self, **more):
        return story.of(self.root, {"lna": LNA}.get, **more)

    def test_nothing_run_yet(self):
        self.assertIsNone(self.tell())

    def test_a_reached_target_says_what_is_still_open(self):
        # Invented straight tuning curves isolate changes in capacitance and current.
        self.save("vco", vco(320, 1.15, 5.5, 6.1, 1.25), vco(280, 1, 6.1, 6.7, 0.75))
        self.save("vco", vco(320, 1, 5.51, 6.11, 0.75), vco(320, 1.05, 5.51, 6.12, 0.95))
        self.save("vco", vco(320, 1, 5.51, 6.11, 0.75), vco(320, 1.15, 5.5, 6.1, 1.25))
        told = self.tell(plan=PLAN, block="osc")
        self.assertEqual((told["state"], told["points"], told["runs"], told["good"]), ("reached", 4, 3, 3))
        self.assertEqual([(r["metric"], r["state"]) for r in told["limits"]], [("noise_dbc", "untested")])
        self.assertEqual(told["plan"]["block"], "vco")
        # The best version is the one that swings the most, read from its latest run.
        self.assertEqual((told["best"]["values"]["tail"], told["best"]["why"]), (1.15, "swing"))
        self.assertTrue(told["best"]["report"].endswith("3-aaaaaaaa"))
        self.assertEqual(told["retest"], {"target": 5.8, "cap": 320, "tail": 1})
        moves = {i["key"]: {m["metric"]: m["little"] for m in i["moves"]} for i in told["inputs"]}
        self.assertEqual(moves, {"cap": {"centre_ghz": False}, "tail": {"centre_ghz": True, "swing_v": False}})

    def test_a_measured_phase_noise_meets_or_misses_the_limit_of_the_plan(self):
        self.save("vco", vco(320, 1.15, 5.5, 6.1, 1.25, -121), vco(320, 1, 5.51, 6.11, 0.75, -114))
        told = self.tell(plan=PLAN, block="osc")
        self.assertEqual((told["state"], told["best"]["why"], told["retest"]), ("reached", "noise", None))
        self.assertEqual((told["limits"][0]["state"], told["limits"][0]["value"]), ("met", -121))
        self.save("vco", vco(320, 0.85, 5.5, 6.1, 1.15, -68), vco(320, 0.7, 5.51, 6.11, 1, -72))
        self.assertEqual(self.tell(plan=PLAN, block="osc")["good"], 2)

    def test_mixer_prefers_lower_noise_within_both_limits(self):
        def option(width, loss, corner, output):
            return {
                "values": {"width": width, "swing": 1, "bias": 0.65, "cap": 1},
                "test": {"readings": {mixer.LOSS: loss, mixer.CORNER: corner, mixer.OUTPUT: output, mixer.DRIVE: 1}},
            }

        plan = {"designs": {"mixer": "mix"}, "specs": {"ghz": 5.8}}
        self.save("mixer", option(16, 8.5, 50, 30), option(20, 7, 120, 35))
        told = self.tell(plan=plan, block="mix")
        self.assertEqual((told["state"], told["good"]), ("short", 0))
        self.assertEqual([r["state"] for r in told["limits"]], ["missed", "met"])
        self.save("mixer", option(24, 3, 10, 55), option(28, 4, 8, 40))
        for told in (self.tell(), self.tell(plan=plan, block="mix")):
            self.assertEqual((told["state"], told["good"], told["best"]["option"]), ("reached", 2, 1))
            self.assertEqual([r["value"] for r in told["limits"]], [4, 8])

    def test_an_amplifier_is_judged_by_its_noise_and_its_gain(self):
        def option(width, slow, gain):
            readings = {baseband.NF: 11, baseband.SLOW: slow, baseband.GAIN: gain, baseband.NOISE: 1700, baseband.POWER: 0.5}
            return {"values": {"width": width, "length": 1, "tail": 400, "load": 2}, "test": {"readings": readings}}

        plan = {"designs": {"baseband": "amp"}, "specs": {"ghz": 24.1}}
        self.save("baseband", option(100, 72, 14), option(200, 66, 9))
        told = self.tell(plan=plan, block="amp")
        self.assertEqual((told["state"], told["good"], told["plan"]["usable"]), ("short", 0, True))
        # The closest version misses the least: the one that is only short of gain.
        self.assertEqual(told["best"]["values"]["width"], 100)
        self.assertEqual([(r["metric"], r["state"]) for r in told["limits"]], [("bb_nf_db", "met"), ("bb_nf1_db", "missed"), ("bb_gain_db", "met")])
        self.save("baseband", option(400, 59, 14), option(800, 56, 14.5))
        for told in (self.tell(), self.tell(plan=plan, block="amp")):
            self.assertEqual((told["state"], told["good"], told["best"]["values"]["width"]), ("reached", 2, 800))
            self.assertEqual([r["value"] for r in told["limits"]], [11, 56, 14.5])
            self.assertEqual((told["best"]["readings"]["noise"], told["best"]["readings"]["power"]), (1700, 0.5))

    def test_a_converter_is_judged_by_its_useful_bits(self):
        def option(pair, bits):
            readings = {adc.BITS: bits, adc.LINE: 1, adc.SLOW: 20, adc.ONCE: 20, adc.STEP: 24, adc.CLOCK: 16, adc.POWER: 0.1}
            return {"values": {"pair": pair, "length": 1, "load": 10, "bits": 14}, "test": {"readings": readings}}

        self.save("adc", option(100, 11.2), option(200, 11.7))
        told = self.tell()
        self.assertEqual((told["state"], told["good"], told["best"]["values"]["pair"]), ("short", 0, 200))
        self.assertEqual([(r["metric"], r["min"], r["state"]) for r in told["limits"]], [("bits", 12.0, "missed")])
        self.save("adc", option(300, 12.1), option(400, 12.4))
        told = self.tell(plan={"designs": {"adc": "conv"}, "specs": {"ghz": 5.8}}, block="conv")
        self.assertEqual((told["state"], told["good"], told["best"]["values"]["pair"]), ("reached", 2, 400))
        self.assertEqual(told["best"]["readings"]["slow"], 20)

    def test_a_missed_target_keeps_the_closest(self):
        self.save("vco", vco(260, 1, 6.3, 6.9, 0.9), vco(300, 1, 5.9, 6.5, 1.15))
        told = self.tell()
        self.assertEqual((told["state"], told["best"]["values"]["cap"], told["best"]["why"]), ("short", 300, "closest"))

    def test_limits_of_the_evaluator_and_of_the_plan(self):
        # An older run has no value for the inputs added later: they were at their start.
        self.save("lna", lna(3.5, 14.0, 2.0, False), lna(3.0, 15.5, 3.4, True))
        told = self.tell()
        self.assertEqual((told["state"], told["good"], told["best"]["values"]["gate"]), ("reached", 1, 3.0))
        start = {key: value for key, _, value, *_ in assistant.PARAMS["lna"]}
        self.assertEqual(told["best"]["values"]["bias_l"], start["bias_l"])
        self.assertEqual([r["metric"] for r in told["limits"]], ["s21_db"])
        # The plan asks for 3 dB of noise, which the evaluator alone does not.
        told = self.tell(plan=PLAN, block="amp")
        states = {r["metric"]: r["state"] for r in told["limits"]}
        self.assertEqual((told["state"], told["good"]), ("short", 0))
        self.assertIn("untested", states["pdc_mw"])
        self.assertIn("missed", states.values())

    def test_a_search_that_met_no_limit_is_an_answer(self):
        search = {"verdict": {"state": "never", "points": 48, "limits": []}, "points": []}
        self.save("lna", lna(3.5, 14.0, 2.0, False), lna(3.0, 13.5, 3.4, False), search=search)
        self.assertEqual(self.tell()["state"], "stuck")

        # One that was stopped, or that ran on another test, says nothing.
        self.save("lna", lna(3.5, 14.0, 2.0, False), lna(3.0, 13.5, 3.4, False), search=search | {"stopped": True})
        self.assertEqual(self.tell()["state"], "stuck")
        (self.root / "assistant" / "20261216-100001-aaaaaaaa.json").unlink()
        self.assertEqual(self.tell()["state"], "short")

    def test_a_version_that_meets_the_noise_limit_wins_over_a_wider_one(self):
        self.save("vco", vco(497, 1.2, 5.7, 5.9, 1, -70), vco(504, 0.8, 5.75, 5.85, 0.9, -93))
        told = self.tell(plan=PLAN, block="osc")
        self.assertEqual((told["state"], told["best"]["option"], told["good"]), ("reached", 1, 1))
        self.assertEqual(told["covered"], 2)

    def test_a_new_target_judges_every_sweep_again(self):
        self.save("vco", vco(497, 1.2, 5.7, 5.9, 1, -93), vco(500, 1.2, 5.71, 5.89, 1, -95))
        moved = [vco(c, 1, 5.9, 6.1, 1) for c in (400, 401)]
        for option in moved:
            option["values"]["target"] = 6.4
        self.save("vco", *moved)
        told = self.tell()
        self.assertEqual((told["state"], told["target"], told["covered"]), ("short", 6.4, 0))
        self.assertTrue(told["best"]["readings"]["margin_mhz"] < 0)
        moved[0]["values"]["target"] = moved[1]["values"]["target"] = 5.95
        self.save("vco", *moved)
        # The old sweeps hold no 5.95 GHz, and their noise was measured at 5.8 GHz.
        self.assertTrue(all("noise_dbc" not in p["readings"] for p in story.points(story.reports(self.root), "vco")))

    def test_the_newest_limits_judge_every_version(self):
        for gate, gain, least in ((3, 16, 15), (4, 17, 18)):
            option = lna(gate, gain, 2, gain >= least)
            option["evaluation"] = {"supply": 1.2, "limits": {"s21_db": {"min": least}}}
            self.save("lna", option)
        told = self.tell()
        self.assertEqual((told["state"], told["points"], told["apart"]), ("short", 2, 0))
        self.assertEqual((told["limits"][0]["min"], told["best"]["values"]["gate"]), (18, 4))
        # Other conditions are another experiment.
        option = lna(5, 19, 2, True)
        option["evaluation"] = {"supply": 1.5, "limits": {"s21_db": {"min": 18}}}
        self.save("lna", option)
        told = self.tell()
        self.assertEqual((told["state"], told["points"], told["apart"]), ("reached", 1, 2))

    def test_a_test_without_numbers_is_no_result(self):
        empty = lna(3, 13, 2, False)
        empty["test"]["readings"] = {}
        self.save("lna", empty, lna(4, 14, 2, False))
        told = self.tell()
        self.assertEqual((told["points"], told["best"]["option"]), (1, 1))

    def test_versions_of_another_circuit_are_not_compared(self):
        def tested(gate, size, noise_db):
            option = lna(gate, 16, noise_db, True)
            option["source"] = f"XLg a b ind l={gate}n w=5u\nXCin c d cap w={size}u l={size}u\n"
            option["evaluation"] = {"supply": 1.2, "limits": {"s21_db": {"min": 15}}}
            return option

        self.save("lna", tested(3, 30, 2.0), tested(4, 30, 2.1))
        self.assertEqual((self.tell()["points"], self.tell()["apart"]), (2, 0))
        # The input changes the inductor in both. The capacitor is another one, so it is another circuit.
        self.save("lna", tested(5, 20, 2.5), tested(6, 20, 2.6))
        told = self.tell()
        self.assertEqual((told["points"], told["apart"], told["best"]["values"]["gate"]), (2, 2, 5))

    def test_older_runs_are_compared_by_what_they_kept(self):
        def kept(gate, size, *missing):
            option = lna(gate, 16, gate / 2, True)
            option["source"] = f"XLg a b ind l={gate}n w=5u\nXCin c d cap w={size}u l={size}u\n"
            option["evaluation"] = {"supply": 1.2, "limits": {"s21_db": {"min": 15}}}
            option["setup"] = f"setup of {size}"
            return {k: v for k, v in option.items() if k not in missing}

        for missing in (("evaluation", "setup"), ("source",), ("evaluation",)):
            with self.subTest(missing=missing):
                self.count = 0
                self.save("lna", kept(3, 30, *missing), kept(4, 30, *missing))
                self.save("lna", kept(5, 20, *missing), kept(6, 20, *missing))
                told = self.tell()
                self.assertEqual((told["points"], told["apart"], told["best"]["values"]["gate"]), (2, 2, 5))

    def bench(self, least, goal="nf_db", size=30):
        """Use the installed 10 GHz amplifier under a different name, with one new limit and goal."""
        files = context.inputs(cli.ROOT / "tasks" / "rf" / "lna10")
        files["design/lna.spice"] = files.pop("design/lna10.spice")
        del files["design/tune.json"]
        way = "maximize" if goal == "s21_db" else "minimize"
        config = {
            "objective": {"metric": goal, "direction": way},
            "constraints": [{"metric": "s21_db", "min": least}],
        }
        files["task.toml"] = (
            f'[objective]\nmetric = "{goal}"\ndirection = "{way}"\n'
            f'[[constraints]]\nmetric = "s21_db"\nmin = {least}\n'
        )
        path = "design/lna.spice"
        self.assertIn("w=45u l=45u", files[path])
        files[path] = files[path].replace("w=45u l=45u", f"w={size}u l={size}u")
        return {**config, "snapshot": files, "image_id": "test"}

    def version(self, gate, gain, noise_db, task):
        least = task["constraints"][0]["min"]
        option = lna(gate, gain, noise_db, gain >= least)
        option["source"] = task["snapshot"]["design/lna.spice"]
        option["evaluation"] = assistant.evaluation("lna", task, option["source"])
        return option

    def job(self, stamp, task, gain):
        folder = self.root / "jobs" / f"{stamp}-abcdab"
        (folder / "runs").mkdir(parents=True)
        (folder / "selection.json").write_text(json.dumps({"task": "lna"}))
        context.materialize(task["snapshot"], folder / "tasks" / "rf" / "lna")
        passed = gain >= task["constraints"][0]["min"]
        row = {"status": "baseline", "passed": passed, "metrics": {"s21_db": gain, "nf_db": 2}}
        (folder / "runs" / "experiments.jsonl").write_text(json.dumps(row))

    def met(self):
        return {s["key"]: s["count"] for s in stages.of(self.root, {"name": "lna"})}["limits"]

    def test_the_limits_of_a_newer_local_run_judge_the_assistant_too(self):
        old = self.bench(15)
        self.save("lna", self.version(3, 16, 2, old), self.version(4, 17, 2, old))
        self.assertEqual(self.met(), 2)
        self.job("20261217-100000", self.bench(19), 17)
        told = self.tell()
        self.assertEqual((told["state"], told["limits"][0]["min"], told["good"], self.met()), ("short", 19, 0, 0))
        # An idea without a test measures nothing, so the limits stay.
        self.stamp = "20261218"
        self.save("lna", {"name": "A", "values": {}}, {"name": "B", "values": {}})
        told = self.tell()
        self.assertEqual((told["state"], told["limits"][0]["min"], told["good"], self.met()), ("short", 19, 0, 0))

    def test_a_changed_circuit_that_passes_stands_on_its_own_numbers(self):
        old = self.bench(15)
        self.save("lna", self.version(3, 12, 2, old), self.version(4, 13, 2, old))
        # A model changed the circuit and its run kept a version that passes. The versions before it
        # were tested with another netlist, so none of them compares.
        folder = self.root / "jobs" / "20261217-100000-abcdab"
        (folder / "runs").mkdir(parents=True)
        (folder / "selection.json").write_text(json.dumps({"task": "lna", "agents": "codex"}))
        context.materialize(self.bench(15, size=20)["snapshot"], folder / "tasks" / "rf" / "lna")
        rows = [
            {"status": "baseline", "passed": False, "metrics": {"s21_db": 13, "nf_db": 2}},
            {"status": "keep", "passed": True, "metrics": {"s21_db": 16, "nf_db": 2}},
        ]
        (folder / "runs" / "experiments.jsonl").write_text("\n".join(map(json.dumps, rows)))
        told = self.tell()
        self.assertEqual((told["state"], told["points"], told["best"]), ("reached", 0, None))
        self.assertEqual([(r["metric"], r["state"], r["value"]) for r in told["limits"]], [("s21_db", "met", 16)])
        # One that still misses is short of the limit, not waiting for a test.
        rows[1] = {"status": "keep", "passed": False, "metrics": {"s21_db": 14, "nf_db": 2}}
        (folder / "runs" / "experiments.jsonl").write_text("\n".join(map(json.dumps, rows)))
        told = self.tell()
        self.assertEqual((told["state"], told["limits"][0]["state"]), ("short", "missed"))

    def test_the_time_settings_of_a_run_do_not_change_its_test(self):
        # A local run writes its own [research] section into its copy of the test. It measures the same.
        bench = self.bench(15)
        self.save("lna", self.version(3, 16, 2, bench))
        timed = {**bench, "snapshot": {**bench["snapshot"]}}
        timed["snapshot"]["task.toml"] += "\n[research]\nminutes=0\npatience=0\nreview=false\n"
        self.job("20261217-100000", timed, 16)
        told = self.tell()
        self.assertEqual((told["state"], told["points"], told["apart"]), ("reached", 1, 0))

    def test_simulated_chips_stand_beside_the_best_version(self):
        bench = self.bench(15)
        options = [self.version(3, 16, 2, bench), self.version(4, 17, 2.4, bench)]
        key = self.save("lna", *options)
        self.assertIsNone(self.tell()["best"]["chips"])
        (self.root / "assistant" / "chips").mkdir()

        def chips(i, passed, limits=None):
            said = {**options[i]["evaluation"], **({"limits": limits} if limits else {})}
            path = self.root / "assistant" / "chips" / f"{key}-{i}.json"
            path.write_text(json.dumps({"evaluation": said, "result": {"passed": passed, "chips": 200}}))

        chips(0, 138)
        chips(1, 149)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["best"]["chips"]), (3, {"passed": 138, "count": 200}))
        self.assertEqual((told["steady"]["passed"], told["steady"]["values"]["gate"], told["steady"]["sure"]), (149, 4, False))
        # The limits that the failing chips miss come with the count, the most missed first.
        path = self.root / "assistant" / "chips" / f"{key}-0.json"
        kept = json.loads(path.read_text())
        kept["result"]["metrics"] = [{"metric": "nf_db", "failed": 4}, {"metric": "s21_db", "failed": 60}, {"metric": "s11_db", "failed": 0}]
        path.write_text(json.dumps(kept))
        self.assertEqual(self.tell()["best"]["chips"], {"passed": 138, "count": 200, "missed": [["s21_db", 60], ["nf_db", 4]]})
        # With the spread of a missed limit known, a search can aim further inside it.
        kept["result"]["metrics"][1].update(min=15, mean=15.5, sd=1.0, fixed=16, values=[14.0, 17.0], silent=0)
        path.write_text(json.dumps(kept))
        self.assertIs(self.tell()["best"]["chips"]["room"], True)
        kept["result"].pop("metrics")
        path.write_text(json.dumps(kept))
        # Too many chips of the first version fail and clearly more of the other pass: the story carries on with that one.
        chips(1, 190)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["best"]["chips"]["passed"], told["best"]["option"], told["steady"]), (4, 190, 1, None))
        self.assertEqual((told["cheaper"]["passed"], told["cheaper"]["values"]["gate"]), (138, 3))
        # With 95 of 100 or more, the version that the fixed test ranks first stays.
        chips(0, 192)
        chips(1, 200)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["cheaper"], told["steady"]["sure"]), (3, None, True))
        chips(0, 138)
        # Chips judged by other limits say nothing here.
        chips(1, 190, {"s21_db": {"min": 3}})
        self.assertIsNone(self.tell()["steady"])
        # Chips from the results page of a build count for the same circuit and limits.
        folder = self.root / "builds" / "20261217-120000-abcdef"
        context.materialize(bench["snapshot"] | {"design/lna.spice": options[1]["source"]}, folder / "task")
        (folder / "build.json").write_text(json.dumps({"task": "lna", "image": cli.image_for("lna")}))
        (folder / "chips.json").write_text(json.dumps({"passed": 180, "chips": 200}))
        (self.root / "assistant" / "chips" / f"{key}-1.json").unlink()
        told = self.tell()
        self.assertEqual((told["best"]["chips"]["passed"], told["cheaper"]["passed"], told["steady"]), (180, 138, None))
        # Both versions can be kept for an export, the better one first.
        self.assertEqual([(v["values"]["gate"], v["metric"], v["value"]) for v in self.tell()["passing"]], [(3, "nf_db", 2), (4, "nf_db", 2.4)])

    def test_a_search_with_room_leads_to_the_chips_of_what_it_found(self):
        bench = self.bench(15)
        options = [self.version(3, 16, 2, bench), self.version(4, 17, 2.4, bench)]
        first = self.save("lna", options[0])
        (self.root / "assistant" / "chips").mkdir()

        def chips(key, i, passed):
            path = self.root / "assistant" / "chips" / f"{key}-{i}.json"
            path.write_text(json.dumps({"evaluation": options[i]["evaluation"], "result": {"passed": passed, "chips": 100}}))

        chips(first, 0, 80)
        told = self.tell()
        self.assertEqual((told["roomed"], told["roomy"]), (0, None))
        # A search with room that started from the best version found another one that passes.
        hunt = {"room": [{"metric": "s21_db", "bound": "min", "limit": 15, "aim": 16.5}], "verdict": {"state": "pass"}, "start": options[0]["values"]}
        # One that came no nearer to its aims counts as a search and offers no version.
        barely = self.save("lna", *options, name="local-search", search={**hunt, "roomy": False, "closed": 0.014})
        told = self.tell()
        self.assertEqual((told["roomed"], told["roomy"]), (1, None))
        (self.root / "assistant" / f"{barely}.json").unlink()
        hunt["closed"] = 0.6
        found = self.save("lna", *options, name="local-search", search=hunt)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["roomed"]), (3, 1))
        self.assertEqual((told["roomy"]["report"], told["roomy"]["option"], told["roomy"]["values"]["gate"], told["roomy"]["chips"]), (found, 1, 4, None))
        # Its chips do no better: the count stays with it and the first version stays the best.
        chips(found, 1, 82)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["roomy"]["chips"]["passed"], told["steady"]["sure"]), (3, 82, False))
        # Clearly more of its chips pass: the story carries on with it, and no search has started from it yet.
        chips(found, 1, 97)
        told = self.tell()
        self.assertEqual((told["best"]["values"]["gate"], told["best"]["chips"]["passed"], told["cheaper"]["passed"]), (4, 97, 80))
        self.assertEqual((told["roomed"], told["roomy"]), (0, None))
        # A point of the search that is a hair better on the goal does not take the place of a version with chips.
        chips(found, 1, 82)
        hair = self.version(3, 16, 1.99, bench)
        hair["values"] = {**hair["values"], "input_w": 161}
        self.save("lna", hair)
        told = self.tell()
        self.assertEqual((told["best"]["readings"]["nf_db"], told["best"]["chips"]["passed"], told["roomed"]), (2, 80, 1))
        # One that is clearly better does.
        hair["test"]["readings"]["nf_db"] = 1.5
        self.save("lna", hair)
        self.assertEqual(self.tell()["best"]["readings"]["nf_db"], 1.5)
        for path in sorted((self.root / "assistant").glob("*.json"))[-2:]:
            path.unlink()
        chips(found, 1, 97)
        # A search that was stopped, or one that started somewhere else, does not count.
        (self.root / "assistant" / f"{found}.json").unlink()
        (self.root / "assistant" / "chips" / f"{found}-1.json").unlink()
        self.save("lna", *options, name="local-search", search={**hunt, "stopped": True})
        self.save("lna", *options, name="local-search", search={**hunt, "start": options[1]["values"]})
        self.assertEqual(self.tell()["roomed"], 0)

    def test_a_newer_local_run_brings_its_goal_and_its_circuit(self):
        old = self.bench(18)
        self.save("lna", self.version(3, 16, 1.5, old), self.version(4, 20, 2.4, old))
        self.job("20261217-100000", self.bench(15, "s21_db"), 13)
        told = self.tell()
        self.assertEqual((told["state"], told["best"]["readings"]["s21_db"], self.met()), ("reached", 20, 2))
        self.job("20261217-110000", self.bench(15, size=20), 13)
        told = self.tell()
        self.assertEqual((told["state"], told["best"], told["points"], told["apart"]), ("moved", None, 0, 2))
        # The next step opens the inputs of the last version tested before the change.
        self.assertEqual(told["tested"], "20261216-100001-aaaaaaaa")
        self.assertEqual((told["limits"][0]["min"], told["limits"][0]["state"], self.met()), (15, "waiting", 0))
        self.assertEqual(story.verdicts(self.root, "lna"), {})

    def test_an_older_version_without_its_conditions_is_not_credited(self):
        old = self.bench(15)
        options = [self.version(g, g + 13, 2, old) for g in (3, 4)]
        for option in options:
            del option["evaluation"]
            option["setup"] = assistant.setup("lna", {**old, "image_id": cli.image_for("lna")})
        self.save("lna", *options)
        # The same test again leaves them in place. Any other one says nothing about them.
        self.job("20261217-100000", old, 16)
        self.assertEqual((self.tell()["state"], self.tell()["points"]), ("reached", 2))
        self.job("20261217-110000", self.bench(14), 16)
        self.assertEqual((self.tell()["state"], self.tell()["apart"]), ("moved", 2))

    def test_relaxed_limits_judge_an_older_local_run_again(self):
        self.job("20261201-090000", self.bench(19), 17)
        self.assertEqual(self.met(), 0)
        new = self.bench(15)
        self.save("lna", self.version(3, 13, 2, new), self.version(4, 14, 2, new))
        self.assertEqual(self.met(), 1)

    def test_inputs_that_do_not_fit_a_new_circuit_leave_no_version_standing(self):
        old, new = self.bench(15), self.bench(19, size=20)
        self.save("lna", self.version(3, 16, 2, old), self.version(4, 17, 2, old))
        source = new["snapshot"]["design/lna.spice"].replace("\nXLg ", "\nxlg ")
        option = {"name": "A", "values": lna(3, 16, 2, True)["values"], "test": {"error": "This source differs."}, "circuit": source}
        option["evaluation"] = assistant.evaluation("lna", new, source)
        self.save("lna", option)
        told = self.tell()
        self.assertEqual((told["state"], told["points"], told["best"], self.met()), ("failed", 0, None, 0))

    def test_a_repeat_without_noise_keeps_the_noise_already_measured(self):
        self.save("vco", vco(497, 1, 5.7, 5.9, 0.5, -72))
        self.save("vco", vco(497, 1, 5.7, 5.9, 0.5))
        self.assertEqual(self.tell()["best"]["readings"]["noise_dbc"], -72)

    def test_many_saved_searches_stay_quick(self):
        points = [lna(round(1 + k / 1000, 3), 14, 2, False) for k in range(3000)]
        self.save("lna", lna(3, 14, 2, False), search={"points": points})
        start = time.perf_counter()
        told = self.tell()
        self.assertLess(time.perf_counter() - start, 5)
        self.assertEqual((told["points"], told["inputs"][0]["from"], told["inputs"][0]["to"]), (3000, 1, 3.999))

    def rated(self, gate, gain, noise_db, least, goal=None):
        option = lna(gate, gain, noise_db, gain >= least)
        option["evaluation"] = {"supply": 1.2, "limits": {"s21_db": {"min": least}}}
        if goal:
            option["evaluation"]["objective"] = {"metric": goal, "direction": "maximize"}
        return option

    def test_the_tighter_of_two_limits_is_the_one_shown(self):
        self.save("lna", self.rated(3, 15, 2, 15), self.rated(4, 17, 2, 15))
        self.save("lna", self.rated(5, 16, 2, 19), self.rated(6, 18, 2, 19))
        told = self.tell(plan=PLAN, block="amp")
        gain = [r for r in told["limits"] if r["metric"] == "s21_db"]
        self.assertEqual([(r["min"], r["value"], r["state"], r["unit"]) for r in gain], [(19, 18, "missed", "dB")])
        # The project page counts with the same limits: the versions that passed before do not any more.
        counts = {s["key"]: s["count"] for s in stages.of(self.root, {"name": "lna"})}
        self.assertEqual((counts["simulated"], counts["limits"]), (4, 0))

    def test_a_stricter_limit_of_the_test_keeps_the_number_of_the_request_beside_it(self):
        for asked, limit, yours in ((12, 15, {"min": 12}), (19, 19, None)):
            self.save("lna", self.rated(4, 17, 2, 15), prompt=(text := f"An LNA with at least {asked} dB of gain"), own=text)
            gain = next(r for r in self.tell()["limits"] if r["metric"] == "s21_db")
            self.assertEqual((gain["min"], gain.get("yours")), (limit, yours))

    def test_a_test_that_has_not_finished_names_the_condition_of_the_request(self):
        self.save("ldo", prompt="An LDO that is stable with 100 nF", stage="Testing")
        load = next(r for r in self.tell()["conditions"] if r["key"] == "load_pf")
        self.assertEqual((load["tested"], load["asked"], load["same"]), ("100 nF", "100 nF", True))

    def test_the_objective_of_the_last_test_decides(self):
        self.save("lna", self.rated(3, 16, 1.5, 15, "s21_db"), self.rated(4, 20, 2.4, 15, "s21_db"))
        self.assertEqual(self.tell()["best"]["values"]["gate"], 4)
        self.save("lna", self.rated(3, 16, 1.5, 15), self.rated(4, 20, 2.4, 15))
        self.assertEqual(self.tell()["best"]["values"]["gate"], 3)

    def test_the_effect_of_an_input_is_shown_on_the_limits_that_were_hard(self):
        # The best version meets the gain limit with nothing to spare, and another version missed it.
        self.save("lna", self.rated(3, 15.1, 2, 15), self.rated(4, 14, 1.8, 15), self.rated(5, 17, 2.4, 15))
        told = self.tell()
        self.assertEqual(told["best"]["values"]["gate"], 3)
        gate = next(i for i in told["inputs"] if i["key"] == "gate")
        self.assertEqual([m["metric"] for m in gate["moves"]], ["s21_db", "nf_db"])

    def test_a_search_is_judged_by_the_limits_in_use(self):
        points = [{"values": lna(g, 0, 0, False)["values"], "test": lna(g, 16 - g, 2, False)["test"]} for g in (0.1, 2)]
        search = {"verdict": {"state": "never", "points": 4, "limits": []}, "points": points}
        self.save("lna", self.rated(3, 13, 2, 18), self.rated(4, 12, 2, 18), search=search)
        told = self.tell()
        self.assertEqual((told["state"], told["searched"]), ("stuck", 4))
        self.save("lna", self.rated(5, 11, 2, 15), self.rated(6, 10, 2, 15))
        told = self.tell()
        self.assertEqual((told["state"], told["best"]["option"], told["best"]["values"]["gate"]), ("reached", None, 0.1))

    def test_a_run_that_failed_is_told_beside_the_results_before_it(self):
        self.save("lna", self.rated(3, 16, 2, 15), self.rated(4, 15, 2, 15))
        late = [self.rated(g, 0, 0, 19) for g in (5, 6)]
        for option in late:
            option["test"] = {"readings": {}, "passed": False, "failed": ["evaluator exited with status 1"]}
        key = self.save("lna", *late)
        told = self.tell()
        # Its limit is the newest, so the version that passed at 15 dB does not count as good.
        self.assertEqual((told["state"], told["limits"][0]["min"], told["points"]), ("short", 19, 2))
        self.assertEqual(told["broken"], {"report": key, "error": "evaluator exited with status 1", "all": True, "again": False})
        self.save("lna", *late, name="local-check", previous=key, previous_option=None)
        self.assertTrue(self.tell()["broken"]["again"])
        self.save("lna", self.rated(7, 20, 2, 19), late[0])
        told = self.tell()
        self.assertEqual((told["state"], told["broken"]["all"]), ("reached", False))

    def hand(self, n, option):
        study = option["result"] | {"values": option["values"], "readings": option["test"]["readings"]}
        path = self.root / "experiments" / f"20261217-10000{n}-aaaaaa.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(study))

    def test_an_oscillator_is_also_read_at_the_frequency_of_the_plan(self):
        self.save("vco", vco(497, 1.2, 5.67, 5.93, 1.3, -93), vco(500, 1.0, 5.68, 5.92, 1.1, -91))
        later = vco(490, 1.1, 5.75, 5.95, 1.2, -92)
        later["values"]["target"] = 5.85
        self.hand(1, later)
        plan = {"designs": {"vco": "osc"}, "specs": {"ghz": 5.85}}
        told = self.tell(plan=plan, block="osc", target=5.85)
        # Two wider ranges also hold 5.85 GHz. Only this version had its noise measured there.
        self.assertEqual((told["best"]["manual"], told["best"]["readings"]["noise_dbc"]), (True, -92))
        self.assertEqual((told["points"], told["covered"]), (3, 3))
        self.assertEqual(self.tell(plan=plan, block="osc", target=5.8)["best"]["readings"]["noise_dbc"], -93)
        # Without a plan the measured version still comes before the wider ones.
        self.assertEqual(self.tell(kind="vco", target=5.85)["best"]["readings"]["noise_dbc"], -92)
        # A noise that misses the limit is told, also when a wider version was never measured there.
        later["test"]["readings"][studies.NOISE] = -72
        self.hand(1, later)
        told = self.tell(plan=plan, block="osc", target=5.85)
        self.assertEqual((told["state"], told["limits"][0]["value"], told["good"]), ("short", -72, 0))

    def test_the_noise_is_measured_beside_another_current(self):
        self.save("vco", vco(497, 1.0, 5.70, 5.90, 1), vco(500, 1.0, 5.71, 5.89, 1))
        moved = [vco(c, 1.0, 5.9, 6.1, 1) for c in (400, 401)]
        for option in moved:
            option["values"]["target"] = 5.85
        self.save("vco", *moved)
        told = self.tell()
        self.assertEqual((told["target"], told["retest"]), (5.85, {"target": 5.85, "cap": 497, "tail": 1.2}))

    def test_the_plan_cannot_use_a_test_at_another_carrier(self):
        option = {
            "values": {"width": 20, "swing": 1, "bias": 0.65, "cap": 1},
            "test": {"readings": {mixer.LOSS: 3, mixer.CORNER: 1}},
        }
        self.save("mixer", option, option | {"values": option["values"] | {"width": 24}})
        for ghz, usable in ((5.8, True), (5.85, False)):
            plan = {"designs": {"mixer": "mix"}, "specs": {"ghz": ghz}}
            self.assertEqual(self.tell(plan=plan, block="mix")["plan"]["usable"], usable)

    def test_a_failed_test_is_named(self):
        late = [dict(vco(c, 1, 5.7, 5.9, 1), test={"error": "Sweep timed out."}) for c in (497, 500)]
        self.save("vco", *late)
        told = self.tell()
        self.assertEqual((told["state"], told["broken"]["error"]), ("failed", "Sweep timed out."))

    def test_concepts_and_unfinished_runs(self):
        idea = {"name": "Idea", "reason": "", "blocks": [], "values": {}}
        self.save("", idea, idea)
        self.assertEqual((self.tell()["state"], self.tell()["points"]), ("concept", 0))

    def test_a_suggestion_already_tested_is_marked(self):
        said = "Try tail current of 1.15 mA with target=5.8 GHz and cap=320 fF per side."
        options = vco(320, 1.15, 5.5, 6.1, 1.25), vco(320, 1, 5.51, 6.11, 0.75)
        self.save("vco", *options, next=said)
        # A test started by hand suggests nothing of its own.
        self.save("vco", *options, name="local-check", next="Change one input at a time.")
        told = self.tell()
        self.assertEqual((told["suggestion"], told["repeated"]), (said, True))
        self.save("vco", *options, next=said.replace("1.15 mA", "0.85 mA"))
        self.assertFalse(self.tell()["repeated"])
        self.save("vco", *options, next="Review the papers.")
        self.assertFalse(self.tell()["repeated"])


class NoiseTest(unittest.TestCase):
    def test_a_pulse_shift_is_read_between_settled_cycles(self):
        period, times = 1.0, [4.5 + 24 * k for k in range(3)]
        base = [float(i) for i in range(80)]
        # Every pulse brings the later crossings forward by a hundredth of a cycle.
        pushed = [t - 0.01 * sum(p < t for p in times) for t in base]
        for shift in noise.shifts(base, pushed, times, period):
            self.assertAlmostEqual(shift, 0.0628, places=4)

    def test_the_plan_reads_the_noise_of_its_own_oscillator(self):
        block = next(b for b in radar.BLOCKS if b[0] == "vco")
        self.assertEqual(block[4][0][0], "noise_dbc")

    @unittest.skipUnless(os.environ.get("TEST_EDA") == "1", "needs the simulator image")
    def test_more_current_lowers_the_noise_of_the_starting_oscillator(self):
        loud = studies.simulate("vco", {"target": 5.8, "cap": 497, "tail": 0.8})
        quiet = studies.simulate("vco", {"target": 5.8, "cap": 497, "tail": 1.2})
        self.assertLess(quiet["readings"][studies.NOISE], loud["readings"][studies.NOISE])
        self.assertTrue(-96 < quiet["readings"][studies.NOISE] < -90)
        self.assertAlmostEqual(sum(quiet["noise"]["parts"].values()), 1)


if __name__ == "__main__":
    unittest.main()
