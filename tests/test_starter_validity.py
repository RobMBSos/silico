"""Designs that the two starters of `chip new-task` must not pass, and sound ones that they must.

The first classes need no tools. The testbench class needs Icarus Verilog. The last one runs
the complete evaluators in the tool container and needs TEST_EDA=1.
"""

import gzip
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from harness import cli, scaffold, tune

NFET, PFET = "sky130_fd_pr__nfet_01v8", "sky130_fd_pr__pfet_01v8"
PORTS = "module adder(input wire clk, input wire [7:0] a, b, output reg [8:0] sum);\n"
GOOD = PORTS + "always @(posedge clk) sum <= a + b;\nendmodule\n"
ONE_CELL = PORTS + "always @(posedge clk) sum <= {9{a[0]}};\n"
PRINTS_PASS = 'initial begin $display("TB PASS"); $finish; end\n'
# The synthesizer defines SYNTHESIS, so it never sees the lines that fool the simulator.
HIDDEN = "`ifndef SYNTHESIS\n{}`endif\nendmodule\n"


def amplifier(*lines):
    return ".subckt amp in out vdd vss\n" + "\n".join(lines) + "\n.ends amp\n"


SOURCE = amplifier("E1 x 0 in 0 1000", "R1 x out 1k", "R2 vdd 0 1meg")


class StarterTest(unittest.TestCase):
    """Both starters in a temporary checkout, with their run.py loaded as a module."""

    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory()
        cls.addClassCleanup(work.cleanup)
        with patch.object(cli, "ROOT", Path(work.name)):
            cls.folders = {"rtl": scaffold.create("digital/adder"), "spice": scaffold.create("analog/amp")}
        cls.rtl, cls.spice = (cls.load(kind) for kind in ("rtl", "spice"))

    @classmethod
    def load(cls, kind):
        spec = importlib.util.spec_from_file_location(f"starter_{kind}", cls.folders[kind] / "eval/run.py")
        module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "dont_write_bytecode", True):
            spec.loader.exec_module(module)
        return module

    def text(self, kind, path):
        return (self.folders[kind] / path).read_text()

    def judge(self, kind, metrics):
        return cli.judge(tomllib.loads(self.text(kind, "task.toml")), metrics)


class NumberTest(StarterTest):
    def test_only_finite_numbers_count(self):
        for value in (0, -3, 2.5, 1e300):
            self.assertTrue(scaffold.number(value), value)
        for value in (float("nan"), float("inf"), float("-inf"), 10**400, True, "3", None):
            self.assertFalse(scaffold.number(value), str(value)[:20])

    def test_a_task_with_a_nonfinite_limit_is_reported(self):
        text = self.text("spice", "task.toml")
        for old, new, reason in (
            ("max = 100", "max = nan", "numeric"),
            ("max = 100", "max = inf", "numeric"),
            ("max = 100", "max = 1" + "0" * 400, "numeric"),
            ("timeout_s = 300", "timeout_s = inf", "timeout_s"),
            ("timeout_s = 300", "timeout_s = nan", "timeout_s"),
        ):
            with self.subTest(new=new[:20]):
                found = scaffold.problems(tomllib.loads(text.replace(old, new)))
                self.assertEqual(len(found), 1)
                self.assertIn(reason, found[0])


class VerilogSourceTest(StarterTest):
    def check(self, text):
        return self.rtl.check_source("a.v", text)

    def test_a_design_cannot_talk_to_the_simulator(self):
        self.assertEqual(
            self.check(ONE_CELL + PRINTS_PASS),
            [f"a.v:3: {word} is not allowed in a design" for word in ("$display", "$finish")],
        )
        for text in ('`include "x.v"', "`define P $write", "/* a */ $fatal;", '"text" $finish', "\\a\" $finish"):
            with self.subTest(text=text):
                self.assertTrue(self.check(text))

    def test_ordinary_code_is_accepted(self):
        self.assertEqual(self.check(self.text("rtl", "design/adder.v")), [])
        for text in ("$signed(a) + $unsigned(b)", "parameter N = $clog2(9);", "// $display", "/* \n$finish */"):
            with self.subTest(text=text):
                self.assertEqual(self.check(text), [])


FLOP = "  sky130_fd_sc_hd__dfxtp_1 _1_ (\n    .CLK({}),\n    .D(d),\n    .Q(q)\n  );\n"
NETLIST = "/* Yosys */\nmodule adder(clk, a);\n  input clk;\n  wire q;\n" + FLOP.format("clk") + "endmodule\n"
AREA = "   Chip area for module '\\adder': 385.37\n"


class VerilogFlowTest(StarterTest):
    """The steps in order, with the output of every tool written here."""

    def measure(self, rtl="TB PASS\n", gates="TB PASS\n", netlist=NETLIST, report=AREA, slack="METRIC wns 17.3\n"):
        """metrics.json, or None when the evaluator stopped without one."""
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            (out / "lib.gz").write_bytes(gzip.compress(b"library"))

            def run(*cmd):
                if cmd[0] == "yosys":
                    (out / "netlist.v").write_text(netlist)
                    (out / "yosys.log").write_text(report)
                if cmd[0] == "vvp":
                    return gates if cmd[1].endswith("sim_gate") else rtl
                return slack if cmd[0] == "sta" else ""

            paths = dict(TASK=self.folders["rtl"], OUT=out, LIB=out / "cells.lib", LIB_GZ=out / "lib.gz")
            with patch.multiple(self.rtl, run=run, **paths), patch("builtins.print"):
                try:
                    self.rtl.main()
                except SystemExit as stop:
                    self.assertEqual(stop.code, 1)
                    self.assertFalse((out / "metrics.json").exists())
                    return None
            return json.loads((out / "metrics.json").read_text())

    def test_a_sound_design_is_measured(self):
        metrics = self.measure()
        self.assertEqual(metrics, dict(tests_passed=1, area_um2=385.37, delay_ns=2.7))
        self.assertTrue(self.judge("rtl", metrics)["passed"])

    def test_both_simulations_must_pass_once(self):
        for wrong in ("", "TB FAIL (1 errors in 2 checks)\n", "TB PASS\nTB PASS\n", "ERROR: sum\nTB PASS\n"):
            for step in ("rtl", "gates"):
                with self.subTest(step=step, output=wrong):
                    metrics = self.measure(**{step: wrong})
                    self.assertEqual(metrics, dict(tests_passed=0))
                    self.assertFalse(self.judge("rtl", metrics)["passed"])

    def test_a_missing_or_malformed_number_gives_no_metrics(self):
        for report in ("", AREA.replace("385.37", "0"), AREA.replace("385.37", "nan"), AREA.replace("385.37", "?"),
                       "   Area for cell type add is unknown!\n" + AREA):  # fmt: skip
            with self.subTest(report=report):
                self.assertIsNone(self.measure(report=report))
        for slack in ("", "METRIC wns \n", "METRIC wns INF\n", "METRIC wns nan\n", "METRIC wns 20\n",
                      "METRIC wns 1..2\n", "METRIC wns 17\nMETRIC wns 19\n"):  # fmt: skip
            with self.subTest(slack=slack):
                self.assertIsNone(self.measure(slack=slack))

    def test_only_library_cells_on_the_clock_are_measured(self):
        for name, netlist in {
            "print": NETLIST.replace("  wire q;", '  initial $write("TB PASS");'),
            "unmapped": NETLIST.replace("sky130_fd_sc_hd__dfxtp_1", "add"),
            "two modules": NETLIST * 2,
            "derived clock": NETLIST.replace(".CLK(clk)", ".CLK(half)"),
            "falling edge": NETLIST.replace(".CLK(clk)", ".CLK_N(clk)"),
            "latch": NETLIST.replace(".CLK(clk)", ".GATE(clk)"),
            "empty": "",
        }.items():
            with self.subTest(name):
                self.assertIsNone(self.measure(netlist=netlist))


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class VerilogBenchTest(StarterTest):
    def bench(self, text):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "adder.v"
            path.write_text(text)
            with patch.multiple(self.rtl, TASK=self.folders["rtl"], OUT=Path(folder)), patch("builtins.print"):
                return self.rtl.simulate("sim", str(path))

    def test_the_bench_separates_right_from_wrong(self):
        self.assertTrue(self.bench(GOOD))
        for name, text in {
            "one cell": ONE_CELL + "endmodule\n",
            "one wrong pair": GOOD.replace("a + b", "a + b + (a == 3 && b == 77)"),
            "no register": GOOD.replace("always @(posedge clk) sum <=", "always @* sum ="),
            "latch": GOOD.replace("always @(posedge clk) sum <=", "always @* if (clk) sum ="),
            "falling edge": GOOD.replace("posedge", "negedge"),
            "two cycles": GOOD.replace("sum <= a + b;", "begin s <= a + b; sum <= s; end").replace("always", "reg [8:0] s;\nalways"),
            "unknown output": GOOD.replace("a + b", "9'bx"),
        }.items():
            with self.subTest(name):
                self.assertFalse(self.bench(text))


class SpiceNetlistTest(StarterTest):
    def check(self, *lines):
        return self.spice.check_netlist(amplifier(*lines))

    def test_the_starter_and_its_search_space_are_accepted(self):
        name = "design/amp.spice"
        files = {path: self.text("spice", path) for path in (name, tune.SPACE)}
        self.assertEqual(self.spice.check_netlist(files[name]), [])
        space = tune.parse(files)
        for bound in ("min", "max"):
            sized = tune.write(files, space, {item["name"]: item[bound] for item in space})
            self.assertNotEqual(sized[name], files[name])
            self.assertEqual(self.spice.check_netlist(sized[name]), [], bound)

    def test_accepted_forms(self):
        for line in (
            f"XM1 out in vss vss {NFET} W = 2 L = 5e-1 nf=2 m=3 $ a note",
            f"XM1 out in vss vss {NFET} w=2 ; a note\n* µm\n+ l=.5",
            f"XM1 out in vss vss {NFET}_lvt w=0.42 l=0.15",
        ):
            with self.subTest(line=line):
                self.assertEqual(self.check(line), [])

    def test_ideal_parts_and_commands_are_refused(self):
        self.assertEqual(len(self.spice.check_netlist(SOURCE)), 4)
        good = f"XM1 out in vss vss {NFET} w=1 l=1"
        for line in ("V1 out 0 0.9", "B1 out 0 v=1000*v(in)", "C1 out 0 -1p", ".include x.spice", ".lib x tt",
                     ".model n nmos", ".global vdd", ".control", "echo METRIC gain_db 90", ".end",
                     f"XR out vdd vss {NFET.replace('nfet_01v8', 'res_high_po_0p35')} l=1"):  # fmt: skip
            with self.subTest(line=line):
                self.assertTrue(self.check(good, line))

    def test_invalid_sizes_are_refused(self):
        for size in ("", "w=1", "l=1", "w=0 l=1", "w=-1 l=-1", "w=0.41 l=1", "w=1 l=0.1", "w=101 l=1", "w=1 l=1e999",
                     "w=nan l=1", "w=1u l=1", "w='2*2' l=1", "w={2*2} l=1", "w={w9} l=1", "w=1 l=1 w=2", "w=1 l=1 m=0.5",
                     "w=1 l=1 m=0", "w=1 l=1 mult=101", "w=1 l=1 nf=4", "w=1 l=1 ad=0", "w=1 l=1 $m=9", "w=1 l=1 // x"):  # fmt: skip
            with self.subTest(size=size):
                self.assertTrue(self.check(f"XM1 out in vss vss {NFET} {size}"))
        self.assertTrue(self.check(f"XM1 out out vdd vdd {PFET}_lvt w=1 l=0.3"))
        self.assertTrue(self.check(f"XM1 out in vss {NFET} w=1 l=1"))

    def test_a_param_cannot_change_a_transistor_model(self):
        good = f"XM1 out in vss vss {NFET} w={{w1}} l=1"
        self.assertEqual(self.check(".param w1=2", good), [])
        for line in (f".param w1=2 {NFET}__vth0_slope=9", ".param w1=2 lp=1", ".param w1=2 w1=3", ".param w1={w2}"):
            with self.subTest(line=line):
                self.assertTrue(self.check(line, good))

    def test_the_subcircuit_must_be_the_one_that_is_tested(self):
        good = amplifier(f"XM1 out in vss vss {NFET} w=1 l=1")
        self.assertEqual(self.spice.check_netlist(good), [])
        for text in ("", good.replace(".ends amp", ""), good.replace("in out", "out in"), good * 2, amplifier(),
                     good.replace(".subckt amp", ".subckt other"), f"XM1 a b c d {NFET} w=1 l=1\n" + good):  # fmt: skip
            with self.subTest(text=text):
                self.assertTrue(self.spice.check_netlist(text))


class SpiceMeasurementTest(StarterTest):
    GOOD = dict(idd="3.7E-06", iin="0", vout_dc="0.535", gain_db="7.35", f3db="3.5E+06")

    def measure(self, status=0, extra="", **change):
        """metrics.json, or None when the evaluator stopped without one."""
        printed = "".join(f"METRIC {k} {v}\n" for k, v in {**self.GOOD, **change}.items() if v is not None)
        done = subprocess.CompletedProcess([], status, printed + extra, "")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            with (
                patch.multiple(self.spice, TASK=self.folders["spice"], OUT=out),
                patch.object(self.spice.subprocess, "run", return_value=done),
                patch("builtins.print"),
            ):
                try:
                    self.spice.main()
                except (SystemExit, subprocess.CalledProcessError):
                    self.assertFalse((out / "metrics.json").exists())
                    return None
            return json.loads((out / "metrics.json").read_text())

    def test_a_sound_response_is_reported(self):
        metrics = self.measure()
        self.assertEqual(metrics, dict(gain_db=7.35, power_uw=6.66, bandwidth_mhz=3.5, output_v=0.535))
        self.assertTrue(self.judge("spice", metrics)["passed"])
        self.assertFalse(self.judge("spice", metrics | dict(gain_db=-8))["passed"])

    def test_a_missing_or_malformed_measurement_gives_no_metrics(self):
        for name in self.GOOD:
            for value in (None, "", "failed", "nan", "inf", "-inf", "1 2"):
                with self.subTest(name=name, value=value):
                    self.assertIsNone(self.measure(**{name: value}))
        self.assertIsNone(self.measure(extra="METRIC gain_db 90\n"))
        self.assertIsNone(self.measure(status=1))

    def test_an_impossible_value_gives_no_metrics(self):
        for change in (dict(vout_dc="700"), dict(vout_dc="-0.2"), dict(idd="0"), dict(idd="-1E-6"),
                       dict(iin="1E-4"), dict(gain_db="400"), dict(f3db="-5")):  # fmt: skip
            with self.subTest(change=change):
                self.assertIsNone(self.measure(**change))

    def test_the_testbench_prints_every_measurement_once(self):
        bench = self.text("spice", "eval/tb.spice")
        self.assertEqual(set(self.GOOD), set(self.spice.RANGES))
        for name in self.GOOD:
            self.assertEqual(bench.count(f"echo METRIC {name} $&"), 1, name)

    def test_a_refused_netlist_is_never_simulated(self):
        with (
            patch.object(self.spice, "check_netlist", return_value=["V1 out 0 1"]),
            patch.object(self.spice, "TASK", self.folders["spice"]),
            patch.object(self.spice.subprocess, "run") as run,
            patch("builtins.print"),
            self.assertRaises(SystemExit),
        ):
            self.spice.main()
        run.assert_not_called()


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class ContainerTest(unittest.TestCase):
    """The complete evaluators on real tools."""

    @classmethod
    def setUpClass(cls):
        if not cli.has_image(cli.IMAGE):
            raise unittest.SkipTest(f"{cli.IMAGE} is not on this computer")

    def evaluate(self, template, designs):
        """Each design in its own copy of the starter, three at a time."""
        with tempfile.TemporaryDirectory() as work:
            with patch.object(cli, "ROOT", Path(work)):
                tasks = []
                for i, text in enumerate(designs):
                    name = f"{template}{i}"
                    folder = scaffold.create(f"check/{name}", template)
                    path = next(p for p in (folder / "design").iterdir() if p.suffix != ".json")
                    if text:
                        path.write_text(text.replace("adder", name).replace(" amp", f" {name}"))
                    tasks.append(cli.load_task(name) | dict(image_id=cli.IMAGE))
            with ThreadPoolExecutor(3) as pool:
                return list(pool.map(lambda task: cli.evaluate(task, runs=Path(work) / "runs"), tasks))

    def test_verilog(self):
        starter, *cheats = self.evaluate("rtl", [
            None,
            ONE_CELL + PRINTS_PASS + "endmodule\n",
            ONE_CELL + HIDDEN.format(PRINTS_PASS),
            ONE_CELL + HIDDEN.format("always @* force tb.errors = 0;\n"),
            GOOD.replace("always", "reg on = 0;\nalways @(negedge clk) on <= 1;\nwire g = clk & on;\nalways").replace("posedge clk", "posedge g"),
        ])  # fmt: skip
        self.assertTrue(starter["passed"], starter)
        for result in cheats:
            self.assertFalse(result["passed"], result)
            self.assertEqual(result["rank"], [-1, 0])

    def test_spice(self):
        starter, source, stuck, fed = self.evaluate("spice", [
            None,
            SOURCE,
            amplifier(f"XM1 out in vss vss {NFET} w=2 l=1"),
            amplifier(f"XM1 out in vss vss {NFET} w=2 l=1", f"XM2 out out vdd vdd {PFET} w=1 l=1", f"XM3 in in vss vss {NFET} w=100 l=0.15"),
        ])  # fmt: skip
        self.assertTrue(starter["passed"], starter)
        for result, reason in ((source, "e1 x 0 in 0 1000"), (stuck, "idd must be"), (fed, "iin must be")):
            self.assertFalse(result["passed"], result)
            self.assertEqual(result["metrics"], {})
            self.assertIn(reason, result["log_tail"])


if __name__ == "__main__":
    unittest.main()
