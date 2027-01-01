import importlib
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import chips, cli

ANALOG = cli.ROOT / "tasks" / "analog"
SHARED = ("comparator", "iref", "ldo", "miller", "ota5t", "ringosc")


def load(task, *names):
    """Modules of one task's test, loaded as the container loads them and forgotten again."""
    # No compiled copy is left in the task: a task folder only takes its own source files.
    with patch.object(sys, "path", [str(ANALOG / task / "eval"), *sys.path]), patch.dict(sys.modules), patch.object(sys, "dont_write_bytecode", True):
        for name in ("spice", "noise"):
            sys.modules.pop(name, None)
        return [importlib.import_module(name) for name in names]


class ModelsTest(unittest.TestCase):
    def test_long_logs_keep_measurements_and_unsuccessful_simulations_do_not_score(self):
        (spice,) = load("ldo", "spice")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "eval").mkdir()
        (folder / "eval/tb.spice").write_text("* test deck")
        for status, extra in ((0, ""), (1, ""), (0, "METRIC iq 8\n")):
            log = "METRIC iq 7\n" + "x" * 5000 + "\n" + extra
            proc = subprocess.CompletedProcess(["ngspice"], status, log, "")
            with (self.subTest(status=status, extra=extra), patch.object(spice, "TASK", folder),
                  patch.object(spice, "OUT", folder), patch.object(spice.subprocess, "run", return_value=proc),
                  patch("builtins.print")):
                self.assertEqual(spice.simulate("tb.spice", "load"), {} if status or extra else {"iq": 7})
                self.assertEqual((folder / "load.measures").read_text(), f"exit {status}\nMETRIC iq 7\n" + extra)

    def test_the_six_tests_share_one_helper(self):
        texts = {(ANALOG / name / "eval" / "spice.py").read_text() for name in SHARED}
        self.assertEqual(len(texts), 1)

    def test_only_the_families_of_the_design_are_loaded(self):
        (spice,) = load("comparator", "spice")
        with tempfile.TemporaryDirectory() as work:
            work = Path(work)
            (work / "design").mkdir()
            (work / "corners").mkdir()
            (work / "corners" / "ss.spice").write_text(
                '.include "../cells/nfet_01v8/sky130_fd_pr__nfet_01v8__ss.pm3.spice"\n'
                '.include "../cells/nfet_01v8_lvt/sky130_fd_pr__nfet_01v8_lvt__ss.pm3.spice"\n'
                '.include "../cells/pfet_01v8/sky130_fd_pr__pfet_01v8__ss.pm3.spice"\n'
                '.include "ss/nonfet.spice"\n'
            )
            design = work / "design" / "amp.spice"
            with patch.object(spice, "TASK", work), patch.object(spice, "SKY", work):
                design.write_text("X1 d g s b sky130_fd_pr__nfet_01v8 w=1 l=0.15\nX2 d g s b sky130_fd_pr__pfet_01v8 w=1 l=0.15\n")
                lines = spice.models("ss").splitlines()
                self.assertEqual(lines[0], ".param mc_mm_switch=0 mc_pr_switch=0")
                self.assertEqual([line.rsplit("/", 1)[-1] for line in lines[2:]],
                                 ['sky130_fd_pr__nfet_01v8__ss.pm3.spice"', 'sky130_fd_pr__pfet_01v8__ss.pm3.spice"'])
                # A resistor brings the files of the passive parts.
                design.write_text("X1 d g s b sky130_fd_pr__nfet_01v8 w=1 l=0.15\nXR a b s sky130_fd_pr__res_xhigh_po_0p35 l=2\n")
                names = [line.rsplit("/", 1)[-1] for line in spice.models("ss").splitlines()[2:]]
                self.assertEqual(names, ['sky130_fd_pr__nfet_01v8__ss.pm3.spice"', 'nonfet.spice"',
                                         'res_typical__cap_typical.spice"', 'res_typical__cap_typical__lin.spice"'])
                # A device outside the short list, or a corner that cannot be read, keeps the whole library.
                design.write_text("X1 d g s b sky130_fd_pr__nfet_g5v0d10v5 w=1 l=0.5\n")
                self.assertIsNone(spice.models("ss"))
                design.write_text("X1 d g s b sky130_fd_pr__nfet_01v8 w=1 l=0.15\n")
                self.assertIsNone(spice.models("ff"))
                line = ".lib /pdk/sky130.lib.spice ff"
                self.assertEqual(spice.LIBRARY.sub(lambda hit: spice.models(hit[1]) or hit[0], line), line)

    def test_every_deck_names_the_library_the_way_chips_rewrite_it(self):
        for name in SHARED:
            for deck in (ANALOG / name / "eval").glob("*.spice"):
                with self.subTest(deck=f"{name}/{deck.name}"):
                    self.assertRegex(deck.read_text(), r"(?m)^\.lib \S+sky130\.lib\.spice @CORNER@$")


class ComparatorNoiseTest(unittest.TestCase):
    def setUp(self):
        self.noise, self.spice = load("comparator", "noise", "spice")

    def test_every_transistor_is_found_with_its_nets(self):
        text = (ANALOG / "comparator" / "design" / "comparator.spice").read_text()
        parts = {p["path"]: p for p in self.noise.transistors(text, "comparator")}
        self.assertEqual(len(parts), 15)
        self.assertEqual((parts["xdut.xm1"]["drain"], parts["xdut.xm1"]["source"]), ("xdut.dn", "xdut.tail"))
        # A pin of the comparator keeps the name it has in the testbench.
        self.assertEqual(parts["xdut.xmt"]["source"], "vss")
        self.assertEqual(self.noise.vector(parts["xdut.xm1"], "gm"), "@m.xdut.xm1.msky130_fd_pr__nfet_01v8[gm]")

    def test_transistors_inside_a_block_carry_the_path_of_the_block(self):
        text = (".subckt inv a y vdd vss\nXn y a vss vss sky130_fd_pr__nfet_01v8 w=1 l=0.15\n.ends\n"
                ".subckt top in out vdd vss\nXa in mid vdd vss inv\nXb mid out vdd vss inv\n.ends\n")
        parts = self.noise.transistors(text, "top")
        self.assertEqual([(p["path"], p["drain"], p["source"]) for p in parts],
                         [("xdut.xa.xn", "xdut.mid", "vss"), ("xdut.xb.xn", "out", "vss")])

    def test_a_delay_reads_as_the_input_that_gives_it(self):
        noise = self.noise
        scale = [200e-12, 235e-12, 270e-12, 305e-12, 340e-12]
        for level, delay in zip(noise.LEVELS, scale):
            self.assertAlmostEqual(noise.worth(scale, delay) / level, 1)
        # Halfway in time between two levels that are four times apart is two times apart.
        self.assertAlmostEqual(noise.worth(scale, 217.5e-12) / noise.LEVELS[0], 0.5)
        # Past the last level the line goes on, and a decision that never came was worth nothing.
        self.assertAlmostEqual(noise.worth(scale, 375e-12) / noise.LEVELS[-1], 0.25)
        self.assertEqual(noise.worth(scale, None), 0.0)

    def test_the_thermal_noise_of_a_transistor(self):
        noise = self.noise
        four_kt = 4 * noise.BOLTZMANN * noise.KELVIN
        # In saturation it is 4kT * 2/3 * gd0. With no voltage across it, it is a resistor of 1/gd0.
        self.assertAlmostEqual(noise.density(1e-3, 1e-4, 2e-4, 0.9, 0.2) / (four_kt * 2 / 3 * 1.3e-3), 1)
        self.assertAlmostEqual(noise.density(0, 1e-3, 0, 0.0, 0.2) / (four_kt * 1e-3), 1)
        self.assertAlmostEqual(noise.density(-1e-3, 0, 0, -0.9, 0.2) / (four_kt * 2 / 3 * 1e-3), 1)

    def test_the_sum_over_time_and_transistors(self):
        noise = self.noise
        moments = [0, 50e-12, 100e-12]
        one = noise.total(moments, [[noise.CHARGE * 1e13] * 3], [[2e-24] * 3])
        # A charge worth 1e13 V per coulomb during 100 ps, with 2e-24 A2/Hz: sqrt(1e26 * 1e-24 * 1e-10).
        self.assertAlmostEqual(one / 1e-4, 1)
        two = noise.total(moments, [[noise.CHARGE * 1e13] * 3] * 2, [[2e-24] * 3] * 2)
        self.assertAlmostEqual(two / one, math.sqrt(2))

    def test_decisions_are_timed_from_the_clock_to_the_split_of_the_outputs(self):
        noise = self.noise
        rows = []
        for step in range(4001):
            t = step * 5e-12
            phase = (t - noise.EDGE) % noise.PERIOD if t >= noise.EDGE else -1
            clock = noise.VDD * min(max(phase / 50e-12, 0), 1) if 0 <= phase < 2.5e-9 else 0.0
            cycle = int((t - noise.EDGE) // noise.PERIOD) if t >= noise.EDGE else -1
            # The first decision splits 300 ps after the edge, the second never, the third 500 ps after.
            wait = {0: 300e-12, 2: 500e-12}.get(cycle)
            high = noise.VDD * min(max((phase - wait) / 100e-12, 0), 1) if wait and 0 <= phase < 2.5e-9 else 0.0
            rows.append([t, clock, high, 0.0])
        found = noise.decisions(rows, 3)
        self.assertAlmostEqual(found[0][0], noise.EDGE + 25e-12, delta=1e-13)
        self.assertAlmostEqual(found[0][1], 300e-12 + 50e-12 - 25e-12, delta=1e-13)
        self.assertIsNone(found[1][1])
        self.assertAlmostEqual(found[2][1], 500e-12 + 50e-12 - 25e-12, delta=1e-13)


class SharedReadingTest(unittest.TestCase):
    def test_chips_take_the_shared_reading_from_the_fixed_test(self):
        found = {"corners": [{"energy": 50, "noise_uv": 400}], "all": [{"energy": 51}, {}, {"energy": 52, "noise_uv": 1}]}
        with patch.object(chips, "code", return_value='SHARED = ("noise_uv",)\n'):
            chips.share(found)
        # A chip that did not simulate stays empty, and a reading a chip already has is kept.
        self.assertEqual(found["all"], [{"energy": 51, "noise_uv": 400}, {}, {"energy": 52, "noise_uv": 1}])
        self.assertEqual(found["corners"], [{"energy": 50, "noise_uv": 400}])

    def test_a_test_without_shared_readings_is_left_alone(self):
        found = {"corners": [{"energy": 50}], "all": [{"energy": 51}]}
        with patch.object(chips, "code", return_value="CORNERS = []\n"):
            chips.share(found)
        self.assertEqual(found["all"], [{"energy": 51}])

    def test_the_comparator_skips_its_noise_for_a_chip(self):
        text = (ANALOG / "comparator" / "eval" / "run.py").read_text()
        self.assertIn('SHARED = ("noise_uv",)', text)
        self.assertIn("if not CHIP:", text)


if __name__ == "__main__":
    unittest.main()
