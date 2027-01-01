import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import asks, assistant, cli, conditions, projects, story, studies, studio


def limits(bench, text):
    return {(r["metric"], r["bound"]): r["value"] for r in asks.rows(bench, text)[0]}


# These three optional RF examples are installed together.
PRIVATE = {"lna", "pa", "spdt"}


class NumberTests(unittest.TestCase):
    """The numbers of a request become limits, in the unit and on the side that the test uses."""

    def test_short_requests_keep_every_number(self):
        for bench, text, wanted in (
            ("pa10", "10 GHz power amplifier, 5 dBm", {"pout_dbm": 5}),
            ("pa10", "10 GHz power amplifier, 0 dBW", {"pout_dbm": 30}),
            ("pa10", "A 10 GHz power amplifier with an output power of 2 mW", {"pout_dbm": 3.01}),
            ("pa10", "10 GHz PA, 5 dBm, under 20 mW of power", {"pout_dbm": 5, "pdc_mw": 20}),
            ("pa", "amplificador de potencia de 10 mW a 5.8 GHz", {"pout_dbm": 10}),
            ("lna", "LNA with 80 dB gain at 1 uW", {"s21_db": 80, "pdc_mw": 0.001}),
            ("lna24", "24 GHz LNA for a 1 W radar, 20 dB, 2.5 dB", {"s21_db": 20, "nf_db": 2.5}),
            ("lna10", "LNA with an input power of -30 dBm, 20 dB gain", {"s21_db": 20}),
            ("miller", "two-stage op amp, 60 dB, 5 MHz, 2 pF", {"gain_db": 60, "ugb_mhz": 5}),
            ("miller", "op amp with 60 dB gain at 1 kHz", {"gain_db": 60}),
        ):
            with self.subTest(text=text):
                self.assertEqual({r["metric"]: r["value"] for r in asks.rows(bench, text)[0]}, wanted)

    def test_a_clock_becomes_the_longest_period(self):
        for text in ("16-bit multiplier at 250 MHz", "a multiplier that runs at 0.25 GHz", "Multiplicador de 16 bits con reloj de 250 MHz"):
            with self.subTest(text=text):
                self.assertEqual(limits("mul16", text), {("tmin_ns", "max"): 4})

    def test_the_words_choose_the_side(self):
        found = limits("miller", "Op-amp with gain over 70 dB, phase margin of at least 60° and power under 0.2 mW")
        self.assertEqual(found, {("gain_db", "min"): 70, ("pm_deg", "min"): 60, ("power_uw", "max"): 200})
        found = limits("ldo", "LDO que consuma menos de 25 µA")
        self.assertEqual(found, {("iq_ua", "max"): 25})

    def test_supply_rejection_offset_and_noise_are_limits(self):
        limits, apart = asks.rows("ldo", "LDO 1.2 V 10 mA, PSRR over 40 dB, noise under 150 uV")
        self.assertEqual({(r["metric"], r["bound"], r["value"]) for r in limits}, {("psrr_db", "min", 40.0), ("noise_uv", "max", 150.0)})
        self.assertEqual(apart, [])
        limits, _ = asks.rows("comparator", "Comparador con offset menor de 3 mV y ruido por debajo de 0.5 mV")
        self.assertEqual({(r["metric"], r["bound"], r["value"]) for r in limits}, {("offset_mv", "max", 3.0), ("noise_uv", "max", 500.0)})
        # Noise per root hertz is another reading, which these tests do not have.
        limits, apart = asks.rows("ldo", "LDO with noise under 50 nV/√Hz")
        self.assertEqual((limits, [a["metric"] for a in apart]), ([], ["asked_noise"]))
        items = {i["topic"]: i for i in asks.help_with("comparator", "quiet comparator", [{"metric": "offset_mv", "max": 5}])["items"]}
        self.assertEqual((items["rms_noise"]["unit"], items["rms_noise"]["vague"], items["offset"]["floor"]), ("µV", "quiet", 5.0))
        self.assertEqual(asks.written("150 uv"), "150 µV")

    def test_the_name_of_a_low_dropout_regulator_is_no_dropout(self):
        limits, apart = asks.rows("ldo", "Low dropout regulator with 1.2 V output, dropout under 300 mV and line regulation below 20 mV")
        self.assertEqual({(r["metric"], r["bound"], r["value"]) for r in limits}, {("dropout_mv", "max", 300.0), ("line_reg_mv", "max", 20.0)})
        self.assertEqual(apart, [])
        self.assertEqual(asks.rows("ldo", "LDO low dropout 1.2 V 10 mA")[0], [])
        spanish = asks.rows("ldo", "Regulador de baja caída con caída menor de 250 mV")[0]
        self.assertEqual([(r["metric"], r["value"]) for r in spanish], [("dropout_mv", 250.0)])

    def test_return_loss_turns_into_a_match(self):
        self.assertEqual(limits("lna", "LNA with a return loss of 12 dB"), {("s11_db", "max"): -12})

    def test_a_decimal_comma_is_a_point(self):
        self.assertEqual(limits("lna", "ruido menor de 2,5 dB de figura de ruido"), {("nf_db", "max"): 2.5})

    def test_where_it_works_is_no_limit(self):
        self.assertEqual(limits("lna", "LNA at 5.8 GHz"), {})
        # Noise in dB is the noise figure, and the name of the circuit is not a limit.
        self.assertEqual(limits("lna24", "24 GHz LNA with noise under 2.5 dB and 20 dB gain"), {("nf_db", "max"): 2.5, ("s21_db", "min"): 20})
        self.assertEqual(limits("lna", "ruido menor de 2,5 dB"), {("nf_db", "max"): 2.5})
        self.assertEqual(limits("lna", "low-noise amplifier 18 dB gain"), {("s21_db", "min"): 18})
        self.assertEqual(limits("lna", "amplificador de bajo ruido de 18 dB de ganancia"), {("s21_db", "min"): 18})
        # The frequency says where the rejection is asked. The test takes the lowest value up to 1 MHz.
        self.assertEqual(limits("ldo", "LDO with PSRR over 40 dB at 10 kHz"), {("psrr_db", "min"): 40})
        rows, apart = asks.rows("ota5t", "Amplifier with PSRR over 40 dB at 10 kHz")
        self.assertEqual(rows, [])
        self.assertEqual([(a["label"], a["min"]) for a in apart], [("PSRR", 40)])

    def test_only_tighter_numbers_are_added(self):
        held = [{"metric": "pm_deg", "min": 60}]
        self.assertEqual(asks.tighter("miller", "phase margin over 55 degrees", held), [])
        self.assertEqual([r["value"] for r in asks.tighter("miller", "phase margin over 65 degrees", held)], [65])

    def test_the_whole_request_says_nothing_about_a_part(self):
        brief = "Clocked comparator that decides each bit.\n" + asks.PART_OF + "10-bit SAR ADC under 100 µW with a 50 ns delay"
        self.assertEqual(asks.read(brief), [])
        self.assertEqual(limits("comparator", brief), {})

    def test_a_fixed_condition_is_named(self):
        self.assertIn("1.2 V", asks.fixed("ldo", "3.3 V to 1.8 V regulator"))
        self.assertEqual(asks.fixed("ldo", "1.8 V to 1.2 V regulator"), "")
        self.assertEqual(asks.fixed("iref", "20 uA current reference"), "")
        self.assertIn("100 µA", asks.fixed("iref", "1 mA current reference"))

    def test_every_measure_exists_in_its_test(self):
        tasks = studio.tasks()
        for bench, topics in asks.MEASURES.items():
            for topic, (metric, side, convert) in topics.items():
                with self.subTest(bench=bench, topic=topic):
                    self.assertIn(topic, asks.TOPIC)
                    self.assertIn(side, (None, "min", "max"))
                    convert(1.0)
        self.assertIn(set(asks.MEASURES) - set(tasks), (set(), PRIVATE))


class PartTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch.object(studio, "HOME", self.root))
        self.base = self.root / "projects/mixed"
        self.base.mkdir(parents=True)
        self.available = set(studio.tasks())

    def change(self, **req):
        return projects.change(self.base, req, self.available)

    def test_a_circuit_without_a_test_is_divided(self):
        for text in ("10-bit SAR ADC", "bandgap reference", "un sensor de temperatura", "RISC-V core"):
            with self.subTest(text=text):
                found = projects.parts(text, self.available)
                self.assertTrue(any(i["bench"] for i in found["items"]))
                self.assertTrue(all(i["bench"] in self.available for i in found["items"] if i["bench"]))
        self.assertIsNone(projects.parts("a nice circuit", self.available))
        self.assertIsNone(projects.parts("10-bit SAR ADC", set()))

    def test_the_parts_open_with_their_tests(self):
        brief = "10-bit SAR ADC at 1 MS/s under 100 µW"
        whole = self.change(op="new-block", brief=brief, choice="concept")
        made = self.change(op="add-parts", key=whole)
        blocks = {b["id"]: b for b in projects.read(self.base)["blocks"]}
        self.assertEqual([blocks[k]["parent"] for k in made], [whole] * len(made))
        self.assertEqual(blocks[made[0]]["bench"], "comparator")
        self.assertTrue(blocks[made[0]]["brief"].endswith(asks.PART_OF + brief))
        # The words of the whole circuit do not route a part back to the whole.
        self.assertIsNone(projects.parts(blocks[made[0]]["brief"], self.available))
        with self.assertRaises(ValueError):
            self.change(op="add-parts", key=whole)

        item = blocks[made[0]]
        self.assertEqual(studio.next_part("mixed", self.base, item)["id"], made[1])
        tested = lambda folder, *_: [{}] if folder.name != projects.folder(self.base, made[2]).name else []  # noqa: E731
        with patch.object(story, "reports", side_effect=tested):
            self.assertEqual(studio.next_part("mixed", self.base, item)["id"], made[2])
        with patch.object(story, "reports", return_value=[{}]):
            self.assertIsNone(studio.next_part("mixed", self.base, item))

    def test_a_design_without_a_list_of_parts(self):
        key = self.change(op="new-block", brief="16-bit multiplier")
        with self.assertRaisesRegex(ValueError, "No list of parts"):
            self.change(op="add-parts", key=key)


class ChangedTests(unittest.TestCase):
    """What the last model run kept, told beside the tested versions."""

    def test_the_kept_change_gives_its_numbers(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertIsNone(story.changed(root, "mul16"))
            for key, agents, records in (
                ("20261216-100000-a", "codex", [
                    {"status": "baseline", "metrics": {"tmin_ns": 5.1}, "passed": False},
                    {"status": "keep", "metrics": {"tmin_ns": 3.8}, "passed": True},
                    {"status": "discard", "metrics": {"tmin_ns": 4.4}, "passed": False}]),
                ("20261216-110000-a", "local-check", [{"status": "keep", "metrics": {"tmin_ns": 9}, "passed": True}]),
            ):
                job = root / "jobs" / key
                (job / "runs").mkdir(parents=True)
                (job / "selection.json").write_text(json.dumps({"task": "mul16", "agents": agents}))
                (job / "runs/experiments.jsonl").write_text("\n".join(map(json.dumps, records)))
            said = story.changed(root, "mul16")
            self.assertEqual(said, {"job": "20261216-100000-a", "tried": 2, "kept": True,
                                    "readings": {"tmin_ns": 3.8}, "passed": True})
            self.assertIsNone(story.changed(root, "crc32"))

    def test_the_wishes_are_the_words_of_the_person(self):
        saved = [{"prompt": "An LDO under 25 µA"}, {"prompt": "Repeat with 0.5 ps and 90 dB", "own": "phase margin over 60°"}]
        self.assertEqual(story.words(saved), "An LDO under 25 µA\nphase margin over 60°")


class FirstTests(unittest.TestCase):
    """The installed circuit can be tested without a model."""

    def start(self, bench, prompt="Design it"):
        with patch.object(assistant, "_start", side_effect=lambda root, report, *_: report):
            return assistant.first(Path("/nowhere"), {"prompt": prompt}, {"name": bench})

    def test_the_second_version_moves_one_input(self):
        for bench in assistant.PARAMS:
            if bench in studies.PARAMS:
                continue
            with self.subTest(bench=bench):
                report = self.start(bench)
                self.assertEqual(report["name"], "local-check")
                one, two = (o["values"] for o in report["options"])
                self.assertEqual(len([k for k in one if one[k] != two[k]]), 1)

    def test_a_mixer_and_an_oscillator_start_at_the_carrier_of_the_request(self):
        first = lambda bench, prompt: assistant.first(Path("/nowhere"), {"prompt": prompt}, None, bench)
        with patch.object(assistant, "_start", side_effect=lambda root, report, *_: report):
            one, two = (o["values"] for o in first("mixer", "The mixers of a 10 GHz radar")["options"])
            self.assertEqual((one["lo"], two["lo"], one["width"], two["width"]), (10, 10, 24, 30))
            one, two = (o["values"] for o in first("vco", "An oscillator for 10 GHz")["options"])
            self.assertEqual((one["target"], one["cap"], two["target"]), (10, 225, 10))
            self.assertNotEqual(one["cap"], two["cap"])
            # The amplifier and the converter work at baseband, so they need no carrier. A width at its top moves down.
            one, two = (o["values"] for o in first("baseband", "The baseband amplifiers of a radar")["options"])
            self.assertEqual((one["width"], two["width"], one["load"], two["load"]), (400, 500, 2, 2))
            one, two = (o["values"] for o in first("adc", "The converters of a radar")["options"])
            self.assertEqual((one["pair"], two["pair"], one["bits"], two["bits"]), (400, 300, 14, 14))
            # Without one carrier the test has nothing to run at, and other studies only draw curves.
            for bench, prompt in (("mixer", "A mixer"), ("vco", "From 5.8 to 10 GHz"), ("pll", "A 5.8 GHz loop")):
                with self.subTest(bench=bench), self.assertRaises(ValueError):
                    first(bench, prompt)

    def test_it_needs_a_goal_and_a_test(self):
        with self.assertRaises(ValueError):
            self.start("miller", " ")
        with self.assertRaises(ValueError):
            assistant.first(Path("/nowhere"), {"prompt": "x"}, None)


class StudioTests(unittest.TestCase):
    def test_the_reading_goes_back_to_the_page(self):
        said = studio.read_back(projects.route("16-bit multiplier at 250 MHz", set(studio.tasks())), "16-bit multiplier at 250 MHz")
        self.assertEqual([r["asked"] for r in said["asked"]["limits"]], ["250 mhz"])
        self.assertLessEqual(len(said["name"]), 60)
        text = "10-bit SAR ADC under 100 µW"
        said = studio.read_back(projects.route(text, set(studio.tasks())), text)
        self.assertEqual(said["parts"]["items"][0]["name"], "Comparator")

    def test_a_block_of_a_plan_can_be_asked_for_more(self):
        plan = [{"metric": "s21_db", "min": 15}, {"metric": "nf_db", "max": 3}, {"metric": "pdc_mw", "max": 20}]
        brief = "Design a 24 GHz LNA. Limits from the system plan: gain at least 15 dB, noise figure at most 3 dB, DC power at most 20 mW."
        # The limits that the plan wrote itself are not asked twice.
        self.assertEqual(asks.tighter("lna24", brief, plan), [])
        later = "Mejora la figura de ruido por debajo de 2,2 dB sin que la adaptación de entrada pase de -10 dB y sin superar los 20 mW."
        found = {r["metric"]: (r["bound"], r["value"]) for r in asks.tighter("lna24", brief + "\n" + later, plan)}
        self.assertEqual(found, {"nf_db": ("max", 2.2), "s11_db": ("max", -10.0)})

    def test_a_useful_answer_survives_a_missing_note(self):
        option = {"name": "x" * 200, "blocks": ["one"], "values": {}}
        answer = {"design": "An SPI register bank.", "options": [option, {**option, "name": None}]}
        found = assistant.plan(answer, "")
        self.assertEqual((found["next"], found["research"], found["options"][1]["name"]), ("", [], "Option B"))
        self.assertLessEqual(len(found["options"][0]["name"]), 120)
        with self.assertRaises(ValueError):
            assistant.plan({**answer, "design": ""}, "")

    def test_a_run_begins_from_a_version_that_was_tested(self):
        task = cli.load_task("miller")
        task["snapshot"] = studio.snapshot(task, "")
        values = {k: v for k, _, v, *_ in assistant.PARAMS["miller"]}
        key, _, value, low, high = assistant.PARAMS["miller"][0][:5]
        moved = {**values, key: value * 1.25 if value * 1.25 <= high else value * 0.75}
        saved = {"bench": "miller", "options": [{"values": moved}]}
        with tempfile.TemporaryDirectory() as folder, patch.object(studio, "workspace", return_value=Path(folder)), \
                patch.object(assistant, "load", return_value=saved):
            before = task["snapshot"][assistant.design_file(task["snapshot"])]
            studio.begin_from(task, ("p", "b"), {"report": "r", "values": moved})
            self.assertNotEqual(task["snapshot"][assistant.design_file(task["snapshot"])], before)
            with self.assertRaisesRegex(ValueError, "tested version"):
                studio.begin_from(task, ("p", "b"), {"report": "r", "values": {**moved, key: value}})
            with self.assertRaises(ValueError):
                studio.begin_from(task, ("p", "b"), {"job": "missing"})

    def test_the_help_writes_requests_that_are_read_back(self):
        installed = studio.tasks()
        for lang in ("en", "es"):
            starts = asks.kinds(installed, lang)
            self.assertEqual(len(starts), len({s["bench"] for s in starts}))
            self.assertIn(set(asks.KINDS) - {s["bench"] for s in starts}, (set(), PRIVATE))
            for start in starts:
                bench, limits = start["bench"], installed[start["bench"]]["constraints"]
                self.assertEqual(projects.route(start["text"], set(installed))["bench"], bench, start)
                help_ = asks.help_with(bench, start["text"], limits, lang)
                for item in help_["items"]:
                    value = 7 if item["floor"] is None else item["floor"]
                    target = f"{item['word']} {item['bound']} {value:g} {item['unit']}"
                    text = "\n".join((start["text"], help_["lines"]["targets"] + target + ".",
                                      help_["lines"]["use"] + "a temperature sensor with a 3 mA supply",
                                      help_["lines"]["most"] + item["word"]))
                    with self.subTest(target=target, bench=bench):
                        found, apart = asks.rows(bench, text)
                        self.assertEqual(([r["topic"] for r in found], apart), ([item["topic"]], []))
                        self.assertEqual(projects.route(text, set(installed))["bench"], bench)
                        if item["floor"] is not None:
                            self.assertEqual(asks.tighter(bench, text, limits), [])

    def test_a_next_request_with_only_a_number_stays_on_its_design(self):
        installed = set(studio.tasks())
        for text in ("Objetivos: corriente de reposo como máximo 15 µA.", "Targets: load step at most 12 mV."):
            self.assertEqual(projects.route(text, installed, "ldo")["bench"], "ldo", text)
        self.assertEqual(projects.route("Un comparador con retardo menor de 300 ps", installed, "ldo")["bench"], "comparator")

    def test_the_help_points_at_words_without_a_number(self):
        limits = studio.tasks()["ldo"]["constraints"]
        first, *rest = asks.help_with("ldo", "Low power LDO with 60° phase margin", limits)["items"]
        self.assertEqual((first["topic"], first["vague"], first["floor"]), ("quiescent", "low power", None))
        self.assertEqual({i["topic"]: i["asked"] for i in rest if i["asked"]}, {"pm": "60°"})
        self.assertFalse(any(i["vague"] for i in asks.help_with("ldo", "Low power LDO under 20 µA", limits)["items"]))
        ask = {"op": "prompt-help", "prompt": "Un amplificador operacional rápido", "lang": "es"}
        found = studio.api(ask)["items"][0]
        self.assertEqual((found["topic"], found["bound"]), ("bandwidth", "al menos"))
        self.assertTrue(studio.api({**ask, "prompt": "A 10 GHz radar for heart and lungs"})["planned"])
        empty = studio.api({**ask, "prompt": ""})
        self.assertEqual((empty["items"], empty["reason"]), ([], ""))

    def test_a_slip_in_the_name_of_a_circuit(self):
        for text, bench in (("a 16-bit multipler", "mul16"), ("an LDO regualtor", "ldo"), ("a clocked comparater", "comparator")):
            self.assertEqual(projects.route(text, studio.tasks())["bench"], bench)
        for word in ("preference", "difference", "conversion", "oscillation", "multiplex", "comparación", "convertidores"):
            self.assertEqual(projects.spelled(word), word)

    def test_what_matters_most_is_a_measurement(self):
        self.assertEqual(asks.most("ldo", "An LDO\nWhat matters most: area\nWhat matters most: quiescent current"), "iq_ua")
        self.assertEqual(asks.most("mul16", "Un multiplicador\nLo más importante: área."), "area_um2")
        self.assertEqual(asks.most("mul16", "Area matters most"), "")

    def test_the_numbers_of_a_whole_circuit(self):
        for text in (
            "a 10-bit SAR ADC for a temperature sensor, 1 MS/s, under 100 µW",
            "un ADC SAR de 10 bits a 1 MS/s por debajo de 100 uW",
        ):
            self.assertEqual(
                [(w["label"], w["asked"]) for w in asks.wishes(text)],
                [("Resolution", "10 bits"), ("Sample rate", "1 MS/s"), ("Power", "≤ 100 µW")],
            )

    def test_a_title_ends_where_a_thought_ends(self):
        for text, title in (
            ("Necesitamos un radar médico de 10 GHz que detecte la respiración y el latido", "Radar médico de 10 GHz"),
            ("Quiero un LNA de 10 GHz con poco ruido y alta ganancia.", "LNA de 10 GHz con poco ruido"),
        ):
            self.assertEqual(projects.short(text, 42), title)

    def test_a_question_about_the_design_stays_on_it(self):
        installed = set(studio.tasks())
        for text in ("Explica en español si la opción B es mejor y por qué", "What changed between option A and B?"):
            self.assertEqual(projects.route(text, installed, "miller")["bench"], "miller", text)
        self.assertEqual(projects.route("A bandgap reference", installed, "ldo")["state"], "unsupported")

    def test_a_vague_name_gives_way_to_the_circuit(self):
        self.assertEqual(
            projects.short("i need a smal circuit that count how many ones there are in 32 bits", 42), "32-bit population count"
        )

    def test_an_interface_becomes_a_part(self):
        text = "un ADC pipeline de 12 bits a 50 MS/s con USB 3 y SPI"
        self.assertEqual(asks.interfaces(text), ["USB 3", "SPI"])
        found = {p["name"]: p["bench"] for p in projects.parts(text, studio.tasks())["items"]}
        self.assertEqual((found["Residue amplifier"], found["Stage comparator"]), ("miller", "comparator"))
        self.assertEqual((found["Bit alignment"], found["USB 3 interface"], found["SPI interface"]), ("", "", ""))

    def test_a_spanish_range_is_no_current(self):
        text = "una referencia de corriente de 7 uA que no cambie, de -40 a 85 °C"
        self.assertEqual(conditions.chosen("iref", text), {"iout_ua": 7.0})
        self.assertEqual(limits("iref", text), {})

    def test_waiting_says_what_is_running(self):
        here, other = Path("/x/here"), Path("/x/other")
        with patch.object(studio.assistant, "busy", return_value=True), patch.object(studio.assistant, "ACTIVE", {other: 1}), \
                patch.object(studio, "owner", return_value="My amplifier"):
            self.assertIn("My amplifier", studio.waiting(here))
            self.assertEqual(studio.waiting(other), "")
        self.assertEqual(studio.waiting(here), "")

    def test_busy_names_what_is_running(self):
        with patch.object(studio.assistant, "busy", return_value=True), patch.object(studio.assistant, "ACTIVE", {Path("/x"): 1}), \
                patch.object(studio, "owner", return_value="My amplifier"):
            with self.assertRaisesRegex(ValueError, "My amplifier"):
                studio.check_busy()


if __name__ == "__main__":
    unittest.main()
