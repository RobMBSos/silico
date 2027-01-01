"""Where a design stands, read from the reports, runs and builds saved for it."""

import json
import tempfile
import unittest
from pathlib import Path

from harness import stages


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


def states(found):
    return {s["key"]: s["state"] for s in found}


class StagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_studies_and_distinct_points_across_searches(self):
        for name in ("mos", "vco"):
            root = self.root / name
            write(
                root / "experiments/one.json",
                {"values": {"x": 1}, "readings": {"y": 2}},
            )
            write(root / "experiments/two.json", {"error": "failed"})
            self.assertEqual(
                [s["count"] for s in stages.of(root, {"name": name})][:2], [1, 1]
            )
        point = {
            "values": {"gate": 1},
            "test": {"readings": {"nf_db": 2}, "passed": True},
        }
        for i, key in enumerate(("a", "a", "b")):
            write(
                self.root / f"assistant/{i}.json",
                {
                    "bench": "lna",
                    "options": [dict(point, setup=key)],
                    "search": {
                        "setup": key,
                        "points": [point, dict(point, values={"gate": 1.0})],
                    },
                },
            )
        # Two setups are two tested points. Only the setup in use now says whether the design meets its limits.
        self.assertEqual(
            [s["count"] for s in stages.of(self.root, {"name": "lna"})][:3], [3, 2, 1]
        )

    def test_an_untouched_design_has_the_request_next(self):
        found = stages.of(self.root, {"name": "ota"})
        self.assertEqual(
            [s["key"] for s in found],
            ["request", "simulated", "limits", "layout", "checked"],
        )
        self.assertEqual(states(found)["request"], "next")
        self.assertEqual(set(states(found).values()), {"next", "todo"})

    def test_simulated_coils_are_part_of_the_answer(self):
        limits = {"s21_db": {"min": 20}, "s11_db": {"max": -10}}
        state = {"state": "Done", "limits": limits, "after": {"passed": False, "readings": {"s21_db": 19.9, "s11_db": -12}}, "tuned": None}
        self.assertIsNone(stages.coils(self.root))
        write(self.root / "coils.json", state)
        self.assertEqual(stages.coils(self.root), {"passed": False, "tuned": False, "missed": ["s21_db"], "saved": False})
        write(self.root / "coils.json", {**state, "tuned": {"better": True, "passed": True, "readings": {"s21_db": 20.1, "s11_db": -11}}})
        self.assertEqual(stages.coils(self.root), {"passed": True, "tuned": True, "missed": [], "saved": False})
        write(self.root / "coils.json", {"state": "Running"})
        self.assertIsNone(stages.coils(self.root))

    def test_rf_reports_count_points_and_have_no_layout_stage(self):
        failing = {"readings": {"s21_db": 11}, "passed": False}
        report = {"bench": "lna", "options": [{"test": failing}, {"test": failing}]}
        report["search"] = {"points": [{"test": failing}, {"test": {"error": "x"}}]}
        write(self.root / "assistant" / "20261215-100000-aaaaaaaa.json", report)
        write(self.root / "assistant" / "broken.json", "not json")
        found = stages.of(self.root, {"name": "lna"})
        self.assertEqual(
            states(found),
            {
                "request": "done",
                "simulated": "done",
                "limits": "next",
                "layout": "none",
                "checked": "none",
            },
        )
        self.assertEqual(found[1]["count"], 3)
        report["options"][1]["test"] = {"readings": {"s21_db": 16}, "passed": True}
        write(self.root / "assistant" / "20261215-100001-aaaaaaaa.json", report)
        self.assertEqual(
            states(stages.of(self.root, {"name": "lna"}))["limits"], "done"
        )

    def test_runs_and_builds_move_a_design_to_a_checked_layout(self):
        job = self.root / "jobs" / "20261215-100000-abcdef"
        write(job / "selection.json", {"task": "ota"})
        rows = [
            {"status": "baseline", "passed": False, "metrics": {"fom": 1}},
            {"status": "discard", "passed": True, "metrics": {"fom": 2}},
            {"status": "noop", "passed": False, "metrics": {}},
        ]
        write(job / "runs" / "experiments.jsonl", "\n".join(map(json.dumps, rows)))
        other = self.root / "jobs" / "20261215-100001-abcdef"
        write(other / "selection.json", {"task": "mul16"})
        found = stages.of(self.root, {"name": "ota"})
        # A discarded trial that passed is not the design the run kept.
        self.assertEqual(
            states(found),
            {
                "request": "done",
                "simulated": "done",
                "limits": "next",
                "layout": "todo",
                "checked": "todo",
            },
        )
        self.assertEqual(found[1]["count"], 2)
        rows.append({"status": "keep", "passed": True, "metrics": {"fom": 3}})
        write(job / "runs" / "experiments.jsonl", "\n".join(map(json.dumps, rows)))
        self.assertEqual(
            states(stages.of(self.root, {"name": "ota"}))["layout"], "next"
        )
        write(
            self.root / "builds" / "one" / "build.json",
            {"task": "ota", "passed": False, "state": "Failed"},
        )
        # A build that broke before the shapes were drawn is not a layout, and the page can say so.
        found = stages.of(self.root, {"name": "ota"})[3]
        self.assertEqual((found["state"], found["tried"], found["building"]), ("next", 1, False))
        write(
            self.root / "builds" / "one" / "build.json",
            {"task": "ota", "passed": False, "state": "Failed", "geometry": "a" * 64},
        )
        self.assertEqual(
            states(stages.of(self.root, {"name": "ota"}))["checked"], "next"
        )
        write(
            self.root / "builds" / "two" / "build.json", {"task": "ota", "passed": True}
        )
        self.assertEqual(
            set(states(stages.of(self.root, {"name": "ota"})).values()), {"done"}
        )

    def test_a_study_counts_each_option_once_and_has_no_limits(self):
        curve = {"readings": {"Tuning span (MHz)": 210}}
        report = {
            "bench": "vco",
            "options": [{"result": curve | {"rows": [[0, 5.7]]}, "test": curve}] * 2,
        }
        write(self.root / "assistant" / "20261215-100000-aaaaaaaa.json", report)
        found = stages.of(self.root, {"name": "vco"})
        self.assertEqual(
            states(found),
            {
                "request": "done",
                "simulated": "done",
                "limits": "none",
                "layout": "none",
                "checked": "none",
            },
        )
        self.assertEqual(found[1]["count"], 2)
        self.assertEqual(states(stages.of(self.root, {"name": ""}))["limits"], "none")

    def test_a_mixer_study_is_judged_by_its_two_limits(self):
        def after(name, loss, corner):
            readings = {"Conversion loss at 1 Hz (dB)": loss, "Flicker corner upper bound (kHz)": corner}
            write(self.root / "experiments" / f"20261215-10000{name}-aaaaaaaa.json", {"values": {"width": 20 + name}, "readings": readings})
            return states(stages.of(self.root, {"name": "mixer"}))["limits"]

        self.assertEqual(after(0, 9, 1), "next")
        self.assertEqual(after(1, 3, 1), "done")


if __name__ == "__main__":
    unittest.main()
