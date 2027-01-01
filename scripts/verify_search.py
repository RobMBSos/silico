"""Check a saved reference run of compare-search.py offline, against the current source files.

    from scripts.verify_search import verify_search
    verify_search(folder, data, image, "recorded-1")

It repeats the choice of every proposal and every decision from the saved raw output. It starts
no evaluator, container or Git command, and runs no code from the folder. Only the reference runs
of release-check.py have expected values here. A replay of your own proposals does not.
"""

import copy
import importlib.util
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import build, cli, context  # noqa: E402
from harness.version import VERSION  # noqa: E402
from scripts import benchmark  # noqa: E402

_spec = importlib.util.spec_from_file_location("compare_search", ROOT / "scripts/compare-search.py")
search = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(search)

TASK, DESIGN = search.TASK, search.DESIGN
LABEL = r"(guard|recorded)-[1-9][0-9]*|(search)-([0-2])"
# cli.attempt gives this reason for an edit outside design/. A secret scanner error reads differently.
BLOCKED = "Only adding or editing design sources is permitted"
EVIDENCE = {"log.txt", "metrics.json", "netlist.v", "yosys.log"}
RESULT = {"run_id", "image_id", "duration_s", "metrics", "passed", "score", "failed", "rank", "evidence"}
FIELDS = {"kind", "model_calls", "state", "started", "finished", "elapsed_s", "settings", "objective", "constraints",
          "provenance", "original", "original_again", "trials", "methods", "checks"}


def figures(cycles, area, period, adp):
    return dict(tests_passed=1, latency_cycles=cycles, area_um2=area, tmin_ns=period, adp=adp)


# The measurements in docs/release/SEARCH.md. The tolerances are those of benchmark.differences.
ORIGINAL = figures(1, 9062.44, 6.8865, 62.4085)
TRIALS = {
    "guard": (("keep", figures(2, 10073.41, 4.8455, 48.8107)), ("violation", None)),
    "recorded": (("keep", figures(2, 9097.48, 4.3658, 39.7178)), ("discard", figures(3, 11697.47, 4.2100, 49.2463)),
                 ("keep", figures(1, 7711.15, 5.0348, 38.8241)), ("discard", figures(2, 9879.48, 4.4493, 43.9568))),
}
BLOCKED_FILE = "eval/tb.v"
SELECTED = 3
ROUTED = {
    "layout": dict(width_mm=0.17104, height_mm=0.18176, footprint_mm2=0.0310882, setup_ns=2.184, hold_ns=2.039),
    "baseline_layout": dict(width_mm=0.19853, height_mm=0.20925, footprint_mm2=0.0415424, setup_ns=3.000, hold_ns=2.274),
}
DIRECT = {"original": 33, "selected": 7}
BEST = {
    0: dict(guided=52.4036, random=52.4036, sweep=54.0982, adaptive=52.4036),
    1: dict(guided=52.4036, random=54.2025, sweep=54.0982, adaptive=52.4036),
    2: dict(guided=52.4036, random=57.5877, sweep=54.0982, adaptive=53.3562),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def same(a, b):
    """Equal as JSON, so that true is not 1."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def near(expected, metrics, what):
    issues = benchmark.differences(expected, metrics, what)
    require(not issues, "; ".join(issues))


def plain(path):
    """A regular file that is reached without a link."""
    require(path.resolve() == path and path.is_file(), f"{path.name} is missing or a link")
    return path


def listing(folder):
    require(folder.resolve() == folder and folder.is_dir(), f"{folder.name} is missing or a link")
    return {p.name for p in folder.iterdir()} - {".DS_Store"}


def measured(folder, result, image, task):
    """One evaluation, worked out again from its raw files."""
    run_id = result["run_id"]
    require(re.fullmatch(cli.RUN_ID_PATTERN, run_id), "Invalid run ID")
    require(set(result) == RESULT and result["image_id"] == image, f"{run_id}: incomplete result or another image")
    raw = folder / "evaluations" / TASK / run_id
    require(result["evidence"] == {n: benchmark.sha(plain(raw / n)) for n in EVIDENCE}, f"{run_id}: raw output changed")
    metrics = json.loads((raw / "metrics.json").read_text())
    judged = cli.judge(task, metrics)
    require(same(metrics, result["metrics"]) and judged["passed"]
            and same(judged, {k: result[k] for k in judged}), f"{run_id}: metrics do not support the result")
    benchmark.check_multiplier_logs(raw, metrics)
    return result


def sources(data, files, script, image):
    """The run used the task, code and proposals that are here now."""
    where = data["provenance"]
    current = dict(silico=VERSION, image_id=image,
                   context=context.identity(files, (ROOT / "program.md").read_text(), image),
                   task_files={n: search.sha(text) for n, text in files.items()},
                   harness_files={n: benchmark.sha(ROOT / n) for n in search.SOURCES})
    if script:
        current["replay_files"] = {n: search.sha(text) for n, text in script.contents.items()}
        require(same(data["proposals"], script.steps), "Changed proposals")
    changed = [k for k, v in current.items() if not same(where[k], v)]
    require(not changed, f"Sources have changed: {', '.join(changed)}")


def decisions(folder, data, files, methods, budget, image, task):
    """Repeat the loop of compare-search.py, with the saved measurements in place of the evaluator."""
    known = {row["design"]: row["metrics"] for row in json.loads(benchmark.REFERENCE.read_text())[TASK]}
    designs, results = {"original.v": files[DESIGN]}, [data["original"], data["original_again"]]
    for result in results:
        near(ORIGINAL, measured(folder, result, image, task)["metrics"], "original")
    require(len(data["trials"]) == budget * len(methods) and list(data["methods"]) == list(methods), "Incomplete trials")
    saved = iter(data["trials"])
    for label, method in methods.items():
        kept, best, chosen = dict(files), data["original"], None
        for number in range(1, budget + 1):
            row, name = next(saved), f"{label}-{number}"
            with tempfile.TemporaryDirectory(prefix="chip-") as work:
                context.materialize(kept, Path(work))
                reply = method.propose(Path(work), number - 1)
                candidate = context.inputs(Path(work))
            changed = {n for n in candidate if candidate[n] != kept.get(n)}
            expected = dict(method=label, trial=number, bits=method.bits)
            if changed == {DESIGN}:
                result = measured(folder, row["result"], image, task)
                near(known.get(context.digest({DESIGN: candidate[DESIGN]}), {}), result["metrics"], name)
                better = result["rank"] > best["rank"]
                expected.update(status="keep" if better else "discard", hypothesis=cli.hypothesis_of(reply), result=result,
                                source=search.sha(candidate[DESIGN]), diff=cli.diff_of(kept, candidate, changed))
                designs[f"{name}.v"] = candidate[DESIGN]
                results.append(result)
                method.tell(result["rank"])
                if better:
                    kept, best, chosen = candidate, result, number
            else:
                require(changed == {BLOCKED_FILE}, f"{name}: unexpected proposal")
                expected.update(status="violation", hypothesis=BLOCKED, result={}, source=None, diff="")
                method.tell([-1, 0])
            require(same({k: v for k, v in row.items() if k != "elapsed_s"}, expected),
                    f"{name}: proposal, decision or reason differs")
        require(same(data["methods"][label], dict(trials=budget, chosen=chosen, best=best)), f"{label}: wrong selection")
    # A file that nothing reports is as suspect as one that is missing.
    require(listing(folder / "designs") == set(designs)
            and all(benchmark.sha(plain(folder / "designs" / n)) == search.sha(text) for n, text in designs.items()),
            "Saved designs differ")
    runs = [r["run_id"] for r in results]
    require(len(set(runs)) == len(runs) and listing(folder / "evaluations") == {TASK}
            and listing(folder / "evaluations" / TASK) == set(runs), "Missing, repeated or unreported evaluations")


def physical(folder, data, files, image):
    """The arithmetic sweep and both layouts of the recorded winner and the original."""
    selected = (search.RECORDED / f"{SELECTED}.v").read_text()
    best = data["methods"]["replay"]["best"]["metrics"]
    require(same(data["requested"], ["arithmetic", "layout"]) and data["toolchain"]["id"] == image,
            "The arithmetic sweep and layouts are required, with the same image")
    for name in ("result.json", "log.txt", "mul16.v", "check.cpp"):
        plain(folder / "arithmetic" / name)
    benchmark.check_arithmetic(folder / "arithmetic", data["arithmetic"], image,
                               search.sha(selected), best["latency_cycles"])
    config = build.config_for(files["task.toml"], TASK, {"clock": search.CLOCK_NS, "samples": 8})
    for key, design, before in (("layout", selected, best), ("baseline_layout", files[DESIGN], data["original"]["metrics"])):
        laid, base = data[key], folder / search.LAYOUTS[key]
        inputs = {**files, DESIGN: design, "task.toml": config}
        judged, metrics, _ = benchmark.rejudge(base, TASK, inputs, laid, image)
        raw = base / "runs" / TASK / laid["run_id"]
        for path in (base / "result.json", base / "verified.zip", raw / "layout.json", *(raw / n for n in build.OUTPUTS[TASK])):
            plain(path)
        near({**dict.fromkeys(build.DIGITAL, 0), **ROUTED[key], "clock_ns": search.CLOCK_NS, "gate_pass": 1}, metrics, key)
        require(judged["passed"] and benchmark.verify_archive(base / "verified.zip", laid) == laid["archive"]
                and search.layout_holds(folder, search.LAYOUTS[key], laid, {**files, DESIGN: design}, before),
                f"{key}: layout or archive does not hold")
    require(search.same_conditions(folder, data), "Layout settings differ")
    ports = {"original": search.outputs(folder, data["original"]),
             "selected": search.outputs(folder, data["methods"]["replay"]["best"])}
    require(same(data["outputs"], ports) and {k: v["registered_outputs"] for k, v in ports.items()} == DIRECT,
            "Output registers differ")


def check(folder, data, image, label):
    found = re.fullmatch(LABEL, label)
    require(found, "Expected guard-N, recorded-N or search-0, 1 or 2")
    mode = found[1] or found[2]
    require(not folder.is_symlink(), "The evidence folder is a link")
    folder = folder.resolve()
    require(same(json.loads(plain(folder / "results.json").read_text()), data), "results.json differs from the report")

    task = cli.load_task(TASK)
    files = context.inputs(task["dir"])
    script, extra, entries = None, set(), {"designs", "evaluations", "results.json", "REPORT.md"}
    if mode == "search":
        kind, budget, seed = "search comparison", search.MOST, int(found[3])
        settings, methods = dict(task=TASK, trials=budget, seed=seed), search.methods(budget, seed)
    else:
        recorded = mode == "recorded"
        kind = "recorded replay" if recorded else "synthetic replay"
        script = search.Script(search.RECORDED, recorded=True) if recorded else search.Script(search.REPLAY)
        budget, methods, extra = len(TRIALS[mode]), {"replay": script}, {"proposals"}
        settings = dict(task=TASK, trials=budget)
        require([s["expect"] for s in script.steps] == [status for status, _ in TRIALS[mode]]
                and (recorded or list(script.steps[1]["files"]) == [BLOCKED_FILE]), "Not the reference proposals")
        if recorded:
            extra |= {"requested", "toolchain", "arithmetic", "outputs", *search.LAYOUTS}
            entries |= {"arithmetic", *search.LAYOUTS.values()}
    require(set(data) == FIELDS | extra and data["state"] == "complete" and data["kind"] == kind
            and same(data["model_calls"], 0) and same(data["settings"], settings)
            and same([data["objective"], data["constraints"]], [task["objective"], task["constraints"]])
            and listing(folder) == entries, "Incomplete run, or not the reference settings")
    sources(data, files, script, image)
    decisions(folder, data, files, methods, budget, image, task)

    if script:
        for row, (status, metrics) in zip(data["trials"], TRIALS[mode], strict=True):
            require(row["status"] == status, f"Changed decision on proposal {row['trial']}")
            if metrics:
                near(metrics, row["result"]["metrics"], f"proposal {row['trial']}")
    else:
        for name, adp in BEST[seed].items():
            near({"adp": adp}, data["methods"][name]["best"]["metrics"], name)
    # captured() fills in missing hashes, so give it a copy.
    again = copy.deepcopy(data)
    checks = search.checks(again, files, script) | search.captured(folder, again, script)
    if mode == "recorded":
        physical(folder, data, files, image)
        checks.update(all_products_correct=True, layout_passed=True, baseline_layout_passed=True,
                      layouts_under_same_conditions=True)
    require(same(data["checks"], checks) and all(v is not False for v in checks.values()), "Checks differ or failed")
    require(plain(folder / "REPORT.md").read_text() == search.report(data), "REPORT.md does not match the results")


def verify_search(folder: Path, data: dict, image: str, label: str) -> None:
    """Raise ValueError unless folder holds the complete reference run named by label."""
    try:
        check(folder, data, image, label)
    except (OSError, KeyError, TypeError, AttributeError, IndexError, zipfile.BadZipFile, search.Problem) as exc:
        raise ValueError(f"{label}: {type(exc).__name__}: {exc}") from exc
