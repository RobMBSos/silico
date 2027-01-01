"""Reference counter trials, scoring and offline controls."""

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import context
from scripts import check_counter as counter

LOG = """TB PASS
TB PASS
All 2^32 words checked at the mapped gates. 6 state bits and the next word were free.
METRIC wns 14.040428772585129
"""
SYNTH = r"""   220 cells
   177 1.61E+03 cells
   Chip area for module '\popcount32': 1614.048000
"""
STA = "create_clock -name clk -period 20.0 [get_ports clk]"


class CounterStudyTest(unittest.TestCase):
    def test_only_the_design_changes_between_candidates(self):
        for layout in (True, False):
            designs = list(counter.designs(layout))
            self.assertEqual(len(designs), 5)
            self.assertEqual(len({context.digest(files) for _, files in designs}), 5)
            for _, files in designs:
                self.assertEqual([k for k in files if files[k] != designs[0][1][k]],
                                 [] if files == designs[0][1] else ["design/popcount32.v"])
                config = tomllib.loads(files["task.toml"])
                self.assertEqual(config.get("implementation", {}).get("clock"), 20 if layout else None)

    def test_reconstruct_score_with_original_rounding(self):
        self.assertEqual(counter.read_score(SYNTH, STA, LOG),
                         dict(cells=177, area_um2=1614.05, delay_ns=5.9596, adp=9.6191))

    def test_reject_incomplete_or_conflicting_measurements(self):
        for log in (LOG[8:], LOG.replace("2^32", "2^31"), LOG + "TB FAIL\n", LOG + "METRIC wns 15\n",
                    LOG.replace("wns", "ignored"), LOG + "ERROR: solver"):
            with self.subTest(log=log), self.assertRaises(ValueError):
                counter.read_score(SYNTH, STA, log)
        for synth, sta in ((SYNTH, STA.replace("20.0", "30.0")), (SYNTH * 2, STA),
                           (SYNTH.replace("popcount32", "other"), STA), ("", STA)):
            with self.subTest(synth=synth, sta=sta), self.assertRaises(ValueError):
                counter.read_score(synth, sta, LOG)

    def test_do_not_keep_a_smaller_but_slower_second_design(self):
        best = None
        actions = []
        for _, _, _, score, *_ in counter.REFERENCE:
            actions.append(counter.decision(score, best))
            if actions[-1] != "discard":
                best = score
        self.assertEqual(actions, ["baseline", "keep", "discard", "keep", "keep"])
        self.assertEqual(counter.decision(best, best), "discard")
        self.assertEqual(best, 2.5607)

    def test_untrusted_report_cannot_request_a_run(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(counter.benchmark, "measure") as measure:
            home = Path(tmp)
            path = home / "report.json"
            tools = dict(digests=["i"], platform="a", id="sha256:" + "a" * 64)
            counter.benchmark.write(path, dict(layout="yes", run=True, tools=tools))
            (home / "SHA256SUMS").write_text(counter.benchmark.sha(path) + "  report.json\n")
            with self.assertRaisesRegex(ValueError, "layout setting"):
                counter.verify(home, dict(image="i", platform="a"))
            measure.assert_not_called()

    def test_only_the_local_intermediate_route_alias_is_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            route = root / "0/runs/popcount32/20261230-000000-abcdef/runs/full/44-openroad-detailedrouting"
            for folder in (route, route / "drt-run-0"):
                folder.mkdir(parents=True)
                target = folder / "popcount32.drc.lyrdb"
                target.write_text("test data")
                (folder / "popcount32.drc.xml").symlink_to(target.name)
            counter.check_tree(root)
            alias = route / "popcount32.drc.xml"
            alias.unlink()
            alias.symlink_to("drt-run-0/popcount32.drc.lyrdb")
            with self.assertRaisesRegex(ValueError, "Unexpected link"):
                counter.check_tree(root)
            alias.unlink()
            (root / "report.json").symlink_to(target)
            with self.assertRaisesRegex(ValueError, "Unexpected link"):
                counter.check_tree(root)
