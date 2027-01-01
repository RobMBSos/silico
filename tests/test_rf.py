import base64
import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import cli, frontend, rf, studio, trials


# These three optional RF examples are installed together.
ABSENT = [n for n in ("lna", "pa", "spdt") if not (cli.ROOT / "tasks" / "rf" / n).is_dir()]
WHY = "the optional RF circuits are not installed"
# An invented bench with what a switch test has: two control voltages and one analysis block.
SWITCH_BENCH = """* switch
.lib models.lib @MOS@
.temp @TEMP@
Vt ct 0 @VTX@
Vr cr 0 @VRX@
Xdut ant tx rx ct cr 0 spdt
.control
run
.endc
.end
"""


def bench_of(name):
    """Use an installed bench of the same family if the optional task is absent."""
    if name == "spdt":
        return SWITCH_BENCH
    name = {"lna": "lna10", "pa": "pa10"}.get(name, name)
    return (cli.ROOT / "tasks" / "rf" / name / "eval" / rf.BENCHES[name][0]).read_text()


class RFTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def test_grid(self):
        p = self.root / "trace"
        p.write_text("10 1\n20 2\n")
        self.assertEqual(len(rf.samples(p, 2, 2, 10, 10)), 2)
        for data in ("10 1", "10 NaN\n20 2", "10 1\n21 2", "10 1\n20 2 3"):
            p.write_text(data)
            with self.assertRaises(ValueError):
                rf.samples(p, 2, 2, 10, 10)
        with self.assertRaises(ValueError):
            rf.check({"mu": 1.0}, "mu", 1.00001)
        with self.assertRaises(ValueError):
            rf.characterize(self.root, "spdt", {"corners": {}})

    def test_presets(self):
        self.assertIn(len(ABSENT), (0, 3))
        for name in cli.RF_TASKS:
            with self.subTest(name=name):
                self.assertEqual(len(rf.corners(name)), 10 if name == "spdt" else 5)
                if name in ABSENT:
                    self.skipTest(WHY)
                path = self.root / (name + ".spice")
                variants = set()
                for i in range(4):
                    trials.rf_trial(path, i)
                    variants.add(path.read_text())
                self.assertEqual(len(variants), 4)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_frontend(self):
        with patch.multiple(studio, HOME=self.root, PROCESS=None, ACTIVE_JOB=None):
            studio.initialize()
            for name in (n for n in cli.RF_TASKS if n not in ABSENT):
                job = studio.api({"op": "demo", "task": name})
                self.assertEqual(studio.PROCESS.wait(timeout=300), 0)
                key = studio.api({"op": "build-start", "task": name, "id": job})
                self.assertEqual(studio.PROCESS.wait(timeout=180), 0)
                raw = studio.api({"op": "build-export", "id": key, "task": name})
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as archive:
                    info = json.loads(archive.read("manifest.json"))
                    self.assertEqual(len(info["rf"]["mhz"]), 101 if name == "lna24" else 61)
                    for path in rf.outputs(name):
                        filename = "results/" + path
                        self.assertEqual(
                            hashlib.sha256(archive.read(filename)).hexdigest(),
                            info["hashes"][filename],
                        )
            if ABSENT:
                self.skipTest("the installed circuits passed. The connected front end needs the optional RF circuits")
            frontend.run()
            item = studio.api({"op": "build-list", "task": "lna"})[0]
            self.assertEqual(item["frontend"]["builds"]["lna"], item["id"])
            for mode in ("rx", "tx"):
                self.assertEqual(len(item["frontend"][mode]["corners"]), 5)


class ResponseTest(unittest.TestCase):
    """The wide display sweep: the task's own bench, with only the analysis replaced."""

    def rows(self, name, value=(0.1, 0.0)):
        start, stop, points = rf.sweep(name)
        step = (stop - start) / (points - 1)
        cells = 2 * rf.ports(name) ** 2
        tail = [2.5] if rf.BENCHES[name][2] else []
        return [
            [start + i * step, *(value * (cells // 2)), *tail] for i in range(points)
        ]

    def test_deck_keeps_the_bench(self):
        for name, (_, modes, noise) in rf.BENCHES.items():
            bench = bench_of(name)
            for mode, fields in modes.items():
                with self.subTest(name=name, mode=mode):
                    deck = rf.response_deck(name, bench, mode)
                    self.assertEqual(deck.count(".control"), 1)
                    self.assertIn(
                        "sp lin 641 1000000000 41000000000" if name in rf.BIPOLAR else "sp lin 461 500000000 12000000000", deck
                    )
                    self.assertEqual("real(NF)" in deck, noise)
                    self.assertNotRegex(deck, r"@[A-Z_]+@")
                    self.assertIn("hbt_typ" if name in rf.BIPOLAR else "mos_tt", deck)
                    # Everything outside the analysis block is the bench as written.
                    filled = bench
                    for key, value in {"MOS": "mos_tt", "HBT": "hbt_typ", "TEMP": "27", **fields}.items():
                        filled = filled.replace(f"@{key}@", value)
                    outside = rf.CONTROL.split(filled)
                    self.assertEqual(len(outside), 2)
                    for part in outside:
                        self.assertIn(part, deck)

    def test_deck_refuses_a_changed_bench(self):
        with self.assertRaisesRegex(ValueError, "analysis block"):
            rf.response_deck("lna", "* no analysis here\n.end\n")
        with self.assertRaisesRegex(ValueError, "unfilled"):
            rf.response_deck("lna", "R1 a b @NEW@\n.control\nrun\n.endc\n.end\n")

    def test_curves(self):
        found = rf.response_curves("lna", self.rows("lna"))
        self.assertEqual(
            sorted(found), ["nf_db", "s11_db", "s12_db", "s21_db", "s22_db"]
        )
        self.assertEqual(len(found["s21_db"]), 461)
        self.assertEqual(found["s21_db"][0], -20.0)
        self.assertEqual(found["nf_db"][0], 2.5)
        switch = rf.response_curves("spdt", self.rows("spdt", (0.0, 1.0)), "tx")
        self.assertEqual(len(switch), 9)
        self.assertEqual(switch["tx_s31_db"][5], 0.0)
        rows = self.rows("lna")
        for bad in (
            rows[:-1],
            [[*rows[0][:-1], float("nan")], *rows[1:]],
            [[1.0, *rows[0][1:]], *rows[1:]],
        ):
            with self.assertRaisesRegex(ValueError, "unexpected grid"):
                rf.response_curves("lna", bad)

    def test_response(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(cli, "run_as", return_value=[]):
            out, task = Path(temp).resolve() / "out", Path(temp).resolve() / "task"
            (task / "eval").mkdir(parents=True)
            (task / "eval" / rf.BENCHES["spdt"][0]).write_text(SWITCH_BENCH)
            calls = []

            def run(cmd, **options):
                calls.append(cmd)
                for mode in rf.BENCHES["spdt"][1]:
                    lines = (
                        " ".join(map(repr, row))
                        for row in self.rows("spdt", (0.5, 0.0))
                    )
                    (out / f"wide{mode}.txt").write_text("\n".join(lines) + "\n")
                return unittest.mock.Mock(returncode=0)

            with patch.object(rf.subprocess, "run", run):
                data = rf.response("spdt", task, out, "image:1")
            self.assertEqual(len(calls), 1)
            self.assertIn("none", calls[0])
            self.assertEqual(
                (data["ghz"][0], data["ghz"][-1], len(data["ghz"])), (0.5, 12.0, 461)
            )
            self.assertEqual(data["band_ghz"], [5.725, 5.875])
            self.assertIn(5.8, data["ghz"])
            self.assertEqual(
                sorted(data["curves"]),
                sorted(f"{m}_s{k}_db" for m, keys in rf.SWITCH.items() for k in keys),
            )
            self.assertEqual(data["curves"]["rx_s32_db"][0], -6.0206)
            with patch.object(
                rf.subprocess, "run", lambda cmd, **o: unittest.mock.Mock(returncode=1)
            ):
                with self.assertRaisesRegex(ValueError, "did not run"):
                    rf.response("spdt", task, out, "image:1")
