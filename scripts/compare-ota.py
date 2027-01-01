#!/usr/bin/env python3
"""Compare three ways to size the SKY130 OTA with four trials each. No account, no model.

    uv run python scripts/compare-ota.py --out runs/ota-search-1

Guided trials, a one-size-at-a-time search and the search of `chip tune` start from the
supplied circuit and change the same three sizes. The fixed seven-corner evaluator measures
every trial afresh. See docs/release/OTA_SEARCH.md for what this can show.
"""

import argparse
import hashlib
import itertools
import json
import math
import os
import platform
import re
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import benchmark  # noqa: E402

from harness import cli, context, trials, tune  # noqa: E402
from scripts import verify_ota  # noqa: E402

TASK = "ota"
DESIGN = "design/ota.spice"
BUDGET = len(trials.SIZING)  # The guided list is this long, so no search gets more.
EXPLORE = BUDGET // 2
# The limits and grid that spec.md sets for a layout, not a box drawn around known results.
SPACE = [
    dict(name="input_w", key="w", on=["XM1", "XM2"], min=1, max=48),
    dict(name="input_l", key="l", on=["XM1", "XM2"], min=0.5, max=2),
    dict(name="mirror_w", key="w", on=["XM3", "XM4"], min=1, max=48),
]
SPACE = [dict(row, file="ota.spice", step=0.005, log=True) for row in SPACE]
CORNERS = {"tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125"}
WORST = {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max}
SOURCES = ("scripts/compare-ota.py", "scripts/benchmark.py", "scripts/verify_ota.py", "harness/cli.py", "harness/usage.py",
           "harness/context.py", "harness/trials.py", "harness/tune.py")  # fmt: skip
PUBLISHED = ROOT / "docs/release/OTA_SEARCH.md"
PUBLISHED_SEEDS = [0, 1, 2]
TOOLS = {"open_pdks", "yosys", "sta", "iverilog", "ngspice", "librelane", "openroad"}


# Each search yields a complete set of task files and receives the rank of its measurement.


def guided(files, folder):
    """The fixed list behind Guided trials in Studio. It ignores the results."""
    for index in range(BUDGET):
        work = folder / f"proposal-{index + 1}"
        context.materialize(files, work)
        trials.propose(work, index)
        yield context.inputs(work)


def one_at_a_time(files, space, rank):
    """Double one size. If that is no better, halve it. Then go on to the next size."""
    best = tune.read(files, space)
    seen = [best]
    for param in itertools.cycle(space):
        name = param["name"]
        for factor in (2, 0.5):
            values = dict(best, **{name: tune.snap(param, best[name] * factor)})
            if values in seen:
                continue
            seen.append(values)
            found = yield tune.write(files, space, values)
            if found > rank:
                best, rank = values, found
                break


def built_in(files, space, rank, seed):
    """tune.Search as `chip tune` uses it, one candidate at a time and with a shorter sweep."""
    search = tune.Search(space, tune.read(files, space), rank, explore=EXPLORE, seed=seed)
    while batch := search.ask(1):
        found = yield tune.write(files, space, batch[0])
        search.tell([(batch[0], found)])


def sizes(files, original, space):
    """The three sizes of a candidate. Refuses one that changes anything else or leaves the range."""
    values = tune.read(files, space)
    expected = tune.write(original, space, values)

    def plain(source):
        return {n: [line.split() for line in text.splitlines()] for n, text in source.items()}

    if plain(files) != plain(expected):
        raise ValueError("A candidate changes more than the three shared sizes, or leaves their range")
    return values


def unmeasured(result):
    """Why a result is no measurement, or None. Missing a limit is a measurement."""
    if result["rank"][0] < 0:
        return "; ".join(result["failed"])
    metrics = result["metrics"]
    corners = metrics.get("corners")
    if not isinstance(corners, dict) or set(corners) != CORNERS:
        return "the seven corners are not all there"
    for name, pick in WORST.items():
        found = [row.get(name) if isinstance(row, dict) else None for row in corners.values()]
        if not all(map(tune.number, found)):
            return f"{name} is not a number in every corner"
        if not tune.number(metrics.get(name)) or metrics[name] != pick(found):
            return f"{name} is not the worst of the seven corners"
    # No limits here: a circuit that misses one is still a measurement.
    if not benchmark.check_ota_rows(corners, CORNERS, []):
        return "power or FOM does not follow from the currents in every corner"
    return None


def state(result):
    return "unmeasured" if result["rank"][0] < 0 else "feasible" if result["passed"] else "infeasible"


def trial(files, original, space, folder, image, out):
    values = sizes(files, original, space)
    result, _ = benchmark.measure(TASK, files, folder, image)
    if reason := unmeasured(result):
        result.update(cli.invalid_result(reason))
    status = state(result)
    print(f"{folder.relative_to(out)!s:28} {status:10} {shown(result['score']):>8}  {tune.label(values)}", flush=True)
    return dict(values=values, status=status, folder=str(folder.relative_to(out)),
                design_sha256=benchmark.sha(folder / "task" / DESIGN), **result)


def summarize(rows, base):
    """The best feasible trial of one search. Nothing to compare if a trial was not measured."""
    count = {s: sum(r["status"] == s for r in rows) for s in ("feasible", "infeasible", "unmeasured")}
    comparable = len(rows) == BUDGET and not count["unmeasured"]
    feasible = [r for r in rows if r["status"] == "feasible"] if comparable else []
    best = max(feasible, key=lambda r: r["rank"], default=None)
    return dict(
        comparable=comparable, **count,
        evaluator_s=round(sum(r["duration_s"] for r in rows), 1),
        best_trial=best and best["trial"], best_score=best and best["score"],
        change_pct=best and round(100 * (best["score"] / base - 1), 2),
        improved=bool(best and best["score"] > base),
    )


def settings():
    """The supplied files, and what a report says about the task and the code in this checkout."""
    task = cli.load_task(TASK)
    original = context.inputs(task["dir"])
    return original, dict(
        objective=task["objective"], constraints=task["constraints"],
        space=tune.parse(original | {tune.SPACE: json.dumps(dict(parameters=SPACE))}),
        task_sha256={n: hashlib.sha256(t.encode()).hexdigest() for n, t in original.items()},
        source_sha256={n: benchmark.sha(ROOT / n) for n in SOURCES},
    )  # fmt: skip


def plans(original, space, rank, seeds, folder):
    """Every search in the order of the report: its folder, name, seed and steps."""
    yield "guided", "guided", None, guided(original, folder / "guided")
    yield "one-at-a-time", "one-at-a-time", None, one_at_a_time(original, space, rank)
    for seed in seeds:
        yield f"built-in-seed-{seed}", "built-in", seed, built_in(original, space, rank, seed)


def unsteady(rows):
    """Whether the same sizes gave different metrics anywhere in the run."""
    return any(a["values"] == b["values"] and a["metrics"] != b["metrics"]
               for a, b in itertools.combinations(rows, 2))  # fmt: skip


def over_seeds(searches):
    """The spread of the built-in search, or None if a seed has no feasible trial."""
    scores = [s["best_score"] for s in searches if s["search"] == "built-in"]
    if None in scores:
        return None
    return dict(seeds=len(scores), min=min(scores), median=statistics.median(scores), max=max(scores))


def run(args, out, data):
    original, fixed = settings()
    data.update(fixed)
    space = data["space"]
    image = data["toolchain"] = benchmark.toolchain()
    lock, stop = threading.Lock(), threading.Event()

    def measure(files, name):
        return trial(files, original, space, out / name, image, out)

    first = data["baseline"] = measure(original, "baseline")
    if first["status"] != "feasible":
        raise ValueError(f"The supplied circuit is {first['status']}: {'; '.join(first['failed'])}")
    rank = first["rank"]

    def search(label, steps, found):
        """One search from start to end. Its own trials stay in order, as each may use the last."""
        rows = found["trials"]
        files = next(steps)
        for index in range(1, BUDGET + 1):
            row = dict(trial=index, **measure(files, f"{label}/trial-{index}"))
            if stop.is_set():
                return  # An interrupted container is no measurement of the design.
            with lock:
                rows.append(row)
                if row["status"] == "unmeasured":
                    data["issues"].append(f"{label} trial {index} was not measured: {'; '.join(row['failed'])}")
                if index == BUDGET:
                    found.update(summarize(rows, first["score"]))
                benchmark.write(out / "results.json", data)
            if index < BUDGET:
                files = steps.send(row["rank"])

    # The searches share nothing, so they can run side by side without changing a result.
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        try:
            jobs = []
            for label, name, seed, steps in plans(original, space, rank, args.seeds, out):
                found = dict(search=name, seed=seed, trials=[])
                data["searches"].append(found)
                jobs.append(pool.submit(search, label, steps, found))
            again = pool.submit(measure, original, "baseline-again")
            for job in jobs:
                job.result()
            data["baseline_again"] = again.result()
        except BaseException:
            stop.set()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    everything = [first, data["baseline_again"], *(r for s in data["searches"] for r in s["trials"])]
    if unsteady(everything):
        data["issues"].append("The same sizes gave different metrics")
    if spread := over_seeds(data["searches"]):
        data["built_in_over_seeds"] = spread


def shown(value):
    return "—" if value is None else f"{value:.2f}"


def report(data):
    lines = [f"# OTA sizing searches · {data['state']}", "", *(f"- {text}" for text in data["issues"]), ""]
    if data["issues"]:
        lines += ["Do not compare the rows below.", ""]
    lines += ["Worst-corner FOM, higher is better. Schematic simulation, no model calls.", "",
              "| Search | Seed | Best FOM | Change | Trial | Feasible | Infeasible | Unmeasured | input_w, input_l, mirror_w | Gain, dB | Power, µW | Gate area, µm² |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |"]  # fmt: skip

    def line(search, seed, change, index, counts, row):
        metrics = row["metrics"] if row else {}
        cells = [search, seed, shown(row and row["score"]), change, index, *counts,
                 ", ".join(f"{v:g}" for v in row["values"].values()) if row else "—",
                 *(shown(metrics.get(k)) for k in ("gain_db", "power_uw", "gate_area_um2"))]  # fmt: skip
        return "| " + " | ".join("—" if c is None else str(c) for c in cells) + " |"

    if "baseline" in data:
        lines.append(line("supplied circuit", None, None, None, [None] * 3, data["baseline"]))
    for s in data["searches"]:
        if "comparable" in s:
            best = next((r for r in s["trials"] if r["trial"] == s["best_trial"]), None)
            change = None if best is None else f"{s['change_pct']:+.2f} %"
            counts = [s["feasible"], s["infeasible"], s["unmeasured"]]
            lines.append(line(s["search"], s["seed"], change, s["best_trial"], counts, best))
    lines += ["", "What this does and does not show: docs/release/OTA_SEARCH.md"]
    return "\n".join(lines) + "\n"


# Everything below reads a saved run back. It starts no tool and writes nothing into the run.


def require(ok, message):
    if not ok:
        raise ValueError(message)


def plain(value):
    """Compare as JSON text, where 1, 1.0 and true differ. Refuses NaN and infinity."""
    return json.dumps(value, sort_keys=True, allow_nan=False)


def text(path):
    """A regular file, never reached through a link."""
    require(path.is_file() and path.resolve() == path, f"Missing or linked evidence: {path}")
    return path.read_text()


def holds(folder, names):
    """A folder with an extra trial hides a result. One with less lost a result."""
    require(folder.is_dir() and folder.resolve() == folder, f"Missing or linked folder: {folder}")
    found = {p.name for p in folder.iterdir()} - {".DS_Store"}
    require(found == set(names), f"Unexpected or missing files in {folder}: {sorted(found ^ set(names))}")


def check_log(log, corners, name):
    """The measured corners must be the numbers that ngspice printed."""
    found = verify_ota.blocks(log)
    require(sorted(key for key, *_ in found) == sorted(CORNERS), f"{name}: the log does not hold the seven corners once")
    for key, raw, _ in found:
        verify_ota.match(raw, corners[key], f"{name} at {key}")


def check_trial(out, name, files, original, space, image, limit):
    """Rebuild the row of one trial from its own folder. Nothing here comes from results.json."""
    step = out / name
    holds(step, ("task", "runs", "result.json"))
    holds(step / "runs", [TASK])
    require(context.inputs(step / "task") == files, f"{name}: the files are not the ones this search proposes")
    saved = json.loads(text(step / "result.json"))
    judged, measured, spec = benchmark.rejudge(step, TASK, files, saved, image)
    require(set(saved) == {"run_id", "image_id", "duration_s", "metrics", "snapshot", "evidence", *judged}
            and plain(saved) == plain({**saved, **judged, "metrics": measured})
            and set(saved["evidence"]) == set(benchmark.raw_files(TASK, spec)), f"{name}: result.json changed")  # fmt: skip
    require(judged["rank"][0] >= 0, f"{name} was not measured: {judged['failed']}")
    reason = unmeasured(saved)
    require(reason is None, f"{name}: {reason}")
    area = math.fsum(float(w) * float(l) for w, l in re.findall(r"^X.* w=(\S+)\s+l=(\S+)$", files[DESIGN], re.M))
    require(set(measured) == {"illegal_lines", "gate_area_um2", "corners", *WORST} and measured["illegal_lines"] == 0
            and math.isclose(measured["gate_area_um2"], area, rel_tol=1e-9), f"{name}: wrong gate area or metrics")  # fmt: skip
    require(tune.number(saved["duration_s"]) and 0 < saved["duration_s"] <= limit, f"{name}: impossible duration")
    holds(step / "runs" / TASK, [saved["run_id"]])
    raw = step / "runs" / TASK / saved["run_id"]
    decks = {f"tb_0_{corner}_0_1.8.spice": corner.split("_") for corner in CORNERS}
    holds(raw, ("log.txt", "metrics.json", *decks))
    for deck, (process, temp) in decks.items():
        expected = files["eval/tb.spice"].replace("@CORNER@", process).replace("@TEMP@", temp)
        require(text(raw / deck) == expected, f"{name}: {deck} is not the testbench of this corner")
    check_log(text(raw / "log.txt"), measured["corners"], name)
    return dict(values=sizes(files, original, space), status=state(judged), folder=name,
                design_sha256=benchmark.sha(step / "task" / DESIGN), **saved)  # fmt: skip


def published():
    """The numbers in OTA_SEARCH.md. The page and the evidence must not drift apart."""
    page = re.sub(r"[ \t]+", " ", PUBLISHED.read_text(encoding="utf-8"))

    def find(pattern):
        found = re.findall(pattern, page, re.M)
        require(len(found) == 1, f"{PUBLISHED.name} no longer states its results in a known form: {pattern}")
        return found[0]

    base = float(find(r"^\| Search \| Best feasible FOM \| Change from ([\d.]+) \| Trials outside limits \|$"))
    rows = {}
    for label, title in [("guided", "Guided"), ("one-at-a-time", "One size at a time"),
                         *((f"built-in-seed-{s}", f"Built-in, seed {s}") for s in PUBLISHED_SEEDS)]:  # fmt: skip
        score, change, missed = find(rf"^\| {title} \| ([\d.]+) \| ([+-][\d.]+)% \| (\d+) \|$")
        require(float(change) == round(100 * (float(score) / base - 1), 2), f"{PUBLISHED.name}: wrong change for {title}")
        rows[label] = float(score), int(missed)
    fom, gain = find(r"a FOM near ([\d.]+) came with only ([\d.]+) dB of gain")
    areas = find(r"increases device gate area from ([\d.]+) to ([\d.]+) µm²")
    return base, rows, dict(fom=float(fom), gain_db=float(gain)), [float(a) for a in areas]


def check_published(first, searches):
    """The reference scores apply to the published experiment only, never to a run of the user."""
    base, rows, rejected, areas = published()

    def same(expected, metrics, label):
        issues = benchmark.differences(expected, metrics, label)
        require(not issues, f"Not the published result: {'; '.join(issues)}")

    same(dict(fom=base), first["metrics"], "baseline")
    best = {}
    for label, found in searches.items():
        score, missed = rows[label]
        best[label] = next((r for r in found["trials"] if r["trial"] == found["best_trial"]), None)
        require(best[label] and found["infeasible"] == missed, f"{label}: not the published number of trials outside limits")
        same(dict(fom=score), best[label]["metrics"], label)
    same(dict(before=areas[0], after=areas[1]), dict(before=first["metrics"]["gate_area_um2"],
         after=best["guided"]["metrics"]["gate_area_um2"]), "gate area")  # fmt: skip
    top = max((r for s in searches.values() for r in s["trials"] if r["status"] == "infeasible"),
              key=lambda r: r["score"])  # fmt: skip
    same(rejected, top["metrics"], "best trial outside limits")


def check_times(data, first, others, limit):
    """The clock of the run must leave room for its evaluations. Each time is rounded to 0.1 s."""
    total, workers = data["duration_s"], data["workers"]
    require(type(workers) is int and 1 <= workers <= 3 and tune.number(total), "Invalid workers or duration")
    longest = max(sum(r["duration_s"] for r in s["trials"]) for s in data["searches"])
    least = first["duration_s"] + max(longest, sum(r["duration_s"] for r in others) / workers)
    require(least <= total + 0.05 * (len(others) + 2), "The run is shorter than its own evaluations")
    require(total <= limit * (len(others) + 1), "The run is longer than all its time limits together")
    require(datetime.fromisoformat(data["started"]).tzinfo is not None, "The start time has no time zone")


def check_tools(chain, image):
    reference = json.loads(benchmark.REFERENCE.read_text())
    require(isinstance(image, str) and re.fullmatch("sha256:[0-9a-f]{64}", image) and chain["id"] == image,
            "The run used another image")  # fmt: skip
    require(reference["image"] in chain["digests"] and chain["platform"] == reference["platform"],
            "The run did not use the reference image and platform")  # fmt: skip
    require(set(chain["versions"]) == TOOLS and all(isinstance(v, str) and v.strip() for v in chain["versions"].values())
            and (chain["trial_cpus"], chain["trial_memory_gib"]) == (4, 8), "Incomplete tool versions")  # fmt: skip


def read_back(out, data, image):
    require(plain(json.loads(text(out / "results.json"))) == plain(data), "results.json is not the report being checked")
    require(data["state"] == "COMPLETE" and data["issues"] == [] and data["seeds"] == PUBLISHED_SEEDS,
            "Not a complete run with the published seeds")  # fmt: skip
    check_tools(data["toolchain"], image)
    original, fixed = settings()
    space = fixed["space"]
    limit = cli.load_task(TASK)["eval"]["timeout_s"] + 10  # Starting and stopping a container takes time too.

    def check(name, files):
        return check_trial(out, name, files, original, space, image, limit)

    first, again = (check(name, original) for name in ("baseline", "baseline-again"))
    require(first["status"] == "feasible", "The supplied circuit is outside its limits")
    searches = {}
    with tempfile.TemporaryDirectory() as scratch:
        scratch = Path(scratch)
        for label, name, seed, steps in plans(original, space, first["rank"], PUBLISHED_SEEDS, scratch):
            names = [f"trial-{i}" for i in range(1, BUDGET + 1)]
            proposals = [f"proposal-{i}" for i in range(1, BUDGET + 1)] if name == "guided" else []
            holds(out / label, names + proposals)
            rows, files = [], next(steps)
            for index, trial_name in enumerate(names, 1):
                rows.append(dict(trial=index, **check(f"{label}/{trial_name}", files)))
                if proposals:
                    require(context.inputs(out / label / proposals[index - 1]) == files, f"{label}: proposal {index} changed")
                if index < BUDGET:
                    # The rank comes from the raw output, so a later proposal cannot rest on an invented one.
                    files = steps.send(rows[-1]["rank"])
            searches[label] = dict(search=name, seed=seed, trials=rows, **summarize(rows, first["score"]))
    holds(out, ("results.json", "REPORT.md", "baseline", "baseline-again", *searches))
    others = [again, *(r for s in searches.values() for r in s["trials"])]
    require(len({r["run_id"] for r in (first, *others)}) == len(others) + 1, "One measurement stands in for two trials")
    require(not unsteady([first, *others]), "The same sizes gave different metrics")
    expected = dict(
        fixed, schema=1, experiment="ota-sizing-search", state="COMPLETE", silico=cli.VERSION, model_calls=0,
        trials_per_search=BUDGET, seeds=PUBLISHED_SEEDS, built_in_sweep_trials=EXPLORE, issues=[],
        baseline=first, baseline_again=again, searches=list(searches.values()),
        built_in_over_seeds=over_seeds(searches.values()),
        # Only the run itself can know these. They are checked above or below, not rebuilt.
        **{k: data[k] for k in ("started", "duration_s", "workers", "host", "toolchain")},
    )  # fmt: skip
    changed = [k for k in sorted(expected.keys() | data.keys())
               if k not in expected or k not in data or plain(expected[k]) != plain(data[k])]  # fmt: skip
    require(not changed, f"The report does not follow from the evidence: {', '.join(changed)}")
    require(set(data["host"]) == {"system", "architecture", "python"}
            and all(isinstance(v, str) and v for v in data["host"].values()), "Incomplete host")  # fmt: skip
    check_times(data, first, others, limit)
    require(text(out / "REPORT.md") == report(data), "REPORT.md does not match the measurements")
    check_published(first, searches)


def verify_sizing(folder, data, image):
    """Check a saved run of the published comparison offline. Raises ValueError on any drift or gap.

    `data` is the content of results.json and `image` the sha256 identifier the run must have used.
    This detects drift and lost evidence. It cannot tell who produced a consistent set of files.
    """
    try:
        read_back(Path(folder).resolve(), data, image)
    except (OSError, LookupError, TypeError, AttributeError, ArithmeticError, RecursionError) as exc:
        raise ValueError(f"Missing or malformed sizing evidence. {type(exc).__name__}: {exc}") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="new folder for everything this run writes")
    parser.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2],
                        help="one built-in search for each seed (default: 0 1 2)")  # fmt: skip
    parser.add_argument("--workers", type=int, default=cli.WORKERS, choices=range(1, cli.WORKERS + 1),
                        help="searches that run side by side, as in chip tune (default: %(default)s)")  # fmt: skip
    args = parser.parse_args(argv)
    if len(set(args.seeds)) != len(args.seeds):
        parser.error("Give each seed once.")
    out = args.out.resolve()
    if any(out.is_relative_to(ROOT / n) for n in ("harness", "tasks", "docs", "scripts", "tests", "examples", ".git")):
        parser.error("Use a new folder under runs/ or outside this project.")
    try:
        out.mkdir(mode=0o700, parents=True)
    except OSError as exc:
        parser.error(f"Cannot create a fresh output folder: {exc}")
    began = time.monotonic()
    data = dict(
        schema=1, experiment="ota-sizing-search", state="running", silico=cli.VERSION,
        started=datetime.now(UTC).isoformat(timespec="seconds"), model_calls=0,
        host=dict(system=platform.system(), architecture=platform.machine(), python=platform.python_version()),
        trials_per_search=BUDGET, seeds=args.seeds, workers=args.workers, built_in_sweep_trials=EXPLORE,
        searches=[], issues=[],
    )  # fmt: skip
    code = 1
    try:
        run(args, out, data)
        data["state"] = "FAILED" if data["issues"] else "COMPLETE"
        code = int(bool(data["issues"]))
    except KeyboardInterrupt:
        data["state"], code = "STOPPED", 130
        data["issues"].append("Stopped by the user")
    except Exception as exc:  # Keep the evidence so far, whatever went wrong.
        data["state"] = "FAILED"
        data["issues"].append(f"{type(exc).__name__}: {exc}")
    data["duration_s"] = round(time.monotonic() - began, 1)
    benchmark.write(out / "results.json", data)
    context.save(out / "REPORT.md", report(data))
    print(f"\n{data['state']} in {data['duration_s']} s · {out / 'results.json'}")
    for issue in data["issues"]:
        print(issue, file=sys.stderr)
    return code


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
