"""Pin the operand strings, sampling window and completeness checks without installing EDA tools."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.connected import power, switching


def circuit():
    # A fixture for reading traces. It performs no multiplication.
    first = [r"\first.out_valid", *(f"\\first.p[{i}]" for i in range(32))]
    second = ["out_valid", *(f"p[{i}]" for i in range(32))]
    wires = "".join(f" wire {s} ;\n" for s in first)
    cells = "".join(f" sky130_fd_sc_hd__dfxtp_1 _{i}_ (.CLK(clk), .D(a[0]), .Q({s} ));\n"
                    for i, s in enumerate(first + second))
    return wires + cells + " sky130_fd_sc_hd__clkbuf_1 clkload0 (.A(clk));\n"


def sequence(model):
    """Build sample rows directly from integer products with the previous two words preloaded."""
    pairs = list(switching.words("full0"))
    products = [a * b for a, b in pairs]
    rows = []

    def observation(ns, clock, rank, operands):
        high, low = divmod(products[rank - 1], 65536)
        pins = dict(clk=clock, rst=0, in_valid=1, out_valid=1)
        pins[r"\first.out_valid"] = 1
        for bus, value in zip(("a", "b", "p", r"\first.p"), (*pairs[operands % 512], high * low, products[rank])):
            for i in range(16 if bus in ("a", "b") else 32):
                pins[f"{bus}[{i}]"] = value >> i & 1
        bits = "".join(str(pins[k]) for k in model.signals)
        rows.append(f"{ns * 1000} {int(bits, 2):0{(len(bits) + 3) // 4}x}")

    observation(80, 0, -1, 0)
    for i in range(512):
        observation(84 + 20 * i, 1, i, i)
        observation(90 + 20 * i, 1, i, i + 1)
        observation(100 + 20 * i, 0, i, i + 1)
    return rows


class SwitchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = switching.inspect(circuit())
        cls.samples = sequence(cls.model)

    def test_exact_operands_and_controls(self):
        for i, first in enumerate([(14647, 9147), (8328, 55429), (17979, 16758)]):
            full = list(switching.words(f"full{i}"))
            self.assertEqual(full[0], first)
            self.assertEqual(len(full), 512)
            self.assertEqual(list(switching.words(f"narrow{i}")), [(a % 256, b % 256) for a, b in full])
        self.assertEqual(list(switching.words("zero")), [(0, 0)] * 512)
        self.assertEqual(list(switching.words("toggle")), [(65535, 65535), (0, 0)] * 256)
        with self.assertRaises(ValueError):
            list(switching.words("narrow"))

    def test_unknown_wiring(self):
        source = circuit()
        self.assertEqual(self.model.pins, 68 + 66 * 3 + 1)
        self.assertEqual(self.model.unused, {"clkload0/X"})
        for bad in (source.replace("clkload0", "gate"), source + " wire floating;\n",
                    source.replace(".Q(p[3] ", ".Q(p[2] "), source.replace("a[0]", "missing", 1),
                    source.replace("wire", "wire [2:0]", 1), source.replace("first.p[4]", "first.other")):
            with self.assertRaises(ValueError):
                switching.inspect(bad)

    def test_complete_wave(self):
        values = switching.samples(self.model, "full0", self.samples)
        wave = switching.waveform(self.model, values)
        self.assertEqual(values[0], values[-1])
        self.assertEqual(wave.count(b"$var wire"), len(self.model.signals))
        self.assertEqual(wave.count(b"\n#"), 1538)
        self.assertIn(b"\n#1\n1v0\n", wave)
        self.assertIn(b"\n#11\n0v0\n", wave)
        self.assertTrue(wave.endswith(b"#10240\n"))

    def test_changed_logic_fails_before_power(self):
        for signal in ("clk", "rst", "a[4]", "b[12]", "in_valid", r"\first.out_valid",
                       r"\first.p[0]", r"\first.p[31]", "out_valid", "p[30]"):
            with self.subTest(signal), self.assertRaises(ValueError):
                rows = self.samples.copy()
                stamp, word = rows[13].split()
                place = self.model.signals[::-1].index(signal)
                rows[13] = f"{stamp} {int(word, 16) ^ (1 << place):0{len(word)}x}"
                switching.samples(self.model, "full0", rows)

    def test_incomplete_or_indeterminate_wave(self):
        for first in ("80001 " + self.samples[0].split()[1], self.samples[0][:-1] + "x",
                      self.samples[0][:-1] + "z", self.samples[0][:-1], ""):
            with self.assertRaises(ValueError):
                switching.samples(self.model, "full0", [first] + self.samples[1:])
        with self.assertRaises(ValueError):
            switching.samples(self.model, "full0", self.samples[:-1])
        with self.assertRaises(ValueError):
            switching.samples(self.model, "full2", self.samples)


# Toy numbers exercise parsing and addition only.
READING = """Found 1 unannotated drivers.
 clkload0/X
Found 0 partially unannotated drivers.
Annotated 267 pin activities.
vcd      267
unannotated 1
Unannotated pins:
 clkload0/X
Group  Internal Switching Leakage Total
       Power Power Power Power (Watts)
Sequential     0.0001 0.0002 0.0001 0.0004 40.0%
Combinational  0.0002 0.0001 0.0001 0.0004 40.0%
Clock          0.0001 0.0001 0      0.0002 20.0%
Macro          0 0 0 0 0.0%
Pad            0 0 0 0 0.0%
Total          0.0004 0.0004 0.0002 0.001 100.0%
"""


class PowerTests(unittest.TestCase):
    def test_wave_recheck_refuses_changed_or_truncated_samples(self):
        with tempfile.TemporaryDirectory() as name:
            path = Path(name).resolve() / "settled.vcd"
            original = b"#11\n0v0\n#20\n"
            power.match(path, original, True)
            power.match(path, original, False)
            for other in (original.replace(b"0v0", b"1v0"), original[:-1]):
                with self.assertRaises(ValueError):
                    power.match(path, other, False)
                self.assertEqual(path.read_bytes(), original)
            with self.assertRaises(FileExistsError):
                power.match(path, original, True)

    def test_require_complete_annotation_and_consistent_units(self):
        design = switching.inspect(circuit())
        self.assertEqual(power.read_power(READING, design)["total_w"], 0.001)
        for old, new in (("267", "68"), ("vcd", "default"), ("clkload0/X", "data/A"),
                         ("Found 0 partially", "Found 1 partially"), ("Watts", "mW"),
                         ("Clock", "Pad"), ("0.001 ", "0.01 "), ("0.001 ", "nan "),
                         ("0.0004 0.0004", "0.0003 0.0005"), ("Group ", "Warning 123\nGroup ")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                power.read_power(READING.replace(old, new), design)

    def test_mean_of_paired_changes_and_a_negative_result(self):
        def row(values):
            return dict(library_sha256="same", cases={k: {"total_w": v / 1000}
                                                      for k, v in zip(switching.CASES, values)})
        data = {"original": row([1, 2, 4] + [1] * 5), "registered-3": row([2, 2, 2] + [1] * 5)}
        output = power.comparison(data)
        self.assertAlmostEqual(output["full"]["mean"]["change_pct"], 50 / 3)
        self.assertEqual(output["full"]["pairs"]["full0"]["change_pct"], 100)
        self.assertEqual(output["zero"]["mean"]["change_pct"], 0)
        data["original"]["library_sha256"] = "changed"
        with self.assertRaises(ValueError):
            power.comparison(data)

    def test_missing_layout_has_no_estimate(self):
        with tempfile.TemporaryDirectory() as name, patch.object(power, "tools") as docker:
            out = str(Path(name) / "new")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(power.main(["--base", name, "--retry", name, "--out", out]), 1)
            docker.assert_not_called()
            self.assertFalse(Path(out).exists())
