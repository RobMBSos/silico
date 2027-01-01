"""Version selection, scoped local checks and reviewed integration suggestions."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, context, studio, systems


class SystemTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(temp.name).resolve(), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        self.scope = studio.api(
            {"op": "create", "name": "Demo", "brief": "Design a digital GPU"}
        )
        self.other = self.call("new-block", brief="Shader core")
        self.signal = {"from": 0, "to": 1, "signal": "Data"}

    def call(self, op, **kwargs):
        return studio.api({"op": op, **self.scope, **kwargs})

    def test_finder_metadata_stays_out_of_snapshot(self):
        folder = studio.HOME / "example"
        folder.mkdir()
        (folder / ".DS_Store").write_bytes(b"\xff")
        self.assertEqual(context.inputs(folder), {})
        (folder / "private.txt").write_text("example")
        with self.assertRaises(ValueError):
            context.inputs(folder)

    def test_pins_graph_and_widths(self):
        blocks = self.call("system-library")
        data = {
            "goal": "Test scheduler",
            "blocks": blocks,
            "links": [dict(self.signal, widths=[64, 32])],
        }
        first = self.call("system-save", **data)
        self.assertFalse(first["plan"]["width_checks"][0]["match"])
        self.assertFalse(first["plan"]["checks"])
        with self.assertRaises(ValueError):
            self.call("system-run", id=first["id"])
        for bad in ({"to": 0}, {"to": False}, {"from": 2}, {"widths": [-1, 8]}):
            with self.assertRaises(ValueError):
                self.call("system-save", **(data | {"links": [self.signal | bad]}))
        self.call("rename-block", key=self.other, name="New name")
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("system-save", **data)
        self.assertEqual(self.call("system-read", id=first["id"]), first)
        with self.assertRaises(ValueError):
            self.call("system-read", id="../../report")
        other = studio.api({"op": "create", "name": "Other"})
        with self.assertRaises(ValueError):
            self.call("system-read", project=other, id=first["id"])

    def test_assisted_review(self):
        blocks = self.call("system-library")
        version = self.call(
            "system-save", goal="Check GPU interfaces", blocks=blocks, links=[]
        )
        req = {"id": version["id"], "name": "codex", "accounts": {"codex": None}}
        with (
            patch.object(context, "scan"),
            patch.object(
                assistant,
                "ask",
                return_value={
                    "assessment": "Plan",
                    "gaps": ["Bus width"],
                    "next": "Specify the ports.",
                    "links": [self.signal],
                },
            ) as ask,
        ):
            token = self.call("system-review", **req)["token"]
            with self.assertRaises(ValueError):
                self.call("system-advise", **req, token="stale")
            ask.assert_not_called()
            self.assertEqual(
                self.call("system-advise", **req, token=token)["links"], [self.signal]
            )
            self.assertEqual(
                self.call("system-read", id=req["id"])["plan"]["links"], []
            )

    def test_only_supported_links(self):
        parts = [{"bench": k, "status": "Verified build"} for k in systems.RF]
        links = [self.signal | {"signal": "TX"}, {"from": 1, "to": 2, "signal": "RX"}]
        self.assertTrue(systems.check(parts, links)["checks"])
        self.assertEqual(systems.check(parts, [self.signal, links[1]])["checks"], [])
        parts[0]["status"] = "Concept"
        self.assertFalse(systems.check(parts, links)["checks"])

    def test_sweep_coverage_includes_overshoot(self):
        vco = {"rows": [[0, 6], [1, 5]]}
        pll = {"rows": [[0, 5500], [1, 5600]], "readings": {"Final target (MHz)": 5600}}
        result = systems.clock_check(pll, vco)
        self.assertTrue(result["covered"])
        self.assertAlmostEqual(result["start_v"], 0.5)
        pll["rows"].append([2, 6050])
        self.assertFalse(systems.clock_check(pll, vco)["covered"])
        with self.assertRaises(ValueError):
            systems.clock_check(pll, {"rows": [[0, 6], [0.5, 5], [1, 5.1]]})

    def test_split_concept(self):
        key = "20261213-100000-aaaaaaaa"
        item = {"stage": "Complete", "id": key, "options": [{"name": "Pipeline"}]}
        with patch.object(assistant, "load", return_value=item):
            created = self.call(
                "split-option", id=key, index=0, names=["Decoder", "Register file"]
            )
        blocks = self.call("state")["blocks"]
        self.assertEqual(len(created), 2)
        self.assertEqual(blocks[0]["group"], "Digital")
        self.assertTrue(all(b["parent"] == self.scope["block"] for b in blocks[-2:]))

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_local_multiplier_comparison(self):
        self.scope["block"] = self.call("new-block", brief="mul16")
        root = studio.workspace(("Demo", self.scope["block"]))
        rid = "20261213-100000-aaaaaaaa"
        opt = {
            "values": {"bits": 6},
            "source": assistant.candidate("mul16", "", {"bits": 6}),
            "reason": "Compare widths",
            "blocks": ["a", "b"],
        }
        report = {
            "bench": "mul16",
            "stage": "Complete",
            "id": rid,
            "prompt": "Design mul16",
            "options": [opt, opt],
        }
        context.save(assistant.report_path(root, rid), json.dumps(report))
        with patch.object(assistant, "ask", side_effect=AssertionError("Model called")):
            new = self.call("assistant-compare", id=rid, index=0, values={"bits": 8})
            deadline = time.monotonic() + 120
            while assistant.busy() and time.monotonic() < deadline:
                time.sleep(0.15)
            saved = assistant.load(root, new)
        self.assertEqual(saved["stage"], "Complete", saved.get("error"))
        self.assertEqual([o["values"]["bits"] for o in saved["options"]], [6, 8])
        for option in saved["options"]:
            self.assertIn("readings", option["test"])

    def test_pinned_clock_worker(self):
        pll = self.call("new-block", brief="PLL")
        self.call(
            "study-run",
            block=pll,
            bench="pll",
            values={
                "reference": 40,
                "divider": 145,
                "natural": 200,
                "damping": 0.7,
                "step": 100,
            },
        )
        vco = self.call("new-block", brief="5.8 GHz VCO")
        with patch(
            "harness.studies.simulate",
            return_value={"rows": [[0, 5.7], [1, 5.9]], "readings": {}},
        ):
            study = self.call(
                "study-run",
                block=vco,
                bench="vco",
                values={"target": 5.8, "cap": 497, "tail": 1},
            )
        blocks = [b for b in self.call("system-library") if b["kind"] == "study"]
        version = self.call(
            "system-save",
            goal="Check tuning",
            blocks=blocks,
            links=[self.signal | {"signal": "Tune"}],
        )
        self.assertEqual(self.call("system-list")[0]["id"], version["id"])
        self.call("system-run", id=version["id"])
        deadline = time.monotonic() + 5
        while systems.ACTIVE and time.monotonic() < deadline:
            time.sleep(0.02)
        report = self.call("system-read", id=version["id"])
        self.assertEqual(report["stage"], "Finished")
        self.assertTrue(report["clock"]["covered"])
        source = (
            studio.workspace(("Demo", vco)) / "experiments" / (study["id"] + ".json")
        )
        source.write_text(json.dumps(study | {"rows": []}))
        with self.assertRaisesRegex(ValueError, "changed"):
            systems.artifact(blocks[1])
