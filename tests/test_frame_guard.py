"""The testbench of the frame buffer: its totals match what crosses the ports, and it sees faults that are easy to miss."""

import re
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from scripts import check_frame

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/rtl/frame_guard"
# It counts on its own, with the ports only: frames that went in, and frames whose last byte left.
MONITOR = """`timescale 1ns/1ps
module monitor;
  integer sent = 0, left = 0;
  always @(posedge frame_guard_tb.clk) if (frame_guard_tb.rst_n) begin
    if (frame_guard_tb.in_valid && frame_guard_tb.in_ready && frame_guard_tb.in_last) sent = sent + 1;
    if (frame_guard_tb.out_valid && frame_guard_tb.out_ready && frame_guard_tb.out_last) left = left + 1;
  end
  final begin
    $display("MONITOR %0d %0d", sent, left);
    $display("COUNTS %0d %0d %0d", frame_guard_tb.arrived, frame_guard_tb.refused, frame_guard_tb.erased);
  end
endmodule
"""
# Without it a register that no reset clears stays unknown, and the simulator gives the fault away. Silicon does not.
KNOWN = """  integer z;
  initial begin
    rd = 0; wr = 0; commit = 0; held = 0; crc = 0; holding = 0; skip = 0; dropped = 0;
    for (z = 0; z < 16; z = z + 1) mem[z] = 0;
  end
endmodule"""


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class FrameGuardTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.right = (EXAMPLE / "frame_guard.v").read_text()

    def simulate(self, name, design):
        source, monitor, target = self.work / f"{name}.v", self.work / f"{name}-monitor.v", self.work / name
        source.write_text(design)
        monitor.write_text(MONITOR)
        subprocess.run(["iverilog", "-g2012", "-s", "frame_guard_tb", "-s", "monitor", "-o", target, EXAMPLE / "frame_guard_tb.v", source, monitor],
                       check=True, capture_output=True, timeout=60)  # fmt: skip
        return subprocess.run(["vvp", "-n", target], check=True, capture_output=True, text=True, timeout=60).stdout

    def test_the_totals_match_the_ports(self):
        said = self.simulate("right", self.right)
        self.assertNotIn("FAIL", said)
        self.assertIn("SILICO_RESULT PASS 671/671", said)
        last = re.search(r"^COUNTS (\d+) (\d+) (\d+)$", said, re.M)
        arrived, dropped, erased = map(int, last.groups())
        sent, left = map(int, re.search(r"^MONITOR (\d+) (\d+)$", said, re.M).groups())
        self.assertEqual((arrived, dropped, erased), (250, 419, 2))
        self.assertEqual(arrived, left)
        self.assertEqual(arrived + dropped + erased, sent)
        # Each of the 255 wrong CRC values and of the 72 wrong data bits is one dropped frame.
        self.assertGreater(dropped, 255 + 72)
        self.assertGreater(erased, 0)

    def test_the_shipped_mistake_ends_before_the_time_limit(self):
        said = self.simulate("wrong", (EXAMPLE / "frame_guard_wrong.v").read_text())
        self.assertRegex(said, r"(?m)^FAIL: \d+ checks$")
        self.assertNotIn("time limit", said)
        self.assertNotIn("PASS", said)

    def test_faults_that_hide_well(self):
        reset = "rd <= 0; wr <= 0; commit <= 0; held <= 0; crc <= 0; holding <= 0; skip <= 0; dropped <= 0;"
        self.assertEqual(self.right.count("endmodule"), 1)
        known = self.right.replace("endmodule", KNOWN)
        faults = {f"crc-bit-{b}": ("check == 8'h00", f"(check & 8'h{255 ^ 1 << b:02X}) == 8'h00") for b in range(8)}
        faults |= {f"reset-{x}": (reset, reset.replace(f"{x} <= 0;", "")) for x in ("rd", "wr", "commit", "crc", "holding", "skip", "dropped")}
        faults |= {
            "one-wrong-crc-passes": ("check == 8'h00", "(check == 8'h00 || check == 8'h3C)"),
            "reset-needs-the-clock": (" or negedge rst_n", ""),
            "last-without-valid": ("take && in_last", "in_ready && in_last"),
            "crc-ends-a-frame-early": ("take && in_last", "take && (in_last || good)"),
        }
        for old, _ in faults.values():
            self.assertEqual(known.count(old), 1, old)
        with ThreadPoolExecutor(4) as pool:
            runs = {name: pool.submit(self.simulate, name, known.replace(old, new)) for name, (old, new) in faults.items()}
            runs["none"] = pool.submit(self.simulate, "none", known)
        self.assertIn("PASS", runs.pop("none").result())
        for name, run in runs.items():
            with self.subTest(fault=name):
                self.assertIn("FAIL", run.result())
                self.assertNotIn("PASS", run.result())


class TraceTest(unittest.TestCase):
    def test_the_one_byte_sweep_covers_each_pair_once(self):
        words = check_frame.stimulus("corrected")
        start = len(check_frame.stimulus("fault")) + 1
        for pair in range(65536):
            payload, check = divmod(pair, 256)
            index = start + 2 * (pair + payload)
            self.assertEqual(words[index:index + 2], [0xe00 | payload, 0xf00 | check])
            if check == 255:
                self.assertEqual(words[index + 2:index + 4], [check_frame.IDLE, 0])
        self.assertEqual(check_frame.checksum(b"123456789"), 0xf4)
        self.assertEqual(len({check_frame.checksum([i]) for i in range(256)}), 256)

    def test_only_the_expected_rollback_failure_counts(self):
        words = check_frame.stimulus("fault")
        prefix = "00400\n" * 5 + "00c00\n" * 2
        good = prefix + "00f42\n00c00\n00c00\n"
        faulty = prefix + "00ede\n00f42\n00c00\n"
        self.assertEqual(check_frame.audit(words, good)["delivered"], 1)
        self.assertTrue(check_frame.check_control(words, faulty)["fault_detected"])
        for changed in (good, faulty[:-6], faulty + "00c00\n", faulty.replace("00ede", "00edd"),
                        faulty.replace("00400", "00000"), faulty.replace("00f42", "00fxx")):
            with self.subTest(trace=changed), self.assertRaises(ValueError):
                check_frame.check_control(words, changed)
        for changed in (faulty, good[:-6], good + "00c00\n", good.replace("00f42", "00e42"),
                        good.replace("00c00", "00400"), good.replace("00f42", "00f4x")):
            with self.subTest(trace=changed), self.assertRaises(ValueError):
                check_frame.audit(words, changed)

    def test_completed_runs_require_their_log_and_correct_tool_identity(self):
        image = "sha256:" + "a" * 64
        log = (f"Frame trace corrected verilator {image}\nVerilator 5.054 test\n"
               "- frame_trace.v:44: Verilog $finish\nFrame trace exit=0\n")
        self.assertEqual(check_frame.log_version(log, "verilator", "corrected", image), "Verilator 5.054 test")
        for edit in (log.replace(image, "other"), log.replace("corrected", "fault"), log.replace("exit=0", "exit=1"),
                     log.replace("$finish", "$stop"), log.replace("- frame_trace", "%Error: exit 1\n- frame_trace"),
                     log + "%Error\n", log.split("- frame_trace")[0]):
            with self.assertRaises(ValueError):
                check_frame.log_version(edit, "verilator", "corrected", image)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_handshake_cases_distinguish_the_correct_circuit_from_control_faults(self):
        original = (EXAMPLE / "frame_guard.v").read_text()
        words = check_frame.handshake_cases()
        for before, after in (("", ""), ("out_valid && out_ready", "out_valid"), ("take && in_last", "in_ready && in_last"),
                              ("stuck && commit == rd", "stuck"), ("skip <= 0; dropped <= 0;", "dropped <= 0;")):
            with self.subTest(fault=before), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                self.assertIn(before, original)
                (root / "design.v").write_text(original.replace(before, after, 1))
                (root / "stimulus.hex").write_text(check_frame.stimulus_text(words))
                subprocess.run(["iverilog", "-g2012", "-s", "frame_trace", "-o", "sim", EXAMPLE / "frame_trace.v",
                                "design.v"], cwd=root, check=True, capture_output=True, timeout=30)
                subprocess.run(["vvp", "-N", "sim"], check=True, cwd=root, capture_output=True, timeout=30)
                trace = (root / "trace.hex").read_text()
                if before:
                    with self.assertRaises(ValueError):
                        check_frame.audit(words, trace)
                else:
                    outcome = check_frame.audit(words, trace)
                    for field in ("output_stalls", "input_blocked_by_output", "idle_inside_frame"):
                        self.assertGreater(outcome[field], 0)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_ports_without_the_example_testbench(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            for case, source in check_frame.DESIGNS.items():
                words = check_frame.stimulus(case)
                (root / "stimulus.hex").write_text(check_frame.stimulus_text(words))
                subprocess.run(["iverilog", "-g2012", "-s", "frame_trace", "-o", "sim", EXAMPLE / "frame_trace.v",
                                EXAMPLE / source], cwd=root, check=True, capture_output=True, timeout=30)
                subprocess.run(["vvp", "-N", "sim"], check=True, cwd=root, capture_output=True, timeout=60)
                trace = (root / "trace.hex").read_text()
                if case == "corrected":
                    self.assertEqual(check_frame.audit(words, trace), check_frame.EXPECTED)
                else:
                    self.assertTrue(check_frame.check_control(words, trace)["fault_detected"])


if __name__ == "__main__":
    unittest.main()
