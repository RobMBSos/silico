#!/usr/bin/env python3
"""Compare simple ways to search one small design space, without an account or a model.

    uv run python scripts/compare-search.py compare --out runs/search-1
    uv run python scripts/compare-search.py replay --out runs/replay-1

compare gives each search the same number of trials on the mul16 example. replay sends
synthetic proposals or a recorded set of designs through the same checks.
Every proposal goes through cli.attempt, as in `chip loop`, and every number comes from
the fixed evaluator in the container. See docs/release/SEARCH.md for what this can show.
"""

import argparse
import hashlib
import json
import math
import platform
import random
import re
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import cli, context, trials, tune  # noqa: E402
from harness.version import VERSION  # noqa: E402
from scripts import benchmark  # noqa: E402

TASK = "mul16"
DESIGN = "design/mul16.v"
# trials.multiplier cuts the 16 bits of b into slices this wide.
WIDTHS = range(1, 17)
# The guided list holds this many proposals, so no method may have more.
MOST = len(trials.WIDTHS)
REPLAY = cli.ROOT / "examples" / "replay"
RECORDED = cli.ROOT / "examples" / "proposals"
# The replay is only the recorded one while these bytes are the ones that were recorded.
FROZEN = {
    "1.v": "ac15f9e215a3f83e096d32e3d583c5316b25cbec148eead0be5ee840491e1840",
    "2.v": "338e9aab1017189bb7db6078b973bbe020f428b1ce7e0aa9d903de428d8ef916",
    "3.v": "7e163a3c9c06760cc658579fb1997a1f698ee092d3518f7e8945a07c2cdf5faf",
    "4.v": "97971730a4474eb40254f21967f0f0bd19a96bafd3baff228e42044418065935",
    "check.cpp": benchmark.CHECKER_SHA,
}
CLOCK_NS = 20  # benchmark.layout builds and checks mul16 with this clock.
TIMED_NS = 20  # eval/run.py times the netlist with this clock and reports it minus the slack.
# Where each layout goes. The winner keeps the folder that earlier versions used.
LAYOUTS = {"layout": "layout", "baseline_layout": "layout-baseline"}
# search() puts each method in place of this function while it runs.
GUIDED = trials.propose
SOURCES = (
    "scripts/compare-search.py",
    "scripts/benchmark.py",
    "harness/build.py",
    "harness/cli.py",
    "harness/usage.py",
    "harness/context.py",
    "harness/trials.py",
    "harness/tune.py",
)


class Problem(Exception):
    """A reason to stop that the reader can act on."""


def sha(text):
    """The same value as `shasum -a 256` on the file."""
    return hashlib.sha256(text.encode()).hexdigest()


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


# ------------------------------------------------------------------ methods
# A method has propose(folder, index), which writes a design and returns a reply, and
# tell(rank), which hears how the evaluator ranked it.


class Guided:
    """The list that Guided trials in Studio and `--agents local-demo` already use."""

    def propose(self, folder, index):
        self.bits = trials.WIDTHS[index]
        return GUIDED(folder, index)

    def tell(self, rank):
        pass


class Widths:
    """Slice widths fixed before the first result."""

    def __init__(self, widths):
        self.widths = widths

    def propose(self, folder, index):
        self.bits = self.widths[index]
        return write(folder, self.bits)

    def tell(self, rank):
        pass


class Adaptive:
    """The seeded search of `chip tune`: half the trials spread out, the rest near the best."""

    def __init__(self, budget, seed):
        space = [dict(name="bits", min=WIDTHS[0], max=WIDTHS[-1], step=1, log=False)]
        # The original has no slice width, so the search starts with no known point.
        self.search = tune.Search(
            space, {"bits": None}, [-2, 0], explore=math.ceil(budget / 2), seed=seed
        )

    def propose(self, folder, index):
        batch = self.search.ask(1)
        if batch:
            self.bits = batch[0]["bits"]
        else:
            # The box around the best point holds nothing new. Use the trial on the
            # nearest untested width, so that every method spends the same budget.
            left = [w for w in WIDTHS if (w,) not in self.search.seen]
            best = self.search.best["bits"]
            self.bits = min(left, key=lambda w: (abs(w - best), w))
            self.search.seen.add((self.bits,))
        return write(folder, self.bits)

    def tell(self, rank):
        self.search.tell([({"bits": self.bits}, rank)])


def write(folder, bits):
    (folder / DESIGN).write_text(trials.multiplier(bits))
    return f"Register partial products in {bits}-bit slices before summing."


def sweep(budget):
    """Evenly spaced widths from the narrowest to the widest."""
    if budget == 1:
        return [WIDTHS[len(WIDTHS) // 2]]
    span = WIDTHS[-1] - WIDTHS[0]
    return [WIDTHS[0] + round(i * span / (budget - 1)) for i in range(budget)]


def methods(budget, seed):
    return {
        "guided": Guided(),
        "random": Widths(random.Random(seed).sample(list(WIDTHS), budget)),
        "sweep": Widths(sweep(budget)),
        "adaptive": Adaptive(budget, seed),
    }


# ------------------------------------------------------------------- replay


class Script:
    """Freeze the files before measuring them. Never follow links out of the replay."""

    def __init__(self, folder, recorded=False):
        self.folder = folder
        self.contents = {}
        self.recorded = recorded
        try:
            data = json.loads(self.read("replay.json"))
            self.steps = data["proposals"]
            sound = (data["synthetic"] is (not recorded) and data["task"] == TASK
                     and isinstance(self.steps, list) and 1 <= len(self.steps) <= MOST)
            if recorded:
                sound = sound and folder == RECORDED and len(self.steps) == MOST
            for step in self.steps:
                sound = sound and isinstance(step["reply"], str) and len(step["files"]) == 1
                sound = sound and step["expect"] in ("keep", "discard", "violation")
                for name, source in step["files"].items():
                    sound = sound and (name == DESIGN or (not recorded and name == "eval/tb.v"))
                    sound = sound and source.endswith(".v")
                    if sound:
                        content = self.read(source)
                        if recorded and sha(content) != FROZEN.get(source):
                            raise Problem(f"{source} is not the recorded proposal. Restore examples/proposals.")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise Problem(f"Cannot read the replay in {folder.name}: {exc}") from exc
        if not sound:
            raise Problem('Use a mul16 replay with one local Verilog source per step. Custom replays require "synthetic": true.')

    def read(self, source):
        if source not in self.contents:
            path = PurePosixPath(source)
            src = self.folder / path
            if (self.folder.is_symlink() or path.is_absolute() or "\\" in source
                    or any(p.startswith(".") or p.lower() in ("private", "secrets") for p in path.parts)
                    or any((self.folder / p).is_symlink() for p in (*path.parents, path))
                    or not src.is_file() or src.stat().st_nlink != 1 or src.stat().st_size > 2_000_000):
                raise Problem("Use regular files up to 2 MB inside the replay folder.")
            content = src.read_bytes().decode()
            context.check_text(content)
            self.contents[source] = content
        return self.contents[source]

    def propose(self, folder, index):
        self.bits = None
        step = self.steps[index]
        for name, source in step["files"].items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(self.contents[source])
        return step["reply"]

    def tell(self, rank):
        pass


# ------------------------------------------------------------------ running


@contextmanager
def swapped(owner, name, value):
    old = getattr(owner, name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        setattr(owner, name, old)


def measure(task, files):
    """Evaluate exactly these sources, from a temporary copy."""
    with tempfile.TemporaryDirectory(prefix="chip-") as work:
        context.materialize(files, Path(work))
        return cli.evaluate(dict(task, dir=Path(work)))


def search(name, method, budget, task, files, start, save):
    """The keep or discard loop of `chip loop`, from the original design, for budget trials."""
    best, files, rows = start, dict(files), []
    chosen = None
    for index in range(budget):
        began = time.monotonic()
        method.bits = None
        with swapped(trials, "propose", method.propose):
            status, result, hypothesis, diff, changes = cli.attempt(
                task, files, "", f"local-{name}", None, trial=index
            )
        method.tell(result.get("rank", [-1, 0]))
        if status == "evaluated":
            status = "keep" if result["rank"] > best["rank"] else "discard"
        source = changes.get(DESIGN)
        if status == "keep":
            best = result
            files.update(changes)
            chosen = index + 1
        rows.append(
            dict(
                method=name,
                trial=index + 1,
                bits=method.bits,
                status=status,
                hypothesis=hypothesis,
                source=source and sha(source),
                diff=diff,
                elapsed_s=round(time.monotonic() - began, 2),
                result=result,
            )
        )
        save(rows[-1], source)
        shown = cli.summary(result) if "rank" in result else ""
        print(f"{name:9} {index + 1}/{budget} {status:9} {shown}  {hypothesis}")
    return dict(trials=len(rows), chosen=chosen, best=best)


def docker_image():
    """The evaluator image by content. Never pulls: a missing image stops the run here."""
    try:
        name = cli.image_for(TASK)
        found = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", name],
            text=True, capture_output=True, timeout=30, check=False,
        )  # fmt: skip
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise Problem(f"Cannot reach the evaluator image: {exc}") from exc
    if found.returncode or not found.stdout.startswith("sha256:"):
        raise Problem(f"Start Docker and install {name} first. `uv run chip doctor` explains how.")
    return name, found.stdout.strip()


def git(*args):
    """Ask only the repository of these files. An unpacked archive can sit inside another one."""
    try:
        if Path(cli.git("rev-parse", "--show-toplevel").strip()).resolve() != cli.ROOT.resolve():
            return None
        return cli.git(*args).strip()
    except (OSError, subprocess.CalledProcessError):
        return None  # A source archive has no repository.


def provenance(files, name, image):
    paths = [*SOURCES, f"tasks/digital/{TASK}", "examples/replay", "examples/proposals", "program.md"]
    changed = git("status", "--porcelain", "--", *paths)
    return dict(
        silico=VERSION,
        revision=git("rev-parse", "HEAD"),
        uncommitted=None if changed is None else changed.splitlines(),
        python=platform.python_version(),
        system=f"{platform.system()} {platform.machine()}",
        image=name,
        image_id=image,
        context=context.identity(files, (cli.ROOT / "program.md").read_text(), image),
        task_files={n: sha(text) for n, text in files.items()},
        harness_files={n: sha((cli.ROOT / n).read_text()) for n in SOURCES},
    )


def output(path):
    """A new or empty folder that belongs to this run alone."""
    out = Path(path).resolve()
    for name in ("tasks", "harness", "examples", "scripts", "tests", "docs"):
        if out.is_relative_to(cli.ROOT / name):
            raise Problem(f"Choose a folder outside {name}/ for --out")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        raise Problem("--out must be a new or empty folder. Earlier results are never overwritten.")
    out.mkdir(parents=True, exist_ok=True)
    return out


def same_answers(rows):
    """Whether every design measured more than once gave the same metrics each time."""
    seen = {}
    for source, metrics in rows:
        seen.setdefault(source, []).append(metrics)
    repeated = [group for group in seen.values() if len(group) > 1]
    return len(repeated), all(m == group[0] for group in repeated for m in group)


def arithmetic(out, image, source, latency):
    try:
        return benchmark.arithmetic(out, image, source, latency, RECORDED / "check.cpp")
    except ValueError as exc:
        raise Problem(str(exc)) from exc


def evidence(out, result, image):
    """Hash the raw files of one evaluation, or None when they do not support its result."""
    try:
        run_id = result["run_id"]
        if not re.fullmatch(cli.RUN_ID_PATTERN, run_id) or result["image_id"] != image:
            return None
        raw = out / "evaluations" / TASK / run_id
        if json.loads((raw / "metrics.json").read_text()) != result["metrics"]:
            return None
        # The testbench runs on the RTL and again on the netlist that is measured.
        passes = (raw / "log.txt").read_text(errors="replace").splitlines().count("TB PASS")
        if result["metrics"].get("tests_passed") == 1 and passes < 2:
            return None
        names = ("log.txt", "metrics.json", "netlist.v", "yosys.log")
        return {n: benchmark.sha(raw / n) for n in names if (raw / n).is_file()}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def captured(out, data, script):
    """Compare what this run saved with what it reports. Call again before publishing."""
    where = data["provenance"]

    def saved(name, digest):
        try:
            return benchmark.sha(out / "designs" / name) == digest
        except OSError:
            return False

    inputs = saved("original.v", where["task_files"][DESIGN])
    for row in data["trials"]:
        if row["source"]:
            inputs = inputs and saved(f"{row['method']}-{row['trial']}.v", row["source"])
            if script:
                name = script.steps[row["trial"] - 1]["files"].get(DESIGN)
                inputs = inputs and row["source"] == where["replay_files"].get(name)

    raw = True
    for result in [data["original"], *(r["result"] for r in data["trials"]), data["original_again"]]:
        if result.get("metrics"):
            found = evidence(out, result, where["image_id"])
            raw = raw and found is not None and result.setdefault("evidence", found) == found

    decisions = True
    for label, method in data["methods"].items():
        best, chosen = cli.judge(data, data["original"]["metrics"]), None
        for row in (r for r in data["trials"] if r["method"] == label):
            if row["status"] not in ("keep", "discard"):
                continue
            judged = cli.judge(data, row["result"].get("metrics"))
            better = judged["rank"] > best["rank"]
            decisions = decisions and row["status"] == ("keep" if better else "discard")
            if better:
                best, chosen = judged, row["trial"]
        decisions = decisions and method["chosen"] == chosen and method["best"]["rank"] == best["rank"]
    return dict(saved_inputs_match=inputs, raw_outputs_match=raw, decisions_recomputed=decisions)


def outputs(out, result):
    """Where the slowest path runs, and how many output bits leave straight from a register.

    Read from the evaluator's own log and netlist. None means that they do not say.
    """
    found = dict(slowest_path=None, output_arrival_ns=None, registered_outputs=None, outputs=33)
    raw = out / "evaluations" / TASK / result["run_id"]
    try:
        log = (raw / "log.txt").read_text(errors="replace")
        netlist = (raw / "netlist.v").read_text(errors="replace")
    except OSError:
        return found
    start = re.findall(r"^Startpoint: (\S+) \((.*)", log, re.M)
    end = re.findall(r"^Endpoint: (\S+) \((.*)", log, re.M)
    arrival = re.findall(r"^\s+(\d+\.\d+)\s+data arrival time", log, re.M)
    slack = re.findall(r"^\s+(-?\d+\.\d+)\s+slack \(", log, re.M)
    # The log rounds to 0.01 ns. It must be the path that set the reported period. Compare the
    # slack: a path into a register also spends its setup time, which the arrival leaves out.
    if (len(start) == len(end) == len(arrival) == len(slack) == 1
            and abs(TIMED_NS - float(slack[0]) - result["metrics"].get("tmin_ns", math.inf)) <= 0.02):
        begin = f"input {start[0][0]}" if start[0][1].startswith("input port") else "a register"
        finish = f"output {end[0][0]}" if end[0][1].startswith("output port") else "a register"
        found["slowest_path"] = f"{begin} to {finish}"
        if finish.startswith("output"):
            found["output_arrival_ns"] = float(arrival[0])
    # An output that is an alias of another net would need more than this to follow.
    if netlist.strip() and not re.search(r"^\s*assign[^=]*\b(?:p|out_valid)\b[^=]*=", netlist, re.M):
        found["registered_outputs"] = len(set(re.findall(r"\.Q\(\s*(p\[\d+\]|out_valid)\s*\)", netlist)))
    return found


def routed(out, name, files, chain):
    """One layout. A failure is a result too: keep what was measured and why it stopped."""
    folder = out / name
    try:
        return benchmark.layout(TASK, files, folder, chain)
    except Exception as exc:
        try:
            laid = json.loads((folder / "result.json").read_text())
        except (OSError, ValueError):
            laid = dict(metrics={}, failed=[])
        # The report is meant to be shared, so do not name the computer's folders.
        reason = f"{type(exc).__name__}: {exc}".replace(str(out), "OUT").replace(str(Path.home()), "~")
        laid.update(passed=False, error=reason, failed=[*laid.get("failed", []), reason])
        return laid


def layout_holds(out, name, laid, files, before):
    """The layout passed, is of this design, and its ZIP is still the one that was checked."""
    try:
        return (laid["passed"] is True
                and laid["metrics"]["clock_ns"] == CLOCK_NS
                and all(laid["metrics"].get(k) == v for k, v in before.items())
                and context.inputs(out / name / "task")[DESIGN] == files[DESIGN]
                and benchmark.sha(out / name / "verified.zip") == laid["archive"]["sha256"])
    except (OSError, ValueError, KeyError, TypeError):
        return False


def same_conditions(out, data):
    """Both layouts used one image, evaluator, limits and flow settings. Only the design differs."""
    def settings(key):
        folder = out / LAYOUTS[key]
        flow = folder / "runs" / TASK / data[key]["run_id"] / "layout.json"
        inputs = context.inputs(folder / "task")
        return (data[key]["image_id"], {k: v for k, v in inputs.items() if k != DESIGN},
                json.loads(flow.read_text()))
    try:
        return settings("layout") == settings("baseline_layout")
    except (OSError, ValueError, KeyError, TypeError):
        return False


def verify_winner(out, data, files, args, store):
    chosen = data["methods"]["replay"]["chosen"]
    if not chosen:
        raise Problem("No accepted proposal to check.")
    source = (out / f"designs/replay-{chosen}.v").read_text()
    if sha(source) != data["trials"][chosen - 1]["source"]:
        raise Problem("Selected source changed after evaluation.")
    best = data["methods"]["replay"]["best"]["metrics"]
    chain = data["toolchain"] = benchmark.toolchain()
    if chain["id"] != data["provenance"]["image_id"]:
        raise Problem("Image changed after evaluation.")
    if args.exhaustive:
        print(f"Testing all input pairs on proposal {chosen}", flush=True)
        checked = data["arithmetic"] = arithmetic(out, chain["id"], source, best["latency_cycles"])
        data["checks"]["all_products_correct"] = checked["passed"]
        store()
        if not checked["passed"]:
            raise Problem("Arithmetic check failed. See arithmetic/log.txt")
    if args.layout:
        designs = {"layout": {**files, DESIGN: source}, "baseline_layout": files}
        before = {"layout": best, "baseline_layout": data["original"]["metrics"]}

        def held(key):
            return layout_holds(out, LAYOUTS[key], data[key], designs[key], before[key])

        for key, label in (("layout", f"proposal {chosen}"), ("baseline_layout", "the original design")):
            print(f"Laying out {label} at {CLOCK_NS} ns", flush=True)
            data[key] = routed(out, LAYOUTS[key], designs[key], chain)
            data["checks"][f"{key}_passed"] = held(key)
            # Save each one as it ends, so that the second cannot lose the first.
            store()
        # The first ZIP waited for the second layout, so look at it again.
        data["checks"].update({f"{key}_passed": held(key) for key in LAYOUTS},
                              layouts_under_same_conditions=same_conditions(out, data))


def run(args, out):
    began = time.monotonic()
    replay = args.mode == "replay"
    script = None
    if replay:
        script = Script(RECORDED, recorded=True) if args.recorded else Script(Path(args.source))
    budget = len(script.steps) if replay else args.trials
    data = dict(
        kind=("recorded replay" if script.recorded else "synthetic replay") if replay else "search comparison",
        model_calls=0,
        state="running",
        started=now(),
        settings=dict(task=TASK, trials=budget, **({} if replay else {"seed": args.seed})),
        trials=[],
        methods={},
    )

    if replay and script.recorded:
        data["requested"] = [k for k, on in (("arithmetic", args.exhaustive), ("layout", args.layout)) if on]

    def store():
        data["elapsed_s"] = round(time.monotonic() - began, 1)
        context.save(out / "results.json", json.dumps(data, indent=1, allow_nan=False) + "\n")

    def save(row, source):
        if source:
            context.save(out / "designs" / f"{row['method']}-{row['trial']}.v", source)
        data["trials"].append(row)
        store()

    try:
        task = cli.load_task(TASK)
        files = context.inputs(task["dir"])
        data.update(objective=task["objective"], constraints=task["constraints"])
        try:
            # cli.attempt repeats this for every proposal. Ask before the first evaluation.
            context.scan("\n".join(files.values()))
            if replay:
                context.scan("\n".join(script.contents.values()))
        except (ValueError, OSError) as exc:
            raise Problem(str(exc)) from exc
        name, image = docker_image()
        # Run by content, so a tag that moves cannot change the evaluator halfway.
        task["image_id"] = image
        data["provenance"] = provenance(files, name, image)
        if replay:
            # A blocked proposal leaves no design and no diff, so keep what it asked for.
            data["proposals"] = script.steps
            data["provenance"]["replay_files"] = {
                n: sha(content) for n, content in sorted(script.contents.items())
            }
        context.save(out / "designs" / "original.v", files[DESIGN])
        store()
        # cli.attempt writes evaluator output under cli.RUNS. Keep it out of the user's runs.
        with swapped(cli, "RUNS", out / "evaluations"):
            start = measure(task, files)
            data["original"] = start
            store()
            print(f"original      {cli.summary(start)}")
            if not start["passed"] or not valid_result(data, start):
                raise Problem("The original design did not pass. Read evaluations/mul16/*/log.txt")
            chosen = {"replay": script} if replay else methods(budget, args.seed)
            for label, method in chosen.items():
                data["methods"][label] = search(label, method, budget, task, files, start, save)
                store()
            data["original_again"] = measure(task, files)
        data["checks"] = checks(data, files, script) | captured(out, data, script)
        if script and script.recorded:
            data["outputs"] = {"original": outputs(out, data["original"])}
            if data["methods"]["replay"]["chosen"]:
                data["outputs"]["selected"] = outputs(out, data["methods"]["replay"]["best"])
        if replay and (args.layout or args.exhaustive) and all(data["checks"].values()):
            verify_winner(out, data, files, args, store)
            # The long checks take minutes. Look at the saved files again before reporting them.
            data["checks"].update(captured(out, data, script))
        data["state"] = "complete"
    except KeyboardInterrupt:
        data["state"] = "stopped"
        data["error"] = "Stopped by the user"
    except Exception as exc:
        data["state"] = "failed"
        data["error"] = str(exc) if isinstance(exc, Problem) else f"{type(exc).__name__}: {exc}"
    data["finished"] = now()
    store()
    context.save(out / "REPORT.md", report(data))
    return data


def valid_result(data, result):
    """A tool error or an incomplete measurement is never an ordinary discard."""
    judged = cli.judge(data, result.get("metrics"))
    return judged["rank"][0] >= 0 and all(result.get(k) == v for k, v in judged.items())


def checks(data, files, script):
    rows = data["trials"]
    first = sha(files[DESIGN])
    measured = [(r["source"], r["result"]["metrics"]) for r in rows if r["result"].get("metrics")]
    measured += [(first, data[k]["metrics"]) for k in ("original", "original_again")]
    repeated, same = same_answers(measured)
    found = dict(
        valid_originals=all(valid_result(data, data[k]) and data[k]["passed"]
                            for k in ("original", "original_again")),
        every_design_measured=all(
            (script is not None and r["status"] == "violation" and not r["result"])
            or (r["status"] in ("keep", "discard") and bool(r["source"]) and valid_result(data, r["result"]))
            for r in rows
        ),
        same_design_same_metrics=same,
        designs_measured_more_than_once=repeated,
    )
    if script:
        found["statuses_as_scripted"] = [r["status"] for r in rows] == [
            s["expect"] for s in script.steps
        ]
    else:
        found["equal_trials"] = all(
            m["trials"] == data["settings"]["trials"] for m in data["methods"].values()
        )
    return found


def sound(data):
    return data["state"] == "complete" and all(
        v for v in data["checks"].values() if isinstance(v, bool)
    )


# ------------------------------------------------------------------- report


def report(data):
    intro = {
        "synthetic replay": "Scripted proposals written by hand. No model was called.",
        "recorded replay": "Four recorded proposals from one supervised session. No model was called during replay.",
        "search comparison": "Four account-free searches with equal budgets, evaluator and selection rule. No model was called.",
    }
    where = data.get("provenance", {})
    lines = [
        f"# {TASK} · {data['kind']}",
        "",
        intro[data["kind"]],
        "",
        f"State · {data['state']}" + (f" · {data['error']}" if data.get("error") else ""),
        f"Settings · {json.dumps(data['settings'])}",
        f"Silicø {where.get('silico')} · revision {where.get('revision')} · uncommitted changes {'not known' if where.get('uncommitted') is None else len(where['uncommitted'])}",
        f"Evaluator · {where.get('image')} · {where.get('image_id')}",
        f"Time · {data['elapsed_s']} s",
    ]
    if "original" in data:
        base = data["original"]["score"]
        lines += [
            "",
            "ADP is cell area × minimum clock period / 1000. Lower is better.",
            "",
            "| Search | Trials | Best ADP | Against the original | Area, µm² | Period, ns | Found at trial | Evaluator time, s |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
            line("original", 0, data["original"], base, "—", data["original"]["duration_s"]),
        ]
        for name, found in data["methods"].items():
            spent = sum(r["result"].get("duration_s", 0) for r in data["trials"] if r["method"] == name)
            lines.append(
                line(name, found["trials"], found["best"], base, found["chosen"] or "none better", round(spent, 1))
            )
    if data["trials"]:
        lines += [
            "",
            "| Search | Trial | Slice width | Decision | ADP | Reason or problem |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    for row in data["trials"]:
        note = "; ".join(row["result"].get("failed", [])) or row["hypothesis"]
        cells = (row["method"], row["trial"], row["bits"] or "—", row["status"], shown(row["result"].get("score")), note)
        lines.append("| " + " | ".join(str(c).replace("|", "/") for c in cells) + " |")
    if "checks" in data:
        lines += ["", "## Checks", ""]
        for key, value in data["checks"].items():
            lines.append(f"- {key.replace('_', ' ')} · {value if type(value) is int else 'yes' if value else 'NO'}")
        failed = {k for k, v in data["checks"].items() if v is False}
        if failed - LAYOUT_CHECKS:
            lines += ["", "A check failed. Do not compare the rows above."]
        elif failed:
            lines += ["", "A layout check failed. The rows above still stand. Do not compare the layouts."]
    if "outputs" in data and data["methods"]["replay"]["chosen"]:
        lines += selected(data)
    if "arithmetic" in data:
        lines += ["", "Verilator input pairs checked · " + str(data["arithmetic"]["pairs"] or "incomplete"),
                  "", "This covers the RTL of the selected proposal only."]
    if "layout" in data:
        lines += layouts(data)
    for key, label in (("arithmetic", "Arithmetic check"), ("layout", "Layout")):
        if key in data.get("requested", []) and key not in data:
            lines += ["", f"{label} · requested, not run"]
    lines += ["", "For limits and interpretation see docs/release/SEARCH.md."]
    return "\n".join(lines) + "\n"


LAYOUT_CHECKS = {"layout_passed", "baseline_layout_passed", "layouts_under_same_conditions"}


def selected(data):
    """The two designs side by side, with what the score leaves out."""
    number = data["methods"]["replay"]["chosen"]
    pair = [(data["original"]["metrics"], data["outputs"]["original"]),
            (data["methods"]["replay"]["best"]["metrics"], data["outputs"]["selected"])]

    def direct(ports):
        n = ports["registered_outputs"]
        return "not determined" if n is None else f"{n} of {ports['outputs']}"

    rows = [
        ("Latency, cycles", [m.get("latency_cycles", "—") for m, _ in pair]),
        ("Cell area, µm²", [m.get("area_um2", "—") for m, _ in pair]),
        ("Minimum period, ns", [m.get("tmin_ns", "—") for m, _ in pair]),
        ("ADP", [m.get("adp", "—") for m, _ in pair]),
        ("Slowest path", [p["slowest_path"] or "not determined" for _, p in pair]),
        ("Outputs straight from a register", [direct(p) for _, p in pair]),
    ]
    lines = ["", "## Selected design before layout", "", f"| | Original | Proposal {number} |", "| --- | --- | --- |"]
    lines += [f"| {name} | {a} | {b} |" for name, (a, b) in rows]
    old, new = data["outputs"]["original"], data["outputs"]["selected"]
    lines += ["", "These figures come from synthesis at one typical corner, without wires."]
    if None in (old["registered_outputs"], new["registered_outputs"]):
        lines += ["", "The saved netlist does not show whether the outputs come straight from registers. "
                  "Do not assume that both designs offer the same output timing."]
    elif new["registered_outputs"] < old["registered_outputs"]:
        late = new["outputs"] - new["registered_outputs"]
        when = new["output_arrival_ns"]
        lines += ["", f"**Output timing differs.** In proposal {number}, {late} of {new['outputs']} output bits pass "
                  "through logic after the last register"
                  + (f", and the slowest arrives {when:.2f} ns after the clock edge" if when else "")
                  + f". In the original, {old['registered_outputs']} of {old['outputs']} come straight from a register. "
                  "The cycle count does not show this. The evaluator gives the outputs the whole period, "
                  "with no time for the circuit that receives them. That circuit must allow for the late arrival. "
                  "Part of the gain may come from this choice. `scripts/controls.py` measures a version of recorded "
                  "proposal 3 with registered outputs."]
    lines += ["", "This is one design from one session on one task. It does not rank models or methods."]
    return lines


def layouts(data):
    number = data["methods"]["replay"]["chosen"]
    verdicts = data.get("checks", {})
    lines = ["", f"## Layout at {CLOCK_NS} ns", "",
             "The layout flow synthesizes the RTL again, adds buffers and routes the wires. Its circuit is not the "
             "netlist measured above. The area, period and ADP above do not describe it.", "",
             f"| | Original | Proposal {number} |", "| --- | --- | --- |"]
    keys = ("baseline_layout", "layout")
    metrics = [data.get(k, {}).get("metrics", {}) for k in keys]

    def row(name, cells):
        lines.append(f"| {name} | " + " | ".join(map(str, cells)) + " |")

    row("Result", ["not run" if k not in data else "passed" if verdicts.get(f"{k}_passed") else "FAILED" for k in keys])
    for name, key in LAYOUT_ROWS:
        row(name, ["—" if m.get(key) is None else f"{m[key]:.4g}" for m in metrics])
    row("Layout ZIP", [f"{LAYOUTS[k]}/verified.zip" if data.get(k, {}).get("archive") else "none" for k in keys])
    row("ZIP SHA-256", [data.get(k, {}).get("archive", {}).get("sha256", "—") for k in keys])
    for key, label in zip(keys, ("Original", f"Proposal {number}")):
        reasons = data.get(key, {}).get("failed") or []
        if reasons:
            lines += ["", f"{label} · " + "; ".join(" ".join(str(r).split()) for r in reasons)]
    lines += ["", f"Slack is the worst of the corners that the flow checks, with a {CLOCK_NS} ns clock and the flow's own "
              "input and output delays. It shows whether that clock is met. It is not a maximum speed, and it cannot "
              "be compared with the period before layout. Power is not compared. Nothing was fabricated."]
    return lines


LAYOUT_ROWS = (
    ("Gate simulation passed (1 = yes)", "gate_pass"),
    ("Setup slack, ns", "setup_ns"),
    ("Hold slack, ns", "hold_ns"),
    ("Magic DRC errors", "drc_errors"),
    ("KLayout DRC errors", "klayout_errors"),
    ("LVS errors", "lvs_errors"),
    ("Routing errors", "route_errors"),
    ("Antenna errors", "antenna_errors"),
    ("Slew violations", "slew_errors"),
    ("Fanout violations", "fanout_errors"),
    ("Capacitance violations", "cap_errors"),
    ("Flow errors", "flow_errors"),
    ("Die width, mm", "width_mm"),
    ("Die height, mm", "height_mm"),
    ("Die area, mm²", "footprint_mm2"),
)


def shown(value):
    return "—" if value is None else f"{value:.5g}"


def line(name, trials_used, result, base, found, spent):
    score = result["score"]
    change = "—" if name == "original" or score is None or not base else f"{100 * (score - base) / base:+.1f} %"
    metrics = result["metrics"]
    cells = (name, trials_used, shown(score), change, shown(metrics.get("area_um2")), shown(metrics.get("tmin_ns")), found, spent)
    return "| " + " | ".join(map(str, cells)) + " |"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    compare = modes.add_parser("compare", help="four searches with the same number of trials")
    compare.add_argument("--trials", type=int, default=MOST, choices=range(1, MOST + 1),
                         help="trials for each search (default: %(default)s, the length of the guided list)")  # fmt: skip
    compare.add_argument("--seed", type=int, default=0, help="for random and adaptive (default: 0)")
    replay = modes.add_parser("replay", help="evaluate fixed proposals without a model")
    source = replay.add_mutually_exclusive_group()
    source.add_argument("--source", default=str(REPLAY), help="folder with a synthetic replay.json")
    source.add_argument("--recorded", action="store_true", help="use the bundled four recorded proposals")
    replay.add_argument("--layout", action="store_true", help="build and check the recorded winner and the original at 20 ns")
    replay.add_argument("--exhaustive", action="store_true", help="check all input pairs on the recorded winner")
    for sub in (compare, replay):
        sub.add_argument("--out", required=True, help="new or empty folder for everything this run writes")
    args = parser.parse_args(argv)
    if args.mode == "replay" and (args.exhaustive or args.layout) and not args.recorded:
        parser.error("--exhaustive and --layout require --recorded")
    try:
        out = output(args.out)
        data = run(args, out)
    except Problem as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"\n{data['state']} in {data['elapsed_s']} s · {out / 'REPORT.md'}")
    if data.get("error"):
        print(data["error"], file=sys.stderr)
    elif not sound(data):
        print("A check failed. See Checks in the report.", file=sys.stderr)
    return 130 if data["state"] == "stopped" else 0 if sound(data) else 1


if __name__ == "__main__":
    sys.exit(main())
