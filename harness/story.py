"""What happened in one design so far, worked out from its saved runs.

The Assistant saves one report per run. Read alone, a report always ends in
one more experiment. This reads all of them together and says what the design
has to do, what was tested, which input matters, which limit no local test can
answer, and whether another run of the same kind can still teach anything.
No model is asked: every sentence comes from a saved number.
"""

import collections
import functools
import itertools
import json
import math
import re
import subprocess
import tomllib
from pathlib import Path

from harness import conditions as at_test
from harness import asks, assistant, cli, context, explore, radar, rf, spread, stages, studies, tune


def reports(root, live=True):
    """Saved reports with options, oldest first. live=False leaves out the one that is still running."""
    found = []
    for path in stages.files(root / "assistant", "*.json"):
        try:
            report = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (
            isinstance(report, dict)
            and isinstance(report.get("options"), list)
            and (live or assistant.ended(root, {"id": path.stem, **report}))
        ):
            found.append({"id": path.stem, **report})
    return found


def by_hand(root, bench):
    """Versions tested by hand, as reports of one option: the plan can choose one of those too."""
    for path in stages.files(root / "experiments", "*.json"):
        try:
            study = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(study, dict) or not isinstance(study.get("values"), dict):
            continue
        option = {"values": study["values"], "test": {"readings": study.get("readings") or {}}, "result": study}
        # A study of another kind, from before this design changed its test, has no such numbers.
        if reading(option, bench):
            yield {"id": path.stem, "bench": bench, "options": [option], "manual": True}


def gathered(root, kinds=(), live=True):
    """Every saved run of a design, oldest first, with the versions tested by hand of these kinds."""
    saved = reports(root, live)
    for bench in ("vco", *studies.JUDGED):
        if bench in kinds or any(r.get("bench") == bench for r in saved):
            saved.extend(by_hand(root, bench))
    return sorted(saved, key=lambda r: str(r.get("id")))


def words(saved, asking=""):
    """What the person asked, oldest first, so that a later number replaces an earlier one.

    Studio writes some follow-up requests itself and quotes measurements in them. Those are not wishes."""
    own = [str(r.get("own") or "") for r in saved[1:]]
    return "\n".join(x for x in [str(saved[0].get("prompt") or ""), *own, asking] if x)


def at_target(result, target):
    """The swing where the tuning curve crosses a frequency, by a straight line."""
    for (_, f, a), (_, g, b) in itertools.pairwise(result["rows"]):
        if f != g and min(f, g) <= target <= max(f, g):
            return a + (b - a) * (target - f) / (g - f)
    return None


def reading(option, bench, target=None):
    """The numbers of one tested option, or None. An oscillator is read at the target in use."""
    test = option.get("test")
    if not option.get("values") or not isinstance(test, dict) or "readings" not in test:
        return None
    found = {k: v for k, v in test["readings"].items() if type(v) in (int, float)}
    if judged := studies.judge(bench):
        values = judged.metrics(found)
        return values if judged.NEEDS <= values.keys() else None
    if bench == "vco":
        if not {"Minimum (GHz)", "Maximum (GHz)"} <= found.keys():
            return None
        low, high = (found[f"{k} (GHz)"] for k in ("Minimum", "Maximum"))
        own = option["values"]["target"]
        target = own if target is None else target
        if (target > 7.5) != (own > 7.5):
            return None
        found = {"centre_ghz": (low + high) / 2, "low_ghz": low, "high_ghz": high}
        # How far the target sits inside the range. Negative means outside it.
        found["margin_mhz"] = min(target - low, high - target) * 1000
        # The noise was measured at one frequency and says nothing about another.
        if studies.NOISE in test["readings"] and own == target:
            found["noise_dbc"] = test["readings"][studies.NOISE]
        result = option.get("result")
        swing = at_target(result, target) if isinstance(result, dict) and result.get("rows") else None
        if swing is not None:
            found["swing_v"] = swing
    return found or None


def conditions(option, bench):
    """What a version was tested with, apart from its limits. An older run may not say all of it."""
    said, setup = option.get("evaluation"), option.get("setup") or ""
    # A circuit that the inputs could not be written into gave no source, and it is still the one tested.
    source = option.get("source", option.get("circuit"))
    if not isinstance(said, dict):
        said, kept = None, {"setup": setup}
    else:
        kept = {k: v for k, v in said.items() if k not in ("source", "limits", "objective")}
    if bench not in assistant.SLOTS and bench not in assistant.NAMED:
        # The inputs write the whole design of these, so there is no circuit apart from them.
        return context.digest([kept]) if said else setup
    if isinstance(source, str):
        # Two versions are the same circuit when only the fields that an input changes differ.
        kept["circuit"] = assistant.template(bench, source).strip()
    elif said is None:
        return setup
    else:
        # Without its source, only the same setup is surely the same circuit.
        kept["setup"] = setup
    return context.digest([kept])


def failure(option):
    """Why the test of an option gave no numbers, or nothing when it did not fail."""
    test = option.get("test")
    if not option.get("values") or not isinstance(test, dict):
        return ""
    if test.get("error"):
        return str(test["error"])
    if "readings" in test and not test["readings"]:
        return "; ".join(map(str, test.get("failed") or []))
    return ""


def newest(saved, bench):
    """The last option that went to this test and the id of its report.

    A test that failed counts too. What it asked for is newer than the numbers before it. An idea
    that was never tested does not count.
    """
    for report in reversed(saved):
        if report.get("bench") == bench:
            for option in reversed(report["options"]):
                asked = isinstance(option.get("evaluation"), dict) or bench == "vco"
                if reading(option, bench) or asked and failure(option):
                    return option, str(report.get("id"))
    return {}, ""


@functools.lru_cache(maxsize=256)
def began(job, path):
    """A design file as it was when a local run started: the run may have changed it since."""
    from harness import studio

    first = studio.job_git(Path(job), "rev-list", "--max-parents=0", "HEAD").split()[0]
    return studio.job_git(Path(job), "show", f"{first}:{path}")


def local(job, bench, option):
    """What a local run tested with, read from the copy it keeps: limits, goal and conditions."""
    (held,) = stages.files(job / "tasks", f"*/{bench}/task.toml")
    files = context.inputs(held.parent)
    config = tomllib.loads(files["task.toml"])
    said = option.get("evaluation")
    image = (said or {}).get("image") or "unknown"
    task = {**config, "snapshot": files, "image_id": image}
    found = {"limits": spread.bounds(config), "objective": config.get("objective"), "used": at_test.settings(config)}
    drawn = sorted(k for k in files if k.startswith("design/") and k != tune.SPACE)
    source = files[drawn[0]] if len(drawn) == 1 else "\n".join(files[k] for k in drawn)
    if len(drawn) == 1 and '"keep"' in (job / "runs/experiments.jsonl").read_text():
        try:
            source = began(str(job), str((held.parent / drawn[0]).relative_to(job)))
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
    if option and not isinstance(said, dict):
        # An older version only keeps a digest of its whole test. The same digest is the same test, and
        # with any other one nobody knows what it was tested with.
        task = {**config, "snapshot": files, "image_id": cli.image_for(bench)}
        if option.get("setup") and option["setup"] == assistant.setup(bench, task):
            return {**found, "now": conditions(option, bench)}
    try:
        seen = assistant.evaluation(bench, task, source)
    except ValueError:
        seen = {"files": context.digest(files)}
    return {**found, "now": conditions({"evaluation": seen, "source": source}, bench)}


def in_use(root, saved, bench):
    """The test in use: limits, goal and conditions, always the three of one run, and which run it is.

    It is the last run that measured, or tried to: one of the Assistant, or a local run that is newer.
    """
    option, last = newest(saved, bench)
    said = option.get("evaluation") or {}
    use = {"limits": said.get("limits"), "objective": said.get("objective")}
    use |= {"now": conditions(option, bench), "last": last, "job": False, "used": option.get("used")}
    for path in reversed(stages.files(root / "jobs", "*/selection.json")):
        if path.parent.name <= last:
            break
        try:
            if json.loads(path.read_text()).get("task") == bench:
                return {**local(path.parent, bench, option), "last": path.parent.name, "job": True}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return use


def rescored(test, numbers, own, rules):
    """Whether a point passes the limits in use, which may be newer than its own."""
    if rules is None or own == rules:
        return bool(test.get("passed"))
    return all(
        metric in numbers and meets(bounds, numbers[metric]) for metric, bounds in rules.items()
    )


def verdicts(root, bench):
    """Whether each option tested in the conditions in use passes the limits in use, by report and place."""
    saved, found = reports(root, live=False), {}
    use = in_use(root, saved, bench)
    now, rules = use["now"], use["limits"]
    for report in saved if rules else ():
        for i, option in enumerate(report["options"]):
            numbers = reading(option, bench) if report.get("bench") == bench else None
            if numbers and conditions(option, bench) == now:
                own = (option.get("evaluation") or {}).get("limits")
                found[report["id"], i] = rescored(option["test"], numbers, own, rules)
    return found


def points(saved, bench, target=None, use=None):
    """Every distinct point tested under the conditions in use, in the order it was first measured.

    An oscillator is judged at its last target, or at another one asked for here. use is the
    test in use, when a local run may have set a newer one than the last of these reports.
    """
    found, (active, _) = {}, newest(saved, bench)
    if bench == "mixer":
        lo = target if target is not None else active.get("values", {}).get("lo", 5.8)
    if bench != "vco":
        target = None
    elif target is None and active:
        target = active["values"]["target"]
    now = use["now"] if use else conditions(active, bench)
    rules = use["limits"] if use else (active.get("evaluation") or {}).get("limits")

    def add(values, option, where):
        if bench == "mixer" and (values or {}).get("lo", 5.8) != lo:
            return
        numbers = reading({**option, "values": values}, bench, target)
        if numbers is None:
            return
        exact = target is None or values["target"] == target
        if not exact:
            values = {**values, "target": target}
        # Older runs offered fewer inputs: the others were at their starting value.
        values = assistant.complete(bench, values)
        key = assistant.point(values)
        if key in found and not exact:
            return
        if key in found and "noise_dbc" in found[key]["readings"] and "noise_dbc" not in numbers:
            # The same point once more, without its noise: what was measured before still stands.
            return
        test, own = option["test"], (option.get("evaluation") or {}).get("limits")
        # An oscillator study has no pass or fail: it is judged by its target.
        if bench == "vco":
            passed = numbers["margin_mhz"] >= 0
        elif judged := studies.judge(bench):
            passed = judged.rank(numbers)[0] == 0
        else:
            passed = rescored(test, numbers, own, rules)
        # The last place it was measured is the one that can be opened and used.
        first = found.get(key, {"first": where["report"]})["first"]
        found[key] = {"values": values, "readings": numbers, "passed": passed, "first": first}
        found[key] |= where

    for report in saved:
        if report.get("bench") != bench:
            continue
        mine = [(i, o) for i, o in enumerate(report["options"]) if conditions(o, bench) == now]
        manual = bool(report.get("manual"))
        for i, option in mine:
            where = {"report": report["id"], "option": None if manual else i, "manual": manual}
            add(option.get("values"), option, where)
        search = report.get("search") if isinstance(report.get("search"), dict) else {}
        # A search belongs to the conditions of the options it started from.
        for row in (search.get("points") or []) if mine else []:
            if not row.get("values"):
                continue
            row = {**row, "evaluation": mine[0][1].get("evaluation")}
            if assistant.point(assistant.complete(bench, row["values"])) not in found:
                add(row["values"], row, {"report": report["id"], "option": None, "manual": False})
    return list(found.values())


def simulated_chips(root, saved, bench, use):
    """How many simulated chips of each version met the limits in use, by the version's own inputs."""
    found, sources = {}, {}
    for report in saved:
        for option in report["options"] if report.get("bench") == bench else ():
            if option.get("values") and isinstance(option.get("source"), str):
                sources[option["source"]] = assistant.point(assistant.complete(bench, option["values"]))
    # The results page of a build simulates chips of the same circuit. A build keeps the name of its tools,
    # and a test keeps their fingerprint: the installed name stands for the fingerprint of the last test.
    pinned = (newest(saved, bench)[0].get("evaluation") or {}).get("image")
    for path in stages.files(root / "builds", "*/chips.json"):
        try:
            info, result = (json.loads(path.with_name(n).read_text()) for n in ("build.json", "chips.json"))
            if info.get("task") != bench:
                continue
            files = context.inputs(path.parent / "task")
            config = tomllib.loads(files["task.toml"])
            source = files[assistant.design_file(files)]
            if source not in sources:
                continue
            image = pinned if pinned and info["image"] == cli.image_for(bench) else info["image"]
            seen = assistant.evaluation(bench, {**config, "snapshot": files, "image_id": image}, source)
            same = conditions({"evaluation": seen, "source": source}, bench) == use["now"]
            if same and seen["limits"] == use["limits"] and result["chips"]:
                found[sources[source]] = chip_count(result)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for report in saved:
        if report.get("bench") != bench or report.get("manual"):
            continue
        for i, option in enumerate(report["options"]):
            if not option.get("values") or conditions(option, bench) != use["now"]:
                continue
            path = root / "assistant" / "chips" / f"{report['id']}-{i}.json"
            try:
                kept = None if path.is_symlink() else json.loads(path.read_text())
                said, result = kept["evaluation"], kept["result"]
                passed, count = result["passed"], result["chips"]
            except (OSError, ValueError, KeyError, TypeError):
                continue
            same = all(said.get(k) == v for k, v in (option.get("evaluation") or {}).items() if k != "limits" and k != "objective")
            if same and said.get("limits") == use["limits"] and type(passed) is int and type(count) is int and count:
                found[assistant.point(assistant.complete(bench, option["values"]))] = chip_count(result)
    return found


def built(root, saved, bench, best, remade):
    """The newest layout or export of this design, and whether it holds the version that leads."""
    from harness import build

    sources = {}
    for report in saved:
        for option in report["options"] if report.get("bench") == bench else ():
            if option.get("values") and isinstance(option.get("source"), str):
                sources[option["source"].strip()] = assistant.point(assistant.complete(bench, option["values"]))
    lead = None if remade and remade["leads"] else best and assistant.point(best["values"])
    for path in reversed(stages.files(root / "builds", "*/build.json")):
        try:
            info = json.loads(path.read_text())
            if info.get("task") != bench or info.get("fields"):
                continue
            files = context.inputs(path.parent / "task")
            source = files[assistant.design_file(files)].strip()
        except (OSError, ValueError, KeyError):
            continue
        active = build.active(path.parent.resolve())
        if not active and info.get("passed") is None:
            continue
        # Searched points keep no source, so the sizes are written into the circuit of this build and compared.
        same = info.get("job") == remade["job"] if lead is None and remade else sources.get(source) == lead
        if not same and lead is not None:
            try:
                same = assistant.candidate(bench, source, best["values"]).strip() == source
            except (ValueError, KeyError, TypeError):
                same = False
        return {"id": path.parent.name, "job": info.get("job"), "same": bool(same),
                "state": "building" if active else "passed" if info["passed"] else "failed"}
    return None


def meets(rule, value):
    return ("min" not in rule or value >= rule["min"]) and (
        "max" not in rule or value <= rule["max"]
    )


def chip_count(result):
    """How many simulated chips pass, and the limits that the others miss, the most missed first."""
    rows = [m for m in result.get("metrics") or [] if isinstance(m, dict) and isinstance(m.get("metric"), str)]
    missed = sorted(([m["metric"], m["failed"]] for m in rows if type(m.get("failed")) is int and m["failed"] > 0), key=lambda m: -m[1])
    # With room: a search can aim further inside the limits that these chips miss.
    return {"passed": result["passed"], "count": result["chips"], **({"missed": missed[:3]} if missed else {}), **({"room": True} if spread.room(result) else {})}


def close(rule, value):
    """Met with no more than 1 % to spare. The page marks the same limits."""
    if rule["metric"] in ("illegal_lines", "decisions"):
        return False
    return any(b in rule and rule[b] not in (0, value) and abs(value - rule[b]) <= 0.01 * abs(rule[b]) for b in ("min", "max"))


def merged(*groups):
    """One row per metric with the tightest of all its limits. The first group that names it wins."""
    rows = {}
    for rule in itertools.chain(*groups):
        row = rows.setdefault(rule["metric"], {"metric": rule["metric"]})
        for key in ("label", "unit"):
            if key in rule:
                row.setdefault(key, rule[key])
        for bound, tighter in (("min", max), ("max", min)):
            if bound in rule:
                row[bound] = tighter(row.get(bound, rule[bound]), rule[bound])
    return list(rows.values())


def shortfall(point, rules):
    """How much is missing in all, each limit in shares of its own size. No number counts as all of it."""
    total = 0.0
    for rule in rules:
        value = point["readings"].get(rule["metric"])
        if value is None:
            total += 1
        if value is None or meets(rule, value):
            continue
        bound = rule["min"] if "min" in rule and value < rule["min"] else rule["max"]
        total += abs(value - bound) / (abs(bound) or 1)
    return total


def choose(found, bench, rules, goal):
    """The point to carry on with, and why it is that one."""
    if not found:
        return None, ""
    if judged := studies.judge(bench):
        best = min(found, key=lambda p: judged.rank(p["readings"]))
        good = sum(p["passed"] for p in found)
        return best, "closest" if not good else "only" if good == 1 else "noise"
    if bench == "vco":
        inside = [p for p in found if p["passed"]]
        if not inside:
            return max(found, key=lambda p: p["readings"]["margin_mhz"]), "closest"
        # A version with its noise measured here comes before one that only holds the frequency,
        # and one that meets every limit before one with more margin that misses one.
        inside = [p for p in inside if "noise_dbc" in p["readings"]] or inside
        inside = [p for p in inside if rules and not shortfall(p, rules)] or inside
        # Among ranges that hold the target about as well, the quieter one is better.
        edge = 0.9 * max(p["readings"]["margin_mhz"] for p in inside)
        near = [p for p in inside if p["readings"]["margin_mhz"] >= edge]
        quiet = [p for p in near if "noise_dbc" in p["readings"]]
        if quiet:
            best = min(quiet, key=lambda p: p["readings"]["noise_dbc"])
            return best, "only" if len(quiet) == 1 else "noise"
        # Without a noise test, the larger swing is the better guess.
        return max(near, key=lambda p: p["readings"].get("swing_v", 0)), (
            "only" if len(inside) == 1 else "swing"
        )
    if not rules:
        return found[-1], "latest"
    passing = [p for p in found if p["passed"] and not shortfall(p, rules)]
    if not passing:
        return min(found, key=lambda p: shortfall(p, rules)), "closest"
    metric = (goal or {}).get("metric")
    ranked = [p for p in passing if metric in p["readings"]]
    if not ranked:
        return passing[-1], "latest"
    pick = max if goal["direction"] == "maximize" else min
    return pick(ranked, key=lambda p: p["readings"][metric]), (
        "only" if len(passing) == 1 else "objective"
    )


HELD = "Other supply voltages: the test holds the supply at 1.8 V."
ENDS = "Slow or fast transistors in the cold or the heat: the five process corners run at 27 °C, and only typical parts at −40 and 125 °C."
QUIET = "Noise: no test here measures it for this circuit."
# What the fixed test of a circuit leaves out, so that nobody takes a pass for more than it is.
UNSEEN = {
    "ldo": ["Other input voltages for most numbers: only line regulation and dropout move the input. The rest is measured at 1.8 V.",
            ENDS, "The noise of the reference: the test feeds an ideal reference voltage and bias current, so the noise is that of the regulator alone."],
    "miller": [HELD, ENDS, QUIET],
    "ota5t": [HELD, ENDS, QUIET],
    "comparator": [HELD, ENDS, "Slow noise: the noise reading is thermal noise with typical parts at 27 °C. Flicker noise is left out."],
    "iref": [ENDS, QUIET],
    "ringosc": [HELD, ENDS, "Jitter and phase noise: no test here measures them for this circuit."],
}


def effects(found, bench, params, watch):
    """What each input did, from two points that differ in that input alone."""
    rows = []
    for key, label, *_ in params:
        seen = sorted({float(p["values"][key]) for p in found if key in p["values"]})
        if key == "target" or not seen:
            continue
        row = {"key": key, "label": label, "low": seen[0], "high": seen[-1], "moves": []}
        alike = {}
        for p in found:
            rest = tuple(sorted((k, float(v)) for k, v in p["values"].items() if k != key))
            alike.setdefault(rest, []).append(p)
        size = lambda p: float(p["values"][key])  # noqa: B023, E731
        pairs = [(min(g, key=size), max(g, key=size)) for g in alike.values() if len(g) > 1]
        pairs = [(a, b) for a, b in pairs if size(a) < size(b)]
        if pairs:
            a, b = max(pairs, key=lambda p: size(p[1]) - size(p[0]))
            row |= {"from": a["values"][key], "to": b["values"][key]}
            for metric in watch:
                x, y = a["readings"].get(metric), b["readings"].get(metric)
                if x is None or y is None:
                    continue
                if metric == "centre_ghz":
                    # Compared with the width of the range, not with the carrier itself.
                    little = abs(y - x) < 0.1 * (a["readings"]["high_ghz"] - a["readings"]["low_ghz"])
                elif metric == "noise_dbc":
                    little = abs(y - x) < 1
                else:
                    little = abs(y - x) < 0.02 * max(abs(x), abs(y))
                row["moves"].append({"metric": metric, "before": x, "after": y, "little": little})
        row["state"] = "fixed" if len(seen) == 1 else "seen" if row["moves"] else "mixed"
        rows.append(row)
    return rows


def repeats(text, found, params):
    """Whether a suggested experiment only names points that were already measured."""
    if not found or not isinstance(text, str):
        return False
    last, choices, named = found[-1]["values"], [], False
    for key, label, _, low, high, *_ in params:
        unit = re.search(r"\(([^)]+)\)$", label)
        said = set()
        if unit:
            number = rf"(?<![\w.,])(\d+(?:\.\d+)?)\s*{re.escape(unit[1])}(?!\w)"
            said = {float(v) for v in re.findall(number, text)}
        said |= {float(v) for v in re.findall(rf"\b{key}\s*=\s*(\d+(?:\.\d+)?)", text)}
        said = {v for v in said if low <= v <= high}
        if key != "target" and said:
            named = True
        choices.append(said or {float(last[key])})
    done = {tuple(float(p["values"][row[0]]) for row in params) for p in found}
    return named and set(itertools.product(*choices)) <= done


def changed(root, bench):
    """The circuit that the last model run kept: how many changes it tried and the numbers of the one it kept."""
    from harness import studio

    for path in reversed(stages.files(root / "jobs", "*/selection.json")):
        try:
            said = json.loads(path.read_text())
            if said.get("task") != bench or said.get("agents") in studio.LOCAL:
                continue
            lines = (path.parent / "runs/experiments.jsonl").read_text().splitlines()
            records = [json.loads(line) for line in lines]
        except (OSError, ValueError, AttributeError):
            continue
        tried = [r for r in records if r.get("status") != "baseline"]
        kept = next((r for r in reversed(tried) if r.get("status") == "keep"), None)
        if tried:
            numbers = {k: v for k, v in ((kept or {}).get("metrics") or {}).items() if type(v) in (int, float)}
            return {"job": path.parent.name, "tried": len(tried), "kept": bool(numbers),
                    "readings": numbers, "passed": bool((kept or {}).get("passed"))}
    return None


def wanted(plan, block):
    """The role and the limits the system plan gave this design, if it came from one."""
    key = next((k for k, v in (plan or {}).get("designs", {}).items() if v == block), None)
    row = next((b for b in radar.BLOCKS if b[0] == key), None)
    if not row:
        return None
    return {
        "block": key,
        "name": row[1],
        "role": row[3],
        "ghz": plan["specs"]["ghz"],
        # Away from the frequencies of its test, the plan takes the block at its limits.
        "usable": radar.available(key, plan["specs"]["ghz"]),
        "limits": [
            {"metric": metric, "label": label, "unit": unit, kind: limit}
            for metric, label, unit, kind, limit in radar.asked_of(key, plan["specs"]["ghz"])
        ],
    }


def of(root, task=None, plan=None, block="", kind="", target=None, live=True):
    """The whole story of a design, or None when nothing was run yet. task returns a test by name.

    kind adds the versions of that test made by hand, target judges an oscillator at another
    frequency, and live=False leaves out a run that has not ended.
    """
    linked = {k for k, v in (plan or {}).get("designs", {}).items() if v == block}
    saved = gathered(root, linked | {kind}, live)
    if not saved:
        return None
    tested = [r for r in saved if points([r], r.get("bench"))]
    bench = (tested or saved)[-1].get("bench") or ""
    use = in_use(root, saved, bench)
    used = use["limits"]
    found = points(saved, bench, target, use) if tested else []
    params = assistant.PARAMS.get(bench, [])
    details = (task(bench) if task and bench not in studies.PARAMS else None) or {}
    asked = wanted(plan, block)
    if asked and asked["usable"]:
        asked["usable"] = bench == radar.bench_for(asked["block"], asked["ghz"])
        if bench == "mixer" and found:
            asked["usable"] &= found[-1]["values"]["lo"] == asked["ghz"]
    goal = use["objective"] or details.get("objective")
    rules = merged(
        [{"metric": metric, **bounds} for metric, bounds in used.items()]
        if used
        else details.get("constraints") or []
    )
    if studies.judge(bench) and not asked:
        rules = [
            {"metric": k, "label": label, "unit": unit, kind: limit}
            for k, label, unit, kind, limit in studies.judge(bench).LIMITS
        ]
    # The numbers of the request are limits: those the test measures and those it does not. The request
    # of a block of a plan quotes the limits of the plan, so only the tighter ones are its own.
    own, apart = asks.rows(bench, words(saved))
    if asked:
        own, apart = asks.tighter(bench, words(saved), asked["limits"]), []
    said = [*({"metric": r["metric"], r["bound"]: r["value"]} for r in own), *apart]
    # The test can ask for more than the request does. The number of the request stays visible beside it.
    yours = {} if asked else {(r["metric"], r["bound"]): r["value"] for r in own}
    # What the request asks of the test itself, like a load, next to what the test did.
    # Before the first result, that is what the request chooses for the test that runs or comes next.
    setting = at_test.rows(bench, words(saved), use["used"] or (None if found else at_test.chosen(bench, words(saved))))
    other = [r for r in setting if not r["same"]]
    every = merged([*(asked["limits"] if asked else []), *said], rules)
    # A limit that no point has a number for cannot tell one point from another.
    known = [r for r in every if any(r["metric"] in p["readings"] for p in found)]
    best, why = choose(found, bench, known, goal)
    # The fixed test picks the best version. Simulated chips can say that another one holds better in production.
    chips = simulated_chips(root, saved, bench, use) if best and spread.covers(bench) else {}
    own = chips.get(assistant.point(best["values"])) if best else None
    first = (goal or {}).get("metric")
    if best and not own and why == "objective" and best["readings"].get(first):
        # A version that is no more than one percent better on the goal does not replace one whose chips
        # were simulated: as much is gained and more is known about that one.
        edge = 0.01 * abs(best["readings"][first])
        tried = [
            p
            for p in found
            if chips.get(assistant.point(p["values"]))
            and p["passed"]
            and not shortfall(p, known)
            and first in p["readings"]
            and abs(p["readings"][first] - best["readings"][first]) <= edge
        ]
        if tried:
            best = (max if goal["direction"] == "maximize" else min)(tried, key=lambda p: p["readings"][first])
            own = chips[assistant.point(best["values"])]
    steady, holder, cheaper = None, None, None
    for p in found if own else ():
        other = chips.get(assistant.point(p["values"]))
        if not other or not p["passed"] or shortfall(p, known) or p["values"] == best["values"]:
            continue
        share, mean = other["passed"] / other["count"], (steady or own)
        if share > mean["passed"] / mean["count"]:
            steady, holder = {**other, "values": p["values"], "report": p["report"], "option": p["option"]}, p
    if steady:
        a, b = (x["passed"] / x["count"] for x in (own, steady))
        error = math.sqrt(a * (1 - a) / own["count"] + b * (1 - b) / steady["count"])
        steady["sure"] = b - a > 1.96 * error
    if steady and steady["sure"] and own["passed"] < 0.95 * own["count"]:
        # Too many chips of the first version fail and clearly more of this one pass: it is the one to carry on with.
        cheaper = {**own, "values": best["values"]}
        best, why, own, steady = holder, "chips", chips[assistant.point(holder["values"])], None
    # A search with room for the spread that started from this version, and the passing version it found.
    roomed, roomy = 0, None
    for report in saved if own else ():
        hunt = report.get("search") or {}
        if report.get("bench") != bench or not hunt.get("room") or not hunt.get("verdict") or hunt.get("stopped"):
            continue
        if assistant.point(assistant.complete(bench, hunt["start"])) != assistant.point(best["values"]):
            continue
        roomed += 1
        kept = report["options"][1].get("values") if len(report["options"]) > 1 else None
        at = kept and assistant.point(assistant.complete(bench, kept))
        p = next((p for p in found if at and assistant.point(p["values"]) == at), None)
        # A version that came no nearer to the aims is not worth another hundred chips.
        nearer = hunt.get("roomy") is True or (hunt.get("closed") or 0) >= 0.25
        if nearer and p and p["passed"] and not shortfall(p, known) and p["values"] != best["values"]:
            roomy = {"report": report["id"], "option": 1, "values": p["values"], "chips": chips.get(at)}
    # A model may have changed the circuit itself since. Its result leads when it is nearer to the limits.
    remade = changed(root, bench) if bench and bench not in studies.PARAMS else None
    if remade:
        remade["leads"] = remade["kept"] and (
            not best or shortfall(remade, every) <= shortfall(best, every)
        )
    lead = remade if remade and remade["leads"] else best
    limits, mine = [], {r["metric"] for r in [*(asked["limits"] if asked else []), *said]}
    # A circuit that a model changed may be the only one tested the way the test now runs.
    solo = bool(remade and remade["leads"] and not found)
    seen = bool(found) or solo
    for rule in every:
        value = lead["readings"].get(rule["metric"]) if lead else None
        met = value is not None and meets(rule, value)
        # A limit of the plan without a number is one that this test does not measure.
        if seen and value is None and rule["metric"] not in mine:
            continue
        # The count of forbidden netlist lines only matters when there is one.
        if (met or not seen) and rule["metric"] == "illegal_lines":
            continue
        state = "met" if met else "waiting" if not seen else "untested" if value is None else "missed"
        looser = {b: yours[rule["metric"], b] for b in ("min", "max") if b in rule and yours.get((rule["metric"], b), rule[b]) != rule[b]}
        limits.append({**rule, "value": value, "state": state, **({"yours": looser} if looser else {})})
    missed = [r["metric"] for r in limits if r["state"] == "missed"]
    if studies.judge(bench):
        watch = list(studies.judge(bench).WATCH)
    elif bench == "vco":
        watch = ["centre_ghz", "noise_dbc", "swing_v"]
    else:
        first = (goal or {}).get("metric")
        # After a search that met every limit, the numbers worth watching are the ones that were hard:
        # a limit met with nothing to spare, then the limits that other tested versions missed.
        tight = [r["metric"] for r in limits if r["state"] == "met" and close(r, r["value"])]
        often = collections.Counter(
            r["metric"]
            for p in found
            for r in every
            if r["metric"] != "illegal_lines" and p["readings"].get(r["metric"]) is not None and not meets(r, p["readings"][r["metric"]])
        )
        watch = list(dict.fromkeys([*missed, *tight, *([first] if first else []), *(m for m, _ in often.most_common())]))[:3]
        if not watch and found:
            watch = list(found[0]["readings"])[:2]
    latest = saved[-1]
    # A test started by hand suggests nothing: the last words of a model are older.
    last = next(
        (
            r["next"]
            for r in reversed(saved)
            if r.get("next") and not str(r.get("name")).startswith("local-")
        ),
        "",
    )
    # Only a search that ran to its end, in these conditions, can say that more of the same is little use.
    now, verdict = use["now"], None
    searches = sum(
        r.get("bench") == bench
        and bool((r.get("search") or {}).get("verdict"))
        and not r["search"].get("stopped")
        and any(conditions(o, bench) == now for o in r["options"])
        for r in saved
    )
    if rules and searches:
        # What it said then was about the limits of then: the same points are judged again.
        verdict = explore.verdict(found, {"constraints": rules})
    good = sum(bool(p["passed"]) and not shortfall(p, known) for p in found)
    tried = {
        assistant.point(assistant.complete(bench, o["values"]))
        for r in saved
        if r.get("bench") == bench
        for o in [*r["options"], *((r.get("search") or {}).get("points") or [])]
        if reading(o, bench)
    }
    # Versions tested before the noise test existed can still get it, two at a time.
    retest = None
    if bench == "vco" and best and best["passed"] and "noise_dbc" not in best["readings"]:
        tail = best["values"]["tail"]
        others = [p for p in found if p["passed"] and p["values"]["tail"] != tail]
        near = min(others, key=lambda p: p["values"]["tail"]) if others else None
        retest = near["values"] if near else {**best["values"], "tail": 1.0 if tail > 1.1 else 1.2}
    # The versions that meet every limit, best first: each one can be kept for a layout or an export.
    first = (goal or {}).get("metric")
    passing = [
        {"report": p["report"], "values": p["values"], "metric": first, "value": p["readings"].get(first)}
        for p in found
        if p["passed"] and not shortfall(p, known) and not p["manual"]
    ]
    if all(p["value"] is not None for p in passing):
        passing.sort(key=lambda p: p["value"], reverse=(goal or {}).get("direction") == "maximize")
    passing = passing[:8]
    judged = found[-1]["values"].get("target") if bench == "vco" and found else None
    failed = [(i, failure(o)) for i, o in enumerate(latest["options"]) if failure(o)]
    broken = None
    if failed and (not found or latest.get("bench") == bench):
        alone = not any(reading(o, latest.get("bench")) for o in latest["options"])
        broken = {"report": latest["id"], "error": failed[0][1], "all": alone}
        # The same numbers failed twice: once more will not help.
        broken["again"] = (
            latest.get("name") == "local-check"
            and bool(latest.get("previous"))
            and latest.get("previous_option") is None
        )
    if solo:
        # It stands on its own numbers: the versions before it were tested another way and are not compared.
        state = "reached" if not missed and remade["passed"] else "short"
    elif not found:
        # A newer local run changed the circuit or its test, and no version was tested that way yet.
        moved = use["job"] and bool(tried)
        ideas = latest.get("stage") == "Complete"
        state = "moved" if moved else "failed" if broken else "concept" if ideas else "waiting"
    elif bench in studies.PARAMS and bench != "vco" and bench not in studies.JUDGED:
        state = "curve"
    elif not missed and lead["passed"]:
        state = "reached"
    else:
        # A wide search that met no limit has answered: more points of this kind will not.
        # The same when two searches met each limit somewhere and never all of them together.
        stuck = verdict and (verdict.get("state") == "never" or searches > 1)
        state = "stuck" if stuck else "short"
    story = {
        "bench": bench,
        "circuit": now,
        "request": saved[0].get("prompt", ""),
        "plan": asked and {k: asked[k] for k in ("block", "name", "role", "ghz", "usable")},
        "target": judged,
        "limits": limits,
        "conditions": setting,
        "unlike": other,
        "unseen": UNSEEN.get(bench, []),
        # This version can still be tried as many chips, each with its own small differences.
        "alike": bench in spread.ANALOG and bool(best) and not own,
        "runs": len(saved),
        "points": len(found),
        "good": good,
        "covered": sum(bool(p["passed"]) for p in found) if bench == "vco" else None,
        # Versions tested in other or unknown conditions are kept and not compared.
        "apart": 0 if bench == "vco" else len(tried) - len(found),
        "searched": verdict["points"] if state == "stuck" else None,
        "searches": searches,
        "broken": broken,
        "state": state,
        "best": best and {**best, "why": why, "chips": own},
        "steady": steady,
        "cheaper": cheaper,
        "roomed": roomed,
        "roomy": roomy,
        "built": built(root, saved, bench, best, remade) if bench not in studies.PARAMS else None,
        "passing": passing,
        "remade": remade,
        "inputs": effects(found, bench, params, watch),
        "suggestion": last,
        "repeated": repeats(last, found, params),
        "latest": latest["id"],
        "tested": newest(saved, bench)[1],
        "retest": retest,
    }
    return json.loads(json.dumps(story), parse_constant=lambda _: None)


