"""The OTA evaluator must not take a gap for variation, or miss power fed through an input. No container is used."""

import importlib.util
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli

OTA = cli.ROOT / "tasks/analog/ota"
LIMITS = cli.load_task("ota")["constraints"]


def load():
    """run.py, loaded as the container loads it. Nothing is left in the task folder."""
    spec = importlib.util.spec_from_file_location("ota_integrity_eval", OTA / "eval/run.py")
    module = importlib.util.module_from_spec(spec)
    with (
        patch.object(sys, "path", [str(OTA / "eval"), *sys.path]),
        patch.dict(sys.modules),
        patch.object(sys, "dont_write_bytecode", True),
    ):
        spec.loader.exec_module(module)
    return module


class MismatchSamplesTest(unittest.TestCase):
    ROW = dict(output_v=0.8973, gain_db=44.0, ugb_mhz=15.0, pm_deg=82.0, fom=1000.0,
               power_uw=52.0, vdd_ua=28.89, input_ua=0, bias_v=0.6)

    @classmethod
    def setUpClass(cls):
        cls.module = load()

    def run_samples(self, change=None, spread=0.0, count=8):
        """`change` replaces values of the last sample. None removes the value."""

        def simulate(corner, temp, extracted, seed):
            row = dict(self.ROW, output_v=self.ROW["output_v"] + spread * (seed - 101))
            if seed == 100 + count:
                row.update(change or {})
            return {k: v for k, v in row.items() if v is not None}

        with patch.object(self.module, "simulate", side_effect=simulate):
            return self.module.mismatch(count, False, LIMITS)

    def test_complete_varying_samples_are_counted(self):
        found = self.run_samples(spread=1e-3)
        self.assertEqual((found["passed"], found["count"], len(found["samples"])), (8, 8, 8))

    def test_rounding_cannot_turn_a_near_miss_into_a_pass(self):
        task = cli.load_task("ota")
        for metric, value in (("gain_db", 39.99999), ("pm_deg", 59.99999),
                              ("ugb_mhz", 1.99999), ("power_uw", 100.00001)):
            with self.subTest(metric=metric), patch.object(
                self.module, "simulate", return_value={**self.ROW, metric: value}
            ):
                measured = self.module.characterize([("tt", 27)], False)
                self.assertEqual(measured[metric], value)
                judged = cli.judge(task, dict(measured, illegal_lines=0, gate_area_um2=78))
                self.assertFalse(judged["passed"])
                self.assertTrue(judged["failed"][0].startswith(metric + "="))

    def test_a_finite_miss_is_a_failed_sample_and_not_an_invalid_run(self):
        self.assertEqual(self.run_samples(dict(gain_db=39.0), spread=1e-3)["passed"], 7)

    def test_a_gap_beside_identical_outputs_is_not_variation(self):
        for value in (None, math.nan, math.inf, -math.inf):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, r"no finite value in samples \[108\]"):
                self.run_samples(dict(output_v=value))

    def test_two_nan_outputs_are_not_two_values(self):
        rows = [dict(self.ROW, output_v=float("nan")) for _ in range(2)]
        with patch.object(self.module, "simulate", side_effect=rows):
            with self.assertRaisesRegex(ValueError, r"\[101, 102\]"):
                self.module.mismatch(2, False, LIMITS)

    def test_every_value_must_be_finite_in_every_sample(self):
        for key in self.ROW:
            for value in (None, math.nan, math.inf):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "Incomplete mismatch run"):
                    self.run_samples({key: value}, spread=1e-3)

    def test_identical_outputs_are_refused(self):
        with self.assertRaisesRegex(ValueError, "varying"):
            self.run_samples()


class InputPowerTest(unittest.TestCase):
    # The tt corner of the bundled design. A gate on vinp takes no DC current.
    GOOD = dict(idd="2.8954E-05", iin="-0", vbias="0.6", vout_dc="0.897311", gain_db="44.6324", ugb="1.4991E+07",
                phase_dc_rad="-1E-07", phase_rad="-1.7037")  # fmt: skip

    @classmethod
    def setUpClass(cls):
        cls.module = load()

    def simulate(self, supply=1.8, **change):
        lines = {k: v for k, v in {**self.GOOD, **change}.items() if v is not None}
        text = "\n".join(f"METRIC {k} {v}" for k, v in lines.items())
        done = subprocess.CompletedProcess([], 0, text, "")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(self.module, TASK=OTA, OUT=Path(folder)),
            patch.object(self.module.subprocess, "run", return_value=done),
            patch("builtins.print"),
        ):
            return self.module.simulate("tt", 27, supply=supply)

    def test_without_input_current_the_numbers_stay_exactly_the_same(self):
        found = self.simulate()
        self.assertEqual(found["power_uw"], 2.8954e-05 * 1.8 * 1e6)
        self.assertEqual(found["fom"], found["ugb_mhz"] * 2 / (2.8954e-05 * 1e3))
        self.assertEqual(found["input_ua"], 0)

    def test_current_fed_by_the_input_counts_in_power_and_objective(self):
        found = self.simulate(iin="1E-03")
        self.assertAlmostEqual(found["input_ua"], 1000)
        self.assertAlmostEqual(found["power_uw"], 28.954 * 1.8 + 1000 * 0.9)
        self.assertAlmostEqual(found["fom"], 14.991 * 2 / 1.028954)
        self.assertGreater(found["power_uw"], next(r["max"] for r in LIMITS if r["metric"] == "power_uw"))

    def test_the_input_keeps_its_own_voltage_when_the_supply_moves(self):
        self.assertAlmostEqual(self.simulate(supply=1.6, iin="1E-04")["power_uw"], 28.954 * 1.6 + 90)

    def test_leakage_is_counted_as_it_is_and_refuses_nothing(self):
        plain, leaky = self.simulate(), self.simulate(iin="1E-09")
        self.assertAlmostEqual(leaky["power_uw"] - plain["power_uw"], 0.0009)
        self.assertLess(1 - leaky["fom"] / plain["fom"], 1e-4)

    def test_current_returned_to_the_input_earns_nothing(self):
        plain, back = self.simulate(), self.simulate(iin="-1E-05")
        self.assertEqual((back["power_uw"], back["fom"], back["input_ua"]), (plain["power_uw"], plain["fom"], 0))

    def test_an_unmeasured_input_current_gives_no_result(self):
        for value in (None, "nan", "failed", "inf", "-inf"):
            with self.subTest(value=value):
                if value == "failed":
                    with self.assertRaisesRegex(ValueError, "Invalid measurement"):
                        self.simulate(iin=value)
                    continue
                self.assertFalse({"power_uw", "fom"} & self.simulate(iin=value).keys())
                with patch.object(self.module, "simulate", return_value=self.simulate(iin=value)):
                    with self.assertRaisesRegex(ValueError, "Incomplete corner response"):
                        self.module.characterize([("tt", 27)], False)

    def test_bias_source_requires_a_measured_voltage_between_the_rails(self):
        for voltage in (None, "nan", "-0.1", "3.12", "1.61"):
            with self.subTest(voltage=voltage), self.assertRaisesRegex(ValueError, "bias voltage"):
                self.simulate(supply=1.6, vbias=voltage)
        self.assertAlmostEqual(self.simulate()["vdd_ua"], 28.954)

    def test_the_testbench_measures_the_input_at_the_operating_point(self):
        deck = (OTA / "eval/tb.spice").read_text()
        self.assertIn(f"Vin  vinp 0 dc {self.module.VCM} ac 1\n", deck)
        self.assertIn("let iin = -i(Vin)\necho METRIC iin $&iin\n", deck)
        # After the AC sweep the same names would read the small-signal current.
        self.assertLess(deck.index("let iin"), deck.index("\nac dec"))


if __name__ == "__main__":
    unittest.main()
