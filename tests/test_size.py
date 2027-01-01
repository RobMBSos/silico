import runpy
import unittest

from harness import cli, studio

dimensions = runpy.run_path(str(cli.ROOT / "tasks/digital/mul16/eval/footprint.py"))[
    "dimensions"
]


class SizeTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(
            studio.DEMO,
            agents="codex",
            limits=[
                dict(metric=k, bound="max", value=1.0)
                for k in ("width_mm", "height_mm", "footprint_mm2")
            ],
        )
        self.task, config, program, *_ = studio.prepare(self.data)
        self.assertIn("width_mm", config)
        self.assertIn("routed DEF", program)
        self.measure = dict(tests_passed=1, adp=1, latency_cycles=1)

    def test_equal_area_wrong_shape(self):
        prefix = "UNITS DISTANCE MICRONS 1000 ;\nDIEAREA ( -10 0 ) "
        good = dimensions(prefix + "( 999990 1000000 ) ;")
        wide = dimensions(prefix + "( 1999990 500000 ) ;")
        self.assertEqual(good["footprint_mm2"], wide["footprint_mm2"])
        self.assertTrue(cli.judge(self.task, self.measure | good)["passed"])
        self.assertFalse(cli.judge(self.task, self.measure | wide)["passed"])
        self.assertFalse(cli.judge(self.task, self.measure)["passed"])
        for text in (
            "",
            "DIEAREA ( 0 0 ) ( 1 1 ) ;",
            prefix + "( -10 1 ) ;",
            prefix + "( 1 2 ) ( 3 4 ) ;",
        ):
            with self.assertRaises(ValueError):
                dimensions(text)

    def test_area_cap_and_bad_inputs(self):
        for v in (0, -1, float("nan"), True):
            self.data["limits"][2]["value"] = v
            with self.assertRaises(ValueError):
                studio.prepare(self.data)
        self.data["limits"][2]["value"] = 0.75
        task = studio.prepare(self.data)[0]
        self.assertFalse(
            cli.judge(
                task, dict(self.measure, width_mm=1, height_mm=1, footprint_mm2=1)
            )["passed"]
        )
        self.assertIn("GDS", studio.prepare(dict(self.data, task="ota"))[2])
        with self.assertRaises(ValueError):
            studio.prepare(
                dict(
                    self.data,
                    task="ota",
                    limits=[dict(metric="area_um2", bound="max", value=1)],
                )
            )
