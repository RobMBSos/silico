"""The conditions of a test next to those of a request, and what a failed run or an import says."""

import json
import os
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness import assistant, build, cli, conditions, stages, studio


def unlike(bench, text, used=None):
    return {r["key"]: r["asked"] for r in conditions.differences(bench, text, used)}


class ConditionsTest(unittest.TestCase):
    def test_a_newer_request_replaces_the_range_of_an_older_one(self):
        for text, asked in (
            ("10 GHz power amplifier\nNow at 5.5 GHz", "5.5 GHz"),
            ("10 GHz power amplifier\nMore output power", "10 GHz"),
            ("A power amplifier from 9.5 to 10.5 GHz", "9.5 to 10.5 GHz"),
        ):
            found = {r["key"]: r["asked"] for r in conditions.rows("pa10", text)}
            self.assertEqual(found["carrier"], asked)

    def test_every_task_says_what_its_test_holds(self):
        found = {p.parent.name for p in cli.ROOT.glob("tasks/*/*/task.toml")}
        self.assertLessEqual(found, set(conditions.FIXED))
        # These three optional RF examples are installed together.
        self.assertIn(set(conditions.FIXED) - found, (set(), {"lna", "pa", "spdt"}))

    def test_a_request_next_to_the_test(self):
        for bench, text, found in (
            ("ota", "An OTA for a 5 pF load at 1.8 V", {"load_pf": "5 pF"}),
            ("ota", "An OTA with a 2 pF load and 60 degrees of phase margin", {}),
            ("ota5t", "An OTA from a 3.3 V supply, -40 to 85 °C", {"supply": "3.3 V"}),
            ("miller", "Miller op-amp, 1 pF compensation capacitor, 5 pF load", {}),
            ("popcount32", "A combinational 32-bit population count", {"answer": conditions.AT_ONCE}),
            ("popcount32", "Contador de unos de 32 bits combinacional", {"answer": conditions.AT_ONCE}),
            ("popcount32", "32-bit popcount at 100 MHz", {}),
            ("comparator", "A comparator clocked at 100 MHz", {}),
            ("comparator", "A comparator clocked at 500 MHz", {"clock": "500 MHz"}),
            ("mul16", "A 16x16 multiplier from -40 to 85 C", {"temperature": "−40 to 85 °C"}),
        ):
            with self.subTest(text=text):
                self.assertEqual(unlike(bench, text), found)

    def test_a_request_chooses_the_load_or_the_current(self):
        for bench, text, key, value in (
            ("miller", "op-amp for a 2 pF load", "load_pf", 2),
            ("ota5t", "OTA that drives 3 pF", "load_pf", 3),
            ("ldo", "Low dropout regulator, 1.2 V out, stable with 100 nF", "load_pf", 100e3),
            ("ldo", "LDO estable con 2,2 uF", "load_pf", 2.2e6),
            ("iref", "a 10 µA current reference", "iout_ua", 10),
        ):
            with self.subTest(text=text):
                before = (cli.load_task(bench)["dir"] / "task.toml").read_text()
                after = conditions.apply(bench, text, before)
                used = conditions.settings(after)
                self.assertEqual(used[key], value)
                self.assertEqual(unlike(bench, text, used), {})
                self.assertEqual(unlike(bench, text), {key: conditions.shown(key, value)})
                self.assertEqual(conditions.apply(bench, "no number here", before), before)
        limits = {c["metric"]: c for c in tomllib.loads(after)["constraints"]}
        self.assertEqual((limits["iout_ua"]["min"], limits["iout_ua"]["max"]), (8, 12))
        self.assertEqual(limits["power_uw"]["max"], 80)

    def test_a_number_out_of_range_changes_nothing(self):
        before = (cli.load_task("miller")["dir"] / "task.toml").read_text()
        self.assertEqual(conditions.apply("miller", "op-amp for a 470 pF load", before), before)
        self.assertEqual(unlike("miller", "op-amp for a 470 pF load"), {"load_pf": "0.47 nF"})

    def test_the_reference_starts_near_the_current_asked(self):
        ranges = {p["name"]: (p["min"], p["max"]) for p in json.loads((cli.load_task("iref")["dir"] / "design/tune.json").read_text())["parameters"]}
        usual = {"l4": 3.4, "m5": 1}
        self.assertEqual(conditions.starting("iref", usual, {"iout_ua": 5}), usual)
        for current in (2.5, 3, 7, 7.5, 12, 33, 100):
            sizes = conditions.starting("iref", usual, {"iout_ua": current})
            with self.subTest(current=current):
                self.assertTrue(all(ranges[k][0] <= v <= ranges[k][1] for k, v in sizes.items()))
                # The measured law: 4.82 µA at 3.4 µm for each copy.
                self.assertAlmostEqual(sizes["m5"] * 4.82 * (3.4 / sizes["l4"]) ** 1.38 / current, 1, delta=0.05)

    def test_ranges_of_the_page_and_of_the_search_agree(self):
        for bench in ("iref", "miller", "ota5t"):
            listed = {p["name"]: (p["min"], p["max"]) for p in json.loads((cli.load_task(bench)["dir"] / "design/tune.json").read_text())["parameters"]}
            for name, _, _, low, high in assistant.PARAMS[bench]:
                self.assertEqual(listed[name], (low, high), (bench, name))


class DiagnosisTest(unittest.TestCase):
    def test_kinds(self):
        for tail, kind in (
            ("/task/eval/tb.v:9: error: no\n/task/design/mul16.v:12: syntax error", {"kind": "source", "file": "mul16.v", "line": 12, "text": "syntax error"}),
            ("Not allowed in the design file:\nR1 a b 5k\n--- ngspice", {"kind": "line", "cases": ["R1 a b 5k"]}),
            ("ERROR: 3 gave 1, expected 2\nTB FAIL (7 errors in 4104 checks)", {"kind": "answer", "cases": ["3 gave 1, expected 2"], "errors": 7, "checks": 4104}),
            ("TB PASS\nERROR: Wrong population count. Input 0x13579bdf",
             {"kind": "answer", "cases": ["Wrong population count. Input 0x13579bdf"], "errors": 1, "checks": 0}),
            ("all fine\nTB PASS", None),
            (None, None),
        ):
            with self.subTest(tail=tail):
                self.assertEqual(cli.diagnosis(tail), kind)

    def test_a_file_cut_short_is_named(self):
        for name, body in (("ota.spice", ".subckt ota a b\nXM1 a b a b x\n"), ("mul16.v", "module mul16 (input clk);\nassign a = 1;\n")):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "cut short"):
                studio.import_ports(name, body)


class StageNotesTest(unittest.TestCase):
    def test_a_passing_version_under_other_conditions(self):
        with tempfile.TemporaryDirectory() as temp:
            report = Path(temp) / "assistant/one.json"
            report.parent.mkdir()
            point = {"values": {"gate": 1}, "test": {"readings": {"nf_db": 2}, "passed": True}}
            report.write_text(json.dumps({"bench": "lna", "options": [point]}))
            found = {s["key"]: s for s in stages.of(Path(temp), {"name": "lna"}, asking="An LNA at 5.8 GHz from a 3.3 V supply")}
        self.assertEqual([(r["key"], r["tested"], r["asked"]) for r in found["limits"]["unlike"]], [("supply", "1.2 V", "3.3 V")])
        self.assertFalse(found["limits"]["broke"])


class DigitalLayoutTest(unittest.TestCase):
    def test_the_three_digital_circuits_have_a_layout(self):
        folder = cli.ROOT / "tasks/digital"
        self.assertEqual((folder / "crc32/eval/layout.py").read_text(), (folder / "popcount32/eval/layout.py").read_text())
        for name in build.GATES:
            with self.subTest(name=name):
                self.assertIn(f"runs/full/final/gds/{name}.gds", build.OUTPUTS[name])
                config = tomllib.loads(build.config_for((folder / name / "task.toml").read_text(), name, {}))
                self.assertEqual(config["implementation"], {"layout": True, "clock": 20})
                self.assertIn(dict(metric="lvs_errors", max=0), config["constraints"])
        self.assertTrue(re.search(r"isGates=name=>\['mul16','crc32','popcount32'\]", (cli.ROOT / "harness/layout.js").read_text()))

    @unittest.skipUnless(os.getenv("TEST_EDA"), "needs the container")
    def test_crc32_layout_in_the_container(self):
        with tempfile.TemporaryDirectory(dir=Path.home()) as temp:
            import shutil

            task = cli.load_task("crc32")
            shutil.copytree(task["dir"], Path(temp) / "task")
            config = build.config_for((Path(temp) / "task/task.toml").read_text(), "crc32", {"clock": 10})
            (Path(temp) / "task/task.toml").write_text(config)
            made = dict(tomllib.loads(config), name="crc32", dir=Path(temp) / "task")
            result = cli.evaluate(made, runs=Path(temp) / "runs")
        self.assertTrue(result["passed"], result["failed"])
        self.assertGreater(result["metrics"]["setup_ns"], 0)


if __name__ == "__main__":
    unittest.main()
