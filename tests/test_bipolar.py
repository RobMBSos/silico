"""The 24 GHz amplifier with bipolar transistors: its own supply, corners and band."""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, conditions, context, projects, radar, rf, spread, studio, trials, tune

NAME = "lna24"


def start():
    return {key: value for key, _, value, *_ in assistant.PARAMS[NAME]}


class BipolarTest(unittest.TestCase):
    def test_request_finds_it(self):
        for text, expected in (
            ("24 GHz LNA", NAME), ("LNA de 24 GHz", NAME), ("SiGe bipolar LNA at 24.125 GHz", NAME),
            ("amplificador de bajo ruido bipolar de 24,1 GHz", NAME), ("LNA at 28 GHz", NAME),
            ("LNA at 15 GHz", ""), ("24 GHz CMOS LNA", ""), ("bipolar LNA at 10 GHz", ""), ("HBT LNA 5.8 GHz", ""),
            ("24 GHz PA", ""), ("24 GHz VCO", ""), ("10 GHz LNA", "lna10"), ("5.8 GHz LNA", "lna"),
        ):  # fmt: skip
            self.assertEqual(projects.classify(text)[1], expected, text)
        self.assertEqual(projects.BENCHES[NAME][2], "IHP bipolar cascode LNA at 24 GHz")

    def test_conditions_of_the_test(self):
        said = {row["key"]: row for row in conditions.rows(NAME, "24 GHz LNA from a 3.3 V supply")}
        self.assertEqual(said["carrier"]["tested"], "24 to 24.25 GHz")
        self.assertEqual(said["supply"]["tested"], "1.9 to 2.1 V")
        self.assertFalse(said["supply"]["same"])
        self.assertTrue(said["carrier"]["same"])
        facts = rf.facts(NAME)
        self.assertEqual((facts["volts"], facts["points"], facts["sweep"]), (2.0, 101, [1.0, 41.0]))
        self.assertEqual(facts["stability"], [1000, 0.1, 100.0])
        self.assertEqual(rf.facts("lna")["stability"], [1991, 0.1, 20.0])
        low, high, points = rf.sweep(NAME)
        seen = {round((low + i * (high - low) / (points - 1)) / 1e9, 6) for i in range(points)}
        self.assertLessEqual({24.0, 24.125, 24.25}, seen)

    def test_start_and_variants(self):
        task = cli.load_task(NAME)
        files = context.inputs(task["dir"])
        source, filename = assistant.rendered(NAME, start(), {"snapshot": files})
        self.assertEqual(source, files["design/" + filename])
        self.assertTrue(tune.read(files, tune.parse(files)))
        root = cli.ROOT / "harness/flows/rf"
        self.assertEqual(source, (root / f"{NAME}-1.spice").read_text())
        measured = json.loads((root / f"{NAME}-1.json").read_text())
        self.assertTrue(cli.judge(task, measured)["passed"])
        self.assertEqual(list(measured["corners"]), rf.corners(NAME))
        changed = assistant.candidate(NAME, source, start() | {"q1": 8.0})
        self.assertIn("npn13G2 Nx=8\n", changed)
        seen = set()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / f"{NAME}.spice"
            for index in range(4):
                said = trials.rf_trial(path, index)
                self.assertIn("resistor" if index == 3 else "24 GHz" if not index else "inductor", said)
                seen.add(path.read_text())
        self.assertEqual(len(seen), 4)

    def test_decks_are_filled_in(self):
        deck = (cli.load_task(NAME)["dir"] / "eval/tb.spice").read_text()
        for text in (rf.response_deck(NAME, deck), spread.noise_deck(deck, NAME)):
            self.assertIn("cornerHBT.lib hbt_typ\n", text)
            self.assertNotRegex(text, r"@[A-Z]+@")
        self.assertIn("24.0G 24.0G", spread.noise_deck(deck, NAME))

    def test_evaluator_refuses_what_the_kit_does_not_have(self):
        code = (cli.load_task(NAME)["dir"] / "eval/run.py").read_text()
        space = {"__name__": "evaluator"}
        exec(compile(code.rstrip()[: -len("main()")], "run.py", "exec"), space)
        good = "XQ1 c b e vss npn13G2 Nx=8\nXL a b ind l=0.5n"
        self.assertEqual(space["check_netlist"](good)[0], [])
        for bad in ("XQ1 c b e vss npn13G2 Nx=20", "XQ1 c b e vss npn13G2 Nx=1.5", "L1 a b 1n", "XQ1 c b e vss npn13G2v Nx=1"):
            self.assertEqual(space["check_netlist"](bad)[0], [bad])

    def test_radar_plan_at_24_ghz(self):
        with tempfile.TemporaryDirectory() as temp, patch.multiple(studio, HOME=Path(temp), PROCESS=None, ACTIVE_JOB=None):
            studio.initialize()
            studio.api({"op": "create", "name": "Radar"})
            call = lambda op, **args: studio.api({"op": op, "project": "Radar", **args})  # noqa: E731
            plan = call("plan-make", goal="24 GHz radar for heart and lungs")
            self.assertEqual([b["bench"] for b in plan["blocks"]], ["", "", NAME, "", "baseband", "adc"])
            # The plan is at 24 GHz, so its table does not repeat that band at 24.1 GHz.
            self.assertEqual([(b["ghz"], b["tests"]) for b in plan["bands"]][-1], (24.0, ["lna"]))
            bounds = {r["label"]: r["limit"] for r in plan["blocks"][2]["rows"]}
            self.assertEqual(bounds["DC power"], 20.0)
            made = call("plan-block", block="lna")
            self.assertEqual(call("design-route", **made)["bench"], NAME)
            # At the other frequencies nothing changes.
            self.assertEqual(radar.asked_of("lna", 10.0)[2][4], 2.0)
            self.assertEqual(radar.bench_for("vco", 24.1), "")

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "needs ngspice and SG13G2")
    def test_real_test_and_curves(self):
        task = cli.load_task(NAME)
        task["snapshot"] = context.inputs(task["dir"])
        option = assistant.simulate(NAME, start(), task)
        self.assertTrue(option["test"]["passed"], option)
        self.assertLess(option["test"]["readings"]["nf_db"], 2.5)
        self.assertGreater(option["test"]["readings"]["s21_db"], 20)
        with tempfile.TemporaryDirectory() as temp:
            data = rf.response(NAME, task["dir"], Path(temp).resolve() / "out", cli.image_for(NAME))
        self.assertEqual(len(data["ghz"]), 641)
        middle = data["ghz"].index(24.125)
        self.assertGreater(data["curves"]["s21_db"][middle], 23)
        chips = spread.check(NAME, task, task["dir"], cli.image_for(NAME))
        self.assertEqual(chips["chips"], spread.CHIPS)
        self.assertGreater(chips["passed"], 100)
        self.assertTrue(chips["noise"])
        self.assertTrue(re.match("xq1|xlb", chips["noise"]["parts"][0]["part"]))


if __name__ == "__main__":
    unittest.main()
