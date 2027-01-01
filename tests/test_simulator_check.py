"""Small synthetic frequency sweeps for the offline, two-simulator check."""

import cmath
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark, check_simulators as study, verify_ota


def points():
    for index in range(501):
        ratio = index / 350
        voltage = cmath.rect(10 ** (2 - 2 * ratio), -1.6 * ratio)
        yield 10 ** (index / 50), voltage.real, voltage.imag


def example(folder, ref, index):
    folder.mkdir()
    for name, value in study.inputs(index, ref).items():
        (folder / name).write_text(value)
    current = 25e-6 if index == 4 else 30e-6
    measured = dict(idd=current, iin=0, vbias=0.8, vout_dc=0.9, gain_db=40, ugb=1e7,
                    phase_dc_rad=0, phase_rad=-1.6)
    ref["ota"][index]["metrics"]["corners"]["tt_27"] = verify_ota.figures(measured)
    (folder / "ng.log").write_text("".join(f"METRIC {k} {v}\n" for k, v in measured.items()))
    rows = [" ".join(map(str, row)) for row in points()]
    (folder / "ng-ac.txt").write_text("frequency v(vout) v(vout)\n" + "\n".join(rows))
    (folder / "dc.sp.csv").write_text("V(IBIAS),V(VOUT),I(VDD),I(VIN)\n" + f"0.8,0.9,{-current},0\n")
    (folder / "ac.sp.FD.csv").write_text("FREQ,VR(VOUT),VI(VOUT)\n" + "\n".join(s.replace(" ", ",") for s in rows))
    for mode in ("dc", "ac"):
        (folder / (mode + ".log")).write_text(
            "Xyce Release 7.10-opensource\nNetlist warning in file\nBSIM4 version 4.5\n"
            "(4.6.1). Using oldest version available\nPbswgd is set to 0.1\nconductance reset\n"
        )


class SimulatorTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.ref = json.loads(benchmark.REFERENCE.read_text())
        self.tools = dict(id="sha256:" + "6" * 64, digests=[self.ref["image"]], platform="linux/arm64",
                          versions={"ngspice": "ngspice-47"})
        for index in study.TRIALS:
            example(self.home / f"ota-{index}", self.ref, index)

    def test_compare_both_inputs_and_read_raw_files_without_running_the_tools(self):
        self.enterContext(patch.object(study.subprocess, "run", side_effect=AssertionError("ran a command")))
        result = study.compare(self.home, self.ref, self.tools)
        self.assertTrue(all(result["higher_fom_on_trial_4"].values()))
        self.assertTrue(all(item["within_one_percent"] for item in result["simulations"].values()))
        path = self.home / "comparison.json"
        sums = self.home / "SHA256SUMS"
        benchmark.write(path, result)
        sums.write_text(benchmark.sha(path) + "  comparison.json\n")
        self.assertEqual(study.verify(self.home, self.ref), result)
        result["simulations"]["4"]["xyce"]["power_uw"] = 0
        benchmark.write(path, result)
        with self.assertRaisesRegex(ValueError, "saved comparison"):
            study.verify(self.home, self.ref)
        sums.write_text(benchmark.sha(path) + "  comparison.json\n")
        with self.assertRaisesRegex(ValueError, "evidence or results"):
            study.verify(self.home, self.ref)

    def test_incomplete_or_ambiguous_ac_data_is_rejected(self):
        rows = list(points())
        self.assertAlmostEqual(study.sweep(rows)["ugb"], 1e7, places=5)
        for replacement in (rows[:-1], [*rows[:177], *rows[178:]], [(1, -3, 0), *rows[1:]],
                            [*rows[:-1], (1e10, 3, 0)], [*rows[:-1], (1e10, math.nan, 0)]):
            with self.assertRaises(ValueError):
                study.sweep(replacement)

    def test_use_linear_gain_instead_of_dividing_decibels(self):
        diff = study.differences({"gain_db": 40}, {"gain_db": 40.1})
        self.assertGreater(diff["gain_linear"], 1)

    def test_changed_decks_measurements_or_missing_warnings_stop_the_check(self):
        changes = (("dc.sp", "TEMP=27", "TEMP=30"), ("ota.spice", "XMB", "XB"),
                   ("dc.log", "conductance reset", "skipped"), ("ng.log", "10000000", "20000000"),
                   ("ng.log", "METRIC iin 0", "METRIC iin 0\nMETRIC iin 0"),
                   ("dc.sp.csv", "0.8,0.9", "0.8,0.9,0.9"), ("ac.sp.FD.csv", "VR(VOUT)", "VI(VOUT)"))
        for name, old, new in changes:
            with self.subTest(name=name):
                path = self.home / "ota-4" / name
                original = path.read_text()
                self.assertIn(old, original)
                path.write_text(original.replace(old, new))
                with self.assertRaises(ValueError):
                    study.compare(self.home, self.ref, self.tools)
                path.write_text(original)

    def test_a_real_difference_stays_in_the_report(self):
        path = self.home / "ota-0/dc.sp.csv"
        path.write_text(path.read_text().replace("0.8,0.9", "0.8,0.8"))
        result = study.compare(self.home, self.ref, self.tools)
        self.assertFalse(result["simulations"]["0"]["within_one_percent"])
        self.assertLess(result["simulations"]["0"]["delta_pct"]["output_v"], -10)

    def test_different_image_is_refused(self):
        with self.assertRaisesRegex(ValueError, "image"):
            study.compare(self.home, self.ref, dict(self.tools, digests=[]))
