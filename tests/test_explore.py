"""The local search: what it tests, what it concludes and what it says each input moves."""

import unittest

from harness import cli, explore

PARAMS = [
    ("width", "XM1 width (µm)", 100, 20, 400),
    ("coil", "XLg (nH)", 3, 0.05, 10),
    ("bias", "XRB length (µm)", 20, 5, 80),
]


def task(gain, power=2.0):
    return {
        "objective": {"metric": "nf_db", "direction": "minimize"},
        "constraints": [
            {"metric": "gain_db", "min": gain},
            {"metric": "pdc_mw", "max": power},
        ],
    }


def amplifier(values):
    """A made-up amplifier: gain grows with width and saturates, and width costs power."""
    width, coil, bias = values["width"], values["coil"], values["bias"]
    gain = 16 * width / (width + 60) - (coil - 4) ** 2 / 8
    return {
        "gain_db": gain,
        "pdc_mw": width / 100 + 20 / bias / 10,
        "nf_db": 1 + 40 / width + bias / 100,
    }


def bench(spec, calls):
    def measure(values):
        calls.append(dict(values))
        readings = amplifier(values)
        result = cli.judge(spec, readings)
        return {
            "readings": readings,
            "passed": result["passed"],
            "failed": result["failed"],
        }

    def rank(test):
        return (
            cli.judge(spec, test["readings"])["rank"] if "readings" in test else [-1, 0]
        )

    return measure, rank


class ExploreTest(unittest.TestCase):
    def search(self, spec, budget=48, known=()):
        calls = []
        measure, rank = bench(spec, calls)
        start = {key: value for key, _, value, *_ in PARAMS}
        found = explore.run(
            PARAMS, (start, measure(start)), measure, rank, budget, known=known
        )
        calls.pop(0)
        return found, calls, measure, start

    def test_space_keeps_the_ranges_and_gives_a_readable_step(self):
        grid = explore.space(PARAMS)
        self.assertEqual(
            [(p["min"], p["max"]) for p in grid], [(20, 400), (0.05, 10), (5, 80)]
        )
        self.assertEqual([p["step"] for p in grid], [0.1, 0.001, 0.01])
        self.assertEqual(
            explore.space([("bits", "Bits", 6, 2, 16)], whole=("bits",))[0]["step"], 1
        )

    def test_a_reachable_limit_is_found(self):
        found, calls, measure, _ = self.search(task(gain=10))
        tests = [p["test"] for p in found["points"]]
        self.assertEqual(len(calls), len(found["points"]))
        self.assertLessEqual(len(calls), 48)
        self.assertEqual(explore.verdict(tests, task(gain=10))["state"], "pass")
        # Every point is new, inside its range and on the grid.
        self.assertEqual(len({tuple(c.values()) for c in calls}), len(calls))
        for call in calls:
            for key, _, _, low, high in PARAMS:
                self.assertTrue(low <= call[key] <= high)
        self.assertEqual(
            {p["phase"] for p in found["points"]}, {"sweep", "step", "nudge"}
        )

    def test_an_unreachable_limit_is_named_with_the_best_value_seen(self):
        spec = task(gain=20)
        found, calls, _, _ = self.search(spec)
        result = explore.verdict([p["test"] for p in found["points"]], spec)
        self.assertEqual(result["state"], "never")
        gain = next(r for r in result["limits"] if r["metric"] == "gain_db")
        self.assertEqual(gain["met"], 0)
        # The gain of the made-up amplifier can never pass 16 dB.
        self.assertLess(gain["best"], 16)
        self.assertGreater(gain["best"], 12)
        self.assertEqual(result["points"], len(calls))

    def test_limits_met_one_at_a_time_but_never_together_are_a_conflict(self):
        # 13 dB needs a width near 260 µm, which draws more than 2.6 mW.
        spec = task(gain=13, power=1.5)
        found, _, _, _ = self.search(spec)
        result = explore.verdict([p["test"] for p in found["points"]], spec)
        self.assertEqual(result["state"], "conflict")
        self.assertTrue(all(r["met"] for r in result["limits"]))
        self.assertEqual(result["passed"], 0)

    def test_moves_say_what_each_input_changes_around_the_best_point(self):
        found, _, _, _ = self.search(task(gain=20))
        moves = found["moves"]
        self.assertEqual({m["key"] for m in moves}, {"width", "coil", "bias"})
        self.assertEqual(len(moves), 6)
        wider = next(m for m in moves if m["key"] == "width" and m["to"] > m["from"])
        self.assertGreater(wider["delta"]["pdc_mw"], 0)
        bias = [m for m in moves if m["key"] == "bias"]
        # Bias length does not enter the gain of the made-up amplifier at all.
        self.assertTrue(all(abs(m["delta"]["gain_db"]) < 1e-9 for m in bias))

    def test_a_small_budget_measures_one_direction_only(self):
        found, calls, _, _ = self.search(task(gain=20), budget=12)
        self.assertLessEqual(len(calls), 12)
        self.assertEqual(len(found["moves"]), 3)

    def test_known_points_are_not_tested_again(self):
        spec = task(gain=20)
        calls = []
        measure, rank = bench(spec, calls)
        start = {key: value for key, _, value, *_ in PARAMS}
        first = explore.run(PARAMS, (start, measure(start)), measure, rank, 24)
        known = [(p["values"], p["test"]) for p in first["points"]]
        again, calls, _, _ = self.search(spec, budget=24, known=known)
        old = {tuple(v.values()) for v, _ in known}
        self.assertTrue(calls)
        self.assertFalse(old & {tuple(c.values()) for c in calls})

    def test_aimed_steps_meet_limits_that_pull_against_each_other(self):
        """A regulator whose current hangs on one width. The points tested say which way to go."""
        params = [("pair", "", 4, 1, 20), ("length", "", 0.5, 0.15, 2), ("bias", "", 4, 1, 20), ("fingers", "", 120, 40, 300)]
        spec = {
            "objective": {"metric": "area", "direction": "minimize"},
            "constraints": [{"metric": "iq", "max": 22}, {"metric": "pm", "min": 55}, {"metric": "error", "max": 14}],
        }

        def measure(v):
            readings = {
                "iq": 5.6 * v["bias"] + 8,
                "pm": 95 - 9 * (v["length"] * v["pair"]) ** 0.5 - v["fingers"] / 12 + 3 * v["bias"] ** 0.5,
                "error": 25 / (v["pair"] * v["length"] * v["bias"]) ** 0.5,
                "area": 10 + 0.6 * v["fingers"] + 2 * v["pair"] * v["length"],
            }
            result = cli.judge(spec, readings)
            return {"readings": readings, "passed": result["passed"], "failed": result["failed"]}

        start = {key: value for key, _, value, *_ in params}
        for seed in range(8):
            with self.subTest(seed=seed):
                found = explore.run(
                    params, (start, measure(start)), measure, lambda t: cli.judge(spec, t["readings"])["rank"],
                    24, whole=("fingers",), seed=seed, task=spec,
                )
                self.assertEqual(len(found["points"]), 24)
                self.assertIn("aimed", {p["phase"] for p in found["points"]})
                self.assertTrue(any(p["test"]["passed"] for p in found["points"]))

    def test_stopping_keeps_the_points_tested_so_far(self):
        spec = task(gain=20)
        calls = []
        measure, rank = bench(spec, calls)
        start = {key: value for key, _, value, *_ in PARAMS}

        def limited(values):
            if len(calls) >= 6:
                raise InterruptedError
            return measure(values)

        found = explore.run(PARAMS, (start, measure(start)), limited, rank, 48)
        self.assertTrue(found["stopped"])
        self.assertEqual(len(found["points"]), 5)
        self.assertEqual(found["moves"], [])

    def test_what_a_missed_limit_could_reach_with_the_others_met(self):
        spec = {
            "constraints": [
                {"metric": "gain", "min": 15},
                {"metric": "power", "max": 2},
                {"metric": "match", "max": -10},
            ]
        }
        tests = [
            # Most gain of all, but over the power limit: it does not count.
            {"readings": {"gain": 14, "power": 3, "match": -12}},
            {"readings": {"gain": 12, "power": 1.9, "match": -11}},
            {"readings": {"gain": 11, "power": 1.5, "match": -15}},
            # Meets gain and power, misses match.
            {"readings": {"gain": 15.5, "power": 1.8, "match": -8}},
        ]
        rows = {
            (r["metric"], r["bound"]): r for r in explore.verdict(tests, spec)["limits"]
        }
        gain = rows["gain", "min"]
        self.assertEqual((gain["best"], gain["met"]), (15.5, 1))
        self.assertEqual(gain["best_with_every_other_limit_met"], 12)
        self.assertEqual(rows["match", "max"]["best_with_every_other_limit_met"], -8)
        # No point meets gain and match together, so nothing can be said for power.
        self.assertIsNone(rows["power", "max"]["best_with_every_other_limit_met"])

    def test_a_failed_simulation_ranks_last_and_is_left_out_of_the_verdict(self):
        spec = task(gain=10)
        calls = []
        measure, rank = bench(spec, calls)
        start = {key: value for key, _, value, *_ in PARAMS}

        def flaky(values):
            return {"error": "no result"} if values["coil"] > 8 else measure(values)

        found = explore.run(PARAMS, (start, measure(start)), flaky, rank, 48)
        tests = [p["test"] for p in found["points"]]
        self.assertTrue(any("error" in t for t in tests))
        result = explore.verdict(tests, spec)
        self.assertEqual(result["points"], sum("readings" in t for t in tests))


if __name__ == "__main__":
    unittest.main()
