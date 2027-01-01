"""Local search over the inputs of a design the Assistant can simulate.

The harness, never a model, picks every point: a sweep of the allowed ranges,
then steps around the best point, then one input at a time to see what moves
what. Two of every three steps go where a straight line through the points already
tested says that the missed limits are met. Every point runs the same fixed test. The result says whether the limits
can be met with these inputs and, when they cannot, which limit holds it back.

It is a search, not a proof: a limit no tested point met may still be reachable
at a point that was not tried. The result always says how many points it rests on.
"""

import math
import random

from harness import tune

BUDGETS = (24, 48, 96)
# One input at a time moves by this share of its value when measuring what it changes.
NUDGE = 0.05


def space(params, whole=()):
    """The Assistant's inputs as a search space. Each row is (key, label, start, low, high)."""
    rows = []
    for key, label, _, low, high in params:
        step = 1 if key in whole else 10 ** math.floor(math.log10((high - low) / 1000))
        if label.endswith("(µm)"):
            # Nothing finer than 5 nm can be drawn in these kits.
            step = max(step, 0.005)
        rows.append(dict(name=key, min=low, max=high, step=step, log=False))
    return rows


def probes(values, grid, sides):
    """Points that differ from values in one input, for measuring what each input moves."""
    out = []
    for param in grid:
        key, here = param["name"], values[param["name"]]
        size = max(param["step"], abs(here) * NUDGE)
        for sign in (1, -1)[:sides]:
            moved = tune.snap(param, here + sign * size)
            if moved == here:
                # Already at the edge of the range: measure the other way.
                moved = tune.snap(param, here - sign * size)
            if moved != here and all(p[1] != key or p[2] != moved for p in out):
                out.append(({**values, key: moved}, key, moved))
    return out


class Guide:
    """Where to step next, from how the tested points near the best one differ from it."""

    MARGIN = 0.02  # aim this far inside each limit, as a share of the limit
    TRIES = 600

    def __init__(self, params, grid, task, seed=0):
        self.grid, self.task = grid, task
        self.rows = {key: (low, high) for key, _, _, low, high in params}
        self.rng = random.Random(seed + 1)
        self.reach = 0.35

    def unit(self, key, value):
        """An input as a share of its range. Sizes act by their ratio, so they go by the logarithm."""
        low, high = self.rows[key]
        return math.log(value / low) / math.log(high / low) if low > 0 else (value - low) / (high - low)

    def back(self, param, u):
        low, high = self.rows[param["name"]]
        u = min(1.0, max(0.0, u))
        return tune.snap(param, low * (high / low) ** u if low > 0 else low + u * (high - low))

    def slopes(self, metric, best, tests):
        """How a measurement changes with each input around the best point, or None with too few points."""
        here = tests[best].get("readings", {}).get(metric)
        if here is None:
            return None
        centre = [self.unit(p["name"], v) for p, v in zip(self.grid, best)]
        rows = []
        for key, test in tests.items():
            value = test.get("readings", {}).get(metric)
            if key != best and value is not None:
                step = [self.unit(p["name"], v) - c for p, v, c in zip(self.grid, key, centre)]
                rows.append((math.sqrt(sum(d * d for d in step)), step, value))
        if len(rows) < 2:
            return None
        # Products and ratios become sums with the logarithm.
        ratio = here > 0 and all(v > 0 for _, _, v in rows)
        turn = math.log if ratio else float
        rows.sort(key=lambda row: row[0])
        width = max(0.05, rows[min(len(rows), len(self.grid) + 1) - 1][0])
        n = len(self.grid)
        left, right = [[0.0] * n for _ in range(n)], [0.0] * n
        for far, step, value in rows:
            weight = math.exp(-((far / width) ** 2)) / max(far, 0.02) ** 2
            change = turn(value) - turn(here)
            for i in range(n):
                right[i] += weight * step[i] * change
                for j in range(n):
                    left[i][j] += weight * step[i] * step[j]
        # An input that never moved gets no slope instead of a wild one.
        held = 1e-3 * max(1e-12, sum(left[i][i] for i in range(n)) / n)
        for i in range(n):
            left[i][i] += held
        return ratio, here, solve(left, right)

    def ask(self, best, tests):
        """A new point that the slopes expect to be better, or None."""
        wanted = [(rule["metric"], bound, rule[bound]) for rule in self.task["constraints"]
                  for bound in ("min", "max") if bound in rule]
        goal = self.task["objective"]
        fits = {m: self.slopes(m, best, tests) for m in {w[0] for w in wanted} | {goal["metric"]}}
        fits = {m: f for m, f in fits.items() if f}
        if not fits:
            return None
        centre = [self.unit(p["name"], v) for p, v in zip(self.grid, best)]
        scale = abs(tests[best]["readings"].get(goal["metric"], 0)) or 1.0

        def cost(step):
            said = {}
            for metric, (ratio, here, slope) in fits.items():
                change = sum(a * b for a, b in zip(slope, step))
                said[metric] = here * math.exp(max(-20, min(20, change))) if ratio else here + change
            missed = 0.0
            for metric, bound, limit in wanted:
                if metric in said:
                    size = abs(limit) or 1.0
                    gap = limit - said[metric] if bound == "min" else said[metric] - limit
                    missed += max(0.0, gap / size + self.MARGIN)
            gain = said.get(goal["metric"], 0.0) / scale * (1 if goal["direction"] == "minimize" else -1)
            # First the limits, then the goal, then the shortest way there.
            return 100 * missed + gain + 0.3 * sum(d * d for d in step)

        step, lowest = [0.0] * len(centre), None
        lowest = cost(step)
        for i in range(self.TRIES):
            size = self.reach * 0.5 ** (i * 5 / self.TRIES)
            trial = [d + (self.rng.uniform(-size, size) if self.rng.random() < 0.5 else 0.0) for d in step]
            trial = [min(1 - c, max(-c, max(-self.reach, min(self.reach, d)))) for d, c in zip(trial, centre)]
            value = cost(trial)
            if value < lowest:
                step, lowest = trial, value
        values = {p["name"]: self.back(p, c + d) for p, c, d in zip(self.grid, centre, step)}
        return None if tuple(values.values()) in tests else values

    def tell(self, improved):
        self.reach = min(0.5, self.reach * 1.5) if improved else max(0.02, self.reach * 0.6)


def solve(left, right):
    """Gauss elimination with the largest pivot. The caller keeps the matrix away from singular."""
    n = len(right)
    rows = [[*line, value] for line, value in zip(left, right)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda k: abs(rows[k][i]))
        rows[i], rows[pivot] = rows[pivot], rows[i]
        for k in range(i + 1, n):
            share = rows[k][i] / rows[i][i]
            for j in range(i, n + 1):
                rows[k][j] -= share * rows[i][j]
    out = [0.0] * n
    for i in reversed(range(n)):
        out[i] = (rows[i][n] - sum(rows[i][j] * out[j] for j in range(i + 1, n))) / rows[i][i]
    return out


def run(params, start, measure, rank, budget, *, known=(), whole=(), seed=0, task=None):
    """Test up to budget new points and say what each input moves.

    start is (values, test). measure(values) returns a test with readings, or an
    error. rank(test) orders tests, higher is better. known holds points tested
    earlier on the same setup as (values, test) pairs: they steer the search and
    are never tested again. measure may raise InterruptedError to stop early: the
    points tested so far are kept in the list passed as points. With task, whose
    limits and goal give the direction, two of every three steps are guided.
    """
    grid = space(params, whole)
    names = [p["name"] for p in grid]
    seen = {tuple(v[k] for k in names): t for v, t in known}
    seen.setdefault(tuple(start[0][k] for k in names), start[1])
    best_key = max(seen, key=lambda k: rank(seen[k]))
    best = dict(zip(names, best_key))
    # Both directions when that leaves two thirds of the tests for the search, else one.
    sides = 2 if 6 * len(grid) <= budget else 1 if 3 * len(grid) <= budget else 0
    hunt = budget - sides * len(grid)
    search = tune.Search(
        grid,
        best,
        rank(seen[best_key]),
        explore=max(0, min(2 * len(grid) + 2, hunt // 2) - (len(seen) - 1 if task else 0)),
        seed=seed,
    )
    search.seen.update(seen)
    guide = Guide(params, grid, task, seed) if task else None
    points = []

    def test(values, phase):
        result = measure(values)
        points.append({"values": values, "test": result, "phase": phase})
        seen[tuple(values[k] for k in names)] = result
        return result

    def walk(most):
        """Sweep and step until most new points are tested or no new point is left nearby."""
        while len(points) < most:
            sweeping = search.swept < search.explore
            # The sweep comes first. A search that starts with many tested points needs less of it.
            aimed = guide and not sweeping and (len(points) - search.explore) % 3 < 2
            aimed = guide.ask(tuple(search.best[k] for k in names), seen) if aimed else None
            if aimed:
                result = test(aimed, "aimed")
                guide.tell(rank(result) > search.rank)
                search.seen.add(tuple(aimed[k] for k in names))
                if rank(result) > search.rank:
                    search.best, search.rank = dict(aimed), rank(result)
                    search.length = max(search.length, 0.1)
                continue
            batch = search.ask(1)
            if not batch and guide and search.length < 0.1:
                # The grid next to the best point is used up. Look a little further away.
                search.length = 0.1
                batch = search.ask(1)
            if not batch:
                break
            result = test(batch[0], "sweep" if sweeping else "step")
            search.tell([(batch[0], rank(result))])

    try:
        walk(hunt)
        best = dict(search.best)
        centre = seen[tuple(best[k] for k in names)]
        moves = []
        for values, key, moved in probes(best, grid, sides):
            if len(points) >= budget:
                break
            old = seen.get(tuple(values[k] for k in names))
            result = old or test(values, "nudge")
            if "readings" in result and "readings" in centre:
                moves.append(
                    {
                        "key": key,
                        "from": best[key],
                        "to": moved,
                        "delta": {
                            m: result["readings"][m] - v
                            for m, v in centre["readings"].items()
                            if m in result["readings"]
                        },
                    }
                )
        if guide:
            # Nudges that were tested before leave tests over. What the new ones taught steers these.
            walk(budget)
    except InterruptedError:
        return {"points": points, "moves": [], "centre": None, "stopped": True}
    # The moves are measured around centre, which a later step may have improved on.
    return {"points": points, "moves": moves, "centre": best, "stopped": False}


def verdict(tests, task):
    """What a set of tested points says about the limits. tests are the points' test results."""
    good = [t for t in tests if "readings" in t]

    def missed(readings):
        return {
            (rule["metric"], bound)
            for rule in task["constraints"]
            for bound in ("min", "max")
            if bound in rule
            and rule["metric"] in readings
            and (
                readings[rule["metric"]] < rule[bound]
                if bound == "min"
                else readings[rule["metric"]] > rule[bound]
            )
        }

    misses = [missed(t["readings"]) for t in good]
    limits = []
    for rule in task["constraints"]:
        seen = [
            t["readings"][rule["metric"]]
            for t in good
            if rule["metric"] in t["readings"]
        ]
        for bound in ("min", "max"):
            if bound not in rule or not seen:
                continue
            best = max(seen) if bound == "min" else min(seen)
            met = sum(
                (v >= rule[bound]) if bound == "min" else (v <= rule[bound])
                for v in seen
            )
            # The best value among points that meet every other limit: what this
            # limit could be set to for a tested point to pass. None when no
            # point met the others at once.
            others = [
                t["readings"][rule["metric"]]
                for t, miss in zip(good, misses)
                if rule["metric"] in t["readings"] and miss <= {(rule["metric"], bound)}
            ]
            limits.append(
                {
                    "metric": rule["metric"],
                    "bound": bound,
                    "limit": rule[bound],
                    "best": best,
                    "met": met,
                    "best_with_every_other_limit_met": (
                        (max(others) if bound == "min" else min(others))
                        if others
                        else None
                    ),
                }
            )
    passed = sum(bool(t.get("passed")) for t in good)
    never = [r for r in limits if not r["met"]]
    # Limits that some point met, listed with how often, when no point met them all.
    state = "pass" if passed else "never" if never else "conflict" if limits else "none"
    return {"state": state, "points": len(good), "passed": passed, "limits": limits}
