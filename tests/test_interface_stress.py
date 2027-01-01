"""Independent hold-sensitivity checks with small synthetic logs and no processes."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import interface_stress as stress
from scripts import verify_routes as vr


from tests.test_verify_routes import path_report


def path(kind, arrival, required, **kwargs):
    return path_report("test", kind, arrival, required, **kwargs).partition("\n")[2]


def scenario(earliest):
    hold = path("min", earliest + 0.25, 2, start="rst", external=earliest)
    setup = path("max", 14.5, 20, start="a[3]")
    result = (f"{stress.SPLIT}{earliest}\n" + hold + setup
              + f"worst slack min {earliest-1.75:.6f}\nworst slack max 5.500000\n")
    for group, mode, _ in stress.groups(earliest == 0):
        result += f"{stress.GROUP}{group} {mode}\n"
        source = {"operands": "a[3]", "reset": "rst", "valid": "in_valid"}.get(group)
        if source:
            if mode == "hold":
                result += path("min", earliest + (0.25 if source == "rst" else 0.5), 2,
                               start=source, external=earliest)
            else:
                result += path("max", 14.5 if source == "a[3]" else 14, 20, start=source)
        else:
            sink = "p[2]" if group == "product" else "out_valid"
            numbers = ("min", 1.5, -3.75) if mode == "hold" else ("max", 8.5, 15.75)
            result += path(*numbers, start="ff2", stop=sink)
    return result


class InterfaceTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        files = {"circuit.v": "e" * 64, **{name + ".spef": "3" * 64 for name in ("min", "nom", "max")}}
        self.route = dict(inputs=dict(sha256=files, unconnected_outputs=["clkload0/X"]), corners={})
        self.log = (f"SILICO_STA {stress.VERSION}\n"
                    + "".join(f"{digest}  /{key}\n" for key, digest in sorted(files.items())))
        for c in vr.CORNERS:
            self.route["corners"][c] = dict(
                hold=vr.critical(path_report(c, "min", 4.25, 2, start="rst"), "hold", c, 2.25),
                setup=vr.critical(path_report(c, "max", 14.5, 20), "setup", c, 5.5))
            self.log += (f"{stress.BANNER}{c}\nSILICO_CHECK\nFound 1 unannotated drivers.\n clkload0/X\n"
                         "Found 0 partially unannotated drivers.\n" + scenario(4) + scenario(0))
        self.warning = "Warning 198: /circuit.v line 10, module sky130_fd_sc_hd__tapvpwrvgnd_1 not found. Creating black box for TAP1.\n"

    def test_only_the_earliest_inputs_change(self):
        command = stress.program()
        self.assertEqual(command.count("set_input_delay -min 0.0000"), len(vr.CORNERS)*34)
        self.assertEqual(command.count("set_input_delay -max 4.0000"), len(vr.CORNERS)*34)
        self.assertEqual(command.count("set_output_delay 4.0000"), len(vr.CORNERS)*33)
        self.assertEqual(command.count("set_load -pin_load 0.033442"), len(vr.CORNERS)*33)
        self.assertNotIn("source ", command)
        checked = stress.parse(self.warning + self.log, self.route)
        self.assertEqual(checked["physical_only_cells"], ["tapvpwrvgnd_1"])
        worst = checked["corners"][checked["worst_corner"]]
        self.assertEqual(worst["0"]["hold"]["slack_ns"], -1.75)
        self.assertEqual(worst["4"]["hold"]["slack_ns"], 2.25)
        self.assertEqual(worst["4"]["setup"], worst["0"]["setup"])
        self.assertEqual(worst["bounds"]["reset"], dict(min_ns=1.75, max_ns=10))
        self.assertEqual(worst["bounds"]["product"]["hold_margin_ns"], -0.25)
        self.assertEqual(worst["bounds"]["product"]["setup_margin_ns"], 0.75)
        table = "\n".join(stress.table([("stage", "case", checked)]))
        self.assertIn("1.500 | 1.500 | 1.750", table)
        self.assertIn("-0.250 | +0.750", table)
        self.assertIn("33.442 fF", table)
        self.assertIn("ideal rising clock edge", table)
        self.assertNotIn("conservative", table)

    def test_compare_in_the_same_corner_with_expanded_clocks_and_nonzero_drivers(self):
        # In a slower corner both the launching and capturing clock arrive later.
        # Pairing that receiver with the faster corner would give a false extra loss.
        selected = vr.CORNERS[1]
        start = self.log.index(stress.BANNER + selected)
        end = self.log.index(stress.BANNER + vr.CORNERS[2])
        chunk = self.log[start:end]
        for delay in (0, 4):
            before = path("min", delay + 0.5, 2, start="a[3]", external=delay)
            after = path("min", delay + 0.5, 2.2, start="a[3]", external=delay)
            after = after.replace(f"0.000000    {delay:.6f} ^ a[3] (in)", f"0.020000    {delay + 0.02:.6f} ^ a[3] (in)")
            after = after.replace(f"0.500000    {delay + 0.5:.6f}", f"0.480000    {delay + 0.5:.6f}")
            after = after.replace("2.050000    2.050000 clock network delay (propagated)",
                                  "0.035000    0.035000 ^ clk (in)\n   2.015000    2.050000 ^ cell_42/CLK (flop)")
            self.assertIn("clk (in)", after)
            chunk = chunk.replace(before, after)
        chunk = chunk.replace(path("min", 1.5, -3.75, start="ff2", stop="p[2]"),
                              path("min", 1.8, -3.75, start="ff2", stop="p[2]"))
        actual = stress.parse(self.log[:start] + chunk + self.log[end:], self.route)
        case = actual["corners"][selected]
        self.assertEqual(case["bounds"]["product"]["hold_margin_ns"], -0.15)
        self.assertEqual(case["0"]["groups"]["operands"]["hold"]["capture_clock_ns"], 2.05)
        self.assertIn("-0.250 | +0.750", stress.table([("stage", "case", actual)])[-2])

    def test_earlier_input_can_replace_internal_path_as_worst_hold(self):
        inside = path("min", 2.125, 2, start="ff0")
        log = self.log.replace(stress.SPLIT + "4\n" + path("min", 4.25, 2, start="rst", external=4),
                               stress.SPLIT + "4\n" + inside)
        log = log.replace("worst slack min 2.250000", "worst slack min 0.125000")
        for corner in vr.CORNERS:
            self.route["corners"][corner]["hold"] = vr.critical(
                path_report(corner, "min", 2.125, 2, start="ff0"), "hold", corner, 0.125)
        actual = stress.parse(log, self.route)
        case = actual["corners"][vr.CORNERS[0]]
        self.assertEqual((case["4"]["hold"]["from"], case["0"]["hold"]["from"]), ("ff0", "rst"))

    def test_edited_pin_latency_uncertainty_or_unconnected_driver_is_detected(self):
        for before, after in (("cell_42", "cell_00"), ("Startpoint: rst", "Startpoint: a[3]"),
                              ("1.850000    1.850000", "7.777777    1.850000"),
                              ("0.250000    2.100000", "0.000000    2.100000"),
                              ("Found 1 unannotated", "Found 12 unannotated"), ("clkload0/X", "ff/D"),
                              ("SILICO_GROUP product hold", "SILICO_GROUP out_valid hold"),
                              ("/min.spef", "/nom.spef"), ("SILICO_STA 3.2.0", "SILICO_STA 3.0.0")):
            with self.subTest(field=before):
                self.assertIn(before, self.log)
                with self.assertRaises(ValueError):
                    stress.parse(self.log.replace(before, after, 1), self.route)

    def test_a_consistent_change_in_just_the_early_operand_path_is_detected(self):
        original = path("min", 0.5, 2, start="a[3]", external=0)
        altered = path("min", 1.0, 2, start="a[3]", external=0)
        self.assertIn(original, self.log)
        with self.assertRaisesRegex(ValueError, "Different slack"):
            stress.parse(self.log.replace(original, altered, 1), self.route)

    def test_missing_paths_black_boxes_extra_corners_and_wrong_measurements_fail(self):
        for changed in (self.log + self.log, self.warning.replace("tapvpwrvgnd_1", "dfxtp_1") + self.log,
                        "Error: unknown input\n" + self.log, self.log.replace("5.500000", "5.600000"),
                        self.log.replace("0.000000 ^ input", "2.000000 ^ input"),
                        self.log.replace("2.250000", "2.250050"),
                        self.log.replace("worst slack max", "total slack max", 1),
                        self.log.replace(stress.SPLIT + "0", "removed", 1)):
            with self.assertRaises(ValueError):
                stress.parse(changed, self.route)
        # Internally consistent min path, but the wrong amount was removed.
        first = path("min", 0.25, 2, start="rst", external=0)
        changed = self.log.replace(first, path("min", 0.40, 2, start="rst", external=0))
        changed = changed.replace("worst slack min -1.750000", "worst slack min -1.600000")
        with self.assertRaisesRegex(ValueError, "Different slack"):
            stress.parse(changed, self.route)

    def test_offline_verification_never_runs_saved_code_or_accepts_missing_logs(self):
        (self.home / "inputs.sh").write_text(stress.program())
        with patch.object(stress.subprocess, "run", side_effect=AssertionError("unexpected process")):
            with self.assertRaisesRegex(ValueError, "missing"):
                stress.verify({"sample": self.route}, self.home)
            (self.home / "sample.log").write_text(self.log)
            self.assertIn("sample", stress.verify({"sample": self.route}, self.home))
            (self.home / "inputs.sh").write_text("echo changed")
            with self.assertRaisesRegex(ValueError, "recipe"):
                stress.verify({"sample": self.route}, self.home)


if __name__ == "__main__":
    unittest.main()
