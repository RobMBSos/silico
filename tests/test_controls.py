"""The registered follow-up is a separate negative timing control. Never promote it on arithmetic alone."""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark, controls


class ControlTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_exactly_one_text_change_per_pair_and_identical_evaluators(self):
        cases = controls.cases()
        self.assertEqual(len(cases), 11)
        base = cases["original"]
        for name, files in cases.items():
            with self.subTest(case=name):
                self.assertEqual({**files, controls.DESIGN: base[controls.DESIGN]}, base)
        for width in controls.WIDTHS:
            original = cases[f"slices-{width}"][controls.DESIGN]
            other = cases[f"no-shift-{width}"][controls.DESIGN]
            self.assertNotEqual(original, other)
            self.assertEqual(original.replace("(part_0 << 0)", "part_0"), other)
        self.assertEqual(benchmark.sha(controls.CONTROL), controls.REGISTERED)

    def test_only_direct_top_level_outputs_on_the_requested_clock_count(self):
        def flop(pin, clock="clk"):
            return f"sky130_fd_sc_hd__dfxtp_1 _33_ (.CLK({clock}), .D(product), .Q({pin}));"

        text = "\n".join((flop("p[0]"), flop("p[0]"), flop("out_valid"), flop("p[1]", "another"),
                          flop("p[32]"), flop("intermediate"), "other _2_ (.CLK(clk), .Q(p[3]));"))
        self.assertEqual(controls.direct_outputs(text), 2)

    def test_success_or_an_unrelated_error_cannot_replace_the_rejected_layout(self):
        files = controls.cases()["control"]
        verdict = dict(passed=False, failed=["setup_ns=-0.93 violates min 0"])
        original = dict(controls.REJECTED)
        before = {"latency_cycles": 1}
        meters = {**original, **before}
        with patch.object(benchmark, "rejudge", return_value=(verdict, meters, {})):
            controls.reject_layout(self.home, files, {}, "image", before)
            with self.assertRaises(ValueError):
                controls.reject_layout(self.home, files, {"archive": {}}, "image", before)
        for changed, values in ((dict(verdict, passed=True), meters), (dict(verdict, failed=[]), meters),
                                (verdict, dict(meters, setup_ns=0.1)), (verdict, dict(meters, gate_pass=0)),
                                (verdict, dict(meters, lvs_errors=1)), (verdict, {})):
            with patch.object(benchmark, "rejudge", return_value=(changed, values, {})), self.assertRaises(ValueError):
                controls.reject_layout(self.home, files, {}, "image", before)

    def test_sweep_needs_all_pairs_and_its_original_source_checker_and_log(self):
        d = self.home
        shutil.copyfile(controls.CONTROL, d / "mul16.v")
        shutil.copyfile(controls.CHECKER, d / "check.cpp")
        log = d / "log.txt"
        log.write_text("PASS 4294967296 pairs, latency 1\n")
        row = dict(passed=True, image_id="image", pairs=2**32, latency_cycles=1, log=benchmark.sha(log),
                   source=controls.REGISTERED, checker=benchmark.CHECKER_SHA)

        def verify(data):
            (d / "result.json").write_text(json.dumps(data))
            benchmark.check_arithmetic(d, data, "image", controls.REGISTERED, 1)

        verify(row)
        for change in (dict(pairs=2**32 - 1), dict(passed=False), dict(latency_cycles=True), dict(source="different")):
            with self.assertRaises(ValueError):
                verify({**row, **change})
        for name in ("mul16.v", "check.cpp", "log.txt"):
            file = d / name
            original = file.read_bytes()
            file.write_text("PASS\n")
            with self.assertRaises(ValueError):
                verify(dict(row, log=benchmark.sha(log)))
            file.write_bytes(original)

    def test_refuse_an_existing_directory_before_starting_any_tools(self):
        with patch.object(benchmark, "toolchain") as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(controls.main(["--out", str(self.home)]), 1)
        run.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])
