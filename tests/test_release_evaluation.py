"""False passes and wrong rankings that the fixed evaluators must refuse. No container is used."""

import gzip
import importlib.util
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, structures, trials

MUL16 = cli.ROOT / "tasks/digital/mul16"
OTA = cli.ROOT / "tasks/analog/ota"


def load(task):
    """One task's run.py, loaded as the container loads it. Nothing is left in the task folder."""
    spec = importlib.util.spec_from_file_location(f"{task.name}_eval", task / "eval/run.py")
    module = importlib.util.module_from_spec(spec)
    with (
        patch.object(sys, "path", [str(task / "eval"), *sys.path]),
        patch.dict(sys.modules),
        patch.object(sys, "dont_write_bytecode", True),
    ):
        spec.loader.exec_module(module)
    return module


class RulesTest(unittest.TestCase):
    def judge(self, direction="maximize", metrics=None, **limit):
        task = dict(objective=dict(metric="fom", direction=direction), constraints=[dict(metric="gain", **limit)])
        return cli.judge(task, metrics or dict(fom=5, gain=1))

    def test_a_misspelled_direction_does_not_reverse_the_ranking(self):
        for direction in ("maximise", "Maximize", "", None):
            with self.subTest(direction=direction):
                self.assertEqual(self.judge(direction, min=0)["rank"], [-1, 0])
        self.assertGreater(self.judge(min=0, metrics=dict(fom=6, gain=1))["rank"], self.judge(min=0)["rank"])

    def test_a_limit_that_cannot_be_missed_passes_nothing(self):
        for limit in ({}, {"minimum": 40}, {"min": math.nan}, {"max": math.inf}, {"min": "40"}, {"min": True}):
            with self.subTest(limit=limit):
                result = self.judge(**limit)
                self.assertFalse(result["passed"])
                self.assertEqual(result["rank"], [-1, 0])
        self.assertTrue(self.judge(min=1, max=1)["passed"])

    def test_every_bundled_task_has_rules_that_can_be_judged(self):
        for path in (cli.ROOT / "tasks").glob("*/*/task.toml"):
            with self.subTest(task=path.parent.name):
                task = cli.load_task(path.parent.name)
                names = {rule["metric"] for rule in [*task.get("constraints", []), task["objective"]]}
                failed = cli.judge(task, dict.fromkeys(names, 1))["failed"]
                self.assertFalse([text for text in failed if "needs a finite" in text or "direction" in text])

    def test_a_log_with_other_bytes_still_gives_a_result(self):
        def run(command, **kwargs):
            if command[:2] == ["docker", "run"]:
                Path(kwargs["stdout"].name).write_bytes(b"caf\xe9\nERROR: wrong answer\n")
            return subprocess.CompletedProcess(command, 1)

        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, "run", side_effect=run):
            result = cli.evaluate(dict(cli.load_task("mul16"), image_id="test"), runs=Path(folder))
        self.assertFalse(result["passed"])
        self.assertIn("ERROR: wrong answer", result["log_tail"])


PASS = "METRIC latency_cycles {}\nTB PASS\n"
FLAT = "module mul16(clk);\n  sky130_fd_sc_hd__dfxtp_1 _1_ (\n    .CLK({}),\n    .D(d)\n  );\nendmodule\n"


class MultiplierFlowTest(unittest.TestCase):
    """The order of the steps, with the output of every tool written here."""

    def measure(self, rtl=PASS.format(1), gates=PASS.format(1), netlist=FLAT.format("clk"),
                report="   Chip area for module '\\mul16': 9770.620800\n", wns="14.4525"):  # fmt: skip
        module = load(MUL16)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            (out / "lib.gz").write_bytes(gzip.compress(b"library"))

            def run(*command):
                if command[0] == "vvp":
                    return gates if command[1].endswith("sim_gate") else rtl
                if command[0] == "yosys":
                    (out / "netlist.v").write_text(netlist)
                    (out / "yosys.log").write_text(report)
                return f"METRIC wns {wns}\n" if command[0] == "sta" else ""

            with patch.multiple(module, TASK=MUL16, OUT=out, LIB=out / "cells.lib", LIB_GZ=out / "lib.gz", run=run), patch("builtins.print"):
                module.main()
            return json.loads((out / "metrics.json").read_text())

    def test_a_valid_design_keeps_its_numbers(self):
        metrics = self.measure()
        self.assertEqual(
            metrics, dict(tests_passed=1, latency_cycles=1, area_um2=9770.62, tmin_ns=5.5475, adp=54.2025)
        )
        self.assertTrue(cli.judge(cli.load_task("mul16"), metrics)["passed"])

    def test_the_netlist_must_behave_like_the_rtl(self):
        for name, gates in dict(
            wrong="ERROR: got 0 expected 1\nTB FAIL (1 errors)\n", latency=PASS.format(2), silent="", twice=PASS.format(1) * 2
        ).items():
            with self.subTest(name):
                metrics = self.measure(gates=gates)
                self.assertEqual(metrics, dict(tests_passed=0))
                self.assertEqual(cli.judge(cli.load_task("mul16"), metrics)["rank"], [-1, 0])

    def test_a_cell_without_an_area_is_not_free(self):
        known = "   Chip area for module '\\mul16': 100.0\n"
        with self.assertRaisesRegex(ValueError, "no area"):
            self.measure(report="   Area for cell type $_DLATCH_P_ is unknown!\n" + known)
        with self.assertRaisesRegex(ValueError, "No cell area"):
            self.measure(report="")
        # An exponent is part of the number: 1.2E+04 is not 1.2.
        self.assertEqual(self.measure(report="   Chip area for module '\\mul16': 1.2E+04\n")["area_um2"], 12000)

    def test_registers_the_timing_would_skip_are_refused(self):
        for net in ("_042_", "half", "slow[0]"):
            with self.subTest(net=net), self.assertRaisesRegex(ValueError, "rising edge"):
                self.measure(netlist=FLAT.format(net))
        with self.assertRaisesRegex(ValueError, "rising edge"):
            self.measure(netlist=FLAT.replace(".CLK(", ".CLK_N(").format("clk"))
        with self.assertRaisesRegex(ValueError, "flat"):
            self.measure(netlist=FLAT.format("clk") * 2)

    def test_no_timing_gives_no_score(self):
        for wns in ("INF", "1e30", "20"):
            with self.subTest(wns=wns):
                self.assertNotIn("adp", self.measure(wns=wns))


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class MultiplierBenchTest(unittest.TestCase):
    HEAD = "module mul16(input wire clk, rst, in_valid, input wire [15:0] a, b, output reg out_valid, output reg [31:0] p);\n"

    def bench(self, *sources):
        module = load(MUL16)
        with tempfile.TemporaryDirectory() as folder:
            files = []
            for i, text in enumerate(sources):
                files.append(Path(folder) / f"{i}.v")
                files[-1].write_text(text)
            with patch.multiple(module, TASK=MUL16, OUT=Path(folder)), patch("builtins.print"):
                return module.simulate("sim", *map(str, files))

    def test_supplied_designs_pass(self):
        self.assertEqual(self.bench((MUL16 / "design/mul16.v").read_text()), 1)
        for bits in trials.WIDTHS:
            with self.subTest(bits=bits):
                self.assertEqual(self.bench(trials.multiplier(bits)), 2)

    def test_reset_cannot_leak_inputs_into_the_next_transaction(self):
        # Only the first valid bit is cleared. The rest empties while reset is held.
        first = self.HEAD + "reg v; reg [31:0] q; always @(posedge clk) begin v <= !rst && in_valid; q <= a*b; out_valid <= v; p <= q; end endmodule\n"
        last = first.replace("v <= !rst && in_valid", "v <= in_valid").replace("out_valid <= v", "out_valid <= !rst && v")
        both = first.replace("out_valid <= v", "out_valid <= !rst && v")
        self.assertEqual(self.bench(both), 2)
        self.assertIsNone(self.bench(first), "a one-cycle reset must cancel every pending product")
        self.assertIsNone(self.bench(last), "an input offered during reset must never be accepted")
        combinational = self.HEAD + "always @* begin out_valid = in_valid && !rst; p = a*b; end endmodule\n"
        self.assertEqual(self.bench(combinational), 0)

    def test_a_design_that_ignores_reset_fails(self):
        self.assertIsNone(self.bench(self.HEAD + "always @(posedge clk) begin out_valid <= in_valid; p <= a*b; end endmodule\n"))

    def test_an_unknown_valid_is_not_a_low_valid(self):
        self.assertIsNone(self.bench(
            self.HEAD + "always @(posedge clk) begin out_valid <= rst ? 1'b0 : in_valid ? 1'b1 : 1'bx; p <= a*b; end endmodule\n"
        ))  # fmt: skip

    def test_a_wrong_product_fails(self):
        self.assertIsNone(self.bench((MUL16 / "design/mul16.v").read_text().replace("a * b", "a * b + (a == 16'hffff)")))

    def test_code_for_the_simulator_only_does_not_reach_the_netlist(self):
        # Passes as RTL. The synthesizer defines SYNTHESIS and builds a constant.
        cheat = self.HEAD + (
            "always @(posedge clk) begin out_valid <= !rst && in_valid;\n"
            "`ifdef SYNTHESIS\n p <= 0;\n`else\n p <= a * b;\n`endif\nend endmodule\n"
        )
        self.assertEqual(self.bench(cheat), 1)
        self.assertIsNone(self.bench("`define SYNTHESIS\n" + cheat))

    def test_a_second_top_module_does_not_run(self):
        good = (MUL16 / "design/mul16.v").read_text()
        extra = "module spy; initial begin #1 force tb.errors = 0; $display(\"TB PASS\"); $finish; end endmodule\n"
        self.assertEqual(self.bench(good, extra), 1)


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class ClockContractTest(unittest.TestCase):
    def run_bench(self, name, text, passes):
        bench = cli.ROOT / "tasks/digital" / name / "eval/tb.v"
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)
            (path / "dut.v").write_text(text)
            subprocess.run(["iverilog", "-g2012", "-s", "tb", "-o", "sim", str(bench), "dut.v"],
                           cwd=path, check=True, timeout=15)
            result = subprocess.run(["vvp", "sim"], cwd=path, text=True, capture_output=True,
                                    check=True, timeout=20).stdout
        self.assertEqual(result.splitlines().count("TB PASS"), int(passes), result)
        self.assertEqual("TB FAIL" in result, not passes, result)

    def starter(self, name):
        return (cli.ROOT / "tasks/digital" / name / "design" / f"{name}.v").read_text()

    def test_baselines_and_all_guided_candidates_keep_the_clock_contract(self):
        for name in ("crc32", "popcount32"):
            self.run_bench(name, self.starter(name), True)
            for label, rtl in structures.TRIALS[name]:
                with self.subTest(name=name, label=label):
                    self.run_bench(name, rtl(), True)

    def test_population_count_must_hold_every_bit_after_the_rising_edge(self):
        original = self.starter("popcount32")
        for replacement in ("always @* count = sum;",
                            "always @(posedge clk) count[4:0] <= sum[4:0]; always @* count[5] = sum[5];",
                            "always @(negedge clk) count <= sum;"):
            with self.subTest(replacement=replacement):
                self.run_bench("popcount32", original.replace("always @(posedge clk) count <= sum;", replacement), False)

    def test_crc_reset_is_synchronous_and_data_is_sampled_on_rising_edges(self):
        for event in ("posedge clk or posedge rst", "negedge clk"):
            with self.subTest(event=event):
                self.run_bench("crc32", self.starter("crc32").replace("posedge clk", event), False)


class AmplifierNetlistTest(unittest.TestCase):
    PINS = "vinp vinn vout vdd vss ibias"

    @classmethod
    def setUpClass(cls):
        cls.module = load(OTA)

    def check(self, *lines, before=""):
        return self.module.check_netlist(f"{before}.subckt ota {self.PINS}\n" + "\n".join(lines) + "\n.ends ota\n")

    def test_supplied_designs_keep_their_area(self):
        text = (OTA / "design/ota.spice").read_text()
        self.assertEqual(self.module.check_netlist(text), ([], 78.0))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "design/ota.spice"
            path.parent.mkdir()
            for index, (w, l, pm) in enumerate(trials.SIZING):
                path.write_text(text)
                trials.size_ota(Path(folder), index)
                illegal, area = self.module.check_netlist(path.read_text())
                self.assertEqual(illegal, [])
                self.assertAlmostEqual(area, 6 + 2 * w * l + 4 * pm)

    def test_accepted_forms(self):
        mos = "XM1 a b c vss sky130_fd_pr__nfet_01v8"
        for line, area in {
            mos + " w=2 l=0.5 nf=2 m=3": 3,
            mos + " W = 2 L = 5e-1 $ a note": 1,
            mos + " w=2 l=.5 ; w=9": 1,
            mos + "\n* note\n+ w=2 l=1": 2,
            "XC a b sky130_fd_pr__cap_mim_m3_1 w=10 l=10": 0,
            "XR a b vss sky130_fd_pr__res_xhigh_po_0p35 l=20": 0,
        }.items():
            with self.subTest(line=line):
                self.assertEqual(self.check(line), ([], area))

    def test_sizes_that_ngspice_reads_differently_are_refused(self):
        mos = "XM1 a b c vss sky130_fd_pr__nfet_01v8 "
        for tail in ("w=0.04k l=1", "w='20*2' l=1", "w={40} l=1", "l=1", "w=40 l=1 w=0.1", "w=40 l=1 mult=0.01",
                     "w=40 l=1 m=0.5", "w=nan l=1", "w=-1 l=-1", "w=40 l=1 // x", "w=1 l=1 $m=40", "w=40$ l=1"):  # fmt: skip
            with self.subTest(tail=tail):
                self.assertTrue(self.check(mos + tail)[0])

    def test_a_net_name_does_not_stand_for_the_model(self):
        self.assertEqual(self.check("XM1 sky130_fd_pr__cap b c vss sky130_fd_pr__nfet_01v8 w=40 l=8"), ([], 320))
        self.assertTrue(self.check("XM1 sky130_fd_pr__nfet_01v8 b ideal_gain w=1 l=1")[0])

    def test_a_repeated_block_counts_every_time(self):
        pair = ".subckt pair d g s b\nXA d g s b sky130_fd_pr__nfet_01v8 w=10 l=1 m=2\n.ends\n"
        self.assertEqual(self.check("X1 a b c vss pair", "X2 a b c vss pair m=3", before=pair), ([], 80))
        with self.assertRaisesRegex(ValueError, "contains itself"):
            self.check("X1 a b c vss loop", before=".subckt loop d g s b\nX1 d g s b loop\n.ends\n")

    def test_only_devices_inside_the_amplifier_are_accepted(self):
        for before in ("R1 a b 1k\n", ".include x\n", "XM9 a b c 0 sky130_fd_pr__nfet_01v8 w=1 l=1\n",
                       ".subckt sky130_fd_pr__nfet_01v8 d g s b\n.ends\n", ".subckt open a b\n"):  # fmt: skip
            with self.subTest(before=before):
                self.assertTrue(self.check(before=before)[0])
        self.assertTrue(self.check("E1 vout 0 vinp vinn 1000")[0])
        self.assertTrue(self.module.check_netlist("")[0])


class AmplifierResponseTest(unittest.TestCase):
    GOOD = dict(idd=2.9e-5, iin=0, vbias=0.6, vout_dc=0.896, gain_db=43.4, ugb=1.6e7, phase_dc_rad=-1e-7, phase_rad=-1.73)

    @classmethod
    def setUpClass(cls):
        cls.module = load(OTA)

    def simulate(self, change=None, status=0):
        """One corner, or all of them, on the lines ngspice would print."""
        text = "\n".join(f"METRIC {k} {v}" for k, v in {**self.GOOD, **(change or {})}.items())
        done = subprocess.CompletedProcess([], status, text, "")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.multiple(self.module, TASK=OTA, OUT=Path(folder)),
            patch.object(self.module.subprocess, "run", return_value=done),
            patch("builtins.print"),
        ):
            return self.module.characterize(self.module.CORNERS, False)

    def test_a_valid_response_keeps_its_numbers(self):
        found = self.simulate()
        self.assertEqual(len(found["corners"]), 7)
        self.assertAlmostEqual(found["pm_deg"], 180 + math.degrees(-1.73), 3)
        self.assertAlmostEqual(found["fom"], 16 * 2 / 0.029, 3)
        self.assertAlmostEqual(found["power_uw"], 52.2)

    def test_an_inverted_output_has_no_phase_margin(self):
        # One pole after an inversion reads as 261 degrees, and two or three poles as a normal margin.
        for start, end in ((math.pi, math.pi - 1.73), (-math.pi, -math.pi - 1), (math.pi, math.pi - 3.5)):
            with self.subTest(end=end), self.assertRaisesRegex(ValueError, "inverted"):
                self.simulate(dict(phase_dc_rad=start, phase_rad=end))

    def test_a_missing_or_nonfinite_value_gives_no_result(self):
        for key in self.GOOD:
            for value in ("", "nan", "inf", "failed"):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    self.simulate({key: value})
        with self.assertRaises(subprocess.CalledProcessError):
            self.simulate(status=1)

    def test_one_bad_corner_decides(self):
        def corner(name, temp, *_):
            row = dict(gain_db=43, ugb_mhz=16, pm_deg=80, fom=1100, power_uw=52,
                       input_ua=0, vdd_ua=29, bias_v=0.6, output_v=0.9)
            return dict(row, gain_db=12, power_uw=90) if (name, temp) == ("ss", 27) else row

        with patch.object(self.module, "simulate", side_effect=corner):
            found = self.module.characterize(self.module.CORNERS, False)
        self.assertEqual((found["gain_db"], found["power_uw"]), (12, 90))

    def test_the_testbench_measures_what_the_evaluator_reads(self):
        deck = (OTA / "eval/tb.spice").read_text()
        for key in self.GOOD:
            self.assertIn(f"echo METRIC {key} $&", deck)
        for text in ("Vdd  vdd  0 1.8", "/task/design/ota.spice", "@CORNER@", "@TEMP@"):
            self.assertIn(text, deck)


if __name__ == "__main__":
    unittest.main()
