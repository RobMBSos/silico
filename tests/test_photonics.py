import base64
import csv
import io
import json
import math
import os
import runpy
import tempfile
import tomllib
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import build, cli, studio, trials


class Photonics(unittest.TestCase):
    def setUp(self):
        self.example = dict(studio.DEMO, task="mzi")
        self.optical = dict(pass_nm=1550, stop_nm=1560, tolerance_nm=10)

    def test_dimensions_and_trials(self):
        path = cli.load_task("mzi")["dir"] / "eval/run.py"
        validate = runpy.run_path(str(path))["design"]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            src = folder / "design/mzi.json"
            src.parent.mkdir()
            src.touch()
            values = set()
            for index in range(len(trials.WIDTHS)):
                trials.propose(folder, index)
                values.add(validate(json.loads(src.read_text())))
            self.assertEqual(len(values), 4)
        for v in [True, float("nan"), 2.001, 81, -1, "10"]:
            with self.assertRaises(ValueError):
                validate(dict(imbalance_um=v, straight_um=50))

    @patch.object(cli, "image_for", return_value="test")
    def test_optical_review(self, _):
        data = dict(self.example, optical=self.optical, priority="insertion_loss_db")
        _, config, _, review, digest = studio.prepare(data)
        task = tomllib.loads(build.config_for(config, "mzi", {}))
        self.assertIn("[optical]", review)
        self.assertEqual(task["optical"], self.optical)
        self.assertEqual(task["objective"]["direction"], "minimize")
        self.assertTrue(task["implementation"]["fdtd"])
        self.assertNotIn("width_mm", config)
        limited = dict(data, limits=[dict(metric="width_mm", bound="max", value=0.1)])
        self.assertNotEqual(digest, studio.prepare(limited)[-1])
        self.assertNotEqual(
            digest,
            studio.prepare(dict(data, optical=dict(self.optical, tolerance_nm=0)))[-1],
        )
        for bad in [
            dict(pass_nm=1499),
            dict(stop_nm=1550.1),
            dict(tolerance_nm=-1),
            dict(tolerance_nm=True),
            dict(pass_nm=float("nan")),
            dict(extra=1),
        ]:
            with self.assertRaises(ValueError):
                studio.prepare(dict(data, optical=self.optical | bad))
        with self.assertRaises(ValueError):
            studio.prepare(dict(studio.DEMO, optical=self.optical))

    def test_ota_footprint_is_optional(self):
        t = tomllib.loads(studio.prepare(studio.PHYSICAL_DEMO)[1])
        self.assertTrue(t["implementation"]["layout"])
        self.assertFalse(
            any(
                c["metric"] in ("width_mm", "height_mm", "footprint_mm2")
                for c in t["constraints"]
            )
        )

    @unittest.skipUnless(os.getenv("TEST_PHOTONICS") == "1", "requires photonics image")
    def test_local_build(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.multiple(studio, HOME=Path(work), PROCESS=None, ACTIVE_JOB=None),
        ):
            studio.initialize()
            data = dict(
                self.example, agents="local-check", iters=0, optical=self.optical
            )
            job = studio.launch(data, studio.prepare(data)[-1])
            self.assertEqual(studio.PROCESS.wait(timeout=330), 0)
            key = studio.api(dict(op="build-start", task="mzi", id=job))
            self.assertEqual(studio.PROCESS.wait(timeout=330), 0)
            req = dict(task="mzi", id=key)
            mask = studio.api(dict(req, op="build-view"))
            self.assertTrue(mask["layers"]["Waveguide"])
            raw = studio.api(dict(req, op="build-export"))
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as archive:
                self.assertGreater(len(archive.read("results/mzi.gds")), 100)
                m = json.loads(archive.read("manifest.json"))["metrics"]
                self.assertGreaterEqual(m["contrast_db"], 10)
                split = json.loads(archive.read("results/fdtd.json"))
                self.assertAlmostEqual(split["upper_pct"] + split["lower_pct"], 100)
                self.assertLess(split["imbalance_db"], 0.5)
                self.assertLess(split["share_change_pp"], 1)
                rows = list(
                    csv.reader(
                        io.StringIO(archive.read("results/spectrum.csv").decode())
                    )
                )
                self.assertEqual(len(rows), 402)
                self.assertEqual(len(rows[0]), 4)

    @patch.object(cli, "image_for", return_value="test")
    def test_wdm4_dimensions_and_review(self, _):
        folder = cli.load_task("wdm4")["dir"]
        validate = runpy.run_path(str(folder / "eval/run.py"))["design"]
        data = json.loads((folder / "design/wdm4.json").read_text())
        self.assertEqual(len(validate(data)), 3)
        for v in (float("nan"), None, False, 39, 71, 55.001):
            with self.assertRaises(ValueError):
                validate(dict(data, root_um=v))
        example = dict(self.example, task="wdm4", priority="fiber_loss_db")
        task, config, *_ = studio.prepare(example)
        self.assertEqual(task["objective"]["direction"], "minimize")
        self.assertEqual(config, build.config_for(config, "wdm4", {}))
        enabled = tomllib.loads(build.config_for(config, "wdm4", {"fields": True}))
        self.assertTrue(enabled["implementation"]["fields"])
        self.assertIn({"metric": "fields_checked", "min": 1}, enabled["constraints"])
        self.assertNotIn("width_mm", config)
        with self.assertRaises(ValueError):
            studio.prepare(dict(example, optical=self.optical))
        with tempfile.TemporaryDirectory() as work:
            src = Path(work) / "design/wdm4.json"
            src.parent.mkdir()
            src.touch()
            values = set()
            for index in range(len(trials.WIDTHS)):
                trials.propose(Path(work), index)
                values.add(tuple(validate(json.loads(src.read_text()))))
            self.assertEqual(len(values), 4)

    @unittest.skipUnless(os.getenv("TEST_PHOTONICS") == "1", "requires photonics image")
    def test_wdm4_channel_map_and_rebuild(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.multiple(studio, HOME=Path(work), PROCESS=None, ACTIVE_JOB=None),
        ):
            studio.initialize()
            data = dict(self.example, task="wdm4", agents="local-check", iters=0)
            job = studio.launch(data, studio.prepare(data)[-1])
            self.assertEqual(studio.PROCESS.wait(timeout=330), 0)
            key = studio.api(dict(op="build-start", task="wdm4", id=job, fields=True))
            self.assertEqual(studio.PROCESS.wait(timeout=330), 0)
            req = dict(task="wdm4", id=key)
            mask = studio.api(dict(req, op="build-view"))
            self.assertEqual(len(mask["ports"]), 9)
            raw = studio.api(dict(req, op="build-export"))
            with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as archive:

                def read(name):
                    return archive.read("results/" + name)

                self.assertGreater(len(read("wdm4.gds")), 100)
                m = json.loads(archive.read("manifest.json"))["metrics"]
                self.assertEqual(m["layout_connected"], 1)
                self.assertGreater(
                    m["reference_lengths_um"]["long"], m["reference_lengths_um"]["ref"]
                )
                self.assertEqual(len(m["channels"]), 4)
                for i, ch in enumerate(m["channels"]):
                    self.assertEqual(ch["nm"], 1542.5 + 5 * i)
                    self.assertEqual(ch["port"], "ch" + str(i + 1))
                    self.assertAlmostEqual(
                        max(ch["outputs_db"]), -ch["chip_loss_db"], places=4
                    )
                    self.assertEqual(max(ch["outputs_db"]), ch["outputs_db"][i])
                    self.assertGreater(ch["fiber_loss_db"] - ch["chip_loss_db"], 11.99)
                corners = list(
                    csv.DictReader(io.StringIO(read("corners.csv").decode()))
                )
                self.assertEqual(len(corners), 108)
                # Independent two-arm calculation using the same PDK phase and loss assumptions.
                for row in corners:
                    wl = float(row["input_nm"]) / 1000
                    stages = []
                    for stage in ("root", "upper", "lower"):
                        delta = (
                            m["paths_um"][stage]
                            + float(row[stage + "_error_nm"]) / 1000
                        )
                        phase = math.tau * delta * (4.30 / wl + (2.38 - 4.30) / 1.55)
                        amplitude = 10 ** (-3 * delta / 10000 / 20)
                        stages.append(
                            [
                                (
                                    1
                                    + amplitude**2
                                    + sign * 2 * amplitude * math.sin(phase)
                                )
                                / 4
                                for sign in (1, -1)
                            ]
                        )
                    powers = [
                        stages[0][i % 2] * stages[1 + i % 2][i // 2] for i in range(4)
                    ]
                    wanted = powers.pop(int(row["port"][-1]) - 1)
                    self.assertGreater(wanted, max(powers))
                    self.assertAlmostEqual(
                        10 * math.log10(wanted / max(powers)),
                        float(row["isolation_db"]),
                        delta=0.05,
                    )
                self.assertAlmostEqual(
                    min(float(row["isolation_db"]) for row in corners),
                    m["isolation_db"],
                )
                self.assertGreaterEqual(m["isolation_db"], 18)
                net = json.loads(read("layout_netlist.json"))
                check = runpy.run_path(
                    str(cli.load_task("wdm4")["dir"] / "eval/run.py")
                )["circuit"]
                check(net, list(m["paths_um"].values()))
                net["nets"].pop()
                with self.assertRaises(ValueError):
                    check(net, list(m["paths_um"].values()))
            view = studio.api(dict(req, op="build-fields"))
            self.assertEqual(m["fields_checked"], 1)
            fields = view["fields"]
            self.assertEqual(fields["nm"], [ch["nm"] for ch in m["channels"]])
            for mode in fields["modes"]:
                self.assertTrue(1.444 < mode["neff"] < 3.48)
                self.assertGreater(mode["ng"], 1)
            for name in ("split", "mmi", "strip", "section"):
                field_map = fields[name]
                self.assertEqual(len(field_map["frames"]), 4)
                for frame in field_map["frames"]:
                    raw = base64.b64decode(frame["samples"], validate=True)
                    self.assertEqual(
                        len(raw), field_map["width"] * field_map["height"] * 4
                    )
                    self.assertTrue(any(raw))
                    self.assertGreater(frame["peak"], 0)
            for share in fields["split"]["upper_share"]:
                self.assertAlmostEqual(share, 0.5, places=3)
            for share in fields["mmi"]["upper_share"]:
                self.assertTrue(0 < share < 1)
            paths = {p["name"]: p for p in view["routing"]["paths"]}
            for i, series in enumerate(m["spectrum"]["outputs_db"]):
                self.assertEqual(len(series), 401)
                actual = paths[f"ch{i + 1}_exit"]["db"]
                for a, b in zip(actual, series, strict=True):
                    self.assertAlmostEqual(a, b, delta=0.0001)
                self.assertAlmostEqual(
                    float(corners[3 * i + 1]["chip_loss_db"]),
                    -series[50 + 100 * i],
                    delta=0.0001,
                )
            archive_path = Path(work) / "examples" / "builds" / key / "verified.zip"
            with archive_path.open("ab") as f:
                f.write(b"tamper")
            with self.assertRaisesRegex(ValueError, "archive has changed"):
                studio.api(dict(req, op="build-fields"))
            limits = [dict(metric="width_mm", bound="max", value=0.89)]
            self.assertFalse(
                cli.judge(studio.prepare(dict(data, limits=limits))[0], m)["passed"]
            )
