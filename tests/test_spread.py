import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, context, rf, spread

RAW = """Title: lna
Plotname: Noise Spectral Density Curves
No. Variables: 8
No. Points: 1
Variables:
\t0\tfrequency\tfrequency grid=3
\t1\tonoise_rsource\tvoltage
\t2\tonoise_rload\tvoltage
\t3\tonoise_n.xdut.xm1.nsg13_lv_nmos\tvoltage
\t4\tonoise_n.xdut.xm1.nsg13_lv_nmos_thermal\tvoltage
\t5\tonoise_r.xdut.xlg.r1\tvoltage
\t6\tonoise_spectrum\tvoltage
\t7\tinoise_spectrum\tvoltage
Values:
 0\t5.8e9
\t2.0
\t1.0
\t1.0
\t0.9
\t1.7320508
\t3.0
\t1.5
"""


class SpreadTest(unittest.TestCase):
    def test_interval(self):
        low, high = spread.interval(200, 200)
        self.assertTrue(0.97 < low < 0.99 and high == 1)
        low, high = spread.interval(100, 200)
        self.assertAlmostEqual(low + high, 1)
        self.assertEqual(spread.interval(0, 200)[0], 0)

    def test_noise_shares(self):
        data = spread.noise_parts(RAW)
        # Source 4, transistor 1, coil 3: the amplifier adds as much as the source.
        self.assertAlmostEqual(data["nf_db"], 3.0103, 3)
        self.assertEqual([p["part"] for p in data["parts"]], ["xlg", "xm1"])
        self.assertAlmostEqual(data["parts"][0]["share"], 0.75, 4)
        self.assertAlmostEqual(data["parts"][0]["without_db"], 0.9691, 3)
        # Parts that do not add up to the total are never shown.
        self.assertIsNone(spread.noise_parts(RAW.replace("\t3.0\n", "\t3.3\n")))
        self.assertIsNone(spread.noise_parts("broken"))

    def test_noise_deck_reads_the_installed_bench(self):
        bench = (
            cli.load_task("lna10")["dir"] / "eval" / rf.BENCHES["lna10"][0]
        ).read_text()
        deck = spread.noise_deck(bench)
        self.assertIn("Rsource src rfin 50", deck)
        self.assertNotIn("portnum", deck)
        self.assertNotIn("@MOS@", deck)
        with self.assertRaises(ValueError):
            spread.noise_deck(bench.replace("portnum 1", "portnum 3"))

    def test_summary(self):
        task = {
            "constraints": [
                {"metric": "gain", "min": 15},
                {"metric": "area", "max": 9},
            ],
            "objective": {"metric": "nf", "direction": "minimize"},
        }
        chip = lambda gain, nf: {
            "gain": gain,
            "area": 5,
            "nf": nf,
            "corners": {"a": {"gain": gain}},
        }
        chips = [chip(14, 2), chip(16, 2.1), chip(17, 2.2), chip(18, 2.3)]
        fixed = {
            "gain": 14.5,
            "area": 5,
            "nf": 2.4,
            "corners": {"mos_ss_27": {"gain": 14.5}, "mos_tt_27": {"gain": 16}},
        }
        found = {
            "corners": [fixed],
            "all": chips,
            "transistors": chips,
            "resistors": chips[:1] * 4,
            "capacitors": chips[1:],
        }
        data = spread.summarize(found, task)
        self.assertEqual((data["passed"], data["chips"]), (3, 4))
        gain, nf = data["metrics"]
        self.assertEqual((gain["failed"], gain["corner"]), (1, "mos_ss_27"))
        self.assertEqual(gain["sd_alone"]["resistors"], 0)
        self.assertNotIn("min", nf)
        # A chip that did not simulate counts as failed and is reported.
        data = spread.summarize({**found, "all": [*chips, {}]}, task)
        self.assertEqual((data["passed"], data["chips"], data["simulated"]), (3, 5, 4))
        with self.assertRaises(ValueError):
            spread.summarize({**found, "all": [chips[0], {}, {}]}, task)
        # A limit that every chip breaks by the same amount is still shown.
        same = [{**c, "gain": 14} for c in chips]
        flat = spread.summarize({**found, "all": same}, task)
        self.assertEqual((flat["passed"], flat["metrics"][0]["failed"]), (0, 4))
        told = spread.note(data)
        self.assertEqual((told["chips_tried"], told["chips_that_simulated"]), (5, 4))
        self.assertEqual(told["limits"][0]["worst_fixed_corner"], "mos_ss_27")
        self.assertIsNone(spread.note(None))

    def test_a_search_gets_room_for_the_spread_of_the_limits_that_chips_miss(self):
        row = dict(silent=0, values=[5.0, 46.0])
        data = {
            "metrics": [
                # An error that the fixed test reads about as the middle chip: two standard deviations of room.
                dict(row, metric="vout_err_mv", max=25, mean=17.0, sd=9.0, fixed=16.8, failed=20),
                # The fixed test reads a worse condition than any chip: its limit stays.
                dict(row, metric="dropout_mv", max=300, mean=165.0, sd=30.0, fixed=298.0, failed=0),
                dict(row, metric="pm_deg", min=45, mean=44.0, sd=2.0, fixed=45.5, failed=70),
                # No chip gave a reading: nothing says how far to aim.
                dict(row, metric="gain_db", min=60, mean=59.0, sd=1.0, fixed=61.0, failed=9, silent=9),
                # A spread wider than the limit of a size that cannot go below zero.
                dict(row, metric="offset_mv", max=10, mean=8.0, sd=7.0, fixed=8.0, failed=40),
                dict(row, metric="iq_ua", mean=24.0, sd=0.5, fixed=24.0, failed=0),
            ]
        }
        rows = spread.room(data)
        self.assertEqual([(r["metric"], r["bound"], r["limit"], r["aim"]) for r in rows],
                         [("vout_err_mv", "max", 25, 6.8), ("pm_deg", "min", 45, 50.5), ("offset_mv", "max", 10, 0.0)])
        self.assertEqual([r.get("wide", False) for r in rows], [False, False, True])
        self.assertEqual(spread.room({"passed": 3, "chips": 3}), [])
        task = {"constraints": [{"metric": "vout_err_mv", "max": 25}, {"metric": "pm_deg", "min": 45}, {"metric": "dropout_mv", "max": 300}], "objective": {}}
        steer = spread.aimed(task, rows)
        self.assertEqual(steer["constraints"], [{"metric": "vout_err_mv", "max": 6.8}, {"metric": "pm_deg", "min": 50.5}, {"metric": "dropout_mv", "max": 300}])
        # The task that judges is not touched.
        self.assertEqual(task["constraints"][0]["max"], 25)

    def test_one_check_at_a_time(self):
        with self.assertRaises(ValueError):
            spread.check("ota", {}, Path("."), "")
        with spread.LOCK, self.assertRaises(ValueError):
            spread.check("lna", {}, Path("."), "")

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "set TEST_EDA=1")
    def test_real_chips(self):
        task = cli.load_task("lna10")
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(spread, "CHIPS", 12),
            patch.object(spread, "PARTS", 4),
        ):
            folder = Path(work).resolve() / "task"
            context.materialize(context.inputs(task["dir"]), folder)
            rules = {k: task[k] for k in ("constraints", "objective")}
            first = spread.check("lna10", rules, folder, cli.image_for("lna10"))
            again = spread.check("lna10", rules, folder, cli.image_for("lna10"))
        self.assertEqual(first["simulated"], 12)
        # The same seeds give the same chips.
        self.assertEqual(json.dumps(first), json.dumps(again))


class AnalogTest(unittest.TestCase):
    def test_a_chip_without_a_reading_fails_and_still_counts(self):
        task = {"constraints": [{"metric": "delay", "max": 10}, {"metric": "right", "min": 8}],
                "objective": {"metric": "energy", "direction": "minimize"}}
        chips = [{"delay": 8, "right": 8, "energy": 50}, {"delay": 9, "right": 8, "energy": 52}, {"right": 5, "energy": 51}]
        data = spread.summarize({"corners": [chips[0]], "all": chips}, task)
        self.assertEqual((data["passed"], data["simulated"], data["chips"]), (2, 3, 3))
        delay = next(m for m in data["metrics"] if m["metric"] == "delay")
        self.assertEqual((delay["failed"], delay["silent"], delay["sd_alone"], delay["corner"]), (1, 1, {}, None))

    def test_every_analog_test_can_be_run_as_chips(self):
        for name in spread.ANALOG:
            with self.subTest(name=name):
                self.assertTrue(spread.covers(name))
                folder = cli.ROOT / "tasks" / "analog" / name / "eval"
                self.assertRegex((folder / "tb.spice").read_text(), r"(?m)^\.lib \S+sky130\.lib\.spice @CORNER@$")
                self.assertTrue((folder / "run.py").read_text().rstrip().endswith("\nmain()"))
        self.assertFalse(spread.covers("mul16"))


if __name__ == "__main__":
    unittest.main()
