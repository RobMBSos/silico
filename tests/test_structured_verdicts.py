"""A test result must survive independent readback at every stage."""

import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import verilog
from harness.flows.verilog import run as flow


def receipt(n=4):
    # Spell out the wire format independently of the reader.
    return dict(verdict="pass", protocol="SILICO_RESULT/1", checks=n, lines=[f"SILICO_RESULT PASS {n}/{n}"])


def mapped(n=4):
    return dict(receipt(n), width_check="checked", startup={"0": "pass", "1": "pass"}, startup_results={"0": receipt(n), "1": receipt(n)},
                mixed={seed: receipt(n) for seed in ("17", "73", "211")},
                output_test=dict(bits=1, widths=[1], events=1, resets={}, baseline=receipt(n),
                                 trials=[dict(bit=0, signal="y", outcome="rejected")]))


def seal(found):
    found["test_sha256"] = flow.test_digest(found)
    if "layout" in found:
        found["layout_sha256"] = flow.layout_digest(found)
    return found


class ProtocolTest(unittest.TestCase):
    def test_external_plan_rejects_a_self_consistent_short_count(self):
        bench = dict(verilog.SAMPLE, expected_checks=256)
        job = verilog.job(verilog.checked(bench))
        self.assertEqual(job["expected_checks"], 256)
        self.assertNotEqual(verilog.mark(bench), verilog.mark(dict(bench, expected_checks=255)))
        self.assertTrue(flow.matches_plan(receipt(256), job))
        self.assertFalse(flow.matches_plan(receipt(255), job))
        for bad in (True, False, None, "256", 256.0, 0, -1, 10**15):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                verilog.checked(dict(bench, expected_checks=bad))
        found = dict(simulation=receipt(255), gates=mapped(255))
        self.assertEqual(verilog.before_layout(found, dict(job=job)), "incomplete")
        self.assertIn("simulation", verilog.missing_checks(found, job))

    def test_only_one_complete_ascii_record_can_grant_a_pass(self):
        good = "SILICO_RESULT PASS 256/256"
        self.assertEqual(flow.judged(good), "pass")
        for text in ("PASS", "PASS: 256", "0 errors\nPASS", "256 of 256 tests passed", "ALL PASSED", ""):
            with self.subTest(text=text):
                self.assertEqual(flow.judged(text), "silent")
        for text in ("SILICO_RESULT FAIL", "SILICO_RESULT PASS 0/0", "SILICO_RESULT PASS 1/2",
                     "SILICO_RESULT PASS 2/1", "SILICO_RESULT PASS 01/01", "SILICO_RESULT PASS 1١/1١",
                     "SILICO_RESULT PASS 1000000000000000/1000000000000000",
                     good.lower(), good + " ", " " + good, "tb: " + good, good + "\n" + good):
            with self.subTest(text=text):
                self.assertEqual(flow.judged(text), "fail")
        for other in ("T=1 FAIL 0", "TB: ERROR 0", "addr 3 ERR 0", "MISMATCHES", "ERRORS vector 0",
                      "data differs", "errors=0", "0 errors", "FAIL: 0", "PASS", "progress", "☃", "x" * 9999):
            with self.subTest(other=other[:40]):
                for text in (good + "\n" + other, other + "\n" + good):
                    self.assertEqual(flow.judged(text), "fail")

    def test_receipts_must_be_complete_and_agree(self):
        record = dict(simulation=receipt(), gates=mapped())
        self.assertEqual(flow.test_count(record), 4)
        for path in (("simulation",), ("gates",), ("gates", "startup_results", "0"), ("gates", "startup_results", "1"),
                     ("gates", "output_test", "baseline"), *(("gates", "mixed", s) for s in ("17", "73", "211"))):
            for change in (None, dict(verdict="silent"), dict(protocol="v2"), dict(lines=["PASS"]),
                           dict(timed_out=True), dict(exit_code=23), dict(unknown=False), dict(error="stopped"),
                           dict(lines=receipt()["lines"] + ["T=1 FAIL 0"]), receipt(3),
                           *(dict(checks=c) for c in (True, False, 4.0, "4", 0, -4, None))):
                altered = copy.deepcopy(record)
                parent = altered
                for key in path[:-1]:
                    parent = parent[key]
                if change is None:
                    del parent[path[-1]]
                else:
                    parent[path[-1]].update(change)
                with self.subTest(stage=path, change=change):
                    self.assertIsNone(flow.test_count(altered))
                    self.assertNotIn(verilog.before_layout(altered, None), ("pass", "slow"))
        for bad in (None, {}, {"0": receipt()}, {"0": receipt(), "1": receipt(), "2": receipt()}):
            self.assertIsNone(flow.test_count(dict(record, gates=dict(mapped(), startup_results=bad))))
        self.assertIsNone(flow.certified(dict(receipt(1), checks=True)))

    def test_only_the_mapped_receipt_can_contain_extra_controls(self):
        complete = mapped()
        self.assertEqual(flow.mapped_count(complete), 4)
        self.assertIsNone(flow.certified(complete))
        for field in ("startup", "startup_results", "mixed", "output_test", "width_check"):
            self.assertIsNone(flow.mapped_count({k: v for k, v in complete.items() if k != field}))
            self.assertIsNone(flow.certified({**receipt(), field: complete[field]}))
        for extra in (dict(timed_out=True), dict(exit_code=23), dict(reason=None), dict(width_check="checked")):
            row = {**receipt(), **extra}
            self.assertIsNone(flow.routed_count(dict(gates="pass", gate_result=row)))

    def test_incomplete_blind_or_duplicated_fault_tests_cannot_pass_even_when_resealed(self):
        baseline = mapped()["output_test"]
        row = baseline["trials"][0]
        for probe in (None, {}, {"bits": 1}, dict(baseline, bits=True), dict(baseline, trials=[]),
                      {k: v for k, v in baseline.items() if k != "resets"},
                      *(dict(baseline, resets=r) for r in (None, {"rst": False}, {"n": 2}, {"": 0})),
                      dict(baseline, bits=2, trials=[row, row]),
                      dict(baseline, bits=2, trials=[row, dict(row, bit=1)]),
                      *(dict(baseline, trials=[dict(row, **change)]) for change in (
                          dict(bit=False), dict(bit=0.0), dict(signal=""), dict(outcome="missed"),
                          dict(outcome="inconclusive"), dict(outcome="endless")))):
            found = seal(dict(simulation=receipt(), gates=dict(mapped(), output_test=probe)))
            with self.subTest(probe=probe):
                self.assertIsNone(flow.test_count(found))
                self.assertEqual(verilog.before_layout(found, None), "gates")

    def test_wide_ports_are_sampled_across_the_range_and_labels_keep_the_declared_order(self):
        ports = {"clk": dict(direction="input", bits=[2]),
                 "q": dict(direction="output", bits=list(range(512)), offset=4, upto=1),
                 "valid": dict(direction="output", bits=[520])}
        with mock.patch.object(flow, "TOP", "dut", create=True):
            _, size, trials = flow.output_wrapper(ports)
        self.assertEqual((size, len(trials)), (513, 64))
        self.assertEqual(trials[0], {"bit": 0, "signal": "q[515]"})
        self.assertEqual(trials[-1], {"bit": 512, "signal": "valid"})
        self.assertEqual(len({t["bit"] for t in trials}), 64)
        # A scalar error output between two wide buses must be tested too.
        self.assertIn(128, flow.sampled_bits(257, [128, 1, 128]))
        positions = flow.sampled_bits(128, [64] + [1] * 64)
        self.assertEqual(len([i for i in positions if i >= 64]), 63)

    def test_reset_mask_uses_the_mapped_sense_and_does_not_guess_at_data(self):
        names = ["rst_n", "reset", "ctrl", "valid", "nrst", "bus_rst_ni", "reset_done"]
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(names, 2)}
        ports["q"] = dict(direction="output", bits=[9, 10, 11, 12])
        cells = {
            "i": dict(type="$_NOT_", connections=dict(A=[2], Y=[42])),
            "s": dict(type="$_SDFFE_PN0P_", connections=dict(R=[42], Q=[9])),
            "a": dict(type="$_DFF_PN0_", connections=dict(R=[4], Q=[10])),
            "ordinary_logic": dict(type="$_SDFF_PP0_", connections=dict(R=[5], Q=[11])),
            "unrelated": dict(type="$_DFFE_PP_", connections=dict(Q=[12])),
        }
        self.assertEqual(flow.reset_masks(ports, cells), [("rst_n", 1), ("ctrl", 0), None, None])
        ports["q"]["bits"] = [9, "0", "0", "0"]
        self.assertEqual(flow.reset_masks(ports, cells), [("rst_n", 1)] * 4)
        for pin, level in (("nrst", 0), ("n_rst", 0), ("n_reset", 0), ("sys_n_reset", 0), ("rst", 1),
                           ("clear", 1), ("bus_rst_ni", 0), ("rst_l", 0), ("sys_nrst", 0),
                           ("reset_sync_n", 0), ("por_n", 0), ("rst_n_in", 0), ("clear_n", 0),
                           ("rst_async_n", 0), ("PRESETn", 0), ("HRESETn", 0), ("bus_preset_n", 0)):
            self.assertEqual(flow.reset_masks({pin: dict(direction="input", bits=[2]), "q": ports["q"]}),
                             [(pin, level)] * 4)

    def test_pipeline_masks_follow_only_data_from_the_same_reset_and_clock(self):
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(("rst_n", "cs_n"), 2)}
        ports["data"] = dict(direction="output", bits=[9, 10, 11, 12, 13, 14, 15, "0"])
        def flop(kind, q, d, clock=5, **pins):
            return dict(type=kind, connections=dict(Q=[q], D=[d], C=[clock], **pins))
        cells = {
            "base": flop("$_DFFE_PN0P_", 7, 6, R=[2]),
            "first": flop("$_DFF_P_", 9, 7),
            "inv": dict(type="$_NOT_", connections=dict(A=[9], Y=[22])),
            "next": flop("$_DFF_P_", 10, 22),
            "opposite": flop("$_DFF_N_", 11, 7),
            "other_clock": flop("$_DFF_P_", 12, 7, clock=4),
            "enable": flop("$_DFFE_PP_", 13, 7, E=[3]),
            "feedback": flop("$_DFF_P_", 14, 14),
            "select": flop("$_DFF_PN0_", 8, 6, R=[3]),
            "shift": flop("$_DFF_P_", 15, 8),
        }
        rst = ("rst_n", 0)
        self.assertEqual(flow.reset_masks(ports, cells), [rst, rst, None, None, rst, None, None, rst])
        ports["data"]["bits"] = [28]
        cells["add"] = dict(type="$_XOR_", connections=dict(A=[7], B=[10], Y=[27]))
        cells["sum"] = flop("$_DFF_P_", 28, 27)
        self.assertEqual(flow.reset_masks(ports, cells), [rst])
        for other in (3, 8, 11, 12, 14, 28, "x"):
            cells["add"]["connections"]["B"] = [other]
            self.assertEqual(flow.reset_masks(ports, cells), [None])

    def test_internal_reset_masks_follow_the_actual_pin_and_ignore_unrelated_controls(self):
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(("rst_n", "clear", "mode", "d"), 2)}
        ports["data"] = dict(direction="output", bits=[8, "0"])
        ports["valid"] = dict(direction="output", bits=[9])
        ports["other"] = dict(direction="output", bits=[10])
        cells = {
            "a": dict(type="$_ORNOT_", connections=dict(A=[3], B=[2], Y=[21])),
            "b": dict(type="$_DFF_PN0_", connections=dict(R=[2], Q=[22])),
            "c": dict(type="$_AND_", connections=dict(A=[4], B=[5], Y=[23])),
            "d": dict(type="$_SDFFE_PP0P_", connections=dict(R=[21], Q=[8])),
            "e": dict(type="$_DFF_PN0_", connections=dict(R=[22], Q=[9])),
            "f": dict(type="$_SDFF_PP0_", connections=dict(R=[23], Q=[10])),
        }
        taps = {}
        self.assertEqual(flow.reset_masks(ports, cells, taps),
                         [("internal_reset_21", 1)] * 2 + [("internal_reset_22", 0), None])
        self.assertEqual(taps, {"internal_reset_21": 21, "internal_reset_22": 22})

    def test_a_valid_pulse_is_not_a_reset_and_a_combinational_output_keeps_its_domain(self):
        names = ("presetn", "clear", "valid", "data")
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(names, 2)}
        ports["output_word"] = dict(direction="output", bits=[10, 11, 12])
        cells = {
            "pulse": dict(type="$_SDFF_PN0_", connections=dict(C=[6], R=[2], D=[4], Q=[7])),
            "mask": dict(type="$_AND_", connections=dict(A=[2], B=[7], Y=[8])),
            "stage": dict(type="$_SDFF_PN0_", connections=dict(C=[6], R=[8], D=[5], Q=[10])),
            "combine": dict(type="$_XOR_", connections=dict(A=[7], B=[10], Y=[11])),
            "other": dict(type="$_SDFF_PP0_", connections=dict(C=[6], R=[3], D=[5], Q=[12])),
        }
        taps = {}
        self.assertEqual(flow.reset_masks(ports, cells, taps), [("presetn", 0)] * 2 + [("clear", 1)])
        self.assertEqual(taps, {})
        # A constant shifted through a reset synchronizer is safe to observe.
        cells["pulse"]["connections"]["D"] = ["1"]
        self.assertEqual(flow.reset_masks(ports, cells, taps)[0], ("internal_reset_8", 0))
        self.assertEqual(taps, {"internal_reset_8": 8})

    def test_a_free_running_divider_is_data_even_when_it_only_depends_on_reset(self):
        ports = {name: dict(direction="input", bits=[i]) for i, name in enumerate(("rst_n", "clear", "v"), 2)}
        ports["word"] = dict(direction="output", bits=[9, 10, 11, 12])
        cells = {
            "invert": dict(type="$_NOT_", connections=dict(A=[6], Y=[5])),
            "divider": dict(type="$_SDFF_PN0_", connections=dict(C=[20], R=[2], D=[5], Q=[6])),
            "strobe": dict(type="$_AND_", connections=dict(A=[2], B=[6], Y=[7])),
            "pulse": dict(type="$_SDFF_PN0_", connections=dict(C=[20], R=[7], D=[4], Q=[9])),
            "valid": dict(type="$_DFF_P_", connections=dict(C=[20], D=[2], Q=[10])),
            "sync": dict(type="$_SDFF_PN0_", connections=dict(C=[20], R=[10], D=[4], Q=[11])),
            "clear": dict(type="$_ORNOT_", connections=dict(A=[3], B=[2], Y=[13])),
            "mixed": dict(type="$_ORNOT_", connections=dict(A=[13], B=[4], Y=[14])),
            "last": dict(type="$_SDFF_PP0_", connections=dict(C=[20], R=[14], D=[4], Q=[12])),
        }
        taps = {}
        self.assertEqual(flow.reset_masks(ports, cells, taps),
                         [("rst_n", 0), ("rst_n", 0), ("internal_reset_10", 0), [("clear", 1), ("rst_n", 0)]])
        self.assertEqual(taps, {"internal_reset_10": 10})

    def test_a_single_or_combined_mask_requires_an_exact_activity_record(self):
        row = dict(bit=0, signal="word", reset="clear", outcome="rejected", delayed="rejected")
        probe = dict(mapped()["output_test"], events=800, resets={"clear": 1}, trials=[row])
        self.assertFalse(flow.observed(probe, 4))
        probe["last_active"] = {"clear": 97}
        self.assertTrue(flow.observed(probe, 4))
        probe["last_active"]["rst_n"] = 100
        probe["resets"]["rst_n"] = 0
        self.assertFalse(flow.observed(probe, 4))
        for others in (None, [], ["clear"], ["rst_n", "rst_n"], ["other"], "rst_n", [{}]):
            self.assertFalse(flow.observed(dict(probe, trials=[dict(row, also_reset=others)]), 4))
        self.assertTrue(flow.observed(dict(probe, trials=[dict(row, also_reset=["rst_n"])]), 4))

    def test_a_multi_domain_verdict_needs_a_complete_event_record(self):
        probe = dict(mapped()["output_test"], events=40, widths=[1, 1], bits=2, resets={"ra": 0, "rb": 1})
        probe["trials"] = [dict(bit=i, signal=name, reset="r" + name, outcome="rejected", delayed="rejected")
                           for i, name in enumerate(("a", "b"))]
        self.assertFalse(flow.observed(probe, 4))
        for last in ({}, {"ra": 8}, {"ra": True, "rb": 40}, {"ra": 9, "rb": 41}, {"ra": 8, "rb": -1}):
            self.assertFalse(flow.observed(dict(probe, last_active=last), 4))
        self.assertTrue(flow.observed(dict(probe, last_active={"ra": 8, "rb": 40}), 4))

    def test_idle_comparison_cannot_excuse_truncating_the_actual_output_in_a_helper(self):
        # A late full-width check when the design is idle can detect both
        # inversions while every working comparison silently loses half the bits.
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "sim").write_text('''S_top .scope module, "tb" "tb" 3 2;
v0 .net "word", 31 0, vP;  1 drivers
v1 .net "stimulus", 31 0, vS;  1 drivers
S_instance .scope module, "u" "dut" 3 2, 4 1 0, S_top;
    .port_info 0 /INPUT 32 "a";
    .port_info 1 /OUTPUT 32 "p";
vS .var "a", 31 0;
vP .var "p", 31 0;
''')
            warning = ("%Warning-WIDTHTRUNC: /task/tb.v:5:69: Operator TASKREF 'check' expects 16 bits on the "
                       "Function Argument, but Function Argument's VARREF 'word' generates 32 bits.")
            with mock.patch.multiple(flow, TASK=Path("/task"), OUT=root, JOB={"bench": "tb"}, TOP="dut", create=True):
                for text, count in ((warning, 1), (warning.replace("TASKREF", "FUNCREF"), 1),
                                    (warning.replace("word", "stimulus"), 0), (warning.replace("word", "i"), 0),
                                    (warning.replace("tb.v", "design/dut.v"), 0), (warning.replace("32", "24"), 0)):
                    with mock.patch.object(flow, "run", return_value=(0, text)):
                        status, issues = flow.narrowed_outputs([])
                        self.assertEqual(len(issues), count)
                        self.assertEqual(status, "truncated" if count else "checked")
                for code, status in ((None, "timeout"), (2, "unavailable"), (0, "checked")):
                    with mock.patch.object(flow, "run", return_value=(code, "")):
                        self.assertEqual(flow.narrowed_outputs([]), (status, []))
                    self.assertEqual(flow.mapped_count(dict(mapped(), width_check=status)), 4)
                for invalid in ("truncated", None, {}, True, "pass"):
                    self.assertIsNone(flow.mapped_count(dict(mapped(), width_check=invalid)))

    def test_a_delayed_response_is_required_when_the_inputs_move(self):
        test = dict(mapped()["output_test"], events=20)
        row = test["trials"][0]
        self.assertFalse(flow.observed(test, 4))
        for value in ("missed", "inconclusive", "endless", None, True, "rejected"):
            row["delayed"] = value
            self.assertEqual(flow.observed(test, 4), value == "rejected")
        for value in (-1, 3, 4.0, False, None, 2**31):
            self.assertFalse(flow.observed(dict(test, events=value), 4))
        for parts in ([], [0], [1, 2], [True], {}, ["1"]):
            self.assertFalse(flow.observed(dict(test, widths=parts), 4))

    def test_output_timeout_is_inconclusive_and_names_the_phase(self):
        ports = {"p": dict(direction="output", bits=[3])}
        def baseline(*args, activity):
            activity["events"] = 20
            return "pass", ["SILICO_RESULT PASS 4/4"]
        with tempfile.TemporaryDirectory() as work, mock.patch.multiple(flow, OUT=Path(work), TOP="dut", create=True):
            with mock.patch.object(flow, "simulate", side_effect=baseline), mock.patch.object(
                    flow, "exercise", side_effect=[("rejected", []), ("endless", [])]):
                result = flow.output_test(ports, 4)
        self.assertEqual(result["timeout"], dict(phase="delayed", finished=0, total=1, signal="p"))
        self.assertFalse(flow.observed(result, 4))
        with mock.patch.object(flow, "output_test", return_value=result), mock.patch.object(
                flow, "simulate", return_value=("pass", ["SILICO_RESULT PASS 4/4"])):
            self.assertIn("Delayed inversion of p timed out after 15 seconds.",
                          flow.check_bench(mapped(), {"ports": ports})["lines"])
            result["timeout"].pop("signal")
            self.assertIn("Delayed output test reached its time limit after 0 of 1 bits.",
                          flow.check_bench(mapped(), {"ports": ports})["lines"])

    def test_mixed_and_reference_timeouts_are_distinct_from_detection(self):
        module = dict(ports={"p": dict(direction="output", bits=[3])})
        with tempfile.TemporaryDirectory() as work, mock.patch.multiple(flow, OUT=Path(work), TOP="dut", create=True):
            with mock.patch.object(flow, "simulate", return_value=("endless", [])):
                self.assertEqual(flow.check_bench(mapped(), module)["reason"], "mixed_timeout")
            with mock.patch.object(flow, "simulate", side_effect=[("pass", receipt()["lines"])] * 3 + [("endless", [])]):
                result = flow.check_bench(mapped(), module)
                self.assertEqual(result["output_test"]["timeout"], {"phase": "reference"})
                self.assertIn("reference run", result["lines"][0])
                self.assertIn("timed out", result["lines"][0])

    def test_a_tool_failure_does_not_count_as_detection(self):
        with tempfile.TemporaryDirectory() as work, mock.patch.multiple(flow, TASK=Path(work), OUT=Path(work)):
            for code, text, expected in ((None, "SILICO_RESULT FAIL", "endless"), (1, "SILICO_RESULT FAIL", "inconclusive"),
                                         (0, "FAIL", "inconclusive"), (0, "", "inconclusive"),
                                         (0, "SILICO_RESULT PASS 2/2\nSILICO_RESULT FAIL", "inconclusive"),
                                         (0, "SILICO_RESULT PASS 2/2", "missed"),
                                         (0, "wrong bit\nSILICO_RESULT FAIL", "rejected")):
                with self.subTest(code=code, text=text), mock.patch.object(flow, "run", return_value=(code, text)):
                    self.assertEqual(flow.exercise("trial", fault=True)[0], expected)

    def test_only_a_complete_failure_record_takes_priority_over_a_timeout(self):
        samples = (("", "endless"), ("SILICO_RESULT PASS 2/2\n", "endless"),
                   ("SILICO_RESULT FAI", "endless"), ("no SILICO_RESULT FAIL here", "endless"),
                   ("SILICO_RESULT FAIL\nMISMATCH y=3, expected 2\n", "fail"))
        with tempfile.TemporaryDirectory() as work, mock.patch.multiple(flow, TASK=Path(work), OUT=Path(work)):
            for output, verdict in samples:
                with self.subTest(output=output), mock.patch.object(flow, "run", return_value=(None, output)) as command:
                    row = flow.report(*flow.exercise("trial"))
                    self.assertEqual(command.call_args.args[:3], ("vvp", "-i", "-N"))
                    self.assertEqual(row["verdict"], verdict)
                    self.assertFalse(flow.certified(row))
                    self.assertEqual(flow.exercise("trial", fault=True)[0], "endless")

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_a_free_running_clock_does_not_hide_a_reported_failure(self):
        import subprocess

        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stdout(io.StringIO()):
            root = Path(work)
            (root / "tb.v").write_text('''module tb;
  reg clk = 0;
  always #1 clk = ~clk;
  initial begin
    #2;
    $display("SILICO_RESULT FAIL");
    $display("MISMATCH y=3, expected 2");
  end
endmodule
''')
            subprocess.run(["iverilog", "-g2012", "-o", "sim", "tb.v"], cwd=root, check=True, timeout=15)
            with mock.patch.multiple(flow, TASK=root, OUT=root):
                row = flow.report(*flow.exercise("sim", timeout=1))
            self.assertEqual(row["verdict"], "fail")
            self.assertTrue(row["timed_out"])
            self.assertEqual(row["reason"], "testbench")
            self.assertIn("MISMATCH y=3, expected 2", row["lines"])

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_narrow_checker_and_uninitialized_errors_are_challenged_with_real_bit_flips(self):
        ports = {"a": dict(direction="input", bits=[2, 3, 4, 5]), "p": dict(direction="output", bits=[6, 7, 8, 9])}
        dut = "module __silico_original_dut(input [3:0] a, output [3:0] p); assign p=a; endmodule"
        bench = """module tb;
  reg [3:0] a; wire [3:0] p; integer errors=0;
  dut u(.a(a),.p(p));
  task compare(input [3:0] got,want); if(got!==want) errors=errors+1; endtask
  initial begin a=6; #1; compare(p,a);
    if(errors) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 1/1");
    $finish;
  end
endmodule
"""
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stdout(io.StringIO()):
            root = Path(work)
            (root / "original.v").write_text(dut)
            with mock.patch.multiple(flow, TASK=root, OUT=root, JOB={"bench": "tb"}, TOP="dut", create=True):
                for text, missed in ((bench, []), (bench.replace("input [3:0]", "input [1:0]"), [2, 3]),
                                     (bench.replace("errors=0", "errors"), [0, 1, 2, 3])):
                    (root / "tb.v").write_text(text)
                    test = flow.output_test(ports, 1)
                    self.assertEqual(flow.observed(test, 1), not missed)
                    self.assertEqual([t["bit"] for t in test["trials"] if t["outcome"] == "missed"], missed)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_a_full_width_reset_check_cannot_mask_a_narrow_working_comparison(self):
        ports = {"a": dict(direction="input", bits=[2, 3, 4, 5]), "p": dict(direction="output", bits=[6, 7, 8, 9])}
        dut = "module __silico_original_dut(input [3:0] a, output [3:0] p); assign p=a; endmodule"
        bench = """module tb;
  reg [3:0] a; wire [3:0] p; integer errors=0, i;
  dut u(.a(a),.p(p));
  task compare(input [1:0] got,want); if(got!==want) errors=errors+1; endtask
  initial begin
    a=0; #1; if(p!==4'b0) errors=errors+1;
    for(i=1;i<16;i=i+1) begin a=i; #1; compare(p,a); end
    if(errors) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 16/16");
    $finish;
  end
endmodule
"""
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stdout(io.StringIO()):
            root = Path(work)
            (root / "original.v").write_text(dut)
            with mock.patch.multiple(flow, TASK=root, OUT=root, JOB={"bench": "tb"}, TOP="dut", create=True):
                for text, missed in ((bench, ["p[2]", "p[3]"]), (bench.replace("[1:0]", "[3:0]"), [])):
                    (root / "tb.v").write_text(text)
                    test = flow.output_test(ports, 16)
                    self.assertGreaterEqual(test["events"], 15)
                    self.assertTrue(all(t["outcome"] == "rejected" for t in test["trials"]))
                    self.assertEqual([t["signal"] for t in test["trials"] if t["delayed"] == "missed"], missed)
                    self.assertEqual(flow.observed(test, 16), not missed)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_reset_checks_at_both_ends_cannot_mask_an_ignored_upper_half(self):
        ports = {"clk": dict(direction="input", bits=[2]), "rst_n": dict(direction="input", bits=[3]),
                 "a": dict(direction="input", bits=[4, 5, 6, 7]), "p": dict(direction="output", bits=[8, 9, 10, 11])}
        dut = """module __silico_original_dut(input clk, rst_n, input [3:0] a, output reg [3:0] p);
  always @(posedge clk or negedge rst_n) if (!rst_n) p <= 0; else p <= a;
endmodule"""
        bench = """module tb;
  reg clk=0, rst_n=0; reg [3:0] a=0; wire [3:0] p; integer errors=0, i;
  dut u(clk,rst_n,a,p); always #5 clk=~clk;
  task compare(input [1:0] got, want); if (got!==want) errors=errors+1; endtask
  initial begin
    repeat(20) @(negedge clk); if (p!==4'b0) errors=errors+1;
    rst_n=1;
    for(i=1;i<=8;i=i+1) begin a=i; @(negedge clk); compare(p,a); end
    rst_n=0; @(negedge clk); if (p!==4'b0) errors=errors+1;
    if(errors) $display("SILICO_RESULT FAIL"); else $display("SILICO_RESULT PASS 10/10");
    $finish;
  end
endmodule
"""
        with tempfile.TemporaryDirectory() as work, contextlib.redirect_stdout(io.StringIO()):
            root = Path(work)
            (root / "original.v").write_text(dut)
            with mock.patch.multiple(flow, TASK=root, OUT=root, JOB={"bench": "tb"}, TOP="dut", create=True):
                for text, missed in ((bench, ["p[2]", "p[3]"]), (bench.replace("[1:0]", "[3:0]"), [])):
                    (root / "tb.v").write_text(text)
                    test = flow.output_test(ports, 10)
                    self.assertEqual(test["resets"], {"rst_n": 0})
                    self.assertTrue(all(t["outcome"] == "rejected" for t in test["trials"]))
                    self.assertEqual([t["signal"] for t in test["trials"] if t["delayed"] == "missed"], missed)
                    self.assertEqual(flow.observed(test, 10), not missed)

    def test_the_recipe_rechecks_before_starting_physical_design(self):
        job = verilog.layout_job(verilog.job(verilog.SAMPLE))
        with tempfile.TemporaryDirectory() as work:
            task = Path(work)
            (task / "design").mkdir()
            (task / "design/design.v").write_text(verilog.EXAMPLE)
            (task / "tb.v").write_text(verilog.EXAMPLE_BENCH)
            before = seal(dict(step="", test_mark=verilog.mark(verilog.SAMPLE), simulation=receipt(25), gates=mapped(25),
                               timing=dict(unclocked=0, loops=0, generated=0, gated=0, slow=dict(setup=1., period=5.))))
            with (mock.patch.multiple(flow, TASK=task, OUT=task, FOUND={}, JOB=job, create=True),
                  mock.patch.object(flow, "layout", return_value={}) as place):
                for change in ({"step": "gates"}, {"gates": mapped(9)}, {"simulation": {"verdict": "pass"}},
                               {"test_mark": "other"}, {"test_sha256": ""}, {"timing": {"slow": {"setup": 0.1}}},
                               {"stopped": {"step": "timing"}}, {"layout": {}}):
                    (task / "before.json").write_text(json.dumps({**before, **change}))
                    with self.subTest(change=change), self.assertRaises(flow.Stop):
                        flow.main()
                for missing in (None, {}, []):
                    (task / "before.json").write_text(json.dumps(seal(dict(before, timing=missing))))
                    with self.subTest(missing=missing), self.assertRaises(flow.Stop):
                        flow.main()
                place.assert_not_called()
                (task / "before.json").write_text(json.dumps(before))
                flow.main()
                place.assert_called_once()

    def test_line_directives_cannot_hide_which_warning_came_from_the_bench(self):
        self.assertFalse(flow.remaps_source('// `line 7 "original.v" 1\n $display("`line");'))
        for field in ("design", "bench"):
            draft = dict(verilog.SAMPLE)
            draft[field] = '`line 7 "original.v" 1\n' + draft[field]
            with self.assertRaisesRegex(ValueError, "line directives"):
                verilog.job(draft)
            with tempfile.TemporaryDirectory() as work:
                task = Path(work)
                (task / "design").mkdir()
                (task / "design/design.v").write_text(draft["design"])
                (task / "tb.v").write_text(draft["bench"])
                with mock.patch.object(flow, "TASK", task), self.assertRaisesRegex(flow.Stop, "line directives"):
                    flow.main()

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_spi_example_checks_all_registers_read_side_effects_and_an_aborted_transfer(self):
        edits = (("", ""), ("n == 15 && write", "n == 15 && write && addr != 2"),
                 ("n == 15 && write", "n == 15 && (write || addr == 2)"),
                 ("n == 15 && write", "n == 15 && write && !(addr == 3 && regs[3] != 0)"),
                 ("if (off) begin n <= 0;", "if (off) begin"), ("led <= regs[0];", "led <= 8'hA5;"))
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "tb.v").write_text(verilog.EXAMPLE_BENCH)
            design = root / "bank.v"
            with (mock.patch.multiple(flow, TASK=root, OUT=root, JOB=verilog.job(verilog.SAMPLE), TOP="spi_regs", create=True),
                  contextlib.redirect_stdout(io.StringIO())):
                for before, after in edits:
                    with self.subTest(change=after):
                        self.assertIn(before, verilog.EXAMPLE)
                        design.write_text(verilog.EXAMPLE.replace(before, after, 1))
                        result = flow.report(*flow.simulate("sim", [design]))
                        if before:
                            self.assertEqual((result["verdict"], result.get("reason")), ("fail", "testbench"))
                        else:
                            self.assertEqual(flow.certified(result), 25)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_stderr_stop_and_hidden_or_truncated_diagnostics_never_certify(self):
        with tempfile.TemporaryDirectory() as work:
            task = Path(work)
            design = task / "dut.v"
            design.write_text("module dut(output y); assign y = 1; endmodule\n")
            with (mock.patch.multiple(flow, TASK=task, OUT=task, JOB=dict(bench="tb"), TOP="dut", create=True),
                  contextlib.redirect_stdout(io.StringIO())):
                marker = '$display("SILICO_RESULT PASS 1/1");'
                for program, expected in (
                    (marker, "pass"),
                    ('$display("PASS");', "silent"),
                    ('$display("T=1 FAIL 0");' + marker, "fail"),
                    ('$fdisplay(32\'h80000002,"SILICO_RESULT PASS 1/1");', "fail"),
                    ('$fdisplay(32\'h80000002,"error");' + marker, "fail"),
                    (marker + "$stop;", "fail"),
                    (marker + '$display("VCD warning: FAIL 0");', "fail"),
                    ('$display("T=1 FAIL 0 $finish called at 1");' + marker, "fail"),
                    ('repeat (80) $display("x"); $display("T=1 FAIL 0"); repeat (80) $display("y");' + marker, "fail"),
                ):
                    (task / "tb.v").write_text(f"module tb; wire y; dut u(y); initial begin #1; {program} $finish; end endmodule\n")
                    with self.subTest(program=program):
                        self.assertEqual(flow.simulate("sim", [design], waves=True)[0], expected)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_connected_width_and_library_defines_cannot_hide_a_mismatch(self):
        with tempfile.TemporaryDirectory() as work:
            task = Path(work)
            design = task / "dut.v"
            design.write_text("module dut(output [7:0] y); assign y = 8'hf1; endmodule\n")
            model = task / "model.v"
            model.write_text("`ifndef FUNCTIONAL\nMissing switch!\n`endif\n`ifndef UNIT_DELAY\nMissing delay!\n`endif\n")
            with (mock.patch.multiple(flow, TASK=task, OUT=task, JOB=dict(bench="tb"), TOP="dut",
                                      KIT=dict(models=[model]), create=True), contextlib.redirect_stdout(io.StringIO())):
                marker = '$display("SILICO_RESULT PASS 1/1");'
                for width in ("", "[3:0]"):
                    (task / "tb.v").write_text(f"module tb; wire {width} y; dut u(y); initial begin #1; "
                                               f"if (y === 1) {marker} $finish; end endmodule\n")
                    self.assertEqual(flow.simulate("sim", [design])[0], "wiring")
                    self.assertEqual(flow.gates("mapped", design)["verdict"], "wiring")
                (task / "tb.v").write_text(f"""module tb; wire [7:0] y; dut u(y); initial begin #1;
                    `ifdef FUNCTIONAL
                    {marker}
                    `elsif UNIT_DELAY
                    {marker}
                    `else
                    if (y !== 1) $display("SILICO_RESULT FAIL");
                    `endif
                    $finish; end endmodule
                """)
                self.assertEqual(flow.gates("mapped", design)["verdict"], "fail")
                # Common unsized constants within the design are not evidence of a miswired bench.
                design.write_text("module inner(input en, output [7:0] y); assign y = en; endmodule\n"
                                  "module dut(output [7:0] y); inner u(.en(1), .y(y)); endmodule\n")
                (task / "tb.v").write_text(f"module tb; wire [7:0] y; dut u(y); initial begin #1; "
                                           f"if (y === 1) {marker} $finish; end endmodule\n")
                self.assertEqual(flow.simulate("sim", [design])[0], "pass")

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_user_waveforms_and_capped_automatic_dump_preserve_the_verdict(self):
        for request, finish in (("$dumpvars(1, tb);", "(1)"), ('$dumpfile("./my wave.VCD"); $dumpvars(1, tb);', "(2)"),
                                ("/* $dumpfile */", ""), ("// $dumpvars\n", "(0)")):
            with self.subTest(dump=request), tempfile.TemporaryDirectory() as work:
                task = Path(work)
                design = task / "dut.v"
                design.write_text("module dut(input a, output y); assign y = a; endmodule\n")
                (task / "tb.v").write_text(f"""module tb; wire y; reg a=0; dut u(a,y);
                    initial begin {request}
                      repeat (1024) begin a=~a; #1; if (y !== a) $display("FAIL"); end
                      $display("SILICO_RESULT PASS 1024/1024"); $finish{finish};
                    end endmodule
                """)
                with (mock.patch.multiple(flow, TASK=task, OUT=task, JOB=dict(bench="tb"), TOP="dut",
                                          WAVE_LIMIT=512, create=True), contextlib.redirect_stdout(io.StringIO())):
                    self.assertEqual(flow.simulate("sim", [design], waves=True), ("pass", ["SILICO_RESULT PASS 1024/1024"]))
                    self.assertGreaterEqual((task / "wave.vcd").stat().st_size, 512)
                    self.assertTrue(flow.waves())
