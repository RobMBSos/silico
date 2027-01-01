import ast
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, ring


def layout(gap=2.0, nmos_tap=True):
    """A two-device layout in the style of the OTA generator: drops down to M2 buses."""
    px = 7 + gap  # left edge of the PMOS implant; the NMOS implant ends at 7
    shapes = {
        "m2": [(1, 0.75, 30, 1.25), (1, 1.85, 30, 2.35), (1, 2.95, 30, 3.45)],
        # NMOS at x 5..7, PMOS in the well
        "diff": [(5.2, 11, 6.8, 15), (px + 0.2, 11, px + 1.8, 14)],
        "poly": [(5.5, 10, 6.5, 15.25), (px + 0.5, 10, px + 1.5, 14.25)],
        "nsdm": [(5, 10.8, 7, 15.2), (px + 3.3, 10.8, px + 4.5, 12.2)],
        "psdm": [(px, 10.8, px + 2, 14.2)],
        "tap": [(px + 3.5, 11, px + 4.3, 12)],
        "nwell": [(px - 0.5, 9.4, px + 5, 15)],
        "li": [(5.82, 10.14, 6.18, 10.5)],
        # drops: NMOS source to vss, PMOS source to vdd, a signal, the two body contacts
        "m1": [
            (5.1, 0.8, 5.5, 14.9),
            (px + 1.5, 1.9, px + 1.9, 13.9),
            (5.8, 3.0, 6.2, 10.7),
            (px + 3.7, 1.9, px + 4.1, 11.7),
        ],
        "via": [
            (5.225, 0.925, 5.375, 1.075),
            (px + 1.625, 2.025, px + 1.775, 2.175),
            (5.925, 3.125, 6.075, 3.275),
            (px + 3.825, 2.025, px + 3.975, 2.175),
        ],
    }
    if nmos_tap:
        shapes["tap"].append((2.8, 11, 3.6, 12))
        shapes["psdm"].append((2.6, 10.8, 3.8, 12.2))
        shapes["m1"].append((3.0, 0.8, 3.4, 11.7))
        shapes["via"].append((3.125, 0.925, 3.275, 1.075))
    labels = [("vss", (1.3, 1.0)), ("vdd", (1.3, 2.1)), ("vin", (1.3, 3.2))]
    return shapes, labels


def gap(a, b):
    """The free distance between two rectangles, 0 when they touch or overlap."""
    dx = max(a[0] - b[2], b[0] - a[2], 0)
    dy = max(a[1] - b[3], b[1] - a[3], 0)
    return round(max(dx, dy) if not (dx and dy) else (dx**2 + dy**2) ** 0.5, 6)


def command(*argv):
    out = io.StringIO()
    status = 0
    with patch("sys.argv", ["chip", *argv]), contextlib.redirect_stdout(out):
        try:
            cli.main()
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


class GeometryTest(unittest.TestCase):
    def setUp(self):
        self.shapes, self.labels = layout()
        self.found = ring.plan(self.shapes, self.labels)

    def test_devices_are_grouped_by_the_well(self):
        groups = ring.split(self.shapes)
        self.assertEqual(groups["p"]["diff"], [(5.2, 11, 6.8, 15)])
        self.assertEqual(groups["n"]["diff"], [(9.2, 11, 10.8, 14)])
        self.assertEqual(len(groups["p"]["tap"]), 1)
        self.assertEqual(len(groups["n"]["tap"]), 1)
        self.assertNotIn("m1", groups["p"])

    def test_each_ring_takes_the_net_of_the_body_contacts_inside_it(self):
        self.assertEqual(self.found["p"]["net"], "vss")
        self.assertEqual(self.found["n"]["net"], "vdd")

    def test_a_ring_is_closed(self):
        for key in ("p", "n"):
            bottom, top, left, right = self.found[key]["taps"]
            outer = self.found[key]["outer"]
            self.assertEqual(ring.box([bottom, top, left, right]), outer)
            for side in (left, right):
                self.assertEqual(gap(side, bottom), 0)
                self.assertEqual(gap(side, top), 0)
            self.assertAlmostEqual(bottom[3] - bottom[1], ring.WIDTH)
            self.assertAlmostEqual(right[2] - right[0], ring.WIDTH)

    def test_the_ring_keeps_the_spacing_rule_of_every_layer_inside_it(self):
        groups = ring.split(self.shapes)
        for key, implant, other in (("p", "psdm", "nsdm"), ("n", "nsdm", "psdm")):
            for tap in self.found[key]["taps"]:
                for layer, rects in groups[key].items():
                    need = {implant: 0.505, other: 0.125}.get(layer) or ring.CLEAR[
                        layer
                    ]
                    for rect in rects:
                        self.assertGreaterEqual(
                            gap(tap, rect) + 1e-9, need, (key, layer)
                        )

    def test_the_well_holds_its_ring_and_stays_off_the_other(self):
        well = self.found["nwell"]
        for tap in self.found["n"]["taps"]:
            self.assertGreaterEqual(tap[0] - well[0] + 1e-9, 0.18)
            self.assertGreaterEqual(well[2] - tap[2] + 1e-9, 0.18)
            self.assertGreaterEqual(tap[1] - well[1] + 1e-9, 0.18)
            self.assertGreaterEqual(well[3] - tap[3] + 1e-9, 0.18)
        for tap in self.found["p"]["taps"]:
            self.assertGreaterEqual(gap(tap, well) + 1e-9, 0.13)
        # The two implants never overlap.
        for a in self.found["p"]["implants"]:
            for b in self.found["n"]["implants"]:
                self.assertFalse(ring.overlap(a, b))

    def test_contacts_sit_inside_the_ring_on_the_grid_and_apart(self):
        for key in ("p", "n"):
            points = self.found[key]["contacts"]
            self.assertGreater(len(points), 20)
            self.assertEqual(len(points), len(set(points)))
            for x, y in points:
                for value in (x, y):
                    self.assertAlmostEqual(value / ring.GRID, round(value / ring.GRID))
                square = (x - 0.085, y - 0.085, x + 0.085, y + 0.085)
                self.assertTrue(
                    any(
                        tap[0] <= square[0] and square[2] <= tap[2]
                        and tap[1] <= square[1] and square[3] <= tap[3]
                        for tap in self.found[key]["taps"]
                    )
                )  # fmt: skip
            ordered = sorted(points)
            for i, a in enumerate(ordered):
                for b in ordered[i + 1 :]:
                    if b[0] - a[0] > 0.6:
                        break
                    apart = max(abs(a[0] - b[0]), abs(a[1] - b[1]))
                    self.assertGreaterEqual(apart + 1e-9, 0.34)

    def test_straps_land_only_under_drops_of_the_ring_net(self):
        drops = ring.nets(self.shapes, self.labels)
        self.assertEqual(
            sorted(net for _, net in drops), ["vdd", "vdd", "vin", "vss", "vss"]
        )
        for key, count in (("p", 2), ("n", 2)):
            found = self.found[key]
            self.assertEqual(len(found["straps"]), count)
            for x, y in found["straps"]:
                over = [net for drop, net in drops if ring.inside((x, y), drop)]
                self.assertEqual(over, [found["net"]])
                self.assertTrue(any(ring.inside((x, y), tap) for tap in found["taps"]))

    def test_every_added_rectangle_is_on_the_grid(self):
        added = ring.rectangles(self.found)
        layers = {layer for layer, _ in added}
        self.assertEqual(
            layers, {"nwell", "tap", "li", "psdm", "nsdm", "licon", "mcon"}
        )
        for _, rect in added:
            self.assertLess(rect[0], rect[2])
            self.assertLess(rect[1], rect[3])
            for value in rect:
                self.assertAlmostEqual(value / ring.GRID, round(value / ring.GRID))

    def test_groups_too_close_for_two_rings_are_refused(self):
        with self.assertRaisesRegex(ValueError, "too close for a ring around each"):
            ring.plan(*layout(gap=1.0))
        ring.plan(*layout(gap=1.6))

    def test_a_group_without_a_body_contact_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no NMOS devices with a body contact"):
            ring.plan(*layout(nmos_tap=False))

    def test_an_unlabelled_supply_is_refused(self):
        shapes, labels = layout()
        with self.assertRaisesRegex(ValueError, "PMOS body contacts reach no labelled"):
            ring.plan(shapes, [label for label in labels if label[0] != "vdd"])


class HostTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_the_file_runs_alone_in_the_container(self):
        # It is copied into the run folder and started there, where harness is absent.
        tree = ast.parse(Path(ring.__file__).read_text())
        top = [
            node.module if isinstance(node, ast.ImportFrom) else node.names[0].name
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ]
        self.assertNotIn("harness", top)
        self.assertNotIn("gdstk", top)

    def test_a_task_without_a_layout_is_refused(self):
        with self.assertRaisesRegex(ValueError, "mul16 has no layout generator"):
            ring.run("mul16")
        with self.assertRaisesRegex(ValueError, "ota5t has no layout generator"):
            ring.run("ota5t")

    def test_violations_are_counted_by_rule(self):
        path = self.root / "violations.tsv"
        path.write_text(
            "rule A (x.1)\t1 2 3 4\nrule B\t0 0 1 1\nrule A (x.1)\t5 6 7 8\n"
        )
        self.assertEqual(ring.rules(path), {"rule A (x.1)": 2, "rule B": 1})
        path.write_text("")
        self.assertEqual(ring.rules(path), {})
        self.assertIsNone(ring.rules(self.root / "absent.tsv"))

    def test_capacitance_is_summed_in_femtofarads(self):
        path = self.root / "extracted.spice"
        path.write_text(
            "X0 a b c d sky130_fd_pr__nfet_01v8 w=1 l=1\n"
            "C0 a b 3.5f\nC1 a vdd 0.25fF\nC2 b vss 500a\nC3 a vss 0.002p\n"
        )
        self.assertEqual(ring.capacitance(path), 6.25)
        self.assertIsNone(ring.capacitance(self.root / "absent.spice"))

    def test_a_match_needs_the_log_and_the_report_to_agree(self):
        good = [{"name": ["ota", "ota"], "badnets": [], "badelements": []}]
        log = "Cell pin lists are equivalent.\nFinal result: Circuits match uniquely.\n"
        (self.root / "lvs.log").write_text(log)
        (self.root / "lvs.json").write_text(json.dumps(good))
        self.assertTrue(ring.matched(self.root, "ota"))
        self.assertFalse(ring.matched(self.root, "other"))
        (self.root / "lvs.json").write_text(json.dumps([good[0] | {"badnets": [1]}]))
        self.assertFalse(ring.matched(self.root, "ota"))
        (self.root / "lvs.json").write_text(json.dumps(good))
        (self.root / "lvs.log").write_text("Final result: Netlists do not match.\n")
        self.assertFalse(ring.matched(self.root, "ota"))
        self.assertFalse(ring.matched(self.root / "absent", "ota"))

    def result(self, **more):
        return dict(
            task="ota", process="sky130A", folder="/x", log="/x/log.txt", duration_s=2.0,
            rings=[
                dict(around="NMOS", net="vss", box_um=[0, 0, 26.5, 22.8], contacts=192, straps=4),
                dict(around="PMOS", net="vdd", box_um=[27, 0, 40, 10.5], contacts=86, straps=3),
            ],
            size_um_before=[39.0, 30.5], size_um=[40.835, 31.58],
            rules_before={"N-diff distance to P-tap must be < 15.0um (LU.2)": 3}, rules={},
            capacitance_ff_before=67.6, capacitance_ff=73.2, lvs_match=True, passed=True,
        ) | more  # fmt: skip

    def test_the_report_compares_the_bare_and_the_ringed_layout(self):
        with patch.object(ring, "run", return_value=self.result()):
            status, text = command("ring", "ota")
        self.assertEqual(status, 0)
        self.assertIn(
            "Ring around the NMOS devices: 26.5 um by 22.8 um, 192 contacts,"
            " tied to vss in 4 places",
            text,
        )
        self.assertRegex(text, r"Size, um\s+39 x 30.5\s+40.835 x 31.58")
        self.assertRegex(text, r"Design rule violations\s+3\s+0")
        self.assertRegex(text, r"Extracted capacitance, fF\s+67.6\s+73.2")
        self.assertRegex(text, r"Layout against schematic\s+match")
        self.assertIn("The bare layout breaks:\n  3 x N-diff distance", text)
        self.assertNotIn("The ringed layout breaks", text)
        self.assertIn("Rings pass [2.0s]", text)
        self.assertIn("performance was not measured again", text)

    def test_a_ringed_layout_that_breaks_a_rule_fails_the_command(self):
        result = self.result(rules={"Via1 width < 0.26um": 2}, passed=False)
        with patch.object(ring, "run", return_value=result):
            status, text = command("ring", "ota")
        self.assertEqual(status, 1)
        self.assertIn("The ringed layout breaks:\n  2 x Via1 width", text)
        self.assertIn("Rings FAIL", text)
        self.assertNotIn("performance was not measured", text)

    def test_json_output_is_the_result(self):
        with patch.object(ring, "run", return_value=self.result()):
            status, text = command("ring", "ota", "--json")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(text)["rings"][1]["net"], "vdd")


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class ContainerTest(unittest.TestCase):
    def test_the_ringed_ota_passes_design_rules_and_matches_its_schematic(self):
        status, text = command("ring", "ota", "--json")
        result = json.loads(text)
        self.addCleanup(shutil.rmtree, result["folder"], True)
        self.assertEqual(status, 0, result.get("error"))
        self.assertEqual(result["rules"], {})
        self.assertTrue(result["lvs_match"])
        self.assertEqual([r["net"] for r in result["rings"]], ["vss", "vdd"])
        self.assertTrue(all(r["straps"] >= 2 for r in result["rings"]))
        self.assertGreater(result["capacitance_ff"], result["capacitance_ff_before"])
        self.assertEqual(len(result["gds_sha256"]), 64)
        folder = Path(result["folder"])
        self.assertTrue((folder / "bare.gds").is_file())
        self.assertFalse((folder / "ring.py").exists())

    def test_rings_clear_the_latch_up_rule_that_tall_devices_break(self):
        with tempfile.TemporaryDirectory() as work:
            copy = Path(work).resolve() / "ota"
            shutil.copytree(cli.ROOT / "tasks" / "analog" / "ota", copy)
            path = copy / "design" / "ota.spice"
            text = path.read_text()
            for old in ("w=2 ", "w=4 ", "w=20", "w=8 "):
                self.assertIn(old, text)
                text = text.replace(old, "w=48")
            path.write_text(text)
            task = cli.load_task("ota") | {"dir": str(copy)}
            result = ring.run(task)
            self.addCleanup(shutil.rmtree, result["folder"], True)
        self.assertTrue(result["passed"], result.get("error"))
        self.assertTrue(any("LU." in rule for rule in result["rules_before"]))
        self.assertEqual(result["rules"], {})


if __name__ == "__main__":
    unittest.main()
