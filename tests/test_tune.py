import contextlib
import hashlib
import io
import json
import math
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import campaign, cli, context, providers, scaffold, studio, tune

NETLIST = """* amplifier
.subckt amp in out vdd vss
.param w1=2 l1=1
XM1 out in vss vss nfet w={w1} l={l1}
XM3 a b vdd vdd pfet w=8 l=0.5
XM4 c b vdd vdd pfet w=8 l=0.5
.ends amp
"""
SPACE = dict(
    parameters=[
        dict(name="w1", file="amp.spice", min=0.5, max=20, step=0.05, log=True),
        dict(name="l1", file="amp.spice", min=0.15, max=4, step=0.05),
        dict(name="wp", key="w", on=["XM3", "XM4"], file="amp.spice", min=1, max=40),
    ]
)


def design(space=SPACE, netlist=NETLIST):
    return {"design/amp.spice": netlist, tune.SPACE: json.dumps(space)}


def run(*argv):
    out = io.StringIO()
    status = 0
    with patch("sys.argv", ["chip", *argv]), contextlib.redirect_stdout(out):
        try:
            cli.main()
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


class SpaceTest(unittest.TestCase):
    def test_values_are_read_and_written_in_place(self):
        files = design()
        space = tune.parse(files)
        self.assertEqual(tune.read(files, space), dict(w1=2, l1=1, wp=8))
        sized = tune.write(files, space, dict(w1=3.5, l1=0.4, wp=12))
        text = sized["design/amp.spice"]
        self.assertIn(".param w1=3.5 l1=0.4\n", text)
        self.assertIn("XM1 out in vss vss nfet w={w1} l={l1}\n", text)
        self.assertEqual(text.count("pfet w=12 l=0.5"), 2)
        self.assertEqual(files["design/amp.spice"], NETLIST)
        self.assertEqual(sized[tune.SPACE], files[tune.SPACE])
        self.assertEqual(tune.read(sized, space), dict(w1=3.5, l1=0.4, wp=12))

    def test_json_sources_bind_by_key(self):
        files = {
            "design/params.json": '{"ring": {"gap_um": 0.2, "radius": 10}}',
            tune.SPACE: json.dumps(
                dict(
                    parameters=[
                        dict(name="gap_um", file="params.json", min=0.1, max=0.5)
                    ]
                )
            ),
        }
        space = tune.parse(files)
        sized = tune.write(files, space, dict(gap_um=0.35))
        self.assertEqual(
            json.loads(sized["design/params.json"])["ring"]["gap_um"], 0.35
        )

    def test_values_snap_to_the_range_and_step(self):
        param = tune.parse(design())[0]
        self.assertEqual(tune.snap(param, 0.01), 0.5)
        self.assertEqual(tune.snap(param, 99), 20)
        self.assertEqual(tune.snap(param, 1.23), 1.25)
        whole = dict(min=1, max=9, step=2)
        self.assertEqual((tune.snap(whole, 4.2), type(tune.snap(whole, 4.2))), (5, int))

    def test_unsound_spaces_are_refused_with_the_reason(self):
        row = SPACE["parameters"][0]
        for space, reason in (
            ("not json", "not valid JSON"),
            (dict(parameters=[]), "1 to 12 parameters"),
            (dict(parameters=[row] * 13), "1 to 12 parameters"),
            (dict(parameters=[row, row]), "unique name"),
            (
                dict(parameters=[dict(row, file="../eval/tb.spice")]),
                "source in design/",
            ),
            (dict(parameters=[dict(row, file="tune.json")]), "source in design/"),
            (dict(parameters=[dict(row, min=5, max=5)]), "min below max"),
            (dict(parameters=[dict(row, min=0)]), "log scale"),
            (dict(parameters=[dict(row, step=100)]), "step must fit"),
            (dict(parameters=[dict(row, name="w", key="w")]), "exactly once"),
            (dict(parameters=[dict(row, name="zz")]), "exactly once"),
            (
                dict(parameters=[dict(row, key="w", on=["XM9"])]),
                "no line starts with XM9",
            ),
            (dict(parameters=[dict(row, min=float("nan"))]), "min below max"),
        ):
            with self.subTest(reason=reason):
                text = space if isinstance(space, str) else json.dumps(space)
                with self.assertRaisesRegex(ValueError, reason):
                    tune.parse({"design/amp.spice": NETLIST, tune.SPACE: text})
        with self.assertRaisesRegex(ValueError, "No search space"):
            tune.parse({"design/amp.spice": NETLIST})
        uneven = NETLIST.replace("XM4 c b vdd vdd pfet w=8", "XM4 c b vdd vdd pfet w=9")
        with self.assertRaisesRegex(ValueError, "different values"):
            tune.read(design(netlist=uneven), tune.parse(design(netlist=uneven)))


def bowl(values):
    """A smooth score with one peak at w1=6, l1=0.5, wp=20."""
    miss = (
        math.log(values["w1"] / 6) ** 2
        + (values["l1"] - 0.5) ** 2
        + ((values["wp"] - 20) / 20) ** 2
    )
    return [1, -miss]


class SearchTest(unittest.TestCase):
    def search(self, seed, evaluations=36):
        space = tune.parse(design())
        start = tune.read(design(), space)
        search = tune.Search(space, start, bowl(start), seed=seed)
        asked = []
        while len(asked) < evaluations:
            batch = search.ask(3)
            if not batch:
                break
            asked += batch
            search.tell([(values, bowl(values)) for values in batch])
        return search, asked, bowl(start)

    def test_the_search_improves_and_stays_in_range(self):
        space = tune.parse(design())
        for seed in range(3):
            search, asked, start = self.search(seed)
            self.assertGreater(search.rank[1], start[1] / 4, seed)
            self.assertEqual(search.rank, bowl(search.best))
            for values in asked:
                for param in space:
                    value = values[param["name"]]
                    self.assertTrue(param["min"] <= value <= param["max"], values)
                    self.assertEqual(value, tune.snap(param, value))
            labels = [tune.label(v) for v in asked]
            self.assertEqual(
                len(labels), len(set(labels)), "no candidate is measured twice"
            )

    def test_the_same_seed_asks_for_the_same_candidates(self):
        self.assertEqual(self.search(4)[1], self.search(4)[1])
        self.assertNotEqual(self.search(4)[1], self.search(5)[1])

    def test_a_tiny_space_runs_out_instead_of_repeating(self):
        files = design(
            dict(parameters=[dict(name="l1", file="amp.spice", min=1, max=3, step=1)])
        )
        space = tune.parse(files)
        search = tune.Search(space, tune.read(files, space), [1, 0])
        seen = []
        for _ in range(20):
            batch = search.ask(3)
            seen += [v["l1"] for v in batch]
            search.tell([(v, [1, -v["l1"]]) for v in batch])
        self.assertEqual(sorted(seen), [2, 3])
        self.assertEqual(search.best, dict(l1=1))


def measured(task):
    """Stand-in evaluator: gain grows with w1 up to 6 and with shorter l1."""
    text = (task["dir"] / "design" / f"{task['name']}.spice").read_text()
    found = dict(re.findall(r"(w1|l1)=([\d.]+)", text))
    if len(found) != 2:
        return dict(
            run_id="x", duration_s=0, metrics={}, **cli.invalid_result("unreadable")
        )
    w1, l1 = float(found["w1"]), float(found["l1"])
    metrics = dict(
        gain_db=round(10 - abs(w1 - 6) - l1, 4),
        power_uw=10 * w1,
        bandwidth_mhz=5,
        output_v=0.5,
    )
    return dict(run_id="x", duration_s=0, image_id="sha256:" + "1" * 64, metrics=metrics, **cli.judge(task, metrics))


class CommandTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for target, value in (("ROOT", self.root), ("RUNS", self.root / "runs")):
            patcher = patch.object(cli, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(cli, "evaluate", side_effect=measured)
        self.evaluate = patcher.start()
        self.addCleanup(patcher.stop)
        self.folder = scaffold.create("analog/amp")
        self.netlist = self.folder / "design/amp.spice"
        self.original = self.netlist.read_text()

    def test_the_starter_ships_a_sound_search_space(self):
        files = context.inputs(self.folder)
        space = tune.parse(files)
        self.assertEqual(tune.read(files, space), dict(w1=2, l1=1, w2=1, l2=1))

    def test_tune_reports_better_values_and_writes_only_when_asked(self):
        status, text = run("tune", "amp", "--evals", "18")
        self.assertEqual(status, 0)
        self.assertIn("start     score=5 PASS", text)
        self.assertIn("Nothing was written. Add --apply", text)
        self.assertIn("+.param w1=", text)
        self.assertEqual(self.netlist.read_text(), self.original)
        report = json.loads(
            next((self.root / "runs/amp").glob("tune-*.json")).read_text()
        )
        self.assertTrue(report["improved"])
        self.assertEqual(report["evaluations"], 18)
        self.assertEqual(len(report["trace"]), 18)
        self.assertGreater(report["best"]["score"], report["start"]["score"])
        self.assertEqual(report["files"], ["design/amp.spice"])
        self.assertFalse(report["applied"])
        self.assertEqual(report["snapshot_sha256"], context.digest(context.inputs(self.folder)))
        self.assertEqual(report["space_sha256"], hashlib.sha256((self.folder / tune.SPACE).read_bytes()).hexdigest())
        self.assertEqual(report["image_id"], "sha256:" + "1" * 64)
        self.assertEqual(report["silico"], cli.VERSION)
        self.assertEqual(report["budget"], 18)
        self.assertEqual(report["start"]["run_id"], "x")
        for call in self.evaluate.call_args_list[1:]:
            self.assertEqual(call.args[0]["image_id"], report["image_id"])
        self.assertIn(report["selected_sha256"], [r["source_sha256"] for r in report["trace"]])

        status, text = run("tune", "amp", "--evals", "18", "--apply", "--json")
        self.assertEqual(status, 0)
        again = json.loads(text)
        self.assertEqual(again["values"], report["values"], "same seed, same answer")
        self.assertTrue(again["applied"])
        files = context.inputs(self.folder)
        self.assertEqual(context.digest(files), report["selected_sha256"])
        self.assertEqual(tune.read(files, tune.parse(files)), again["values"])
        self.assertEqual(files[tune.SPACE], (self.folder / tune.SPACE).read_text())
        self.assertEqual(
            measured(cli.load_task("amp"))["score"], again["best"]["score"]
        )

    def test_search_sequence_is_independent_of_parallelism(self):
        results = []
        for workers in (1, 3):
            with patch.object(cli, "WORKERS", workers):
                status, text = run("tune", "amp", "--evals", "23", "--json")
            self.assertEqual(status, 0)
            data = json.loads(text)
            self.assertEqual(data["workers"], workers)
            self.assertEqual(data["batch_size"], 3)
            self.assertEqual(len(data["trace"]), 23)
            results.append(data["trace"])
        self.assertEqual(*results)

    def test_apply_refuses_to_overwrite_a_concurrent_edit(self):
        new = self.original + "* another edit\n"
        def editing(task):
            self.assertNotEqual(task["dir"], self.folder)
            if "image_id" not in task:
                self.netlist.write_text(new)
            return measured(task)
        self.evaluate.side_effect = editing
        status, _ = run("tune", "amp", "--evals", "18", "--apply")
        self.assertIn("changed during the search", str(status))
        self.assertEqual(self.netlist.read_text(), new)
        report = json.loads(next((self.root / "runs/amp").glob("tune-*.json")).read_text())
        self.assertTrue(report["improved"])
        self.assertFalse(report["applied"])

    def test_apply_refuses_to_mix_images_or_install_a_failing_candidate(self):
        def mixed(task):
            result = measured(task)
            return dict(result, image_id="sha256:" + "2" * 64) if "image_id" in task else result
        self.evaluate.side_effect = mixed
        status, _ = run("tune", "amp", "--evals", "9", "--apply")
        self.assertIn("evaluator changed", str(status))
        self.assertEqual(self.netlist.read_text(), self.original)
        self.evaluate.side_effect = measured
        config = self.folder / "task.toml"
        config.write_text(config.read_text().replace("max = 100", "max = 0.1"))
        status, text = run("tune", "amp", "--evals", "21", "--apply", "--json")
        self.assertEqual(status, 1)
        report = json.loads(text)
        self.assertFalse(report["applied"])
        self.assertFalse(report["improved"])
        self.assertFalse(report["best"]["passed"])
        self.assertTrue(all(item["failed"] for item in report["trace"]))
        self.assertEqual(self.netlist.read_text(), self.original)

    def test_a_failing_limit_never_wins(self):
        config = self.folder / "task.toml"
        config.write_text(config.read_text().replace("max = 100", "max = 35"))
        status, text = run("tune", "amp", "--evals", "30", "--json")
        report = json.loads(text)
        self.assertTrue(report["best"]["passed"])
        self.assertLessEqual(report["best"]["metrics"]["power_uw"], 35)

    def test_an_outside_space_sizes_a_task_that_ships_none(self):
        space = self.root / "space.json"
        space.write_text((self.folder / tune.SPACE).read_text())
        (self.folder / tune.SPACE).unlink()
        status, text = run("tune", "amp")
        self.assertIn("No search space at", str(status))
        status, text = run(
            "tune", "amp", "--evals", "6", "--space", str(space), "--apply"
        )
        self.assertEqual(status, 0)
        self.assertFalse((self.folder / tune.SPACE).exists())

    def test_bad_input_is_explained(self):
        for argv, reason in (
            (("tune", "amp", "--evals", "0"), "1 to 500"),
            (("loop", "amp", "--agents", "local-tune"), "chip tune amp"),
        ):
            status, _ = run(*argv)
            self.assertIn(reason, str(status))
        (self.folder / tune.SPACE).write_text("{}")
        status, _ = run("tune", "amp")
        self.assertIn("1 to 12 parameters", str(status))
        self.evaluate.side_effect = lambda task: dict(
            run_id="x", duration_s=0, metrics={}, **cli.invalid_result("broken")
        )
        (self.folder / tune.SPACE).write_text(
            scaffold.SPICE["design/tune.json"].replace("@NAME@", "amp")
        )
        status, _ = run("tune", "amp")
        self.assertIn("Starting design incomplete", str(status))


class LoopTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        patcher = patch.object(cli, "ROOT", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = patch.object(cli, "evaluate", side_effect=measured)
        patcher.start()
        self.addCleanup(patcher.stop)
        (self.root / "program.md").write_text("Improve the design.\n")
        self.task = cli.load_task(scaffold.create("analog/amp").name)
        self.files = context.inputs(self.task["dir"])

    def propose(self, edit):
        def fake(agent, prompt, cwd, timeout):
            edit(cwd)
            return "HYPOTHESIS: longer channel for gain"

        return patch.object(providers, "invoke", side_effect=fake)

    def test_a_model_change_is_sized_before_it_is_judged(self):
        def edit(cwd):
            path = cwd / "design/amp.spice"
            path.write_text(path.read_text().replace("l1=1 ", "l1=0.5 "))

        with self.propose(edit):
            plain = cli.attempt(self.task, self.files, "sample", "codex", 10)
            sized = cli.attempt(self.task, self.files, "sample", "codex", 10, sizing=12)
        self.assertEqual(plain[1]["score"], 5.5)
        self.assertEqual(plain[2], "longer channel for gain")
        status, result, note, diff, changes = sized
        self.assertEqual(status, "evaluated")
        self.assertGreater(result["score"], 5.5)
        self.assertRegex(
            note, r"^longer channel for gain · Sized w1=.* in 12 evaluations$"
        )
        self.assertEqual(list(changes), ["design/amp.spice"])
        self.assertIn("+.param w1=", diff)
        with tempfile.TemporaryDirectory() as tmp:
            context.materialize(self.files | changes, Path(tmp))
            self.assertEqual(
                measured(dict(self.task, dir=Path(tmp)))["score"], result["score"]
            )

    def test_a_broken_space_costs_the_trial_nothing(self):
        def edit(cwd):
            path = cwd / "design/amp.spice"
            path.write_text(path.read_text().replace("l1=1 ", "l1=0.5 "))
            (cwd / tune.SPACE).write_text('{"parameters": []}')

        with self.propose(edit):
            status, result, note, _, changes = cli.attempt(
                self.task, self.files, "sample", "codex", 10, sizing=12
            )
        self.assertEqual((status, result["score"]), ("evaluated", 5.5))
        self.assertIn("Sizing skipped. design/tune.json needs 1 to 12 parameters", note)
        self.assertEqual(sorted(changes), ["design/amp.spice", tune.SPACE])

    def test_the_prompt_explains_sizing_only_when_it_is_on(self):
        best = {"metrics": {}, "passed": False, "score": 0, "failed": []}
        self.assertNotIn("Numeric sizing is on", cli.build_prompt(self.task, best, []))
        text = cli.build_prompt(self.task, best, [], 16)
        self.assertIn("Numeric sizing is on", text)
        self.assertIn("up to 16 sets of values", text)

    def test_one_search_round_is_one_trial(self):
        space = tune.parse(self.files)
        start = measured(self.task)
        search = tune.Search(space, tune.read(self.files, space), start["rank"])
        status, result, note, diff, changes = cli.size_round(
            self.task, self.files, search
        )
        self.assertEqual(status, "evaluated")
        self.assertRegex(note, rf"^Sized w1=.* · best of {cli.WORKERS} candidates$")
        self.assertEqual(list(changes), ["design/amp.spice"])
        self.assertTrue(diff.startswith("--- design/amp.spice"))
        with patch.object(search, "ask", return_value=[]):
            self.assertEqual(cli.size_round(self.task, self.files, search)[0], "noop")


class SettingsTest(unittest.TestCase):
    def setUp(self):
        # A private Studio home, so the test does not depend on files of the person running it.
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.multiple(studio, HOME=Path(home), PROCESS=None, ACTIVE_JOB=None)
        )
        studio.initialize()

    def test_sizing_is_a_run_setting_left_out_when_off(self):
        plain = campaign.settings(dict(agents="codex", research={}))
        self.assertNotIn("tune", plain)
        self.assertNotIn(
            "tune", campaign.settings(dict(agents="codex", research=dict(tune=0)))
        )
        on = campaign.settings(dict(agents="codex", research=dict(tune=16)))
        self.assertEqual(on, dict(plain, tune=16))
        for bad in (65, -1, 1.5, True):
            with self.assertRaises(ValueError):
                campaign.settings(dict(agents="codex", research=dict(tune=bad)))

    def test_studio_offers_sizing_only_where_a_space_exists(self):
        state = studio.api(dict(op="state"))
        for name, task in state["tasks"].items():
            space = (cli.ROOT / "tasks" / task["domain"] / name / tune.SPACE).is_file()
            self.assertEqual(task.get("sizing", False), space, name)
        self.assertNotIn("sizing", state["tasks"]["ota"])
        data = dict(task="ota", files=[], limits=[], agents="local-tune", iters=8)
        with self.assertRaisesRegex(ValueError, "Name the numbers to size"):
            studio.launch(data, studio.prepare(data)[-1])
        with self.assertRaises(ValueError):
            studio.prepare(dict(data, prompt="Try wider devices."))
        with self.assertRaisesRegex(ValueError, "1 to 100 rounds"):
            studio.launch(
                dict(data, iters=101), studio.prepare(dict(data, iters=101))[-1]
            )


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class ContainerTest(unittest.TestCase):
    def test_the_starter_amplifier_gains_from_a_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(cli, "ROOT", root),
                patch.object(cli, "RUNS", root / "runs"),
            ):
                scaffold.create("analog/amp")
                status, text = run("tune", "amp", "--evals", "9", "--json")
        self.assertEqual(status, 0)
        report = json.loads(text)
        self.assertTrue(report["improved"], report)
        self.assertTrue(report["best"]["passed"])
        self.assertGreater(report["best"]["score"], report["start"]["score"])


if __name__ == "__main__":
    unittest.main()
