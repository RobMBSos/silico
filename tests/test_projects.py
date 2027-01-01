import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import projects, studies, studio


class RouteTests(unittest.TestCase):
    def test_only_installed_rf_bands_are_offered(self):
        available = {"lna10", "lna24", "pa10"}
        for goal in ("LNA at 2.4 GHz", "LNA at 5.8 GHz"):
            message = projects.route(goal, available)["reason"]
            self.assertIn("10 GHz, 24 GHz", message)
            self.assertNotIn("5.8 GHz", message)
        self.assertIn("10 GHz", projects.route("LNA", available)["reason"])
        self.assertNotIn("5.8 GHz", projects.route("PA at 2 GHz", available)["reason"])

    def check_route(self, text, state, bench="", fallback="", available=None):
        if available is None:
            available = set(projects.BENCHES)
        route = projects.route(text, available, fallback)
        self.assertEqual(json.loads(json.dumps(route)), route)
        self.assertEqual((route["state"], route["bench"]), (state, bench), text)
        self.assertIn(route["group"], projects.GROUPS)
        self.assertTrue(route["reason"])
        self.assertTrue(set(route["candidates"]) <= available)
        self.assertLessEqual(len(route["questions"]), 3)
        self.assertEqual(bool(route["questions"]), state != "ready")
        return route["candidates"]

    def test_explicit_circuit_and_follow_up(self):
        for text, expected in [
            ("Analog RF low-noise amp at 5800 MHz for a radar front end", "lna"),
            ("An NMOS LC oscillator at 5,8 GHz", "vco"),
            ("Design a phase-locked loop with 40 MHz reference", "pll"),
            ("Single-pole double-throw antenna switch", "spdt"),
            ("A 16×16 unsigned Verilog multiplier for a GPU", "mul16"),
            ("Mach–Zehnder interferometer at 1550 nm", "mzi"),
            ("WDM4 using MZI stages", "wdm4"),
            ("Improve the tail current", "vco"),
            ("Compare the two options", "vco"),
            ("5.8 GHz VCO with a 100 MHz tuning range", "vco"),
            ("5.8 GHz VCO with tuning bandwidth of 100 MHz", "vco"),
            ("16 by 16 multiplier with a 32 bit product", "mul16"),
            ("Switch from the VCO to an LNA at 5.8 GHz", "lna"),
            ("Compare two options for an OTA in Sky130", "ota"),
            (
                (
                    "Start from a VCO with a small tuning capacitor and compare two bias settings. "
                    "Use the same load for both versions and explain the frequency difference."
                ),
                "vco",
            ),
        ]:
            with self.subTest(text=text):
                self.check_route(text, "ready", expected, fallback="vco")

    def test_a_circuit_named_on_the_way_does_not_take_over(self):
        for text in (
            "Improve phase margin of option B, explain with gm/Id.",
            "Raise the phase margin to 55 degrees (gm/Id, poles), keep the current low",
            "Make the input pair transistors wider",
            "Lower the current mirror mismatch",
            "Reduce the offset with a two-stage amplifier inside",
            "Mejora el margen de fase y explica con gm/Id",
            "Keep the pass device, use the OTA tail current for speed",
        ):
            with self.subTest(text=text):
                self.check_route(text, "ready", "ldo", fallback="ldo")
        for text, bench in (("Improve the comparator offset", "comparator"), ("An NMOS transistor", "mos"), ("Design an op amp with 60 dB", "miller")):
            with self.subTest(text=text):
                self.check_route(text, "ready", bench, fallback="ldo")

    def test_unsupported_goals_do_not_inherit_the_last_test(self):
        for text in [
            "Now design a GPU instead",
            "Switch from VCO to a SAR ADC",
            "A signed 16-bit multiplier",
            "8x8 multiplier",
            "32 by 32 multiplier",
            "8 × 16 multiplier",
            "VCO covering 2.4–6 GHz",
            "VCO at 2.4G",
            "A frequency multiplier",
            "PMOS gm/Id sweep",
            "LNA at 2.4 GHz",
            "Change the target to 2400 MHz",
            "A buck converter",
            "VCO in Sky130",
            "Try a 65 nm process",
            "Folded cascode OTA",
            "OTA in IHP SG13G2",
            "MZI at 1310 nm",
            "8-channel optical demultiplexer",
        ]:
            with self.subTest(text=text):
                self.assertEqual(
                    self.check_route(text, "unsupported", fallback="vco"), []
                )
        self.check_route("LNA", "unsupported", available={"vco"})

    def test_a_name_leaves_out_the_asking_and_the_purpose(self):
        for text, name in (
            (
                "Please design a byte-wide FIFO with an overflow flag for a classroom demonstration",
                "Byte-wide FIFO with an overflow flag",
            ),
            ("Write a UART receiver at 115200 baud", "UART receiver at 115200 baud"),
            ("Quiero hacer un contador de 8 bits para probar", "Contador de 8 bits"),
            ("Design a test chip to try the new pads", "Test chip to try the new pads"),
            ("Do it", "Do it"),
        ):
            with self.subTest(text=text):
                self.assertEqual(projects.short(text), name)

    def test_a_name_keeps_the_second_thing_when_it_fits(self):
        for text, name in (
            (
                "Quiero un radar a 24 GHz que detecte la respiración y el latido de un paciente en la cama, a 1,5 metros",
                "Radar a 24 GHz que detecte la respiración y el latido",
            ),
            ("A circuit that counts the ones of a 32-bit word and is as small as it can be made", "Circuit that counts the ones of a 32-bit word"),
            ("Measure drain current versus gate bias and compare three channel lengths", "Measure drain current versus gate bias"),
            ("We need a sensor that reads the temperature and the humidity of a room every second", "Sensor that reads the temperature and the humidity"),
        ):
            with self.subTest(text=text):
                self.assertEqual(projects.short(text), name)

    def test_words_that_are_not_about_the_design_do_not_start_its_test(self):
        for text in (
            "Milk, eggs, bread, coffee, bananas and rice for Saturday",
            "Comprar leche, huevos, pan y fruta para el sábado",
            "What is the weather in Malaga tomorrow morning please",
            # "it", "this" and "that" are in any long text and say nothing about a circuit.
            "Buy milk and bread, and put it in the fridge when you are back home",
            "Remember that this weekend we visit grandma and we bring the cake again",
        ):
            with self.subTest(text=text):
                route = projects.route(text, set(projects.BENCHES), "pa10")
                self.assertEqual((route["state"], route["bench"], route["candidates"]), ("unclear", "", []))
                self.assertIn("about this design", route["reason"])
                self.assertTrue(route["aside"])
        for text in (
            "go on",
            "Why?",
            "Can we push the phase margin further",
            "Quiero que sea estable y consuma menos en reposo",
            "do it again",
            "why is that?",
            "try the same with less",
            "Please change the resistor at the top to twice what it is now",
            "I think that we should try something else with the second stage here",
            "Please lower the consumption of the whole thing by a lot if you can",
            "Baja el consumo de todo esto a la mitad si se puede, por favor",
        ):
            with self.subTest(text=text):
                self.check_route(text, "ready", "pa10", fallback="pa10")

    def test_two_frequencies_far_apart_are_asked_about(self):
        route = projects.route("PA at 5.8 GHz and 10 GHz, 0 dBm", set(projects.BENCHES))
        self.assertEqual((route["state"], route["candidates"]), ("multiple", ["pa", "pa10"]))
        self.assertIn("5.8 GHz and 10 GHz", route["reason"])
        self.assertIn("both frequencies", route["questions"][0])
        route = projects.route("Design a 1 GHz and 10 GHz power amplifier", set(projects.BENCHES), "pa10")
        self.assertEqual((route["state"], route["candidates"]), ("multiple", ["pa10"]))
        self.assertIn("no local test at 1 GHz", route["reason"])
        # A band, or two numbers inside one band, is one design.
        self.check_route("LNA from 24 to 24.25 GHz", "ready", "lna24")
        self.check_route("An LNA at 5.8 and 5.85 GHz", "ready", "lna")

    def test_open_ended_and_composite_designs(self):
        self.check_route("", "unclear", fallback="vco")
        self.check_route("Can you design a chip?", "unclear", fallback="pll")
        self.assertEqual(self.check_route("digital design", "unclear"), ["mul16", "crc32", "popcount32"])
        self.assertEqual(
            self.check_route("RF front end", "multiple", available={"lna", "pa"}),
            ["lna", "pa"],
        )
        self.assertCountEqual(
            self.check_route(
                "PLL + VCO, 40 MHz reference and 5.8 GHz output", "multiple"
            ),
            ["vco", "pll"],
        )
        self.check_route("Analog and photonic design", "multiple")
        self.assertEqual(self.check_route("LNA and mixer at 2.4 GHz", "multiple"), [])
        self.assertEqual(self.check_route("PLL and VCO in 65 nm", "multiple"), ["pll"])


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        self.call("create", name="Receiver")

    def call(self, op, **kw):
        return studio.api({"op": op, "project": "Receiver", **kw})

    def test_auto_and_manual(self):
        self.assertEqual(self.call("state")["blocks"], [])
        for brief, expected in [
            ("Study a PLL", "pll"),
            ("LNA 5.8 GHz", "lna"),
            ("NMOS gm/Id", "mos"),
            ("Bluetooth LNA at 2.4 GHz", ""),
            ("PMOS transistor", ""),
            ("SAR ADC", ""),
        ]:
            self.assertEqual(projects.classify(brief)[1], expected)
        self.call("create", name="Sandbox")
        self.call("new-block", project="Sandbox", brief="study a PLL")

        def category():
            return next(
                p["category"]
                for p in self.call("state")["catalog"]["items"]
                if p["name"] == "Sandbox"
            )

        self.assertEqual(category(), "Mixed-signal")
        self.call("category", name="Thesis")
        self.call("organize", project="Sandbox", category="Thesis")
        self.call("category", name="Lab", previous="Thesis")
        self.assertEqual(category(), "Lab")
        self.call("organize", project="Sandbox", category=None)
        self.assertEqual(category(), "Mixed-signal")

    def test_shared_library_separate_sources(self):
        a, b = [self.call("new-block", brief="OTA", name=n) for n in ("A", "B")]
        for key in (a, b):
            self.call("bind", key=key, bench="ota")
        self.call(
            "add", block=a, name="targets.md", data=base64.b64encode(b"gain").decode()
        )
        self.assertIn("targets.md", self.call("state", block=b)["files"])
        self.call(
            "import-design",
            block=a,
            task="ota",
            body="* private\n.subckt ota vinp vinn vout vdd vss ibias\n.ends ota",
        )
        for key in (b, ""):
            self.assertNotIn(
                "* private", self.call("read", name="design/", block=key, task="ota")
            )
        with self.assertRaises(ValueError):
            self.call("read", name="design/", block=b, task="mul16")
        with self.assertRaises(ValueError):
            self.call("state", block="../other")
        self.call("create", name="Other")
        with self.assertRaises(ValueError):
            self.call("state", project="Other", block=a)
        with self.assertRaises(ValueError):
            self.call("bind", key=a, bench="mos")

    def test_defaults_are_explicit_and_scoped(self):
        def new(bench):
            key = self.call("new-block", brief=bench)
            self.call("bind", key=key, bench=bench)
            return key

        a = new("ota")
        defaults = {
            "files": ["Method/First principles.md"],
            "limits": [{"metric": "width_mm", "bound": "max", "value": 1}],
        }
        self.call("project-defaults", block=a, **defaults)
        b = new("ota")
        c = new("mul16")
        designs = {b["id"]: b for b in self.call("state")["blocks"]}
        self.assertNotIn("defaults", designs[a])
        self.assertEqual(designs[b]["defaults"], defaults)
        self.assertNotIn("defaults", designs[c])
        with self.assertRaises(ValueError):
            self.call(
                "project-defaults",
                block=a,
                files=[],
                limits=[{"metric": "arbitrary", "bound": "max", "value": 5}],
            )

    def test_legacy_sources_remain_accessible(self):
        self.call(
            "import-design",
            task="ota",
            body="* original circuit\n.subckt ota vinp vinn vout vdd vss ibias\n.ends ota",
        )
        self.assertTrue(self.call("state")["legacy"])
        key = self.call("new-block", brief="OTA")
        self.call("bind", key=key, bench="ota")
        self.call("organize", category="Analog")
        req = {"task": "ota", "name": "design/"}
        self.assertIn("original circuit", self.call("read", **req))
        self.assertNotIn("original circuit", self.call("read", block=key, **req))

    def test_pll(self):
        key = self.call("new-block", brief="2.4 GHz PLL")
        with self.assertRaises(ValueError):
            self.call("study-run", block=key, values={})
        self.call("bind", key=key, bench="pll")
        self.call("expand-pll", key=key)
        self.assertEqual(
            sum(b["parent"] == key for b in self.call("state")["blocks"]), 5
        )
        with self.assertRaises(ValueError):
            self.call("expand-pll", key=key)
        values = {k: v for k, _, v, *_ in studies.PARAMS["pll"]}
        result = self.call("study-run", block=key, values=values)
        self.assertAlmostEqual(result["rows"][0][1], 2400)
        self.assertAlmostEqual(result["rows"][-1][1], 2400.24, places=3)
        self.assertEqual(self.call("study-list", block=key), [result["id"]])
        self.assertEqual(result, self.call("study-read", block=key, id=result["id"]))
        for bad in (False, -2, 3.1, float("nan"), "40"):
            with self.assertRaises(ValueError):
                self.call("study-run", block=key, values=dict(values, divider=bad))
        with self.assertRaises(ValueError):
            self.call("study-read", block=key, id="../test")

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires the EDA image")
    def test_dc(self):
        result = studies.mos(2, 0.13, 0.6)
        self.assertEqual(len(result["rows"]), 241)
        self.assertGreater(result["rows"][-1][1], result["rows"][120][1])
        self.assertGreater(result["rows"][120][2], 0)

    def test_existing_vco_brief_and_failed_first_run(self):
        for brief in ("VCO 5.8GHz", "5,8 GHz voltage-controlled oscillator", "LC-VCO"):
            self.assertEqual(projects.classify(brief)[1], "vco")
        self.assertEqual(projects.classify("ring VCO")[1], "ringosc")
        for brief in ("VCO in 65 nm", "VCO 70GHz", "VCO 2.4 GHz"):
            self.assertEqual(projects.classify(brief)[1], "")
        key = self.call("new-block", brief="Design a 5.8 GHz VCO")
        path = studio.workspace("Receiver") / "workspace.json"
        old = path.read_text().replace('"suggested": "vco"', '"suggested": ""')
        path.write_text(old)
        self.assertEqual(self.call("state")["blocks"][0]["suggested"], "vco")
        for bench in ("pll", "vco"):
            with self.assertRaises(ValueError):
                self.call(
                    "study-run",
                    block=key,
                    bench=bench,
                    values={"target": 5.8, "cap": 0, "tail": 1},
                )
        self.assertEqual(path.read_text(), old)
        with self.assertRaisesRegex(ValueError, "stable oscillation"):
            studies.measure_oscillation(
                [f"{t}e-12 0.00001" for t in range(8000, 12001, 2)]
            )

    def test_first_local_run(self):
        key = self.call("new-block", brief="Study a PLL")
        values = {k: v for k, _, v, *_ in studies.PARAMS["pll"]}
        result = self.call("study-run", block=key, bench="pll", values=values)
        self.assertEqual(self.call("state")["blocks"][0]["bench"], "pll")
        self.assertEqual(self.call("study-list", block=key), [result["id"]])

    def test_reuse_and_select_library_files(self):
        name = "References/source.md"
        self.call("add", project="", name=name, data=base64.b64encode(b"source"))
        self.assertEqual(self.call("copy-library", source="", name=name), name)
        with self.assertRaises(ValueError):
            self.call("copy-library", source="", name=name)
        with self.assertRaises(ValueError):
            self.call("copy-library", source="", name="../source.md")
        keys = [self.call("new-block", brief="OTA") for _ in range(2)]
        for key in keys:
            self.call("bind", key=key, bench="ota")
            self.assertIn(name, self.call("state", block=key)["files"])
        self.call("select-files", block=keys[0], files=[name])
        with self.assertRaises(ValueError):
            self.call("select-files", block=keys[0], files=["missing.md"])
        a, b = self.call("state")["blocks"]
        self.assertEqual(a["selected_files"], [name])
        self.assertNotIn("selected_files", b)
        self.call("select-files", block=keys[0], files=[])
        self.assertEqual(self.call("read", name=name, block=keys[0]), "source")

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires the EDA image")
    def test_vco_sweep(self):
        key = self.call("new-block", brief="VCO 5.8 GHz")
        values = {k: v for k, _, v, *_ in studies.PARAMS["vco"]}
        result = self.call("study-run", block=key, bench="vco", values=values)
        self.assertEqual(len(result["waves"]), 9)
        self.assertEqual(len(result["rows"]), 9)
        self.assertLess(result["rows"][0][1], 5.8)
        self.assertGreater(result["rows"][-1][1], 5.8)
        self.assertTrue(0 < result["estimate"] < 1.2)
        self.assertEqual(self.call("study-read", block=key, id=result["id"]), result)
