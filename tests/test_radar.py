import json
import math
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import asks, assistant, cli, context, mixer, projects, radar, studies, studio


def with_stand_ins(root):
    """A copy of the installed tasks where the 10 GHz amplifiers also stand under the names of the 5.8 GHz ones.

    Those two are private, so a public copy lacks them. With the stand-ins the plan has the same tests everywhere.
    """
    shutil.copy(cli.ROOT / "program.md", root)
    shutil.copytree(cli.ROOT / "tasks", root / "tasks", ignore=shutil.ignore_patterns("lna", "pa", "spdt", "__pycache__"))
    for name in ("lna", "pa"):
        files = context.inputs(root / "tasks/rf" / (name + "10"))
        files[f"design/{name}.spice"] = files.pop(f"design/{name}10.spice")
        del files["design/tune.json"]
        # The plan asks for a noise figure that this fixed test has no limit for.
        files["task.toml"] = files["task.toml"].replace('[[constraints]]\nmetric = "nf_db"\nmax = 3.0\n', "")
        context.materialize({k: v.replace(f"/{name}10.spice", f"/{name}.spice") for k, v in files.items()}, root / "tasks/rf" / name)


class RadarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.checkout = Path(temp.name).resolve()
        with_stand_ins(cls.checkout)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for p in (
            patch.multiple(studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None),
            patch.object(context, "scan", side_effect=context.check_text),
            patch.object(cli, "ROOT", self.checkout),
            patch.object(radar, "INSTALLED", radar.INSTALLED | {"lna", "pa"}),
        ):
            p.start()
            self.addCleanup(p.stop)
        studio.initialize()

    def test_a_public_install_starts_where_all_four_blocks_can_be_tested(self):
        with patch.object(radar, "INSTALLED", {"lna10", "lna24", "pa10"}):
            found = radar.understand("heartbeat radar")
            self.assertEqual((found["specs"]["ghz"], found["said"]), (10, []))
            self.assertIn("10 GHz", radar.starting_specs()[0][-1])
            self.assertNotIn("5.8", radar.starting_specs()[0][-1])
            self.assertEqual(radar.understand("5.8 GHz heartbeat radar")["specs"]["ghz"], 5.8)
            self.assertFalse(radar.available("lna", 5.8))

    def test_plain_requests(self):
        for text in (
            "we need a radar for biomedical purposes and detect lung hearth movement",
            "Necesito un radar que detecte la respiración y el corazón",
            "Doppler sensor for vital signs",
        ):
            found = radar.understand(text)
            self.assertEqual((found["specs"]["ghz"], found["said"]), (5.8, []))
        found = radar.understand("a 10GHz heart radar at 50 cm")
        self.assertEqual((found["specs"]["ghz"], found["specs"]["range_m"]), (10, 0.5))
        self.assertEqual(found["said"], ["ghz", "range_m"])
        self.assertEqual(radar.understand("radar cardíaco a 1,5 metros")["specs"]["range_m"], 1.5)  # fmt: skip
        for text in ("a car radar at 77 GHz", "heart rate chip", "5.8 GHz LNA"):
            self.assertIsNone(radar.understand(text))

    def test_every_number_of_a_request_is_used_or_named(self):
        read = radar.understand
        found = read("10 GHz heartbeat radar at 2 m, 0.1 mm chest motion, accuracy 2 bpm")
        kept = {k: found["specs"][k] for k in found["said"]}
        self.assertEqual(kept, {"ghz": 10, "range_m": 2, "heart_mm": 0.1, "bpm_error": 2})
        # "Chest" does not say whose motion it is, so the page asks to check it.
        self.assertEqual((found["unsure"], found["ignored"]), (["heart_mm"], []))
        found = read("radar para el corazón con error máximo de 2 lpm")
        self.assertEqual(found["specs"]["bpm_error"], 2)
        # A minus sign is part of the number, and a hyphen before the unit is not.
        self.assertEqual(read("heart radar at -10 GHz")["refused"], {"ghz": -10})
        self.assertEqual(read("5.9-GHz heart radar")["specs"]["ghz"], 5.9)
        found = read("heart radar, breathing 8 mm, heart 0.2 mm, 60-100 bpm, 20 mW")
        self.assertEqual((found["specs"]["lung_mm"], found["specs"]["heart_mm"]), (8, 0.2))
        self.assertEqual(found["ignored"], ["60-100 bpm", "20 mw"])
        self.assertTrue(read("radar de 10 GHz para medir las pulsaciones"))

    def test_a_number_goes_with_the_word_that_says_what_it_is_for(self):
        for text, kept in (
            ("heart radar, 2 GHz bandwidth at 24 GHz", {"ghz": 24}),
            ("heart radar, 40 MHz reference clock at 24 GHz", {"ghz": 24}),
            ("heart radar, BW 2 GHz at 24 GHz", {"ghz": 24}),
            ("heart radar at 24 GHz, bandwidth 2 GHz", {"ghz": 24}),
            ("heart radar 24 GHz sampling 2 MHz", {"ghz": 24}),
            ("heart radar at 24 GHz sampling rate 2 GHz", {"ghz": 24}),
            ("heart radar at 24 GHz sampling frequency of 2 MHz", {"ghz": 24}),
            ("heart radar sampling rate 2 GHz at 24 GHz", {"ghz": 24}),
            ("heart radar at 24 GHz sampling rate 100 Hz", {"ghz": 24}),
            ("heart radar at 24 GHz sampling frequency of 2 kHz", {"ghz": 24}),
            ("heart radar at 24 GHz clock accuracy 2 ppm", {"ghz": 24}),
            ("heart radar at 24 GHz sampling the chest", {"ghz": 24}),
            ("heart radar with 2 GHz bandwidth", {}),
            ("heart radar at 24 GHz sampling rate 100 samples per second", {"ghz": 24}),
            ("heart radar, 40 MHz reference clock accuracy 2 ppm, 24 GHz", {"ghz": 24}),
            ("heart radar with a 40 MHz reference clock source at 24 GHz", {"ghz": 24}),
            ("heart radar 2 GHz sweep bandwidth 24 GHz carrier", {"ghz": 24}),
            # Only the heart rate has a limit in this plan: not a crystal and not the breathing.
            ("heart radar crystal accuracy ±2 ppm", {}),
            ("heart radar breathing error ±2 bpm", {}),
            ("heart radar error ±2 bpm", {"bpm_error": 2}),
            ("radar de corazón error ±2 ppm", {"bpm_error": 2}),
            ("heart radar 8 mm breathing 0.3 mm heart", {"lung_mm": 8, "heart_mm": 0.3}),
            ("radar for vital signs heart motion 0.2 mm breathing 8 mm", {"lung_mm": 8, "heart_mm": 0.2}),
            ("heart radar chest displacement 6 mm", {"lung_mm": 6}),
            # A sign gives the word to the number after it. A distance takes no word from its neighbour.
            ("heart radar at 24 GHz BW=2 GHz", {"ghz": 24}),
            ("heart radar 24 GHz BW: 2 GHz", {"ghz": 24}),
            ("heart radar at 2 m breathing error ±2 bpm", {"range_m": 2}),
            ("radar cardíaco a 1 m error de respiración ±2 lpm", {"range_m": 1}),
            ("heart radar at 2 m breathing 8 mm heart 0.2 mm", {"range_m": 2, "lung_mm": 8, "heart_mm": 0.2}),
            ("radar para respiración con latido de 0,2 mm y respiración de 8 mm", {"lung_mm": 8, "heart_mm": 0.2}),
        ):
            found = radar.understand(text)
            self.assertEqual({k: found["specs"][k] for k in found["said"]}, kept, text)
            self.assertEqual(found["refused"], {}, text)

    def test_budget(self):
        specs = {row[0]: row[3] for row in radar.SPECS}
        level = radar.budget(specs, radar.limits())
        # Radar equation by hand: 0 dBm, 6 dBi twice, 51.7 mm, 0.3 m², 1 m.
        self.assertAlmostEqual(level["echo_dbm"], -51.94, 1)
        self.assertAlmostEqual(level["heart_rad"], 4 * math.pi * 0.15 / 51.688, 4)
        far = radar.budget({**specs, "range_m": 2.0}, radar.limits())
        self.assertAlmostEqual(level["echo_dbm"] - far["echo_dbm"], 40 * math.log10(2))
        shares = radar.heart_margin(specs, radar.limits())["share"]
        self.assertAlmostEqual(sum(shares.values()), 1)

    def test_signal_tools(self):
        wave = [math.cos(math.tau * 32 * n / radar.POINTS) for n in range(radar.POINTS)]
        size = radar.spectrum(wave)
        self.assertAlmostEqual(radar.peak(size, 0.3, 2), 32 * radar.RATE / radar.POINTS, 3)  # fmt: skip
        turns = [k / 7 for k in range(40)]
        x, y = radar.centre([3 + math.cos(t) for t in turns], [4 + math.sin(t) for t in turns])  # fmt: skip
        self.assertAlmostEqual(x, 3)
        self.assertAlmostEqual(y, 4)
        import random

        noise = radar.coloured(random.Random(1), lambda f: 2.0)
        power = sum(v * v for v in noise) / len(noise)
        self.assertAlmostEqual(power / (2.0 * radar.RATE / 2), 1, 1)

    def test_people(self):
        specs = {row[0]: row[3] for row in radar.SPECS}
        good = radar.simulate(specs, radar.limits(), people=20)
        self.assertEqual(good, radar.simulate(specs, radar.limits(), people=20))
        self.assertGreaterEqual(good["pulse_right"], 16)
        self.assertEqual(good["breath_right"], 20)
        # A receiver drowned in noise must fail: the test can say no.
        deaf = {**radar.limits(), "pa.pout_dbm": -80.0}
        self.assertLess(radar.simulate(specs, deaf, people=20)["pulse_right"], 10)
        # A signal below one step of the converter is a lost person, not a stopped test.
        far = {**specs, "ghz": 24.1, "range_m": 5.0, "isolation_db": 10.0}
        lost = radar.simulate(far, radar.limits(), people=20)
        self.assertEqual(len(lost["rows"]), 20)
        self.assertGreater(lost["lost"], 0)
        self.assertEqual(sum(r["pulse_read"] is None for r in lost["rows"]), lost["lost"])  # fmt: skip

    def test_a_number_out_of_range_is_reported(self):
        found = radar.understand("77 GHz radar for heartbeat at 7 m")
        self.assertEqual(found["refused"], {"ghz": 77.0, "range_m": 7.0})
        self.assertEqual((found["specs"]["ghz"], found["said"]), (5.8, []))

    def test_the_linked_design_is_the_one_that_counts(self):
        entry = lambda block, gain: {
            "block": block, "bench": "lna", "status": "Passed", "name": block,
            "readings": {"s21_db": gain},
        }  # fmt: skip
        power = {"block": "p", "bench": "pa", "status": "Passed", "name": "p", "readings": {"pout_dbm": 3.0, "pdc_mw": 2.0}}  # fmt: skip
        library = {"a": entry("one", 16.0), "b": entry("two", 18.0), "c": power}
        with patch("harness.systems.library", lambda project: library if project else {}):  # fmt: skip
            self.assertEqual(radar.measured("P", 5.8)["lna"]["readings"]["s21_db"], 16.0)  # fmt: skip
            found = radar.measured("P", 5.8, {"lna": "two"})
            self.assertEqual(found["lna"]["readings"]["s21_db"], 18.0)
            self.assertEqual(found["pa"]["readings"]["pout_dbm"], 3.0)
            # The power test has one tone, at 5.8 GHz.
            self.assertNotIn("pa", radar.measured("P", 5.875))

    def test_plan_of_a_project(self):
        studio.api({"op": "create", "name": "Heart"})
        call = lambda op, **kw: studio.api({"op": op, "project": "Heart", **kw})
        self.assertIsNone(call("plan-read"))
        self.assertTrue(call("plan-hint", text="heart radar"))
        with self.assertRaises(ValueError):
            call("plan-make", goal="a 5.8 GHz LNA")
        view = call("plan-make", goal="a radar that sees the heart at 1 m")
        self.assertTrue(call("state")["plan"])
        self.assertEqual([b["key"] for b in view["blocks"]], [b[0] for b in radar.BLOCKS])  # fmt: skip
        numbers = {s["key"]: s["value"] for s in view["specs"]}
        for bad in ({}, {**numbers, "ghz": 500}, {**numbers, "ghz": "5.8"}):
            with self.assertRaises(ValueError):
                call("plan-save", specs=bad)
        with patch.object(radar, "PEOPLE", 4):
            test = call("plan-run")
        self.assertFalse(test["stale"])
        self.assertEqual(set(test["test"]), {"digest", "when", "ghz", "sources", "bpm_error", "who", "limits", "used", "ideal"})
        # New numbers make the old result stale, and neither band covers 8 GHz.
        view = call("plan-save", specs={**numbers, "ghz": 8})
        self.assertTrue(view["stale"])
        # The amplifiers and the converters work at baseband, so their tests fit any carrier.
        self.assertEqual([b["bench"] for b in view["blocks"]], ["", "", "", "", "baseband", "adc"])
        call("plan-save", specs=numbers)
        for block, bench in (("lna", "lna"), ("vco", "vco"), ("mixer", "mixer")):
            made = call("plan-block", block=block)
            self.assertIn("5.8 GHz", made["prompt"])
            self.assertEqual(made["block"], call("plan-block", block=block)["block"])
            saved = projects.block(projects.read(studio.workspace("Heart")), made["block"])  # fmt: skip
            self.assertEqual(saved["suggested"], bench)
        with self.assertRaises(ValueError):
            call("plan-block", block="antenna")
        # A number saved while the test runs stays, and the test says that it used the one before.
        real, asked = radar.simulate, []

        def slow(*args, **more):
            if not asked:
                asked.append(call("plan-save", specs={**numbers, "ghz": 5.9}))
            return real(*args, **more)

        with patch.object(radar, "PEOPLE", 4), patch.object(radar, "simulate", slow):
            view = call("plan-run")
        self.assertEqual(({s["key"]: s["value"] for s in view["specs"]}["ghz"], view["stale"]), (5.9, True))
        call("plan-save", specs=numbers)
        # A test asked for with numbers that changed since is refused.
        with self.assertRaises(ValueError):
            call("plan-run", digest="old")
        # The limits of the plan that its fixed test lacks go into that test.
        amp = call("plan-block", block="lna")["block"]
        task = studio.tasks()["lna"]
        rules = radar.demands(studio.workspace("Heart"), amp, task)
        self.assertEqual(rules, [{"metric": "nf_db", "bound": "max", "value": 3.0}])
        self.assertEqual(radar.demands(studio.workspace("Heart"), "", task), [])
        run = {"task": "lna", "limits": [], "files": [], "agents": "local-check", "iters": 0}
        held, config, *_ = studio.prepare(run, ("Heart", amp))
        self.assertIn({"metric": "nf_db", "max": 3.0}, held["constraints"])
        self.assertIn('metric = "nf_db"\nmax = 3.0', config)
        # Another frequency starts another design and keeps the first.
        view = call("plan-save", specs={**numbers, "ghz": 10})
        block = next(b for b in view["blocks"] if b["key"] == "lna")
        self.assertEqual((block["design"], block["other_ghz"]), (amp, 5.8))
        other = call("plan-block", block="lna")
        self.assertNotEqual(other["block"], amp)
        self.assertIn("10 GHz", other["prompt"])
        names = {b["id"]: b["name"] for b in call("state")["blocks"]}
        self.assertEqual(names[other["block"]], "Low-noise amplifier · 10 GHz")
        self.assertIn(amp, names)
        # The project list says that there is a plan, and each design says how far it got.
        found = projects.catalog(studio.HOME)
        item = next(p for p in found["items"] if p["name"] == "Heart")
        self.assertTrue(item["plan"])
        steps = call("project-stages")
        self.assertEqual(set(steps), {b["id"] for b in call("state")["blocks"]})
        with self.assertRaises(ValueError):
            studio.api({"op": "project-stages"})

    def project(self, block):
        """A radar project with one design started from its plan, and a way to save tests in it."""
        studio.api({"op": "create", "name": "Heart"})
        call = lambda op, **kw: studio.api({"op": op, "project": "Heart", **kw})
        call("plan-make", goal="Heart radar at 5.8 GHz")
        design = call("plan-block", block=block)["block"]
        root = studio.workspace(("Heart", design))
        (root / "assistant").mkdir(exist_ok=True)

        def save(n, *options, stage="Complete"):
            key = f"20261216-10000{n}-aaaaaaaa"
            report = {"id": key, "name": "codex", "bench": block, "prompt": "Make it", "stage": stage}
            options = [{"name": "V", "reason": "", "blocks": [], **o} for o in options]
            context.save(root / "assistant" / f"{key}.json", json.dumps(report | {"options": options}))
            return key

        return call, design, save

    def sweep(self, cap, low, high, dbc):
        rows = [[i * 0.15, low + (high - low) * i / 8, 1.0] for i in range(9)]
        readings = {"Minimum (GHz)": low, "Maximum (GHz)": high, studies.NOISE: dbc}
        values = {"target": 5.8, "cap": cap, "tail": 1.0}
        return {"values": values, "result": {"rows": rows}, "test": {"readings": readings}}

    def test_the_plan_uses_an_amplifier_and_a_converter_that_pass(self):
        from harness import adc, baseband

        def amp(width, slow, gain):
            readings = {baseband.NF: 11.0, baseband.SLOW: slow, baseband.GAIN: gain, baseband.NOISE: 1700, baseband.POWER: 0.5}
            return {"values": {"width": width, "length": 1, "tail": 400, "load": 2}, "test": {"readings": readings}}

        call, design, save = self.project("baseband")
        block = lambda view, key: next(b for b in view["blocks"] if b["key"] == key)
        self.assertEqual(projects.block(projects.read(studio.workspace("Heart")), design)["suggested"], "baseband")
        # A version short of gain is not used: the plan keeps the amplifiers at their limits.
        save(1, amp(400, 59.0, 9.0), amp(500, 58.0, 10.0))
        view = call("plan-read")
        self.assertEqual((block(view, "baseband")["source"], view["used"]["baseband.bb_nf1_db"]), (None, 70.0))
        quiet = view["levels"]["flicker"]
        save(2, amp(400, 59.0, 14.0), amp(800, 56.0, 14.5))
        view = call("plan-read")
        self.assertEqual(block(view, "baseband")["source"]["version"]["width"], 800)
        self.assertEqual([view["used"][f"baseband.{k}"] for k in ("bb_nf_db", "bb_nf1_db", "bb_gain_db")], [11.0, 56.0, 14.5])
        self.assertEqual([r["met"] for r in block(view, "baseband")["rows"]], [True, True, True])
        # 14 dB less noise at 1 Hz than the limit, so the slow noise of the receiver falls.
        self.assertLess(view["levels"]["flicker"], quiet / 10)
        # The converter of the same plan, read by its own page.
        other = call("plan-block", block="adc")["block"]
        self.assertEqual(projects.block(projects.read(studio.workspace("Heart")), other)["suggested"], "adc")
        root = studio.workspace(("Heart", other))
        (root / "assistant").mkdir(exist_ok=True)
        readings = {adc.BITS: 12.4, adc.LINE: 1, adc.SLOW: 20, adc.ONCE: 20, adc.STEP: 24, adc.CLOCK: 16, adc.POWER: 0.1}
        option = {"name": "V", "reason": "", "blocks": [], "values": {"pair": 400, "length": 1, "load": 10, "bits": 14}, "test": {"readings": readings}}
        report = {"id": "20261216-100009-aaaaaaaa", "name": "local-check", "bench": "adc", "prompt": "Make it", "stage": "Complete"}
        context.save(root / "assistant" / f"{report['id']}.json", json.dumps(report | {"options": [option, option | {"values": option["values"] | {"pair": 300}}]}))
        view = call("plan-read")
        self.assertEqual((view["used"]["adc.bits"], block(view, "adc")["source"]["version"]["bits"]), (12.4, 14))

    def test_the_plan_takes_the_version_that_the_design_page_names(self):
        call, design, save = self.project("vco")
        save(1, self.sweep(500, 5.7, 5.9, -85), self.sweep(505, 5.7, 5.9, -95))
        block = lambda view: next(b for b in view["blocks"] if b["key"] == "vco")
        view = call("plan-read")
        self.assertEqual((block(view)["source"]["version"]["cap"], view["used"]["vco.noise_dbc"]), (505, -95))
        with patch.object(radar, "simulate", return_value={}):
            view = call("plan-run")
        self.assertFalse(view["stale"])
        kept = view["test"]["sources"]["vco"]["noise_dbc"]
        self.assertEqual((kept["version"]["cap"], kept["option"], kept["block"]), (505, 1, design))
        # The same numbers from another version: the test says which one it used and is not current.
        save(2, self.sweep(511, 5.68, 5.92, -95), self.sweep(400, 6.4, 6.6, -95))
        view = call("plan-read")
        self.assertEqual((block(view)["source"]["version"]["cap"], view["stale"]), (511, True))
        self.assertEqual(view["test"]["sources"]["vco"]["noise_dbc"]["version"]["cap"], 505)
        # A run that stopped half way measured this one all the same, and it can also be used in a system.
        half = save(3, self.sweep(520, 5.65, 5.95, -110), {"values": {"target": 5.8, "cap": 1, "tail": 1}}, stage="Incomplete")
        told = call("story", block=design)
        self.assertEqual((told["best"]["report"], told["best"]["readings"]["noise_dbc"]), (half, -110))
        self.assertEqual(call("plan-read")["used"]["vco.noise_dbc"], -110)
        from harness import systems

        found = [e for e in systems.library("Heart").values() if e["id"] == half]
        self.assertEqual([(e["kind"], e["status"]) for e in found], [("A", "Simulated")])
        # The range also holds 5.85 GHz. The noise was not simulated there.
        specs = {row["key"]: row["value"] for row in view["specs"]}
        view = call("plan-save", specs={**specs, "ghz": 5.85})
        self.assertEqual((block(view)["source"]["version"]["cap"], view["used"]["vco.noise_dbc"]), (520, -80))

    def test_the_limits_in_use_choose_the_amplifier_of_the_plan(self):
        call, design, save = self.project("lna")

        def amp(gate, gain, noise, least):
            values = {"gate": gate, "source": 0.15, "drain": 2.5, "input_w": 160, "cascode_w": 160}
            readings = {"s21_db": gain, "nf_db": noise, "pdc_mw": 1.5}
            limits = {"s21_db": {"min": least}, "nf_db": {"max": 3}}
            return {"values": values, "source": "* lna", "evaluation": {"limits": limits},
                    "test": {"readings": readings, "passed": gain >= least, "failed": []}}  # fmt: skip

        old = save(1, amp(3, 16, 1.5, 18), amp(4, 17, 2.4, 18))
        self.assertEqual(call("plan-read")["used"]["lna.nf_db"], 3.0)
        # With a lower limit the first version passes, and it is still the quietest one.
        save(2, amp(5, 16, 2.8, 15), amp(6, 16, 2.9, 15))
        view, told = call("plan-read"), call("story", block=design)
        self.assertEqual((told["best"]["values"]["gate"], view["used"]["lna.nf_db"]), (3, 1.5))
        from harness import systems

        status = {(e["id"], e["kind"]): e["status"] for e in systems.library("Heart").values()}
        self.assertEqual(status[old, "A"], "Passed")
        # A run still on its way waits: the plan and the library use the same finished tests.
        late = save(3, amp(7, 17, 1.1, 15), {"values": {}}, stage="Testing option 2 of 2")
        with patch.dict(assistant.ACTIVE, {studio.workspace(("Heart", design)): (late, None)}):
            self.assertEqual(call("plan-read")["used"]["lna.nf_db"], 1.5)
        self.assertEqual(call("plan-read")["used"]["lna.nf_db"], 1.1)
        # Another circuit whose test gave no numbers: the results of the old one do not stand in for it.
        broken = [amp(g, 0, 0, 19) | {"source": "* another lna"} for g in (8, 9)]
        for option in broken:
            option["test"] = {"error": "evaluator exited with status 1"}
        save(4, *broken)
        self.assertEqual(call("plan-read")["sources"]["lna"]["nf_db"], {"from": "limit"})

    def test_a_test_of_the_plan_names_the_circuit_too(self):
        call, _, save = self.project("vco")
        with patch.object(radar, "simulate", return_value={}):
            self.assertFalse(call("plan-run")["stale"])
            # Measured at exactly the limit: the number is the same and where it comes from is not.
            save(1, self.sweep(500, 5.7, 5.9, -80.0), self.sweep(505, 5.7, 5.9, -79))
            self.assertTrue(call("plan-read")["stale"])
        old = {"lna": {"nf_db": {"from": "project", "block": "a", "run": "1", "version": {"gate": 3}, "circuit": "x"}}}
        new = lambda **kw: {"lna": {"nf_db": {**old["lna"]["nf_db"], **kw}}}
        self.assertFalse(radar.replaced({"sources": old}, new(run="2")))
        self.assertTrue(radar.replaced({"sources": old}, new(circuit="y")))

    def test_numbers_that_are_not_for_this_radar(self):
        def said(text):
            found = radar.understand("heart radar" + text)
            return {k: found["specs"][k] for k in found["said"]}, found["ignored"], found["refused"]

        self.assertEqual(said(", bandwidth 2 GHz at 24 GHz")[:2], ({"ghz": 24.0}, ["2 ghz"]))
        self.assertEqual(said(" at 24 GHz, bandwidth 2 GHz")[:2], ({"ghz": 24.0}, ["2 ghz"]))
        self.assertEqual(said(" at 24 GHz with 2 GHz bandwidth")[:2], ({"ghz": 24.0}, ["2 ghz"]))
        self.assertEqual(said(", ±2 ppm accuracy")[:2], ({}, ["±2 ppm"]))
        self.assertEqual(said(" at 24 GHz; breathing error ±2 bpm")[:2], ({"ghz": 24.0}, ["±2 bpm"]))
        self.assertEqual(said(", heart rate within 3 bpm")[0], {"bpm_error": 3.0})
        # A number too large to write down never reaches the saved plan.
        self.assertEqual(said(" at " + "9" * 350 + " MHz")[2], {})

    def test_a_design_of_another_project_is_offered_and_copied(self):
        for name in ("Heart", "Amplifier"):
            studio.api({"op": "create", "name": name})
        call = lambda op, **kw: studio.api({"op": op, "project": "Heart", **kw})
        call("plan-make", goal="Heart radar at 5.8 GHz")
        made = studio.api({"op": "new-block", "project": "Amplifier", "brief": "A 5.8 GHz LNA", "choice": "lna"})
        self.assertEqual(call("plan-elsewhere"), [])
        good = {"readings": {"s21_db": 20.0, "nf_db": 2.0}, "version": {"R": 1}, "circuit": "", "run": "r", "option": "a", "usable": True}
        passing = lambda project, design, block, linked, ghz: {**good, "usable": ghz == 5.8}
        with patch.object(radar, "recommended", passing):
            (offer,) = call("plan-elsewhere")
            self.assertEqual((offer["block"], offer["project"], offer["id"]), ("lna", "Amplifier", made))
            for wrong in ({"block": "pa"}, {"from": "Nobody"}, {"id": "0" * 16}):
                with self.assertRaises(ValueError):
                    call("plan-take", **{"block": "lna", "from": "Amplifier", "id": made, **wrong})
            call("plan-take", **{"block": "lna", "from": "Amplifier", "id": made})
            # A second press uses the copy that is there.
            view = call("plan-take", **{"block": "lna", "from": "Amplifier", "id": made})
        self.assertEqual(next(b["design"] for b in view["blocks"] if b["key"] == "lna"), made)
        self.assertEqual([b["id"] for b in projects.read(studio.workspace("Heart"))["blocks"]], [made])
        self.assertEqual([b["id"] for b in projects.read(studio.workspace("Amplifier"))["blocks"]], [made])

    def test_a_plan_for_a_baby_tests_babies(self):
        read = lambda text: radar.understand(text)["who"]
        self.assertEqual(read("A radar that reads the heartbeat of a sleeping baby"), "infant")
        self.assertEqual(read("Radar para el latido de un recién nacido"), "infant")
        self.assertEqual(read("A radar that reads the heartbeat of a driver"), "adult")
        studio.api({"op": "create", "name": "Cot"})
        call = lambda op, **kw: studio.api({"op": op, "project": "Cot", **kw})
        view = call("plan-make", goal="Heartbeat radar for a newborn at 5.8 GHz")
        self.assertEqual((view["who"], view["who_said"]), ("infant", True))
        # The motions and the echo were measured on adults: the page asks to check them.
        self.assertEqual([s["key"] for s in view["specs"] if s["grown"]], ["heart_mm", "lung_mm", "rcs_m2"])
        baby = next(p for p in view["persons"] if p["key"] == "infant")
        self.assertEqual((baby["breath"], baby["pulse"]), ([30, 60], [100, 160]))
        tested = call("plan-run")
        self.assertEqual(tested["test"]["who"], "infant")
        rows = tested["test"]["used"]["rows"]
        self.assertTrue(all(100 <= r["pulse"] <= 161 and 29 <= r["breath"] <= 61 for r in rows))
        self.assertFalse(tested["stale"])
        with self.assertRaises(ValueError):
            call("plan-who", who="horse")
        # Another person is another test: the saved one is stale, and the choice is no longer from the request.
        adult = call("plan-who", who="adult")
        self.assertEqual((adult["who"], adult["who_said"], adult["stale"]), ("adult", False, True))
        self.assertFalse(any(s["grown"] for s in adult["specs"]))

    def test_simulated_babies_are_read_at_their_own_rates(self):
        specs = {key: start for key, _, _, start, *_ in radar.SPECS}
        small = {**specs, "lung_mm": 3.0}
        babies = radar.simulate(small, radar.limits(), people=20, who="infant")
        self.assertGreaterEqual(babies["pulse_right"], 17)
        self.assertEqual(babies["breath_right"], 20)
        # Read as adults, the same babies come out wrong: their rates are outside the bands searched.
        rng, level = random.Random(1), radar.budget(small, radar.limits())
        fast = radar.chest(rng, small, "infant")
        phase = radar.unwrapped(*radar.receive(rng, small, radar.limits(), level, fast["place"]))
        self.assertLess(radar.rates(phase)[1], 133)
        self.assertAlmostEqual(radar.rates(phase, "infant")[1], fast["pulse"], delta=5)

    def test_the_plan_uses_a_circuit_that_a_model_changed_once_it_passes(self):
        call, design, _ = self.project("pa")
        remade = {"job": "20261217-100000-abcdab", "tried": 3, "kept": True, "leads": True, "passed": True, "readings": {"pout_dbm": 0.1, "pdc_mw": 2.9}}
        told = {"bench": "pa", "best": None, "state": "reached", "circuit": "c", "remade": remade}
        block = lambda view: next(b for b in view["blocks"] if b["key"] == "pa")
        with patch("harness.story.of", return_value=told):
            view = call("plan-read")
            self.assertEqual(block(view)["source"], {"name": "Power amplifier", "example": False, "block": design, "version": None, "changed": True})
            self.assertEqual([r["measured"] for r in block(view)["rows"]], [0.1, 2.9])
            self.assertEqual(view["sources"]["pa"]["pout_dbm"]["option"], "model")
        # While it still misses a limit, the plan keeps the block at its limits.
        with patch("harness.story.of", return_value={**told, "state": "short"}):
            self.assertIsNone(block(call("plan-read"))["source"])

    def test_an_oscillator_of_another_project_is_offered_with_its_range(self):
        for name in ("Heart", "Carrier"):
            studio.api({"op": "create", "name": name})
        studio.api({"op": "plan-make", "project": "Heart", "goal": "Heart radar at 5.8 GHz"})
        studio.api({"op": "new-block", "project": "Carrier", "brief": "A 5.8 GHz oscillator", "choice": "vco"})
        tuned = {"Minimum (GHz)": 5.69, "Maximum (GHz)": 5.9}
        have = lambda *_: {"readings": tuned, "version": {"cap": 1}, "circuit": "", "run": "r", "option": 1, "usable": True}
        with patch.object(radar, "recommended", have):
            (offer,) = studio.api({"op": "plan-elsewhere", "project": "Heart"})
        # Its noise was never read at this carrier, so the offer says so and still shows what is known.
        self.assertEqual((offer["rows"], offer["tunes"], offer["open"]), ([], [5.69, 5.9], ["Phase noise at 100 kHz offset"]))

    def test_mixer_study_replaces_both_limits_only_at_its_carrier(self):
        studio.api({"op": "create", "name": "Heart"})
        call = lambda op, **kw: studio.api({"op": op, "project": "Heart", **kw})
        plan = call("plan-make", goal="Heart radar at 5.8 GHz")
        made = call("plan-block", block="mixer")
        self.assertIn("8 dB", made["prompt"])
        self.assertIn("100 kHz", made["prompt"])
        self.assertEqual(call("design-route", **made)["bench"], "mixer")
        values = {k: v for k, _, v, *_ in studies.PARAMS["mixer"]}
        readings = {mixer.LOSS: 3.2, mixer.CORNER: 1.5}
        with patch.object(studies, "mixer", return_value={"readings": readings}):
            call("study-run", block=made["block"], bench="mixer", values=values)
        told = call("story", block=made["block"])
        self.assertEqual((told["state"], told["best"]["option"]), ("reached", None))
        with patch.object(radar, "simulate", return_value={}) as simulate:
            run = call("plan-run")
        self.assertEqual(simulate.call_args_list[1].args[1], run["used"])
        self.assertEqual(run["used"]["mixer.loss_db"], 3.2)
        self.assertEqual(run["used"]["mixer.corner_khz"], 1.5)
        self.assertEqual(run["test"]["sources"]["mixer"]["corner_khz"]["from"], "project")
        specs = {row["key"]: row["value"] for row in plan["specs"]}
        changed = call("plan-save", specs={**specs, "ghz": 5.875})
        block = next(b for b in changed["blocks"] if b["key"] == "mixer")
        self.assertEqual((block["bench"], block["source"], block["other_ghz"]), ("", None, 5.8))
        self.assertEqual(changed["used"]["mixer.corner_khz"], 100)
        self.assertTrue(changed["stale"])

    def test_the_numbers_of_the_plan_can_be_repeated_by_hand(self):
        specs = {k: start for k, _, _, start, *_ in radar.SPECS} | {"ghz": 10.0}
        lines = dict(radar.working(specs, radar.limits()))
        self.assertIn("= -56.67 dBm", lines["Echo at the antenna"])
        # 0.3 mm from peak to peak is 0.15 mm to each side: 720° × 0.15 / 29.98.
        self.assertIn("± 3.602°", lines["Heartbeat turns the phase by"])
        self.assertIn("= 37.19 dB", lines["Heartbeat above the noise"])
        self.assertAlmostEqual(radar.heart_margin(specs, radar.limits())["snr_db"], 37.19, 2)

    def test_a_distance_in_words(self):
        for text, metres in (("a un metro", 1), ("at half a meter", 0.5), ("a dos metros", 2)):
            found = radar.understand("radar de 10 GHz para el latido " + text)
            self.assertEqual((found["specs"]["range_m"], found["said"], found["ignored"]), (metres, ["ghz", "range_m"], []))

    def test_the_request_of_a_block_in_spanish_asks_the_same(self):
        specs = {k: start for k, _, _, start, *_ in radar.SPECS} | {"ghz": 10.0}
        same = lambda text, bench: {(r["metric"], r["bound"], r["value"]) for r in asks.rows(bench, text)[0]}  # noqa: E731
        for block, *_ in radar.BLOCKS:
            english, spanish = radar.brief(block, specs), radar.brief(block, specs, "es")
            self.assertTrue(spanish.startswith("Diseña "), spanish)
            self.assertNotRegex(spanish, r"Design|Limits|at most|at least")
            bench = radar.bench_for(block, 10.0)
            if bench in asks.MEASURES:
                self.assertEqual(same(english, bench), same(spanish, bench))
                self.assertEqual(projects.route(spanish, studio.tasks())["bench"], bench)
            elif bench in studies.JUDGED:
                # A limit in kHz or a band in Hz is not a second carrier, in either language.
                for text in (english, spanish):
                    self.assertEqual(projects.classify(text)[1], bench, text)

    def test_a_test_can_ask_for_more_than_the_plan(self):
        self.assertEqual(radar.stricter("lna24", radar.asked_of("lna", 24.0)).get("s21_db"), 18)
        self.assertEqual(radar.stricter("", radar.asked_of("adc", 24.0)), {})

    def test_measured_blocks_replace_limits(self):
        studio.api({"op": "create", "name": "Heart"})
        entry = {
            "bench": "lna",
            "status": "Verified build",
            "name": "LNA",
            "block": "",
            "readings": {"s21_db": 17.0, "nf_db": 4.0, "pdc_mw": 1.5},
        }
        from harness import systems

        with patch.object(systems, "library", side_effect=lambda p: {} if p else {"a": entry}):  # fmt: skip
            plan = {"specs": radar.understand("heart radar")["specs"], "goal": "x", "said": [], "designs": {}}  # fmt: skip
            view = radar.view("Heart", plan)
            row = next(b for b in view["blocks"] if b["key"] == "lna")
            self.assertEqual([r["met"] for r in row["rows"]], [True, False, True])
            self.assertEqual(view["used"]["lna.nf_db"], 4.0)
            self.assertTrue(all(r["test_limit"] is None or r["test_limit"] != r["limit"] for r in row["rows"]))
            self.assertTrue(row["source"]["example"])
            plan["specs"] = {**plan["specs"], "ghz": 10.0}
            self.assertFalse(any(b["source"] for b in radar.view("Heart", plan)["blocks"]))  # fmt: skip


if __name__ == "__main__":
    unittest.main()
