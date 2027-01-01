"""The connected study must distinguish internal paths from the whole design."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from examples.connected import run, timing


def flat():
    """A toy connection graph, not arithmetic or timing evidence."""
    gates = []

    def flop(index, source, output):
        gates.append(f" sky130_fd_sc_hd__dfxtp_1 _{index}_ (.CLK(clk), .D({source}), .Q({output}));")

    def combine(index, a, b, out):
        gates.append(f" sky130_fd_sc_hd__and2_1 u{index} (.A({a}), .B({b}), .X({out}));")

    for i in range(32):
        combine(i, f"a[{i % 16}]", f"b[{(i + i // 16) % 16}]", f"d{i}")
        flop(i, f"d{i}", f"q{i}")
        combine(i + 32, f"q{i}", f"q{(16+i)%32}", f"r{i}")
        flop(i + 32, f"r{i}", f"p[{i}]")
    combine(64, "in_valid", "rst", "v1")
    flop(64, "v1", "m")
    combine(65, "m", "rst", "v2")
    flop(65, "v2", "out_valid")
    return "\n".join(gates)


class ConnectedTest(unittest.TestCase):
    def test_corner_retry_cannot_silently_change_clock_load_or_utilization(self):
        baseline = dict(CLOCK_PERIOD=20, OUTPUT_CAP_LOAD=33.442, FP_CORE_UTIL=40, PNR_CORNERS=None, RSZ_CORNERS=None)
        changed = dict(baseline, **run.verilog.corner_settings(True))
        run.check_settings(changed, baseline)
        for key in baseline:
            with self.subTest(key=key), self.assertRaises(ValueError):
                run.check_settings({**changed, key: 1}, baseline)
        with self.assertRaises(ValueError):
            run.check_settings(changed, changed)

    def test_both_retries_need_positive_margins_and_no_open_checks(self):
        first = dict(analysis=dict(boundary_passed=True), open=[], accepted=True, automatic_retry=None,
                     layout=dict(setup_ns=1.5, hold_ns=0.25, slew_errors=0))
        data = dict(baseline_sha256="a"*64, cases={"original": first, "registered-3": first.copy()})
        run.expected(data)
        for bad in (dict(automatic_retry="routing"), dict(accepted=False), dict(open=["gates"]),
                    dict(layout={**first["layout"], "hold_ns": 0})):
            with self.subTest(bad=bad), patch.dict(first, bad), self.assertRaises(ValueError):
                run.expected(data)

    def test_connections_define_the_groups(self):
        area = {"sky130_fd_sc_hd__dfxtp_1": 10, "sky130_fd_sc_hd__and2_1": 3}
        with patch.object(timing.places, "widths", return_value=area):
            graph = flat()
            paths, cells = timing.partition(graph, "")
            self.assertEqual(paths["valid"], (["_64_"], ["_65_"]))
            self.assertEqual([len(x) for x in paths["product"]], [32, 32])
            self.assertEqual(cells["total_um2"], 66 * 13)
            for before, after in ((".A(m)", ".A(in_valid)"), (".D(v1)", ".D(v2)"),
                                  (".A(q0)", ".A(q1)"), (".Q(p[3])", ".Q(p[0])")):
                with self.subTest(bad=before), self.assertRaises((ValueError, KeyError)):
                    timing.partition(graph.replace(before, after), "")

    def test_the_first_result_survives_an_automatic_retry(self):
        row = dict(first_layout={"first": True}, layout={"first": False}, chosen_attempt=2)
        with patch.object(run, "read", return_value=row):
            self.assertEqual(run.primary(Path("trial")), (row["first_layout"], Path("trial/layout/runs/first")))
            row["chosen_attempt"] = 1
            self.assertEqual(run.primary(Path("trial"))[1], Path("trial/layout/runs/full"))

    def test_an_internal_pass_cannot_approve_a_rejected_design(self):
        analysis = dict(boundary_passed=True, worst={"all": {"setup": {"from_type": "input"}}})
        row = dict(analysis=analysis, accepted=False, open=["setup_ns", "slew_errors", "flow_errors"], layout={"slew_errors": 2})
        data = {"cases": {"original": row, "registered-3": dict(row, layout={"slew_errors": 4})}}
        run.expected(data)
        for key, value in (("accepted", True), ("open", []), ("open", ["setup_ns", "slew_errors"]),
                           ("open", [*row["open"], "lvs_errors"]), ("analysis", dict(analysis, boundary_passed=False))):
            with self.subTest(key=key), patch.dict(row, {key: value}), self.assertRaises(ValueError):
                run.expected(data)

    @unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
    def test_registered_composition_and_miswiring(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for label in run.CASES:
            draft = run.draft(label)
            self.assertEqual(draft["expected_checks"], 4164)
            (home / "bench.v").write_text(draft["bench"])
            for name, old, new in (("good", "module mul_pair", "module mul_pair"),
                                   ("data", "middle[31:16]", "middle[30:15]"),
                                   ("valid", ".in_valid(middle_valid)", ".in_valid(in_valid)")):
                with self.subTest(core=label, wiring=name):
                    (home / "design.v").write_text(draft["design"].replace(old, new))
                    subprocess.run(["iverilog", "-g2012", "-s", "pair_tb", "-o", "sim", "bench.v", "design.v"],
                                   cwd=home, timeout=30, check=True, capture_output=True)
                    log = subprocess.check_output(["vvp", "-n", "sim"], cwd=home, timeout=60, text=True)
                    if name == "good":
                        self.assertEqual(log.splitlines()[:1], run.RESULT)
                    else:
                        self.assertIn("FAIL:", log)
                        self.assertNotIn("SILICO_RESULT PASS", log)
