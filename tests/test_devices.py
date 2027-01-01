import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import devices, workbench

BASE = {
    "kit": "sky130A",
    "model": "sky130_fd_pr__nfet_01v8",
    "corner": "tt",
    "lengths": [0.15, 0.5],
    "vds": 0.9,
    "vsb": 0,
    "temp": 27,
    "action": "sweep",
}


def curve():
    return {
        "x": [0, -0.5, -0.7],
        "series": {
            "id": [0, -5e-6, -15e-6],
            "gm": [0, 100e-6, 150e-6],
            "gds": [0, 2e-6, 5e-6],
            "cgg": [0, 2e-15, 4e-15],
            "vth": [0, -0.4, -0.4],
        },
    }


class DeviceTest(unittest.TestCase):
    def test_validation_before_docker(self):
        size = {"action": "size", "length": 0.5, "targets": {"gm": 0.001, "id": 0.0001}}
        with patch.object(workbench.cli, "circuit_image") as image:
            for change in (
                {"kit": "ideal"},
                {"model": []},
                {"model": "sg13_lv_nmos"},
                {"model": "nfet_03v3\n.control"},
                {"corner": "all"},
                {"corner": "tt; quit"},
                {"action": "op"},
                {"temp": 201},
                {"temp": float("nan")},
                {"vds": 0},
                {"vds": "1e500"},
                {"vsb": -0.1},
                {"vsb": True},
                {"temp": "10k"},
                {"lengths": []},
                {"lengths": [0.15] * 7},
                {"lengths": [0.5, "0.5"]},
                {"lengths": [0.1]},
                {"lengths": [100]},
                {"lengths": ["0.5\nquit"]},
                {"lengths": [float("inf")]},
                {"lengths": "1,2"},
                {**size, "length": 0.3},
                {**size, "targets": {"gm": 0}},
                {**size, "targets": {"gm": 0, "id": 1}},
                {**size, "targets": {"gm": 1, "id": 1, "gm_id": 1}},
                {**size, "targets": {"gm": 1, "x": 1}},
                {**size, "targets": {"id": 1, "gm_id": "1; shell"}},
            ):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    devices.run({**BASE, **change})
            image.assert_not_called()

    def test_kit_units_and_sign(self):
        for row in devices.catalog():
            name, kit = row["name"], row["kit"]
            bias, lengths = devices.settings(
                {**BASE, "model": name, "kit": kit, "lengths": [row["min_l"]]}
            )
            part = bias.part(lengths[0], 5, 1)
            self.assertIn("w=5 " if kit == "sky130A" else "w=5u ", part)
            self.assertIn("ng=1" if kit == "ihp-sg13g2" else "nf=1", part)
            found = workbench.transistors(["X1 d g 0 b " + part], kit)
            self.assertEqual(found[0][2], bias.sign < 0)

    def test_package_and_bin_messages(self):
        with (
            patch.object(workbench.cli, "circuit_image", return_value="absent"),
            patch.object(workbench, "container") as container,
        ):
            container.return_value.stderr = b"No such image: absent"
            with self.assertRaisesRegex(ValueError, "Tools, Packages"):
                devices.run(BASE)
        with patch.object(
            workbench,
            "run",
            return_value={"error": "failed", "log": "could not find a valid modelname"},
        ):
            bias, _ = devices.settings(BASE)
            with self.assertRaisesRegex(ValueError, "SKY130"):
                bias.simulate([bias.part(0.5, 0.1, 1)])

    def test_parse(self):
        data = curve()
        points = devices.parse(data, [0.5], data["x"])[0]["points"]
        self.assertEqual(len(points), 2)
        first = points[0]
        self.assertAlmostEqual(first["density"], 1e-6)
        self.assertAlmostEqual(first["gm_id"], 20)
        self.assertAlmostEqual(first["gain"], 50)
        self.assertAlmostEqual(first["vov"], 0.1)
        self.assertAlmostEqual(first["ft"] * math.tau * 2e-15, 1e-4)
        for bad in ([0, -0.5], [0, -0.5, -0.6]):
            with self.assertRaises(ValueError):
                devices.parse(data, [0.5], bad)
        data["series"]["gm"][2] = math.nan
        with self.assertRaises(ValueError):
            devices.parse(data, [0.5], data["x"])

    def test_size_and_range(self):
        data = curve()
        line = devices.parse(data, [0.5], data["x"])[0]
        bias, _ = devices.settings({**BASE, "model": "sky130_fd_pr__pfet_01v8"})
        for omit in ("id", "gm", "gm_id"):
            values = {"id": 40e-6, "gm": 600e-6, "gm_id": 15}
            del values[omit]
            ratio, current = devices.targets(values)
            size = devices.size(bias, line, ratio, current, False)
            self.assertAlmostEqual(size["width"], 20)
            self.assertEqual(size["fingers"], 4)
            self.assertAlmostEqual(size["predicted"]["vgs"], -0.6)
            self.assertAlmostEqual(size["predicted"]["cgg"] / 1e-15, 12)
        for ratio in (9.99, 20.01):
            with self.assertRaisesRegex(ValueError, "gm/Id outside"):
                devices.interpolate(line["points"], ratio)
        for point in line["points"]:
            self.assertAlmostEqual(
                devices.interpolate(line["points"], point["gm_id"])["vgs"], point["vgs"]
            )
        wide = devices.size(bias, line, 15, 1e-2, False)
        self.assertGreater(wide["width"], 1000)
        finger = wide["width"] / wide["groups"] / wide["fingers"] / devices.GRID
        self.assertAlmostEqual(finger, round(finger), 3)
        with self.assertRaisesRegex(ValueError, r"W = 0\.0005 µm outside"):
            devices.size(bias, line, 15, 1e-9, False)

    def test_cache_and_check(self):
        devices.sweep.cache_clear()
        self.addCleanup(devices.sweep.cache_clear)
        data = curve()
        data["x"] = [0, -0.9, -1.8]
        req = {**BASE, "model": "sky130_fd_pr__pfet_01v8", "lengths": [0.5], "vsb": 0.1}
        with (
            patch.object(workbench.cli, "circuit_image", return_value="test"),
            patch.object(devices, "STEPS", 2),
            patch.object(
                workbench, "run", return_value={"results": [{"curve": data}]}
            ) as run,
        ):
            devices.run(req)
            devices.run({**req, "temp": 30})
            devices.run({**req, "corner": "ff"})
            sizing = {
                **req,
                "action": "size",
                "length": 0.5,
                "targets": {"gm_id": 15, "id": 40e-6},
            }
            result = devices.run(sizing)
            self.assertEqual(run.call_count, 3)
            run.return_value = {"results": [{"devices": [result["predicted"]]}]}
            checked = devices.run({**sizing, "action": "check"})
            self.assertEqual(run.call_count, 4)
            text = run.call_args.args[0]["text"]
            self.assertIn(result["part"], text)
            self.assertIn("Vd d 0 -0.9\nVb b 0 0.1", text)
            self.assertEqual(checked["predicted"], checked["simulated"])
            # Kept for AI requests: the size is simulated again and saved with its bias.
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                self.assertEqual(devices.kept(root), [])
                rows = devices.keep(root, sizing)
                self.assertEqual(run.call_count, 5)
                self.assertEqual(len(rows), 1)
                row = rows[0]
                self.assertEqual(
                    [row[k] for k in ("kit", "device", "corner", "L_um", "VDS_V", "VSB_V")],
                    ["sky130A", "sky130_fd_pr__pfet_01v8", "tt", 0.5, -0.9, -0.1],
                )
                self.assertEqual(row["W_um"], result["width"])
                self.assertAlmostEqual(row["gm_over_Id_per_V"], 15)
                self.assertAlmostEqual(row["Id_A"], 40e-6)
                # The same transistor twice is one row. Another bias is a second row, on top.
                self.assertEqual(len(devices.keep(root, sizing)), 1)
                other = devices.keep(root, {**sizing, "targets": {"gm_id": 15, "id": 20e-6}})
                # Half the current at the same gm/Id is half the width.
                self.assertEqual(len(other), 2)
                self.assertAlmostEqual(other[0]["W_um"] * 2, other[1]["W_um"], delta=0.02)
                self.assertEqual(other[1], row)
                self.assertEqual(devices.kept(root), other)
                with self.assertRaisesRegex(ValueError, "kept transistor"):
                    devices.forget(root, 2)
                self.assertEqual(devices.forget(root, 0), [row])
                self.assertEqual(devices.forget(root), [])
                (root / "devices.json").write_text("{broken")
                self.assertEqual(devices.kept(root), [])


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class DeviceModelsTest(unittest.TestCase):
    def test_against_handwritten_operating_points(self):
        # ngspice 47, TT, 27 °C, W/L = 5/0.5 µm, VGS = VDS = half supply.
        for name, current, gm, gds, cgg in (
            (
                "sky130_fd_pr__nfet_01v8",
                1.009510631e-4,
                6.628906925e-4,
                8.245177242e-6,
                1.405258274e-14,
            ),
            (
                "sg13_lv_nmos",
                1.761771261e-4,
                1.020421698e-3,
                4.279594972e-5,
                1.725299913e-14,
            ),
            (
                "nfet_03v3",
                4.641282219e-4,
                7.355125951e-4,
                1.179683711e-5,
                7.557569478e-15,
            ),
        ):
            with self.subTest(name=name):
                m = devices.MODELS[name]
                req = {
                    **BASE,
                    "model": name,
                    "kit": m.kit,
                    "vds": m.volts / 2,
                    "lengths": [m.min_l, 0.5],
                }
                line = devices.run(req)["lines"][1]
                p = next(p for p in line["points"] if p["vgs"] == req["vds"])
                for key, expected in {
                    "density": current / 5,
                    "gm_id": gm / current,
                    "gain": gm / gds,
                    "cgg": cgg,
                    "ft": gm / (math.tau * cgg),
                }.items():
                    self.assertAlmostEqual(p[key] / expected, 1, places=5)
                out = devices.run(
                    {
                        **req,
                        "action": "check",
                        "length": 0.5,
                        "targets": {"id": current, "gm_id": p["gm_id"]},
                    }
                )
                self.assertAlmostEqual(out["simulated"]["id"] / current, 1, places=3)

    def test_wide_hv_pmos(self):
        for name, vds in (("pfet_06v0", 3), ("pfet_05v0", 2.5)):
            with self.subTest(name=name):
                result = devices.run(
                    {
                        **BASE,
                        "kit": "gf180mcuD",
                        "model": name,
                        "lengths": [0.5],
                        "length": 0.5,
                        "action": "check",
                        "vds": vds,
                        "targets": {"gm": 0.001, "gm_id": 12},
                    }
                )
                self.assertGreater(result["groups"], 1)
                self.assertLess(result["simulated"]["vgs"], 0)
                for key in ("id", "gm", "ft", "cgg"):
                    self.assertAlmostEqual(
                        result["simulated"][key] / result["predicted"][key],
                        1,
                        delta=0.05,
                    )


if __name__ == "__main__":
    unittest.main()
