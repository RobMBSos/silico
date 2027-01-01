import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import bench_stats, projects, studio, workbench

AMP = """Common source amplifier
.subckt amp in out vdd vss
XM1 out in vss vss sg13_lv_nmos w=10u l=0.13u ng=2
XM2 out out vdd vdd sg13_lv_pmos w=10u l=0.13u ng=2
.ends
V1 vdd 0 1.2
Vin in 0 dc 0.5 ac 1
X1 in out vdd 0 amp
.lib "elsewhere.lib" tt
.control
shell echo hello
.endc
.tran 1n 1u
.end
"""
RC = "V1 in 0 dc 0 ac 1 pulse(0 1 0 1n 1n 5u 10u)\nR1 in out 1k\nC1 out 0 1n"


class WorkbenchTest(unittest.TestCase):
    def test_reads_a_netlist(self):
        found = workbench.read(AMP)
        self.assertEqual(found["nodes"], ["vdd", "in", "out"])
        self.assertEqual(found["sources"], ["v1", "vin"])
        self.assertEqual(found["blocks"], {"amp": ["in", "out", "vdd", "vss"]})
        # Files and commands of the user's own never reach ngspice.
        self.assertEqual(
            found["left_out"],
            ['.lib "elsewhere.lib" tt', ".control block", ".tran 1n 1u"],
        )
        kept = "\n".join(found["lines"])
        self.assertNotIn("shell", kept)
        self.assertNotIn(".lib", kept)
        self.assertTrue(found["ready"])
        self.assertFalse(workbench.read(AMP.split("V1 vdd")[0])["ready"])

    def test_title_line_and_formulas(self):
        # SPICE takes the first line as a title, but a pasted circuit often has none.
        titled = workbench.read("Cascode stage of my amp\n" + RC)
        self.assertEqual(titled["nodes"], ["in", "out"])
        self.assertEqual(workbench.read(RC)["sources"], ["v1"])
        text = (
            "V1 d 0 1\nXM1 d d 0 0 nfet_03v3 l=0.28u w = 1u\n"
            "+ as='int((nf+2)/2) * w/nf * 0.18u' m=1"
        )
        found = workbench.read(text)
        self.assertEqual(found["nodes"], ["d"])
        parts = workbench.transistors(found["lines"], "gf180mcuD")
        self.assertEqual([p[1] for p in parts], ["m.xm1.m0"])
        for bad in (
            "",
            "\x00",
            ".subckt a b\nR1 b 0 1k",
            RC + "\n(((",
            "x" * 300000,
        ):
            with self.assertRaises(ValueError):
                workbench.read(bad)

    def test_numbers(self):
        for text, value in (
            ("10meg", 1e7),
            ("2,5u", 2.5e-6),
            ("1e-9", 1e-9),
            ("100f", 1e-13),
            ("5", 5),
        ):
            self.assertAlmostEqual(workbench.number(text) / value, 1)
        for bad in ("", "abc", "1;quit", "1 2", "inf"):
            with self.assertRaises(ValueError):
                workbench.number(bad)

    def test_transistors_inside_blocks(self):
        parts = workbench.transistors(workbench.read(AMP)["lines"], "ihp-sg13g2")
        self.assertEqual(
            [p[:3] for p in parts],
            [
                ("x1.xm1", "n.x1.xm1.nsg13_lv_nmos", False),
                ("x1.xm2", "n.x1.xm2.nsg13_lv_pmos", True),
            ],
        )

    def test_analysis_is_checked(self):
        circuit = workbench.read(RC)
        sweep = {"kind": "dc", "source": "V1", "start": "0", "stop": "1"}
        self.assertEqual(workbench.analysis(sweep, circuit)[1], "dc v1 0 1 0.0025")
        for bad in (
            None,
            {"kind": "shell"},
            {"kind": "dc", "source": "v9", "start": 0, "stop": 1},
            {"kind": "dc", "source": "v1", "start": 1, "stop": 1},
            {"kind": "ac", "start": 0, "stop": 1},
            {"kind": "tran", "stop": "1meg"},
            {"kind": "noise", "source": "v1", "node": "nowhere", "start": 1, "stop": 9},
        ):
            with self.assertRaises(ValueError):
                workbench.analysis(bad, circuit)

    def test_steps_follow_the_fastest_source(self):
        wave = lambda source: workbench.read(f"V1 in 0 {source}\nR1 in out 1k\nC1 out 0 1p")
        step = lambda command: float(command.split()[1])
        _, run, meta = workbench.analysis({"kind": "tran", "stop": "1u"}, wave("sin(0 1 1g)"))
        self.assertLessEqual(step(run), 1 / (20 * 1e9) * 1.001)
        self.assertTrue(meta["sure"])
        _, run, _ = workbench.analysis({"kind": "tran", "stop": "1u"}, wave("pulse(0 1 0 1p 1p 1n 2n)"))
        self.assertLessEqual(step(run), 1e-10 * 1.001)
        with self.assertRaisesRegex(ValueError, "stop time of up to 5e-06 s"):
            workbench.analysis({"kind": "tran", "stop": "1m"}, wave("sin(0 1 1g)"))
        self.assertEqual(workbench.fastest(["V1 in 0 sin(0 1 {f})"]), (0.0, False))
        long = {"x": list(range(90001)), "series": {"v": list(range(90001))}, "phase": {}}
        drawn = workbench.thinned(long)
        self.assertLessEqual(len(drawn["x"]), 2502)
        self.assertEqual((drawn["x"][0], drawn["x"][-1], drawn["samples"]), (0, 90000, 90001))

    def test_every_spelling_of_a_fast_source_counts(self):
        for source in ("sin 0 1 1.85meg", "SIN 0 1 1.85meg ac 1", "dc 0 ac 1 sin(0,1,1.85meg)", "sin(0 1 -1.85meg)"):
            self.assertEqual(workbench.fastest([f"V1 in 0 {source}"]), (1.85e6, True), source)
        # A node called sin is no wave, and the carrier of a modulated one is found wherever it stands.
        self.assertEqual(workbench.fastest(["V1 sin 0 sin(0 1 2meg)"]), (2e6, True))
        self.assertEqual(workbench.fastest(["V1 sin 0 1.2"]), (0.0, True))
        self.assertEqual(workbench.fastest(["V1 in 0 SFFM(0 1 1.85meg 0 1k)"]), (1.85e6, False))
        self.assertEqual(workbench.fastest(["B1 in 0 v=sin(6.28*1.85e6*time)"]), (0.0, False))
        self.assertEqual(workbench.fastest(["E1 in 0 value={sin(1e6*TIME)}"]), (0.0, False))
        # A function can hold the time of the source that calls it.
        hidden = [".func tone(f) sin(2*pi*f*time)", "B1 in 0 v=tone(1.85meg)"]
        self.assertEqual(workbench.fastest(hidden), (0.0, False))
        self.assertEqual(workbench.fastest(["R1 time 0 1k"]), (0.0, True))
        # A supply ramp is safe. A repeated or long list of points may be a wave.
        self.assertEqual(workbench.fastest(["Vdd vdd 0 pwl(0 0 1u 1.2)", "B2 a 0 v=2*v(in)"]), (0.0, True))
        self.assertFalse(workbench.fastest(["V1 in 0 pwl(0 0 1n 1 2n 0 r=0)"])[1])
        self.assertFalse(workbench.fastest(["V1 in 0 pwl(" + " ".join(f"{k}n {k % 2}" for k in range(9)) + ")"])[1])

    def test_a_formula_hides_only_the_value_it_stands_for(self):
        for amplitude in ("{sqrt(1)}", "{abs(-1)}", "{amp}", "'1+{x}'", "{max(1, {x})}"):
            self.assertEqual(workbench.fastest([f"V1 in 0 sin(0 {amplitude} 1.85meg)"]), (1.85e6, True), amplitude)
        self.assertEqual(workbench.fastest(["V1 in 0 dc {sin(1)} pulse(0 1 0 1n 1n {w} 10n)"]), (1e8, True))
        # Here the place of the frequency is a formula, or cannot be told at all.
        for values in ("0 1 {f0}", "0 (1) 1.85meg", "0 {a 1.85meg", "0 2 * 1 1.85meg"):
            self.assertFalse(workbench.fastest([f"V1 in 0 sin({values})"])[1], values)

    def test_every_sample_is_kept_for_the_table(self):
        with self.assertRaisesRegex(ValueError, "Simulate it again"):
            workbench.samples("missing")
        rows = [{"corner": "tt", "curve": {"x": [0.0], "series": {}, "phase": {}}}]
        with patch.dict(workbench.SAMPLES, {"key": rows}):
            self.assertIs(workbench.samples("key"), rows)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_a_fast_source_with_a_formula_is_followed(self):
        text = "Vdd vdd 0 1.2\nV1 in 0 sin(0 {sqrt(1)} 1.85meg)\nR1 in 0 1k"
        req = dict(kit="ideal", corner="tt", text=text, probes=["in"], analysis=dict(kind="tran", stop="1m"))
        found = workbench.run(req)
        (row,) = found["results"]
        speed = next(r["value"] for r in row["readings"] if "frequency" in r["name"])
        self.assertAlmostEqual(speed / 1.85e6, 1, 4)
        (whole,) = workbench.samples(found["samples"])
        wave = whole["curve"]["series"]["in"]
        self.assertEqual(len(wave), row["curve"]["samples"])
        self.assertAlmostEqual(sum(a < 0 <= b for a, b in zip(wave, wave[1:])), 1850, delta=2)

    def test_a_fast_wave_keeps_its_height_when_it_is_drawn(self):
        # 2500 cycles with 20 samples each: one sample in 20 would fall at the same phase every time.
        wave = [math.sin(math.tau * k / 20) for k in range(50001)]
        curve = {"x": list(range(50001)), "series": {"a": wave, "b": [-2 * v for v in wave]}, "phase": {}}
        drawn = workbench.thinned(curve)
        for name, high in (("a", 1), ("b", 2)):
            column = drawn["series"][name]
            for k in range(0, len(column) - 60, 60):
                self.assertAlmostEqual(max(column[k : k + 60]), high)
                self.assertAlmostEqual(min(column[k : k + 60]), -high)
        self.assertEqual(drawn["x"], sorted(set(drawn["x"])))
        self.assertIs(workbench.thinned(drawn), drawn)

    def test_readings(self):
        x = [10 ** (k / 20) for k in range(161)]
        curve = {
            "x": x,
            "series": {"out": [40 - 10 * math.log10(1 + (f / 1e4) ** 2) for f in x]},
            "phase": {"out": [-math.degrees(math.atan(f / 1e4)) for f in x]},
        }
        rows = workbench.readings("ac", curve, ["out"], {}, {"reference": "in"})
        found = {r["name"]: r["value"] for r in rows}
        self.assertAlmostEqual(found["out: bandwidth at −3 dB"] / 1e4, 1, 2)
        self.assertAlmostEqual(found["out: unity gain frequency"] / 1e6, 1, 2)
        self.assertAlmostEqual(found["out: phase turned at unity gain"], -89.4, 0)

    def test_errors_are_plain(self):
        log = "Warning: singular matrix:  check node out\n"
        self.assertIn("Node out has no path", workbench.explain(log))
        log = "Error: unknown subckt: xm1 a b nfet_99 w=1"
        self.assertEqual(workbench.explain(log), "The kit has no part called nfet_99 (line xm1).")
        with self.assertRaises(ValueError):
            workbench.schematic({"kit": "sky130A", "text": "not a drawing"})
        absent = "silico-test-no-such-image:0"
        with patch.multiple(workbench.cli, IMAGE=absent, ANALOG_IMAGE=absent):
            with self.assertRaises(ValueError):
                workbench.run(
                    {
                        "kit": "ideal",
                        "corner": "tt",
                        "analysis": {"kind": "op"},
                        "text": RC,
                    }
                )

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_against_the_formulas(self):
        base = {"kit": "ideal", "corner": "tt", "probes": ["out"], "text": RC}
        ac = workbench.run(
            {
                **base,
                "analysis": {
                    "kind": "ac",
                    "start": 10,
                    "stop": "1g",
                    "reference": "in",
                },
            }
        )
        found = {r["name"]: r["value"] for r in ac["results"][0]["readings"]}
        self.assertAlmostEqual(found["out: bandwidth at −3 dB"] * math.tau * 1e-6, 1, 3)
        noise = workbench.run(
            {
                **base,
                "analysis": {
                    "kind": "noise",
                    "node": "out",
                    "source": "v1",
                    "start": 1,
                    "stop": "10g",
                },
            }
        )
        # kT/C at 27 °C with 1 nF.
        volts = math.sqrt(1.380649e-23 * 300.15 / 1e-9)
        total = noise["results"][0]["readings"][0]["value"]
        self.assertAlmostEqual(total / volts, 1, 2)
        amp = workbench.run(
            {
                "kit": "ihp-sg13g2",
                "corner": "all",
                "text": AMP,
                "analysis": {"kind": "op"},
            }
        )
        self.assertEqual([r["corner"] for r in amp["results"]], list(workbench.CORNERS))
        one, two = amp["results"][0]["devices"]
        self.assertEqual((one["state"], one["pmos"], two["pmos"]), ("saturated", False, True))
        self.assertAlmostEqual(abs(one["id"] / two["id"]), 1, 2)


class ConditionsTest(unittest.TestCase):
    def setUp(self):
        self.inputs = dict(
            text=AMP,
            kit="ihp-sg13g2",
            corner="tt",
            temp="27",
            analysis={"kind": "op"},
            probes=[],
        )
        self.row = dict(corner="tt", nodes={"out": 0.5}, devices=[{"name": "x1.xm1", "id": -5e-6}])
        self.result = dict(
            kind="op",
            temp=27,
            source="",
            results=[self.row],
            metrics={"out: DC voltage": "V", "x1.xm1: current": "A"},
            supplies={"v1": 1.2},
        )
        self.snap = dict(inputs=self.inputs, result=self.result, reports={}, original={})
        self.opts = dict(
            seed=21,
            limits=[dict(name="out: DC voltage", min=0.1, max=0.9)],
            supply="v1",
        )

    def test_reference_and_zero_drive(self):
        spec = dict(kind="ac", start=1, stop="10meg", reference="in")
        circuit = workbench.read(RC)
        self.assertEqual(circuit["drives"], {"v1": "in"})
        chosen = workbench.analysis(spec, circuit)
        deck = workbench.deck(circuit, "ideal", "tt", 27, chosen, ["out"], [])
        for expr in ("db(v(out)/v(in))", "cph(v(out)/v(in))"):
            self.assertIn(expr, deck)
        for ref in ("bad", "in);shell", ["in"]):
            with self.assertRaises(ValueError):
                workbench.analysis(dict(spec, reference=ref), circuit)
        for drive in ("ac 0", "ac 0.000 45", ""):
            with self.assertRaisesRegex(ValueError, "AC drive"):
                workbench.analysis(spec, workbench.read(RC.replace("ac 1", drive)))
        curve = {"x": [1, 2], "series": {"out": [6, -3]}, "phase": {"out": [10, 20]}}
        rows = workbench.readings("ac", curve, ["out"], {}, {"reference": ""})
        self.assertEqual([r["unit"] for r in rows], ["dBV"])
        for src, unit in (("i1", "A"), ("vin", "V")):
            rows = workbench.readings(
                "noise", curve, [], dict(out=5e-6, **{"in": 5e-9}), {"source": src}
            )
            self.assertEqual([r["unit"] for r in rows], ["V", unit])

    def test_cases_and_source_selection(self):
        batch = bench_stats.Batch(self.snap, "matrix", self.opts)
        circuit = workbench.read(AMP)
        decks = batch.decks(circuit, ("op", "", {}), [], [])
        self.assertEqual(len(decks), 45)
        self.assertEqual(len({(c["corner"], c["temp"], c["percent"]) for c in batch.cases}), 45)
        self.assertIn("V1 vdd 0 1.08", decks["s000"])
        self.assertIn("V1 vdd 0 1.32", decks["s044"])
        self.assertIn("Vin in 0 dc 0.5 ac 1", decks["s000"])
        self.assertIn(".temp -40", decks["s000"])
        self.assertIn("mos_fs", decks["s044"])
        self.assertEqual(bench_stats.measures(self.row)["x1.xm1: current"], ("A", 5e-6))
        chips = bench_stats.Batch(self.snap, "chips", self.opts)
        self.assertEqual([c["seed"] for c in chips.cases], list(range(21, 121)))
        self.assertIn("mm_ok=1", chips.decks(circuit, ("op", "", {}), [], [])["s000"])
        self.assertNotIn("mm_ok", AMP)
        self.assertIn("sw_stat_global=1", " ".join(bench_stats.statistical("gf180mcuD")))
        self.assertEqual(bench_stats.statistical("sky130A"), [".include chips.spice"])
        self.assertIn("mc_mm_switch=1 mc_pr_switch=1", bench_stats.SKY_SETUP)
        with self.assertRaisesRegex(ValueError, "statistical models"):
            bench_stats.coverage("sky130A", workbench.read(RC))
        self.assertIn(
            "r1",
            bench_stats.coverage("ihp-sg13g2", workbench.read(AMP + "\nR1 out 0 100")),
        )

    def test_limits_and_incomplete_chips(self):
        rules = [
            dict(name="v: DC voltage", min=1, max=4),
            dict(name="a: DC voltage", max=1),
        ]
        rows = [dict(nodes=dict(v=v, a=a)) for v, a in [(1, 0), (2, 1), (3, 2), (5, 0)]] + [
            {"error": "missing"}
        ]
        report = bench_stats.summary(rows, rules)
        self.assertEqual((report["total"], report["passed"], report["missing"]), (5, 2, 1))
        v, a = report["metrics"]
        self.assertEqual((v["worst"], a["worst"]), ([3], [2]))
        self.assertEqual((sum(v["bins"]), v["mean"], v["failed"]), (4, 2.75, 1))
        self.assertAlmostEqual(v["sigma"], math.sqrt(8.75 / 3))
        none = bench_stats.summary(rows, [dict(name="v: DC voltage")])
        self.assertIsNone(none["passed"])
        self.assertEqual(none["metrics"][0]["worst"], [0, 3])
        self.assertIsNone(
            bench_stats.summary([self.row], self.opts["limits"])["metrics"][0]["sigma"]
        )

    def test_checked_before_running(self):
        rule = self.opts["limits"][0]
        for bad in (
            dict(seed=True),
            dict(seed=0),
            dict(seed=1e20),
            dict(supply="vin"),
            dict(supply="v1;rm"),
            dict(limits=[rule] * 13),
            dict(limits=[rule, rule]),
            dict(limits=[dict(rule, name="fake")]),
            dict(limits=[dict(rule, min=1)]),
            dict(limits=[dict(rule, max="0;quit")]),
            dict(limits=[dict(rule, max="1e500")]),
            dict(limits=[dict(rule, max="1oops")]),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bench_stats.options(bad, self.snap)
        # SPICE reads M as a thousandth, so a limit of 2M would fail a good circuit in silence.
        with self.assertRaisesRegex(ValueError, "not M"):
            bench_stats.options(dict(limits=[dict(rule, min="", max="2M")]), self.snap)
        for text, value in (("2meg", 2e6), ("2m", 2e-3)):
            kept = bench_stats.options(dict(limits=[dict(rule, min="", max=text)]), self.snap)
            self.assertEqual(kept["limits"][0]["max"], value)
        with self.assertRaises(ValueError):
            bench_stats.Batch(self.snap, "matrix", dict(self.opts, supply=""))
        self.inputs["analysis"] = {"kind": "dc"}
        self.result["source"] = "v1"
        with self.assertRaises(ValueError):
            bench_stats.Batch(self.snap, "matrix", self.opts)

    def test_project_round_trip_and_provenance(self):
        for drawing in ("", "v {xschem version=3.4.5}\n"):
            with (
                self.subTest(drawing=drawing),
                tempfile.TemporaryDirectory() as work,
                patch.object(studio, "HOME", Path(work)),
                patch.object(workbench, "run", return_value=self.result),
                patch.object(
                    workbench,
                    "schematic",
                    return_value={"netlist": AMP, "svg": "<svg/>"},
                ),
            ):
                root = Path(work) / "projects" / "Lab"
                root.mkdir(parents=True)
                key = (
                    studio.api(dict(op="bench-schematic", text=drawing, kit=self.inputs["kit"]))[
                        "drawing"
                    ]
                    if drawing
                    else ""
                )
                if key:
                    with self.assertRaises(ValueError):
                        studio.api(dict(self.inputs, op="bench-run", text=RC, drawing=key))
                result = studio.api(dict(self.inputs, op="bench-run", drawing=key))
                token = result["token"]
                bench_stats.recall(token)["reports"]["matrix"] = {
                    "options": self.opts,
                    "passed": 33,
                }
                req = dict(
                    op="bench-save",
                    project="Lab",
                    token=token,
                    options=self.opts,
                    name="Bias",
                    text=RC,
                    result={"fake": True},
                )
                item = studio.api(req)
                self.assertEqual(projects.read(root)["blocks"][0]["choice"], "circuit")
                opened = studio.api(dict(op="bench-open", project="Lab", key=item["id"]))
                self.assertEqual(opened["inputs"], self.inputs)
                self.assertEqual(opened["result"]["results"], [self.row])
                self.assertEqual(opened["options"], self.opts)
                self.assertEqual(opened["reports"]["matrix"]["passed"], 33)
                if drawing:
                    self.assertEqual(bench_stats.recall(opened["drawing"])["drawing"], drawing)
                self.assertEqual(
                    bench_stats.snapshot(dict(req, options=dict(self.opts, limits=[])))["reports"],
                    {},
                )
                for bad in (
                    dict(token="fake"),
                    dict(project=""),
                    dict(project="../"),
                    dict(name=""),
                ):
                    with self.assertRaises(ValueError):
                        studio.api(dict(req, **bad))
                with self.assertRaises(ValueError):
                    projects.open_circuit(root, "../")

    def test_progress_and_stop(self):
        with (
            patch.object(bench_stats, "_active", None),
            patch("threading.Thread.start"),
        ):
            req = dict(
                op="bench-start",
                mode="matrix",
                token=bench_stats.remember(self.snap),
                options=self.opts,
            )
            started = bench_stats.check(req)
            job = started["job"]
            self.assertEqual(started["total"], 45)
            with self.assertRaises(ValueError):
                bench_stats.check(req)
            with self.assertRaises(ValueError):
                bench_stats.check(dict(op="bench-stop", job="other"))
            with tempfile.TemporaryDirectory() as work, patch("subprocess.run") as kill:
                batch = bench_stats._active
                batch.folder = Path(work)
                (batch.folder / "done_s000").touch()
                self.assertEqual(bench_stats.check(dict(op="bench-status", job=job)), {"done": 1})
                bench_stats.check(dict(op="bench-stop", job=job))
                self.assertTrue(batch.stop.is_set())
                self.assertEqual(kill.call_args.args[0], ["docker", "kill", job])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_kit_spread_and_seed_replay(self):
        for kit, part, v, g in (
            ("sky130A", "sky130_fd_pr__nfet_01v8 w=5 l=0.5", 1.8, 0.85),
            ("ihp-sg13g2", "sg13_lv_nmos w=2u l=0.5u", 1.2, 0.65),
            ("gf180mcuD", "nfet_03v3 w=2u l=0.5u", 3.3, 1.3),
        ):
            with self.subTest(kit=kit):
                text = f"Vdd d 0 {v}\nVin g 0 {g} ac 1\nX1 d g 0 0 {part}\nX2 d g 0 0 {part}"
                inputs = dict(self.inputs, text=text, kit=kit)
                snap = bench_stats.recall(bench_stats.simulate(inputs)["token"])
                opts = bench_stats.options(
                    dict(
                        seed=21,
                        limits=[dict(name="x1: current"), dict(name="x2: current")],
                    ),
                    snap,
                )
                batch = bench_stats.Batch(snap, "chips", opts)
                batch.cases = batch.cases[:3] + [batch.cases[0]]
                batch.run()
                self.assertIsNone(batch.error)
                a, b = batch.report["metrics"]
                self.assertEqual(batch.report["missing"], 0)
                for m in (a, b):
                    self.assertGreater(m["sigma"], 0)
                    self.assertEqual(m["values"][0], m["values"][-1])
                self.assertNotEqual(a["values"], b["values"])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_full_matrix_and_chips(self):
        text = """Vdd vdd 0 1.2
Vin in 0 dc 0.6 ac 2 45
X1 out in 0 0 sg13_lv_nmos w=2u l=0.5u
R1 vdd out 4k
C1 out 0 10p"""
        spec = dict(kind="ac", start="1k", stop="10g", reference="in")
        req = dict(self.inputs, text=text, analysis=spec, probes=["out"])
        snap = bench_stats.recall(bench_stats.simulate(req)["token"])
        names = [
            "out: gain at 1000 Hz",
            "out: bandwidth at −3 dB",
            "vdd: DC voltage",
            "x1: current",
        ]
        opts = bench_stats.options(
            dict(self.opts, supply="vdd", limits=[dict(name=n) for n in names]), snap
        )
        opts["limits"][2]["min"] = 1.1
        for mode, size, passed in (("matrix", 45, 30), ("chips", 100, 100)):
            with self.subTest(mode=mode):
                batch = bench_stats.Batch(snap, mode, opts)
                batch.run()
                self.assertIsNone(batch.error)
                report = batch.report
                self.assertEqual(
                    (report["total"], report["missing"], report["passed"]),
                    (size, 0, passed),
                )
                self.assertGreater(report["metrics"][3]["sigma"], 0)
                if mode == "matrix":
                    self.assertEqual(set(report["metrics"][2]["values"]), {1.08, 1.2, 1.32})
                else:
                    self.assertEqual(report["fixed"], ["c1", "r1"])

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_phase_amplitude_and_input_noise(self):
        req = dict(kit="ideal", corner="tt", probes=["out"])
        spec = dict(kind="ac", start=1, stop="10meg", reference="in")
        for amplitude in (0.1, 1, 2):
            text = RC.replace("ac 1", f"ac {amplitude} 45")
            row = workbench.run(dict(req, text=text, analysis=spec))["results"][0]
            self.assertAlmostEqual(row["readings"][0]["value"], 0, 6)
            self.assertAlmostEqual(row["curve"]["phase"]["out"][0], 0, 3)
            self.assertFalse(any("unity" in r["name"] for r in row["readings"]))
        row = workbench.run(dict(req, text=text, analysis=dict(spec, reference="")))["results"][0]
        self.assertEqual(len(row["readings"]), 1)
        self.assertAlmostEqual(row["readings"][0]["value"], 6.0206, 3)
        noise = dict(kind="noise", source="i1", node="out", start=1, stop="10meg")
        row = workbench.run(dict(req, text="I1 out 0 dc 0 ac 1\nR1 out 0 1k", analysis=noise))[
            "results"
        ][0]
        out, inp = row["readings"]
        self.assertEqual(inp["unit"], "A")
        self.assertAlmostEqual(out["value"] / inp["value"], 1000, 1)


if __name__ == "__main__":
    unittest.main()
