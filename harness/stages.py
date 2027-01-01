"""Where a design stands, read from what is saved on disk.

A design goes from a request to tested points, to a point that meets the
limits, to a layout, to a checked layout and, for some, to a die. This says
which of those are done, so a design that stopped half way shows where.
"""

import json

from harness import assistant, build, cli, conditions, fab, studies


def files(folder, pattern):
    if folder.is_symlink() or not folder.is_dir():
        return []
    return [p for p in sorted(folder.glob(pattern)) if not p.is_symlink()]


def coils(folder):
    """What the simulated coils of the newest passing build say, when that work is done."""
    path = folder / "coils.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
        if data["state"] != "Done":
            return None
        tuned = data["tuned"] if (data.get("tuned") or {}).get("better") else None
        last = tuned or data["after"]
        away = [m for m, rule in data["limits"].items() if m in last["readings"] and not story_meets(rule, last["readings"][m])]
        return {"passed": bool(last["passed"]), "tuned": bool(tuned), "missed": away, "saved": bool(data.get("saved"))}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def story_meets(rule, value):
    from harness import story

    return story.meets(rule, value)


def of(root, task, die=False, asking=""):
    """The stages of one design as a list of dicts: key, state and what was counted.

    asking is the request of the design: what it asks of the test and the test did not do is counted too.

    A point meets the limits when it passes those in use now, not those of the day it was tested.
    """
    from harness import story

    name = task["name"]
    requests = points = met = 0
    distinct = set()
    if name in studies.PARAMS:
        for path in files(root / "experiments", "*.json"):
            try:
                study = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if (
                isinstance(study, dict)
                and study.get("readings")
                and not study.get("error")
            ):
                requests += 1
                points += 1
    for path in files(root / "assistant", "*.json"):
        try:
            report = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict) or report.get("bench", name) != name:
            continue
        requests += 1
        found = report.get("search") if isinstance(report.get("search"), dict) else {}
        for group, rows in ((report, "options"), (found, "points")):
            for row in group.get(rows) or []:
                test = row.get("test") or {}
                if not test.get("readings") and not row.get("result"):
                    continue
                setup = row.get("setup") or group.get("setup")
                values = row.get("values")
                if setup and values:
                    distinct.add((setup, assistant.point(assistant.complete(name, values))))
                else:
                    # Older reports lack a setup identity. Do not merge unrelated tests.
                    points += 1
                    met += not values and assistant.passes(name, test)
    points += len(distinct)
    # A study draws curves and has no limits to meet, unless it has limits of its own. Neither has a design with no test yet.
    judged = bool(name) and (name not in studies.PARAMS or name in studies.JUDGED)
    saved = story.gathered(root, {name}) if judged else []
    use = story.in_use(root, saved, name) if judged else {}
    met += sum(bool(p["passed"]) for p in story.points(saved, name, use=use)) if judged else 0
    tested = story.newest(saved, name)[0] if judged else {}
    runs, last = 0, None
    for path in files(root / "jobs", "*/selection.json"):
        try:
            if json.loads(path.read_text()).get("task") != name:
                continue
            journal = path.parent / "runs" / "experiments.jsonl"
            rows = [json.loads(line) for line in journal.read_text().splitlines()]
        except (OSError, ValueError):
            continue
        runs += 1
        tries = [r for r in rows if r.get("status") in ("baseline", "keep")]
        last = {"id": path.parent.name, "passed": bool(tries[-1].get("passed"))} if tries else last
        rules = None
        if use.get("limits") and path.parent.name != use["last"]:
            # A newer run set the limits: they judge this one again, when both tested the same circuit the same way.
            try:
                alike = story.local(path.parent, name, tested)["now"] == use["now"]
            except (OSError, ValueError, KeyError, TypeError):
                alike = True
            rules = use["limits"] if alike else {}
        for row in rows:
            found = row.get("metrics")
            if not found:
                continue
            points += 1
            if row.get("status") not in ("baseline", "keep"):
                continue
            if rules is None:
                met += bool(row.get("passed"))
            elif rules:
                met += all(k in found and story.meets(v, found[k]) for k, v in rules.items())
    builds = checked = tried = 0
    building, clocks, asked, solved = False, [], None, None
    for path in files(root / "builds", "*/build.json"):
        try:
            item = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if item.get("task") == name:
            # A build that is still running, or that broke before the shapes were drawn, is not a layout.
            building = building or build.active(path.parent.resolve())
            tried += 1
            builds += bool(item.get("geometry") or item.get("passed"))
            checked += bool(item.get("passed"))
            if item.get("passed") and item.get("clock"):
                clocks.append(item["clock"])
            if item.get("clock"):
                # The newest build says which clock the request asks for.
                asked = min((r["value"] for r in item.get("limits") or [] if r["metric"] in ("tmin_ns", "delay_ns") and r["bound"] == "max"), default=None)
            solved = coils(path.parent) if item.get("passed") and name in cli.RF_TASKS else solved
    # RF designs are built as a frequency sweep, not as a layout.
    layout = name in build.OUTPUTS and name not in cli.RF_TASKS
    done = [
        ("request", requests + runs, True),
        ("simulated", points, True),
        ("limits", met, judged),
        ("layout", builds, layout),
        ("checked", checked, layout),
    ]
    if die and "die" in fab.kinds(task):
        result = fab.status("die", task).get("result") or {}
        done.append(("die", int(bool(result.get("passed"))), True))
    stages, reached = [], True
    for key, count, exists in done:
        state = (
            "none" if not exists else "done" if count else "next" if reached else "todo"
        )
        if exists and not count:
            reached = False
        stages.append({"key": key, "state": state, "count": count})
        if key == "limits" and solved:
            stages[-1]["coils"] = solved
        if key == "checked" and clocks and asked and min(clocks) > asked * 1.0001:
            # A layout that is clean at a slower clock is a step on the way, not the request.
            stages[-1]["clock"] = {"built": min(clocks), "asked": asked}
        if key == "limits" and judged:
            # A run newer than every other test whose design fails says nothing about the versions before it.
            stages[-1]["broke"] = bool(count and last and not last["passed"] and last["id"] >= use.get("last", ""))
            stages[-1]["unlike"] = conditions.differences(name, asking, use.get("used"))
        if key == "layout":
            stages[-1].update(building=building, tried=tried)
    return stages
