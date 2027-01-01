#!/usr/bin/env python3
"""Compare chip tune with independent random sampling. See docs/release/TUNING_PROTOCOL.md."""

import argparse
import json
import random
import re
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import cli, context, tune  # noqa: E402
from scripts import benchmark, verify_tuning  # noqa: E402
from scripts.verify_tuning import require  # noqa: E402

TASKS = tuple(verify_tuning.SCORED)
SEEDS = list(range(10))
BUDGET = 24
# A missing or null field in saved JSON must never start a live simulation.
LIVE = object()


class Uniform(tune.Search):
    """Reuse the transform, snapping, duplicate filter and ranking. Ignore feedback when drawing."""

    def __init__(self, space, start, rank, *, seed):
        super().__init__(space, start, rank, seed=seed)
        self.rng = random.Random(seed)

    def point(self):
        return [self.rng.random() for _ in self.space]


def plan(tasks, seeds):
    require(tasks and all(task in TASKS for task in tasks) and len(set(tasks)) == len(tasks), "Invalid tasks")
    require(seeds and all(type(seed) is int and seed in SEEDS for seed in seeds)
            and sorted(set(seeds)) == seeds, "Use distinct seeds from 0 to 9 in increasing order")
    require(cli.TUNE_BATCH == 3, "The sizing batch size has changed")
    sources = benchmark.source_hashes(tasks)
    for name in ("scripts/tuning_study.py", "scripts/verify_tuning.py", "docs/release/TUNING_PROTOCOL.md", "harness/tune.py"):
        sources[name] = benchmark.sha(ROOT / name)
    return dict(tasks=tasks, seeds=seeds, silico=cli.VERSION, budget=BUDGET, batch_size=cli.TUNE_BATCH,
                model_calls=0, sources=sources)


def check_tools(tools):
    reference = json.loads(benchmark.REFERENCE.read_text())
    require(reference["image"] in tools["digests"] and tools["platform"] == reference["platform"]
            and re.fullmatch(r"sha256:[a-f0-9]{64}", tools["id"])
            and tools["versions"]["ngspice"] and tools["versions"]["open_pdks"]
            and (tools["trial_cpus"], tools["trial_memory_gib"]) == (4, 8),
            "Use the reference image and platform in docs/release/REPRODUCIBILITY.md")


def point(root, task, files, values, trial):
    run = trial["run_id"]
    require(re.fullmatch(cli.RUN_ID_PATTERN, run), "Invalid run identifier")
    folder = root / task["name"] / run
    sums = verify_tuning.files(folder)
    metrics = verify_tuning.metrics(task, values, folder)
    decision = cli.judge(task, metrics)
    if "metrics" in trial:
        require(trial["metrics"] == metrics and trial["image_id"] == task["image_id"]
                and all(trial[key] == value for key, value in decision.items()), f"Inconsistent evaluation {run}")
    return dict(run_id=run, values=values, files=sums, source_sha256=context.digest(files),
                metrics_sha256=context.digest(metrics), **decision)


def contest(root, task, files, space, starter, seed, method, saved=LIVE):
    require(saved is LIVE or isinstance(saved, dict) and len(saved["trials"]) == BUDGET,
            "Incomplete search trace")
    factory = Uniform if method == "random" else tune.Search
    search = factory(space, starter["values"], starter["rank"], seed=seed)
    best, trace = starter, []
    for index in range(0, BUDGET, cli.TUNE_BATCH):
        if saved is LIVE:
            proposed = cli.explore(task, files, search, cli.TUNE_BATCH, runs=root)
        else:
            proposed = [(p, saved["trials"][index + i], tune.write(files, space, p))
                        for i, p in enumerate(search.ask(cli.TUNE_BATCH))]
        require(len(proposed) == cli.TUNE_BATCH, "The search did not supply a full batch")
        observations = []
        for values, measured, candidate in proposed:
            row = point(root, task, candidate, values, measured)
            trace.append(row)
            observations.append((values, row["rank"]))
            if row["rank"] > best["rank"]:
                best = row
        if saved is not LIVE:
            search.tell(observations)
    require(len({row["source_sha256"] for row in [starter, *trace]}) == BUDGET + 1,
            "The same candidate was evaluated twice")
    require(best["values"] == search.best and best["rank"] == search.rank, "Unexpected search decision")
    return dict(method=method, seed=seed, trials=trace, selected=best["run_id"],
                passed=sum(row["passed"] for row in trace),
                incomplete=sum(row["rank"][0] < 0 for row in trace),
                improved=best["passed"] and best is not starter,
                score=best["score"] if best["passed"] else None)


def measure(out, settings, tools, saved=LIVE):
    """Repeat each proposal sequence from its original inputs. Verification never invokes a tool."""
    root, experiments, expected = out / "raw", {}, set()
    require(saved is LIVE or isinstance(saved, dict) and set(saved) == set(settings["tasks"]),
            "Missing sizing experiments")
    for name in settings["tasks"]:
        task = dict(cli.load_task(name), image_id=tools["id"])
        files = context.inputs(task["dir"])
        space = tune.parse(files)
        if saved is LIVE:
            with tempfile.TemporaryDirectory(prefix="sizing-") as work:
                context.materialize(files, Path(work))
                trial = cli.evaluate(dict(task, dir=Path(work)), runs=root)
        else:
            require(len(saved[name]["runs"]) == 2 * len(settings["seeds"]), "Incomplete sizing experiments")
            trial = saved[name]["starter"]
        starter = point(root, task, files, tune.read(files, space), trial)
        require(starter["rank"][0] >= 0, f"Incomplete starting measurement for {name}")
        runs = []
        experiments[name] = dict(starter=starter, runs=runs)
        for seed in settings["seeds"]:
            for method in (("tune", "random") if seed % 2 == 0 else ("random", "tune")):
                previous = LIVE if saved is LIVE else saved[name]["runs"][len(runs)]
                result = contest(root, task, files, space, starter, seed, method, previous)
                runs.append(result)
                if saved is LIVE:
                    print(f"{name} · {seed} · {method} · {result['passed']}/{BUDGET} feasible · best {result['score']}", flush=True)
                    benchmark.write(out / "traces" / f"{name}-{seed}-{method}.json", result)
                else:
                    require(read(out / "traces" / f"{name}-{seed}-{method}.json") == result, "The saved trace changed")
        ids = [row["run_id"] for row in [starter, *(item for run in runs for item in run["trials"])]]
        require(len(set(ids)) == len(ids), "A measurement was reused")
        expected.update((name, key) for key in ids)
    require({(p.parent.name, p.name) for p in root.glob("*/*")} == expected, "Missing or unexpected runs")
    require({p.name for p in (out / "traces").iterdir()} ==
            {f"{t}-{s}-{m}.json" for t in experiments for s in settings["seeds"] for m in ("tune", "random")},
            "Traces do not match the plan")
    return experiments


def summary(task, data):
    lower = task["objective"]["direction"] == "minimize"
    start = data["starter"]
    report = dict(metric=task["objective"]["metric"], direction=task["objective"]["direction"],
                  starter=start["score"] if start["passed"] else None, pairs=[])
    by_seed = {}
    for method in ("tune", "random"):
        runs = [r for r in data["runs"] if r["method"] == method]
        scores = [r["score"] for r in runs if r["score"] is not None]
        report[method] = dict(feasible_trials=sum(r["passed"] for r in runs),
                              incomplete_trials=sum(r["incomplete"] for r in runs), feasible_runs=len(scores),
                              improvements=sum(r["improved"] for r in runs),
                              median=statistics.median(scores) if scores else None)
        for row in runs:
            by_seed.setdefault(row["seed"], {})[method] = row["score"]
    for seed, pair in sorted(by_seed.items()):
        a, b = pair["tune"], pair["random"]
        diff = None if a is None or b is None else round((b - a) if lower else (a - b), 4)
        winner = ("tie" if a == b else "tune" if b is None or a is not None and diff > 0 else "random")
        report["pairs"].append(dict(seed=seed, **pair, difference=diff, winner=winner))
    for label in ("tune", "random", "tie"):
        report[label + "_wins" if label != "tie" else "ties"] = sum(r["winner"] == label for r in report["pairs"])
    diffs = sorted(r["difference"] for r in report["pairs"] if r["difference"] is not None)
    if len(diffs) == len(SEEDS):
        report.update(median_difference=statistics.median(diffs), median_interval=[diffs[1], diffs[-2]],
                      full_range=[diffs[0], diffs[-1]])
    return report


def read(path):
    require(path.is_file() and path.resolve() == path, f"Missing or linked report {path}")
    return json.loads(path.read_text())


def render(experiments):
    return {name: summary(cli.load_task(name), data) for name, data in experiments.items()}


def execute(out, tasks, seeds):
    require(not out.exists(), "Use a fresh output directory")
    benchmark.check_manifest(ROOT)
    settings, tools = plan(tasks, seeds), benchmark.toolchain()
    check_tools(tools)
    out.mkdir(mode=0o700, parents=True)
    benchmark.write(out / "plan.json", settings)
    experiments = measure(out, settings, tools)
    report = dict(plan=settings, toolchain=tools, experiments=experiments, comparison=render(experiments))
    benchmark.write(out / "report.json", report)
    benchmark.write(out / "comparison.json", report["comparison"])
    context.save(out / "SHA256SUMS", benchmark.sha(out / "report.json") + "  report.json\n")


def verify(out):
    report = read(out / "report.json")
    require((out / "SHA256SUMS").read_text() == benchmark.sha(out / "report.json") + "  report.json\n",
            "The sizing report changed")
    settings = read(out / "plan.json")
    require(settings == plan(settings["tasks"], settings["seeds"]) == report["plan"], "Different sizing inputs")
    check_tools(report["toolchain"])
    runs = measure(out, settings, report["toolchain"], saved=report["experiments"])
    require(context.digest(runs) == context.digest(report["experiments"]), "A measurement or decision changed")
    comparison = render(runs)
    require(context.digest(read(out / "comparison.json")) == context.digest(comparison)
            == context.digest(report["comparison"]), "The comparison changed")
    return report


def decisions(report):
    """Everything that must repeat, excluding identifiers, log ordering and host metadata."""
    rows = []
    for name, data in report["experiments"].items():
        for row in [data["starter"], *(item for run in data["runs"] for item in run["trials"])]:
            rows.append((name, row["source_sha256"], row["metrics_sha256"], row["rank"]))
    return report["plan"], report["toolchain"]["id"], report["comparison"], rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="fresh directory for raw evidence and decisions")
    action.add_argument("--verify", type=Path, help="read saved results without Docker")
    parser.add_argument("--compare", type=Path, help="check for identical proposals, metrics and choices in a second run")
    parser.add_argument("--task", choices=TASKS, help="run a single task")
    parser.add_argument("--seeds", type=int, nargs="+", help="run a subset of seeds 0 to 9 in order")
    args = parser.parse_args()
    if args.verify and (args.task or args.seeds):
        parser.error("--verify uses the saved task and seed list")
    out = (args.out or args.verify).resolve()
    try:
        if args.out:
            execute(out, [args.task] if args.task else list(TASKS), args.seeds or SEEDS)
        report = verify(out)
        if args.compare:
            require(out != args.compare.resolve(), "Use two independent runs")
            require(decisions(report) == decisions(verify(args.compare.resolve())), "The sizing runs differ")
            print("Both runs have identical proposals, metrics and decisions.")
        for name, item in report["comparison"].items():
            print(f"{name}: {item['tune_wins']} sizing wins, {item['ties']} ties, {item['random_wins']} random wins")
        print("Verified", out / "comparison.json")
    except (OSError, KeyError, TypeError, IndexError, ValueError) as error:
        sys.exit(f"Sizing comparison failed: {error}")


if __name__ == "__main__":
    main()
