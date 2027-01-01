"""One plan, two RF bands and no measurements shared between them."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, context, mixer, projects, radar, rf, spread, studies, studio, tune


class TenGHzTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None)
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        studio.api({"op": "create", "name": "Radar"})

    def call(self, op, **args):
        return studio.api({"op": op, "project": "Radar", **args})

    def test_select_by_band(self):
        for text, expected in (
            ("10 GHz LNA", "lna10"), ("PA at 10000 MHz", "pa10"),
            ("LNA de 9,925 GHz", "lna10"), ("10.075 GHz LNA", "lna10"),
            ("LNA at 9.924 GHz", "lna10"), ("PA at 11 GHz", "pa10"), ("5 GHz LNA", "lna"), ("LNA at 8 GHz", "lna10"), ("2.4 GHz LNA", ""), ("7.5 GHz PA", ""),
            ("5.8 to 10 GHz LNA", ""), ("10 GHz SPDT", ""),
            ("8 GHz VCO", ""), ("10 GHz mixer", "mixer"), ("10.01 GHz mixer", ""),
        ):
            self.assertEqual(projects.classify(text)[1], expected, text)
        self.assertEqual(projects.route("reduce noise", projects.BENCHES, "lna10")["bench"], "lna10")
        self.assertFalse(radar.available("pa", 10.01))
        self.assertFalse(radar.available("mixer", 10.01))
        self.assertEqual(radar.measured("Radar", 8), {})
        with self.assertRaises(ValueError):
            studies.simulate("mixer", dict(width=24, cap=1, swing=1, bias=.65, lo=8))
        with self.assertRaises(ValueError):
            studies.simulate("vco", dict(target=8, cap=225, tail=1))

    def test_new_test_preserves_an_older_sketch(self):
        self.call("plan-make", goal="10 GHz radar for heart and lungs")
        with patch.object(radar, "bench_for", return_value=""):
            sketch = self.call("plan-block", block="lna")
        self.assertFalse(self.call("plan-read")["blocks"][2]["design"])
        new = self.call("plan-block", block="lna")
        self.assertNotEqual(sketch["block"], new["block"])
        self.assertEqual(self.call("design-route", **new)["bench"], "lna10")
        self.assertEqual(self.call("plan-block", block="lna"), new)
        self.assertIn(sketch["block"], {b["id"] for b in self.call("state")["blocks"]})

    def test_beta_without_private_tasks(self):
        with patch.object(radar, "INSTALLED", {"lna10", "pa10"}):
            plan = self.call("plan-make", goal="5.8 GHz heart radar")
            self.assertEqual([b["bench"] for b in plan["blocks"][:4]], ["vco", "", "", "mixer"])
            tests = {row["ghz"]: row["tests"] for row in plan["bands"]}
            self.assertEqual(tests[5.8], ["vco", "mixer"])
            self.assertEqual(tests[10], ["lna", "pa", "vco", "mixer"])
            self.assertFalse(tests[24.1])
            self.call("plan-block", block="lna")

    def test_baselines(self):
        for name in ("lna10", "pa10"):
            task = cli.load_task(name)
            files = context.inputs(task["dir"])
            values = {k: v for k, _, v, *_ in assistant.PARAMS[name]}
            source, filename = assistant.rendered(name, values, {"snapshot": files})
            self.assertEqual(source, files["design/" + filename])
            self.assertTrue(tune.read(files, tune.parse(files)))
            self.assertEqual(rf.edges(name), (9.925, 10.075))
            root = cli.ROOT / "harness/flows/rf"
            self.assertEqual(source, (root / f"{name}-1.spice").read_text())
            measured = json.loads((root / f"{name}-1.json").read_text())
            self.assertTrue(cli.judge(task, measured)["passed"])
            self.assertEqual(set(measured["corners"]), set(rf.corners(name)))
        deck = (cli.load_task("lna10")["dir"] / "eval/tb.spice").read_text()
        self.assertIn("10.0G 10.0G", spread.noise_deck(deck, "lna10"))

    def test_plan_and_legacy_mixer(self):
        plan = self.call("plan-make", goal="10 GHz radar for heart and lungs")
        self.assertEqual([b["bench"] for b in plan["blocks"]], ["vco", "pa10", "lna10", "mixer", "baseband", "adc"])
        for row in plan["blocks"][:4]:
            made = self.call("plan-block", block=row["key"])
            self.assertEqual(self.call("design-route", **made)["bench"], row["bench"])
        values = dict(width=24, cap=1, swing=1, bias=.65)
        with patch.object(studies, "mixer", return_value={"readings": {mixer.LOSS: 3, mixer.CORNER: 5}}):
            self.call("study-run", block=made["block"], bench="mixer", values=values)
        self.assertNotIn("mixer", radar.measured("Radar", 10))
        self.assertEqual(radar.measured("Radar", 5.8)["mixer"]["readings"]["loss_db"], 3)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "needs ngspice and SG13G2")
    def test_plan_uses_all_four_real_tests(self):
        plan = self.call("plan-make", goal="10 GHz radar for heart and lungs")
        for row in plan["blocks"][:4]:
            made = self.call("plan-block", block=row["key"])
            bench = row["bench"]
            values = {k: v for k, _, v, *_ in assistant.PARAMS[bench]}
            if bench in studies.PARAMS:
                values.update({"lo": 10} if bench == "mixer" else {"target": 10, "cap": 225})
                self.call("study-run", block=made["block"], bench=bench, values=values)
                continue
            task = cli.load_task(bench)
            task["snapshot"] = context.inputs(task["dir"])
            option = assistant.simulate(bench, values, task)
            self.assertTrue(option["test"]["passed"], option)
            option.update(values=values, name=bench, blocks=[], reason="")
            assistant.record_setup(bench, task, option)
            root = studio.workspace(("Radar", made["block"])) / "assistant"
            root.mkdir(exist_ok=True)
            key = "20261217-120000-aaaaaaaa"
            report = dict(id=key, name="local", bench=bench, stage="Complete", options=[option])
            context.save(root / (key + ".json"), json.dumps(report))
        with patch.object(radar, "PEOPLE", 4):
            result = self.call("plan-run")
        for row in result["blocks"][:4]:
            for bound in row["rows"]:
                self.assertIs(bound["met"], True, row)
            for source in result["test"]["sources"][row["key"]].values():
                self.assertEqual(source["from"], "project")
        self.assertFalse(radar.measured("Radar", 5.8))
