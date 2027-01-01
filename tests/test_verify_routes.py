"""Synthetic OpenROAD paths to check signs, assumptions and archived reports without Docker."""

import json
import tempfile
import unittest
from pathlib import Path

from scripts import verify_routes as vr


def path_report(corner, kind, arrival, required, *, start="a[3]", stop="cell_42", external=4):
    setup = kind == "max"
    amount = round((required - arrival) * (1 if setup else -1), 6)
    register = "rising edge-triggered flip-flop"
    launch = "input port" if start in vr.PORTS["input"] else register
    target = "output port" if stop in vr.PORTS["output"] else register
    edge = 20 if setup else 0
    uncertainty = -0.25 if setup else 0.25
    adjust = -4 if target == "output port" else -0.1
    latency = required - edge - uncertainty - adjust
    rows = [f"====== {corner} Corner ====", f"Startpoint: {start} ({launch} clocked by clk)",
            f"Endpoint: {stop} ({target} clocked by clk)", "Path Group: clk", f"Path Type: {kind}"]

    def row(step, when, name):
        rows.append(f"       {step:.6f}    {when:.6f} {name}")

    row(0, 0, "clock clk (rise edge)")
    row(0, 0, "clock network delay (propagated)")
    if launch == register:
        external = 0.5
        row(0, 0, f"^ {start}/CLK (flop)")
        row(0.5, 0.5, f"^ {start}/Q (flop)")
    else:
        row(external, external, "^ input external delay")
        row(0, external, f"^ {start} (in)")
    row(arrival - external, arrival, f"^ {stop} (out)" if target != register else f"^ {stop}/D (flop)")
    rows.append(f"          {arrival:.6f}    data arrival time")
    row(edge, edge, "clock clk (rise edge)")
    row(latency, edge + latency, "clock network delay (propagated)")
    row(uncertainty, required - adjust, "clock uncertainty")
    if target == register:
        rows.append(f"          {required - adjust:.6f} ^ {stop}/CLK (flop)")
    label = "library setup time" if setup else "library hold time"
    row(adjust, required, label if target == register else "output external delay")
    rows.append(f"          {required:.6f}   data required time")
    rows.append(f"          {amount:.6f}   slack ({'MET' if amount >= 0 else 'VIOLATED'})")
    return "\n".join(rows) + "\n"


def sdc():
    return "\n".join(["# Example", *sorted(vr.interface())]) + "\n"


class RouteReportsTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.raw = self.home / "layout/runs/mul16/20010101-000000-aaaaaa"
        info = {"metrics": {"setup_ns": -0.5, "hold_ns": 2.0}, "run_id": self.raw.name, "passed": False}
        (self.home / "results.json").write_text(json.dumps({"layout": info}))
        self.metrics = {"design__instance__area__stdcell": 15430, "timing__setup__ws": -0.5, "timing__hold__ws": 2.0}
        for i, corner in enumerate(vr.CORNERS):
            folder = self.raw / vr.REPORTS / corner
            folder.mkdir(parents=True)
            (folder / "resolved.sdc").write_text(sdc())
            for mode, value, rpt in (("setup", i - 0.5, path_report(corner, "max", 20.5 - i, 20)),
                                     ("hold", 2 + i, path_report(corner, "min", 5 + i, 3))):
                self.metrics[f"timing__{mode}__ws__corner:{corner}"] = value
                self.metrics[f"timing__{mode}_r2r__ws__corner:{corner}"] = float("inf")
                (folder / ("max.rpt" if mode == "setup" else "min.rpt")).write_text(rpt)
        self.final = self.raw / "runs/full/final/metrics.json"
        (self.raw / vr.REPORTS / "config.json").write_text(json.dumps({"OUTPUT_CAP_LOAD": 33.442}))
        self.final.parent.mkdir()
        self.final.write_text(json.dumps(self.metrics))
        (self.final.parent / "nl").mkdir()
        (self.final.parent / "nl/mul16.nl.v").write_text(" sky130_fd_sc_hd__clkbuf_1 clkload1 (.A(n1));\n")
        for wire in ("min", "nom", "max"):
            directory = self.final.parent / "spef" / wire
            directory.mkdir(parents=True)
            (directory / f"mul16.{wire}.spef").write_text(wire)

    def test_only_disconnected_clock_loads_can_lack_parasitics(self):
        self.assertEqual(vr.replay_inputs(self.raw)["unconnected_outputs"], ["clkload1/X"])
        netlist = self.final.parent / "nl/mul16.nl.v"
        netlist.write_text(" sky130_fd_sc_hd__clkbuf_1 clkload1 (.A(n1), .X(n2));\n")
        self.assertEqual(vr.replay_inputs(self.raw)["unconnected_outputs"], [])
        (self.final.parent / "spef/max/mul16.max.spef").write_text("")
        with self.assertRaisesRegex(ValueError, "STA input"):
            vr.read_layout(self.raw)

    def test_both_polarities_all_corners_and_the_rejected_layout_are_kept(self):
        found = vr.stage("controls", self.home)["control"]
        self.assertEqual(len(found["corners"]), 9)
        self.assertEqual(found["output_load_ff"], 33.442)
        self.assertFalse(found["accepted"])
        first = found["corners"][found["setup_corner"]]
        self.assertEqual((first["setup"]["slack_ns"], first["hold"]["slack_ns"]), (-0.5, 2.0))
        self.assertEqual(first["setup"]["input_path_ns"], 16.5)
        self.assertIsNone(first["hold"]["register_slack_ns"])
        row = vr.table([("controls", "control", found)])[-2]
        self.assertIn("no | 15430.0", row)
        self.assertIn("a[3] | +2.000", row)

    def test_missing_port_delay_false_path_or_different_constraint_blocks_comparison(self):
        original = sdc()
        for changed in (original.replace("20.0000", "16.0000"), original.replace("0.2500", "0.0000"),
                        original.replace("4.0000", "0.0000", 1), original.replace("0.0334", "0.0001"),
                        original.replace("clkinv_2", "inv_2"), original + "set_false_path -from rst\n",
                        original + original.splitlines()[-1], "\n".join(original.splitlines()[:-1])):
            with self.assertRaisesRegex(ValueError, "constraints"):
                vr.constraints(changed)

    def test_inconsistent_path_numbers_or_startpoint_are_rejected(self):
        corner = vr.CORNERS[0]
        path = path_report(corner, "min", 5, 3)
        for before, after in (("a[3]", "other"), ("MET", "VIOLATED"), ("min", "max"), (corner, "other"),
                              ("5.000000", "5.000015"), ("2.000000", "1.99995"), ("4.000000", "0.000000")):
            with self.subTest(before=before), self.assertRaises(ValueError):
                vr.critical(path.replace(before, after), "hold", corner, 2)
        registered = path_report(corner, "min", 5, 3, start="_45_")
        self.assertNotIn("input_path_ns", vr.critical(registered, "hold", corner, 2))

    def test_missing_or_changed_corner_is_not_masked_by_the_overall_worst(self):
        original = json.dumps(self.metrics)
        for name, value in [("timing__setup__ws__corner:" + vr.CORNERS[7], 10.1), ("timing__hold__ws", -2),
                            ("timing__setup__ws__corner:extra", 3.2), ("design__instance__area__stdcell", False)]:
            self.final.write_text(json.dumps({**self.metrics, name: value}))
            with self.assertRaises(ValueError):
                vr.read_layout(self.raw)
        self.final.write_text(original)
        last = self.raw / vr.REPORTS / vr.CORNERS[-1] / "min.rpt"
        last.rename(self.home / "elsewhere.rpt")
        with self.assertRaisesRegex(ValueError, "Missing"):
            vr.read_layout(self.raw)
        last.symlink_to(self.home / "elsewhere.rpt")
        with self.assertRaisesRegex(ValueError, "redirected"):
            vr.read_layout(self.raw)


if __name__ == "__main__":
    unittest.main()
