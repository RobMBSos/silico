"""chip-harness: an autoresearch-style loop for open-source chip design.

One iteration = a provider edits a task's design/ directory, the
frozen evaluator scores it inside the EDA container, and git keeps or discards it.
"""

import argparse
import difflib
import hashlib
import itertools
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from harness import allowance, campaign, context, i18n, installation, providers, rf, structures, trials, tune, usage
from harness.version import VERSION

ROOT = installation.directory()
RUNS = ROOT / "runs"
IMAGE = os.environ.get("CHIP_IMAGE", "hpretl/iic-osic-tools:2026.11")
RF_TASKS = tuple(rf.TASKS)
PHOTONICS_TASKS = ("mzi", "wdm4")
PHOTONICS_IMAGE = "silico-photonics:1"
# The same simulator, models and drawing tool as IMAGE, without layout and digital tools.
ANALOG_IMAGE = "silico-analog:1"
CIRCUIT_TASKS = ("comparator", "iref", "ldo", "miller", "ota", "ota5t", "ringosc", *RF_TASKS)
# Sizing candidates evaluated side by side. Each container may use four CPUs.
WORKERS = min(3, max(1, (os.cpu_count() or 4) // 4))
# Search feedback arrives in fixed batches, even on a machine with just one worker.
TUNE_BATCH = 3


def has_image(image):
    try:
        return subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image],
            capture_output=True, timeout=10, check=False,
        ).returncode == 0  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False


def circuit_image():
    """The image that simulates circuits: the complete one, or the small one when only that is here."""
    return ANALOG_IMAGE if not has_image(IMAGE) and has_image(ANALOG_IMAGE) else IMAGE


def image_id(reference):
    """Resolve a local tag once so a trial, its checkpoint and a replay use the same bytes."""
    if re.fullmatch(r"sha256:[a-f0-9]{64}", reference):
        return reference
    try:
        found = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", reference],
            text=True, capture_output=True, timeout=10, check=False,
        )
        key = found.stdout.strip()
        if not found.returncode and re.fullmatch(r"sha256:[a-f0-9]{64}", key):
            return key
    except (OSError, subprocess.TimeoutExpired):
        pass
    raise ValueError(f"Cannot find {reference} locally. Start Docker and check the installed tools with chip doctor.")


def other_account():
    """Whether this is Linux and neither root nor user 1000, the user of the tool images."""
    return sys.platform.startswith("linux") and os.getuid() not in (0, 1000)


def moved_ids(info):
    """Whether this Docker gives the users of a container other ids on this computer."""
    return any(word in str(info.get("SecurityOptions")) for word in ("rootless", "name=userns"))


def user_flags(info):
    """The docker run flags that let a tool write into the private folders of this account.

    The images work as user 1000. An engine on the same Linux compares that number with the owner of
    the folder, so another account has to run them as itself. It has no home in the image, hence /tmp.
    macOS, Docker Desktop, an engine that moves the ids and root keep the user of the image.
    """
    if not other_account():
        return []
    system = info.get("OperatingSystem")
    if not system or "Docker Desktop" in str(system) or moved_ids(info):
        return []
    return ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]


def run_as():
    """user_flags for the engine that answers now. Docker is asked only where the answer matters."""
    if not other_account():
        return []
    try:
        found = subprocess.run(
            ["docker", "info", "--format", "{{json .}}"],
            text=True, capture_output=True, timeout=10, check=False,
        )
        info = json.loads(found.stdout) if not found.returncode else None
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError):
        info = None  # docker run says what is wrong with the engine
    return user_flags(info) if isinstance(info, dict) else []


def image_for(name, layout=False):
    if name not in PHOTONICS_TASKS:
        image = circuit_image()
        if image != IMAGE and (layout or name not in CIRCUIT_TASKS):
            raise ValueError(
                "This step needs the chip tools package. Install it under Tools, Packages."
            )
        return image
    try:
        inspect = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", PHOTONICS_IMAGE],
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        inspect = (
            None  # Docker is absent or not answering: same advice as a missing image
        )
    if not inspect or inspect.returncode or not inspect.stdout.startswith("sha256:"):
        raise ValueError(
            "Install the photonics tools with: chip packages install photonics"
        )
    return inspect.stdout.strip()


def load_env():
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "DATABASE_URL":
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def git(*args):
    return subprocess.run(
        ["git", *args], cwd=ROOT, text=True, capture_output=True, check=True
    ).stdout


def load_task(name):
    hits = list((ROOT / "tasks").glob(f"*/{name}/task.toml"))
    if len(hits) != 1:
        known = sorted(p.parent.name for p in (ROOT / "tasks").glob("*/*/task.toml"))
        sys.exit(f"unknown task {name!r}; available: {', '.join(known)}")
    return task_settings(name, hits[0].parent, hits[0].read_text())


def task_settings(name, folder, text):
    task = tomllib.loads(text)
    task.pop("image_id", None)
    task["name"] = name
    task["dir"] = folder
    task["domain"] = folder.parent.name
    return task


# ---------------------------------------------------------------- evaluation


def invalid_result(reason):
    # Broken evaluations must rank below even a badly out-of-spec design.
    return {"passed": False, "score": None, "failed": [reason], "rank": [-1, 0]}


def judge(task, metrics):
    """Turn raw metrics into pass/fail, a score, and a rank that orders any two results."""
    if not isinstance(metrics, dict) or not metrics:
        return invalid_result("missing or malformed metrics")
    if task["objective"].get("direction") not in ("minimize", "maximize"):
        return invalid_result("objective direction must be minimize or maximize")
    for rule in task.get("constraints", []):
        # A limit that cannot be missed would pass every design.
        bounds = [rule[b] for b in ("min", "max") if b in rule]
        if not bounds or not all(type(b) in (int, float) and abs(b) <= sys.float_info.max for b in bounds):
            return invalid_result(f"the limit on {rule['metric']} needs a finite min or max")
    for spec in [*task.get("constraints", []), task["objective"]]:
        key = spec["metric"]
        if key in metrics:
            value = metrics[key]
            if type(value) not in (int, float) or not abs(value) <= sys.float_info.max:
                return invalid_result(f"{key} must be a finite number")
    footprint_failed = False
    incomplete = False
    failed = []
    violation = 0.0
    for c in task.get("constraints", []):
        value = metrics.get(c["metric"])
        if value is None:
            incomplete = True
            failed.append(f"{c['metric']} missing")
            violation += 1.0
            continue
        for bound, sign in (("min", 1), ("max", -1)):
            if bound in c and sign * (c[bound] - value) > 0:
                if c["metric"] in {"width_mm", "height_mm", "footprint_mm2"}:
                    footprint_failed = True
                failed.append(f"{c['metric']}={value:.8g} violates {bound} {c[bound]}")
                violation += abs(c[bound] - value) / (abs(c[bound]) or 1.0)
    objective = task["objective"]
    score = metrics.get(objective["metric"])
    if score is None:
        failed.append(f"objective {objective['metric']} missing")
        violation += 1.0
        incomplete = True
    if incomplete:
        return invalid_result(", ".join(failed))
    if not math.isfinite(violation):
        return invalid_result("constraint violation overflow")
    passed = not failed
    if footprint_failed:
        # Keep a failing baseline for feedback, but never promote an oversized proposal.
        rank = [0, -sys.float_info.max]
    elif passed:
        rank = [1, score if objective["direction"] == "maximize" else -score]
    else:
        # Failing designs are ordered by how far they are from the spec, so the
        # loop still gets a gradient before the first passing design exists.
        rank = [0, -violation]
    return {"passed": passed, "score": score, "failed": failed, "rank": rank}


def diagnosis(tail):
    """What went wrong in a test, read from the end of its log: the line that does not compile, the
    inputs with a wrong answer or the netlist lines that are not allowed."""
    lines = [line.strip() for line in str(tail or "").splitlines()]
    for line in lines:
        # A message about the test itself follows from the one about the design.
        if hit := re.match(r"(?:ERROR: )?/task/design/([\w./-]+):(\d+):\s*(?:error:\s*)?(.+)", line):
            return {"kind": "source", "file": hit[1], "line": int(hit[2]), "text": hit[3][:300]}
    if "Not allowed in the design file:" in lines:
        at = lines.index("Not allowed in the design file:") + 1
        wrong = list(itertools.takewhile(lambda text: text and text[0] not in "{-", lines[at : at + 5]))
        if wrong:
            return {"kind": "line", "cases": [text[:200] for text in wrong]}
    total = next((re.search(r"TB FAIL(?: \((\d+) errors(?: in (\d+) checks)?\))?", text) for text in lines if "TB FAIL" in text), None)
    cases = [text[7:][:200] for text in lines if text.startswith("ERROR: ")]
    if total:
        return {"kind": "answer", "cases": cases[:3], "errors": int(total[1] or 0), "checks": int(total[2] or 0)}
    if cases and cases[0].startswith("Wrong population count. Input "):
        return {"kind": "answer", "cases": cases[:1], "errors": 1, "checks": 0}
    return {"kind": "tool", "cases": cases[:3]} if cases else None


RUN_ID_PATTERN = r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}"


def new_run_id():
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]


def evaluate(task, *, runs=None):
    image = task.get("image_id") or image_id(image_for(
        task["name"], bool(task.get("implementation"))
    ))
    run_id = new_run_id()
    out = (RUNS if runs is None else runs) / task["name"] / run_id
    out.mkdir(parents=True)
    container = f"chip-{run_id}"
    profile, command = usage.wrap("eval-" + run_id, task["eval"]["cmd"])
    cmd = [
        "docker", "run", "--rm", "--pull=never", "--name", container, "--network", "none",
        *run_as(), "-e", "PYTHONUNBUFFERED=1",
        "-v", f"{task['dir']}:/task:ro", "-v", f"{out}:/out", "-w", "/out",
        *profile, "--cpus=4", "--memory=8g", "--entrypoint", "/bin/bash", image, "-lc", command,
    ]  # fmt: skip
    start = time.monotonic()
    timeout = task["eval"]["timeout_s"]
    if task.get("deadline"):
        timeout = min(timeout, task["deadline"] - start)
        if timeout <= 0:
            return dict(
                run_id=run_id,
                duration_s=0,
                metrics={},
                **invalid_result("Time budget reached"),
            )
    error = None
    with open(out / "log.txt", "w") as log:
        try:
            process = subprocess.run(
                cmd,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
            if process.returncode:
                error = f"evaluator exited with status {process.returncode}"
        except subprocess.TimeoutExpired:
            error = "evaluator timed out"
            subprocess.run(["docker", "kill", container], capture_output=True)
            log.write(f"\nTIMEOUT after {timeout:.1f}s\n")
    metrics = {}
    if error is None:
        try:
            data = json.loads((out / "metrics.json").read_text())
            if not isinstance(data, dict):
                raise ValueError("expected an object")
            # Check nested corner data too, before it reaches history or Postgres.
            json.dumps(data, allow_nan=False)
            metrics = data
        except (OSError, ValueError):
            error = "missing or invalid metrics.json"
    result = {
        "run_id": run_id,
        "image_id": image,
        "duration_s": round(time.monotonic() - start, 1),
        "metrics": metrics,
        **(invalid_result(error) if error else judge(task, metrics)),
    }
    if not result["passed"]:
        result["log_tail"] = "\n".join((out / "log.txt").read_text(errors="replace").splitlines()[-25:])
    return result


# -------------------------------------------------------------------- store


def history(task_name):
    path = RUNS / "experiments.jsonl"
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text().splitlines() if line]
    return [r for r in rows if r["task"] == task_name]


def record(task, agent, status, result, hypothesis="", diff="", identity="", *, postgres=False):
    rec = {
        "ts": datetime.now(UTC).isoformat(timespec="seconds"),
        "task": task["name"],
        "domain": task["domain"],
        "agent": agent,
        "context": identity,
        "pdk": task["pdk"],
        "status": status,
        "hypothesis": hypothesis,
        "commit": git("rev-parse", "--short", "HEAD").strip(),
        "diff": diff,
        **result,
    }
    RUNS.mkdir(exist_ok=True)
    with open(RUNS / "experiments.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
        if "hosted_calls" in rec:
            f.flush()
            os.fsync(f.fileno())
    url = os.environ.get("DATABASE_URL") if postgres else None
    if url:
        import psycopg

        try:
            with psycopg.connect(url) as conn:
                conn.execute((ROOT / "db" / "schema.sql").read_text())
                conn.execute(
                    "insert into experiments (ts, task, domain, agent, status, passed, score,"
                    " hypothesis, commit_sha, run_id, duration_s, metrics, failed, diff)"
                    " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (
                        rec["ts"],
                        rec["task"],
                        rec["domain"],
                        agent,
                        status,
                        rec.get("passed"),
                        rec.get("score"),
                        hypothesis,
                        rec["commit"],
                        rec.get("run_id"),
                        rec.get("duration_s"),
                        json.dumps(rec.get("metrics", {})),
                        json.dumps(rec.get("failed", [])),
                        diff,
                    ),  # fmt: skip
                )
        except psycopg.Error:
            # The JSONL file is the source of truth; a database outage must not stop a run.
            print("  warning: could not write to Postgres", file=sys.stderr)
    return rec


# ------------------------------------------------------------------- agents


def hypothesis_of(reply):
    lines = [line.strip() for line in reply.splitlines() if line.strip()]
    tagged = [line for line in lines if line.upper().startswith("HYPOTHESIS:")]
    if tagged:
        return tagged[-1][len("HYPOTHESIS:") :].strip()[:400]
    return lines[-1][:400] if lines else "(no reply)"


def build_prompt(task, best, rows, sizing=0):
    lines = []
    # Each resume rechecks the baseline. Repeating that row or a sign-in error
    # only consumes the model's context and can displace an actual experiment.
    history_rows = [r for r in rows if r["status"] not in ("baseline", "unavailable", "interrupted")]
    for r in history_rows[-15:]:
        score = "-" if r.get("score") is None else f"{r['score']:.5g}"
        fails = f" | FAILED: {'; '.join(r['failed'])}" if r.get("failed") else ""
        lines.append(
            f"- {r['status']:9} {r['agent']:8} score={score}{fails} | {r['hypothesis']}"
        )
        if r.get("review_note"):
            lines.append("  Independent review · " + r["review_note"][:300])
    # Preserve the rationale for older rejected approaches beyond the recent window.
    rejected = list(
        dict.fromkeys(
            r["hypothesis"][:180]
            for r in history_rows[:-15]
            if r["status"] in ("discard", "veto", "violation")
        )
    )
    if rejected:
        lines.insert(
            0,
            "Previous discarded approaches (up to 32):\n"
            + "\n".join("- " + item for item in rejected[-32:]),
        )
    last = rows[-1] if rows else {}
    crash = ""
    if last.get("log_tail") and last["status"] != "baseline":
        crash = f"\n## Evaluator log tail of the last experiment\n```\n{last['log_tail'][-2000:]}\n```\n"
    rules = {
        k: task[k]
        for k in (
            "constraints",
            "objective",
            "conditions",
            "implementation",
            "em",
            "optical",
        )
        if k in task
    }
    metrics = {k: v for k, v in best["metrics"].items() if k != "spectrum"}
    return f"""You are one iteration of an automated chip-design research loop.
Your working directory is the task `{task["name"]}` ({task["domain"]}, PDK {task["pdk"]}).

{(ROOT / "program.md").read_text()}

## Task specification
{(task["dir"] / "spec.md").read_text()}

## Pass/fail constraints and objective
```json
{json.dumps(rules, separators=(',', ':'))}
```

## Current best design (this is what is in design/ now)
passed: {best["passed"]}   score: {best["score"]}   failing: {best["failed"] or "nothing"}
```json
{json.dumps(metrics, separators=(',', ':'))}
```

## Experiment history (oldest first)
{chr(10).join(lines) or "(none yet)"}
{crash}
## Rules for this iteration
- Edit only files under `design/`. Any other change is reverted and the iteration is wasted.
- Apply your change yourself by editing the files in `design/` now. A reply that only
  describes a change counts as no change.
- Do not try to run simulators or EDA tools: they are not installed here. When you
  finish, the harness runs the frozen evaluator in `eval/` (read it: it defines exactly
  how you are measured) and keeps your change only if it beats the current best.
- Make one coherent change with a clear rationale. Do not repeat a discarded experiment.
- If a reference informed your change, cite its [R#] in the hypothesis. Never infer measured results from citations.
{sizing_rule(sizing)}- End your reply with a single line: `HYPOTHESIS: <what you changed and why it should win>`
"""


def sizing_rule(evaluations):
    if not evaluations:
        return ""
    return f"""- Numeric sizing is on. After your change the harness tries up to {evaluations} sets of values
  for the numbers named in `{tune.SPACE}` and keeps the best set under the same evaluator.
  Spend your effort on structure and on choosing ranges, not on hand-tuning those numbers.
  Format: {{"parameters": [{{"name": "w1", "file": "amp.spice", "min": 0.5, "max": 20, "step": 0.05, "log": true}}]}}
  `name` must be assigned a number exactly once in that file under design/, as in `w1=2` or `"w1": 2`.
  To tie matched devices use "key": "w", "on": ["XM1", "XM2"]: each named line then gets the same value.
"""


# --------------------------------------------------------------------- loop


def summary(result):
    score = "-" if result["score"] is None else f"{result['score']:.5g}"
    state = "PASS" if result["passed"] else "FAIL (" + "; ".join(result["failed"]) + ")"
    return f"score={score} {state} [{result['duration_s']}s]"


def cmd_eval(args):
    task = load_task(args.task)
    result = evaluate(task)
    if args.json:
        log = str(RUNS / task["name"] / result["run_id"] / "log.txt")
        print(json.dumps(dict(result, task=task["name"], log=log), indent=1))
        sys.exit(0 if result["passed"] else 1)
    print(json.dumps(result["metrics"], indent=1))
    print(summary(result))
    print(f"log: {RUNS / task['name'] / result['run_id'] / 'log.txt'}")
    sys.exit(0 if result["passed"] else 1)


def diff_of(files, candidate, changed):
    return "".join(
        "".join(
            difflib.unified_diff(
                files.get(n, "").splitlines(True),
                candidate[n].splitlines(True),
                n,
                n,
            )
        )
        for n in sorted(changed)
    )


def explore(task, files, search, count, *, runs=None):
    """Evaluate one batch of sizing candidates side by side, each in its own folder and container."""
    batch = search.ask(count)
    candidates = [tune.write(files, search.space, values) for values in batch]

    def measure(candidate):
        with tempfile.TemporaryDirectory(prefix="chip-") as work:
            context.materialize(candidate, Path(work))
            options = {} if runs is None else {"runs": runs}
            return evaluate(dict(task, dir=Path(work)), **options)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(measure, candidates))
    search.tell([(values, r["rank"]) for values, r in zip(batch, results)])
    return list(zip(batch, results, candidates))


def size(task, candidate, result, evaluations, seed=0):
    """Size the numbers a candidate names. Returns the best design, its result and a note."""
    try:
        space = tune.parse(candidate)
        search = tune.Search(
            space, tune.read(candidate, space), result["rank"], seed=seed
        )
    except ValueError as exc:
        return candidate, result, f"Sizing skipped. {exc}"
    best, done, values = candidate, 0, None
    while done < evaluations:
        batch = explore(task, candidate, search, min(WORKERS, evaluations - done))
        if not batch:
            break
        done += len(batch)
        top = max(batch, key=lambda row: row[1]["rank"])
        if top[1]["rank"] > result["rank"]:
            values, result, best = top
    if values is None:
        return candidate, result, f"Sizing found no better values in {done} evaluations"
    return best, result, f"Sized {tune.label(values)} in {done} evaluations"


def size_round(task, files, search):
    """One round of the local sizing search: the best of a batch, as a trial."""
    batch = explore(task, files, search, WORKERS)
    if not batch:
        return "noop", {}, "Every value near the best design has been tried", "", {}
    values, result, candidate = max(batch, key=lambda row: row[1]["rank"])
    changed = {n for n in candidate if candidate[n] != files[n]}
    note = f"Sized {tune.label(values)} · best of {len(batch)} candidates"
    changes = {n: candidate[n] for n in changed}
    return "evaluated", result, note, diff_of(files, candidate, changed), changes


def attempt(task, files, prompt, agent, timeout, trial=None, sizing=0, seed=0, *, invoke=None):
    with tempfile.TemporaryDirectory(prefix="chip-") as work:
        folder = Path(work)
        context.scan(prompt + "\n" + "\n".join(files.values()))
        context.materialize(files, folder)
        try:
            if agent == "local-known":
                reply = structures.write(folder, trial)
            elif trial is not None:
                reply = trials.propose(folder, trial)
            else:
                reply = (invoke or providers.invoke)(agent, prompt, folder, timeout)
        except providers.ProviderError as exc:
            return "unavailable", {}, str(exc), "", {}
        except (ValueError, OSError):
            return "unavailable", {}, "Provider unavailable", "", {}
        except subprocess.TimeoutExpired:
            return "timeout", {}, "Provider timed out", "", {}
        if agent.partition(":")[0] == "antigravity":
            (folder / "BRIEF.md").unlink(missing_ok=True)
        try:
            candidate = context.inputs(folder)
            context.scan(reply + "\n" + "\n".join(candidate.values()))
        except (ValueError, OSError):
            return "violation", {}, "Blocked unsafe output or unexpected file", "", {}
        hypothesis = hypothesis_of(reply)
        changed = {
            n
            for n in files.keys() | candidate.keys()
            if files.get(n) != candidate.get(n)
        }
        if not changed:
            return "noop", {}, hypothesis, "", {}
        if any(not n.startswith("design/") or n not in candidate for n in changed):
            return (
                "violation",
                {},
                "Only adding or editing design sources is permitted",
                "",
                {},
            )
        result = evaluate(dict(task, dir=folder))
        if sizing and tune.SPACE in candidate and result["rank"][0] >= 0:
            candidate, result, note = size(task, candidate, result, sizing, seed)
            hypothesis = f"{hypothesis} · {note}"[:600]
            changed = {n for n in candidate if files.get(n) != candidate[n]}
        diff = diff_of(files, candidate, changed)
        return "evaluated", result, hypothesis, diff, {n: candidate[n] for n in changed}


def loop_permissions(args, studio):
    """A checkpoint remembers limits. Permission to share always comes from this invocation."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", args.task):
        raise ValueError("Choose a task name from chip tasks.")
    args.studio = studio
    if args.show_plan and (not args.resume or args.postgres):
        raise ValueError("Use --show-plan with --resume and without --postgres.")
    args.saved = None
    if args.resume:
        saved = allowance.read_private(RUNS / args.task / "checkpoint.json")
        args.saved = context.loop_policy(saved)
        if not args.show_plan and args.saved["studio"] != studio:
            raise ValueError("Resume this run where you started it. Studio jobs need a fresh review in Studio.")
        for key in ("agents", "branch", "agent_timeout", "tune"):
            value = getattr(args, key)
            if value is not None and value != args.saved[key]:
                raise ValueError(f"--{key.replace('_', '-')} changed. Start a new reviewed run in a fresh workspace.")
            setattr(args, key, args.saved[key])
        if args.iters is not None and args.iters > args.saved["iters"]:
            raise ValueError("Resume cannot increase the approved proposals per batch.")
        if args.iters is not None and args.iters < 1:
            raise ValueError("Choose 1–500 proposals.")
    if args.agents is None:
        raise ValueError("Choose --agents local, or name the hosted provider and add --allow-remote.")
    if not studio and args.agents in ("local-demo", "local-check", "local-known"):
        raise ValueError("Start the guided demo in Studio to isolate its design files.")
    if not studio and args.agents == "local-tune":
        raise ValueError(f"Use `chip tune {args.task}` here. Studio runs this mode on a private copy.")
    agents = args.agents.split(",")
    if not studio and not args.allow_remote and not args.show_plan and any(map(allowance.hosted, agents)):
        raise ValueError(
            f"The selected models ({args.agents}) can receive design files and results and use account quota. "
            "Review the files first, then add --allow-remote to agree or use --agents local."
        )
    if args.iters is None:
        args.iters = args.saved["iters"] if args.saved else 1
    if args.agent_timeout is None:
        args.agent_timeout = 1800
    if args.agent_timeout <= 0:
        raise ValueError("Choose a positive provider timeout.")
    if args.branch is None:
        args.branch = f"auto/{args.task}"
    if args.branch.startswith("-"):
        raise ValueError("Choose a named branch.")


def loop_settings(args, task, offline):
    research = dict(task.get("research", {}))
    if args.budget is not None or args.call_cost is not None:
        if not args.budget or not args.call_cost or args.calls_only:
            raise ValueError("Use positive --budget and --call-cost together. For a call count only use --calls-only.")
        research.update(budget_usd=args.budget, call_usd=args.call_cost)
    elif args.saved:
        stored = args.saved["settings"]
        research.update(budget_usd=stored.get("budget_usd", 0), call_usd=stored.get("call_usd", 0))
    options = campaign.settings(dict(agents=args.agents, research=research))
    if args.calls_only and options.get("budget_usd"):
        raise ValueError("--calls-only cannot disable a spending cap.")
    if (not offline and not args.studio and any(map(allowance.hosted, args.agents.split(",")))
            and not options.get("budget_usd") and not args.calls_only and not args.saved):
        raise ValueError("Choose --budget and --call-cost, or --calls-only to limit invocations without a USD cap.")
    evaluations = options.get("tune", 0) if args.tune is None else args.tune
    if not 0 <= evaluations <= 64:
        raise ValueError("Choose 0–64 sizing evaluations per trial")
    if args.saved and options != args.saved["settings"]:
        raise ValueError("The reviewed spending or stopping limits changed. Start a new run in a fresh workspace.")
    return options, 0 if offline else evaluations


def loop_models(args, agents, folder, options, evaluations):
    names = {a.partition(":")[0] for a in agents}
    saved = args.saved
    models = saved["models"] if saved else {}
    if "SILICO_MODELS" in os.environ:
        models = json.loads(os.environ["SILICO_MODELS"])
        if not isinstance(models, dict) or set(models) - names or (saved and models != saved["models"]):
            raise ValueError("Model or effort changed. Review the selected providers.")
    for agent in agents:
        name, _, selected = agent.partition(":")
        config = models.get(name, {})
        if not isinstance(config, dict) or (selected and config.get("model") and config["model"] != selected):
            raise ValueError("The model in --agents conflicts with SILICO_MODELS. Choose one model.")
    for name, config in models.items():
        providers.model_config(name, config)
    expected = json.loads(os.getenv("SILICO_ACCOUNTS", "null"))
    if saved:
        original = allowance.read_private(folder / "accounts.json")
        if expected is not None and expected != original:
            raise ValueError("Provider account changed. Start a new reviewed run.")
        expected = original
    accounts = providers.require_ready(agents, expected)
    if any(not identity and name != providers.LOCAL for name, identity in accounts.items()):
        print("Verify the account in the provider tool. Its identity is unavailable to Silicø.")
    defaults = saved["defaults"] if saved else {}
    if not saved:
        for name, resolve in (("antigravity", providers.gemini_model), (providers.LOCAL, providers.local_model)):
            if name in agents and not models.get(name, {}).get("model"):
                defaults[name] = resolve()
    policy = dict(
        version=1, studio=args.studio, agents=args.agents, iters=saved["iters"] if saved else args.iters,
        branch=args.branch, agent_timeout=args.agent_timeout, tune=evaluations,
        settings=options, models=models, defaults=defaults,
    )
    if saved and saved != policy:
        raise ValueError("Run permissions changed. Start a new reviewed run.")
    if not saved:
        context.save(folder / "accounts.json", json.dumps(accounts), durable=True)
    return policy, accounts


def cmd_loop(args):
    if args.show_plan:
        # Inspect the saved terms without checking out code, probing an account,
        # contacting a provider, touching the evaluator or creating a lock.
        saved = allowance.read_private(RUNS / args.task / "checkpoint.json")
        rows = history(args.task)
        baseline = next((r for r in reversed(rows) if r["status"] == "baseline"), {})
        if (context.loop_policy(saved) != args.saved or saved["journal"] != context.digest(rows)
                or baseline.get("policy_hash") != context.digest(args.saved)):
            raise ValueError("The checkpoint changed. Review this run again.")
        loop_settings(args, {"research": args.saved["settings"]}, offline=False)
        costs = allowance.charges(RUNS) if args.saved["studio"] else {}
        usage = allowance.summary(args.saved, rows, costs, saved["pending"])
        print(allowance.describe(args.saved, usage, args.iters))
        return
    try:
        with allowance.worker(RUNS):
            run_loop(args)
    except BlockingIOError as exc:
        raise ValueError("Another worker is already running in this workspace.") from exc


def run_loop(args):
    agents = args.agents.split(",")
    demo = args.agents == "local-demo"
    known = args.agents == "local-known"
    local = args.agents == "local-check"
    sizing = args.agents == "local-tune"
    if local and (args.iters != 0 or args.resume):
        sys.exit("Local checks only evaluate the starting design.")
    if sizing and (not 1 <= args.iters <= 100 or args.resume):
        sys.exit("A sizing search takes 1 to 100 new rounds.")
    if demo and (
        args.task not in ("mul16", "ota", *PHOTONICS_TASKS, *RF_TASKS)
        or args.iters != len(trials.WIDTHS)
        or args.resume
    ):
        sys.exit("The guided demo requires a new example run.")
    if known and (
        args.iters != len(structures.TRIALS.get(args.task, ())) or args.resume or not args.iters
    ):
        sys.exit("Known structures need a circuit that has them, and a new run.")
    offline = demo or known or local or sizing
    if not offline and (
        not 1 <= args.iters <= 500
        or any(a.partition(":")[0] not in providers.KNOWN or
               not re.fullmatch(r"[a-z]+(?::[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,99})?", a) for a in agents)
    ):
        sys.exit("Choose a supported provider and 1–500 iterations.")
    try:
        top = Path(git("rev-parse", "--show-toplevel").strip()).resolve()
    except subprocess.CalledProcessError:
        top = None
    if top != ROOT.resolve():
        sys.exit("The loop needs its own Git checkout. Use chip ui to run a private copy, or chip eval to measure the source.")
    loop_settings(args, load_task(args.task), offline)
    folder = RUNS / args.task
    if folder.is_symlink():
        raise ValueError("Linked run folders are not supported.")
    if not args.studio and (RUNS / "STOP").exists():
        raise ValueError("This workspace is paused. Move runs/STOP aside before starting another batch.")
    if not args.resume and not offline and (history(args.task) or (folder / "checkpoint.json").exists()):
        raise ValueError("A run already exists. Use --resume or start a new reviewed run in a fresh workspace.")
    if git("status", "--porcelain").strip():
        sys.exit("Start from a clean working tree.")
    branch = args.branch
    exists = subprocess.run(
        ["git", "rev-parse", "--verify", "-q", "refs/heads/" + branch],
        cwd=ROOT,
        capture_output=True,
    )
    if args.resume and exists.returncode:
        sys.exit("Checkpoint branch missing.")
    git("switch", branch) if exists.returncode == 0 else git("switch", "-c", branch)
    task = load_task(args.task)
    options, evaluations = loop_settings(args, task, offline)
    image = image_id(image_for(task["name"], bool(task.get("implementation"))))
    task["image_id"] = image
    if (ROOT / "selection.json").exists():
        selection = allowance.read_private(ROOT / "selection.json")
        task["references"] = selection.get("files", [])
    print(f"branch {branch}, image {image}")
    program = (ROOT / "program.md").read_text()
    files = context.inputs(task["dir"])
    identity = context.identity(files, program, image)
    rows = history(task["name"])
    revision = git("rev-parse", "HEAD").strip()
    offset = 0
    pending = None
    if args.resume:
        saved = context.verify(folder, task, program, image, rows, revision)
        if saved["policy"] != args.saved:
            raise ValueError("The checkpoint changed. Review this run again.")
        offset = saved["attempts"]
        pending = saved["pending"]
    context.scan(program + "\n" + "\n".join(files.values()))
    costs = allowance.charges(RUNS) if args.studio and not offline else {}
    policy = batch = None
    if not offline:
        if args.studio:
            expected = json.loads(os.getenv("SILICO_ACCOUNTS", "null"))
            if not isinstance(expected, dict) or os.getenv("SILICO_APPROVAL") != allowance.approval(
                ROOT, selection, expected, saved if args.resume else None, costs
            ):
                raise ValueError("Run approval missing or changed. Review again in Studio.")
        policy, accounts = loop_models(args, agents, folder, options, evaluations)
        batch = allowance.Batch(folder, policy, accounts, rows, costs, args.iters)
        if any(map(allowance.hosted, agents)):
            print(allowance.describe(policy, allowance.summary(policy, rows, costs, pending), args.iters))
            print("An unpinned provider default may change. Check the provider's own limits before use.")

    def verify():
        if (
            git("rev-parse", "HEAD").strip() != revision
            or git("status", "--porcelain").strip()
            or files != context.inputs(task["dir"])
            or program != (ROOT / "program.md").read_text()
            or rows != history(task["name"])
        ):
            raise ValueError("Context mismatch. No candidate accepted.")

    def journal_name(agent):
        # Preserve the resolved Gemini model in the trial history, including
        # interrupted calls. The approval and provider rotation keep their
        # original selectors. Never consult a new default when resuming.
        if policy and agent == "antigravity":
            model = policy["models"].get(agent, {}).get("model") or policy["defaults"][agent]
            return f"{agent}:{model}"
        return agent

    def log(agent, status, result, hypothesis, diff=""):
        if policy and status == "baseline":
            result = dict(result, policy_hash=context.digest(policy))
        if result.get("reviewer"):
            result = dict(result, reviewer=journal_name(result["reviewer"]))
        rows.append(record(task, journal_name(agent), status, result, hypothesis, diff, identity, postgres=args.postgres))
        context.checkpoint(folder, task, best, rows, revision, image, policy=policy)

    def usage():
        return allowance.summary(policy, rows, costs)

    started = time.monotonic()
    deadline = started + 60 * options["minutes"] if options.get("minutes") else None
    task["deadline"] = deadline

    def remaining():
        return (
            min(args.agent_timeout, max(0.01, deadline - time.monotonic()))
            if deadline
            else args.agent_timeout
        )

    space = tune.parse(files) if sizing else None
    reason = "Starting design checked" if local else "Iteration limit reached"
    stale = 0
    if pending:
        # The tool may have consumed quota even when it left no reply. Materialize
        # the pending debit exactly once before opening another batch.
        best = saved["best"]
        result = {}
        batch.annotate(result, pending)
        if pending.get("reviewer"):
            result.update(reviewer=pending["reviewer"], review_note="Interrupted before completion.")
        verify()
        log(pending["agent"], "interrupted", result, "Interrupted. The reserved calls still count.")
        offset += 1
    best = evaluate(task)
    best.update(elapsed_s=round(time.monotonic() - started, 2), cost_usd=0)
    verify()
    log("-", "baseline", best, "starting point")
    print(f"baseline  {summary(best)}")
    if best["rank"][0] < 0:
        campaign.report(
            folder,
            [r for r in rows if r.get("context") == identity],
            task,
            "Baseline incomplete",
        )
        sys.exit("Baseline incomplete. Check the evaluator log before continuing.")
    search = (
        tune.Search(space, tune.read(files, space), best["rank"], seed=offset)
        if sizing
        else None
    )
    for i in range(args.iters):
        if (RUNS / "STOP").exists():
            reason = "Stopped by user"
            break
        stopped = campaign.stop(
            options, deadline, stale, best, task["objective"]["direction"]
        )
        if stopped:
            reason = stopped
            break
        verify()
        agent = agents[(offset + i) % len(agents)]
        reviewer = agents[(offset + i + 1) % len(agents)]
        if batch and (current := usage())["blocked"]:
            reason = ("Spending cap reached · about " + allowance.money(allowance.micros(current["spent_usd"]))
                      + " of " + allowance.money(allowance.micros(options["budget_usd"])))
            break
        if batch:
            batch.begin(offset + i)
        matching = [r for r in rows if r.get("context") == identity]
        prompt = build_prompt(task, best, matching, evaluations)
        print(f"Trial {i + 1}/{args.iters} · {agent}")
        start = time.monotonic()
        if sizing:
            status, result, hypothesis, diff, changes = size_round(task, files, search)
            if status == "noop":
                reason = hypothesis
                break
        else:
            status, result, hypothesis, diff, changes = attempt(
                task,
                files,
                prompt,
                agent,
                remaining(),
                i if demo or known else None,
                evaluations,
                offset + i,
                invoke=batch.invoke if batch else None,
            )
        if batch:
            batch.annotate(result, batch.pending)
        else:
            result["cost_usd"] = 0
        if status in ("unavailable", "timeout") and not (demo or known):
            result["pause"] = hypothesis
        verify()
        if status == "evaluated":
            status = "keep" if result["rank"] > best["rank"] else "discard"
        if (
            status == "keep"
            and options.get("review")
            and (not deadline or time.monotonic() < deadline)
        ):
            if (RUNS / "STOP").exists():
                status = "unreviewed"
                reason = "Stopped by user"
            else:
                approved, note = campaign.review(
                    reviewer, program, files | changes, result, diff, remaining(), invoke=batch.invoke
                )
                result.update(reviewer=reviewer, review_note=note)
                batch.annotate(result, batch.pending)
                if approved is None:
                    status = "unreviewed"
                    result["pause"] = "Review by " + reviewer + " failed. " + note
                elif not approved:
                    status = "veto"
            verify()
        if deadline and time.monotonic() >= deadline:
            status = "timeout"
            reason = "Time budget reached"
        result["elapsed_s"] = round(time.monotonic() - start, 2)
        stale = 0 if status == "keep" else stale + 1
        if status == "keep":
            score = f"{result['score']:.5g}" if result["passed"] else "fail"
            context.materialize(changes, task["dir"])
            paths = [str((task["dir"] / n).relative_to(ROOT)) for n in changes]
            git("add", "--", *paths)
            git(
                "commit",
                "-q",
                "-m",
                f"{task['name']}: update design [{score}]",
                "--",
                *paths,
            )
            best = result
            revision = git("rev-parse", "HEAD").strip()
            files.update(changes)
            verify()
        log(agent, status, result, hypothesis, diff)
        detail = summary(result) if "rank" in result else ""
        print(f"{i + 1:3} {agent:8} {status:9} {detail}\n      {hypothesis}")
        if result.get("pause"):
            reason = "Paused · " + result["pause"]
            break
    if not reason.startswith("Paused"):
        reason = (
            campaign.stop(
                options, deadline, stale, best, task["objective"]["direction"]
            )
            or reason
        )
    campaign.report(
        folder, [r for r in rows if r.get("context") == identity], task, reason
    )
    print(f"best      {summary(best)} · {reason}")


def cmd_tune(args):
    """Size the numbers a search space names. No model, no Git: the evaluator decides."""
    task = load_task(args.task)
    files = context.inputs(task["dir"])
    if not 1 <= args.evals <= 500:
        sys.exit("Choose 1 to 500 evaluations.")
    source = Path(args.space) if args.space else task["dir"] / tune.SPACE
    if not source.is_file():
        sys.exit(
            f"No search space at {source}. Name the numbers to size there, or pass --space <file>.\n"
            "See README.md, section 'Sizing search'."
        )
    # Freeze all inputs, including the starting evaluation and any external space.
    task = task_settings(args.task, task["dir"], files["task.toml"])
    settings = source.read_bytes().decode() if args.space else files[tune.SPACE]
    space = tune.parse(files | {tune.SPACE: settings})
    quiet = args.json
    with tempfile.TemporaryDirectory(prefix="chip-") as work:
        context.materialize(files, Path(work))
        start = evaluate(dict(task, dir=Path(work)))
    if start["rank"][0] < 0:
        sys.exit("Starting design incomplete. Run `chip eval` and read the log.")
    task["image_id"] = start["image_id"]
    if not quiet:
        print(f"start     {summary(start)}  {tune.label(tune.read(files, space))}")
    search = tune.Search(space, tune.read(files, space), start["rank"], seed=args.seed)
    best, values, sized, done, trace = start, None, files, 0, []
    began = time.monotonic()
    while done < args.evals:
        batch = explore(task, files, search, min(TUNE_BATCH, args.evals - done))
        if not batch:
            break
        done += len(batch)
        for candidate_values, result, candidate in batch:
            if result.get("image_id") != task["image_id"]:
                raise ValueError("The sizing evaluator changed during the search. No design files were written.")
            trace.append(
                dict(
                    values=candidate_values,
                    score=result["score"],
                    passed=result["passed"],
                    failed=result["failed"],
                    run_id=result["run_id"],
                    duration_s=result["duration_s"],
                    source_sha256=context.digest(candidate),
                    metrics_sha256=context.digest(result["metrics"]),
                )
            )
            if result["rank"] > best["rank"]:
                best, values, sized = result, candidate_values, candidate
        if not quiet:
            print(f"{done:3}/{args.evals}  best {summary(best)}")
    changed = sorted(n for n in sized if sized[n] != files[n])
    fields = ("run_id", "score", "passed", "failed", "duration_s", "metrics")
    report = dict(
        silico=VERSION,
        task=task["name"],
        image_id=task["image_id"],
        objective=task["objective"],
        constraints=task.get("constraints", []),
        snapshot_sha256=context.digest(files),
        space_sha256=hashlib.sha256(settings.encode()).hexdigest(),
        selected_sha256=context.digest(sized),
        seed=args.seed,
        budget=args.evals,
        workers=WORKERS,
        batch_size=TUNE_BATCH,
        evaluations=done,
        elapsed_s=round(time.monotonic() - began, 1),
        improved=values is not None and best["passed"],
        start={key: start[key] for key in fields},
        best={key: best[key] for key in fields},
        values=values or tune.read(files, space),
        files=changed,
        applied=False,
        trace=trace,
    )
    out = RUNS / task["name"] / f"tune-{start['run_id']}.json"
    context.save(out, json.dumps(report, indent=1))
    if args.apply and report["improved"]:
        if context.inputs(task["dir"]) != files or source.read_bytes() != settings.encode():
            raise ValueError(f"Task or sizing space changed during the search. No design files were written. Report: {out}")
        context.materialize({n: sized[n] for n in changed}, task["dir"])
        report["applied"] = True
        context.save(out, json.dumps(report, indent=1))
    if quiet:
        print(json.dumps(dict(report, report=str(out)), indent=1))
    elif not best["passed"]:
        print(f"No design passed all limits. The design is unchanged. Report: {out}")
    elif values is None:
        print(f"No better values in {done} evaluations. The design is unchanged.")
    else:
        print(f"best      {summary(best)}  {tune.label(values)}")
        print(diff_of(files, sized, changed), end="")
        print(
            f"Wrote {', '.join(changed)}. Review the changes before using them."
            if args.apply
            else "Nothing was written. Add --apply to write these values into the design."
        )
    if not quiet and best["passed"]:
        print(f"report: {out}")
    if not best["passed"]:
        sys.exit(1)


def cmd_log(args):
    task = load_task(args.task)["name"]
    rows = history(task)
    if args.json:
        print(json.dumps(rows, indent=1))
        return
    if not rows:
        print(f"No trials recorded for {task} yet.")
    for r in rows:
        score = "-" if r.get("score") is None else f"{r['score']:.5g}"
        print(
            f"{r['ts'][:19]} {r['status']:9} {r['agent']:8} {score:>10}  {r['hypothesis'][:90]}"
        )


def compare(rows):
    """Per-agent results from experiment records, oldest first. Baselines belong to no agent."""
    table, best = {}, {}
    for r in rows:
        run = (r["task"], r.get("context", ""))
        score = r.get("score") if r.get("passed") else None
        if r["status"] == "baseline":
            best[run] = score
            continue
        row = table.setdefault(
            r["agent"],
            dict(
                agent=r["agent"],
                trials=0,
                kept=0,
                not_kept=0,
                no_result=0,
                gain_pct=0.0,
            )
            | dict(times=[], cost_usd=0.0, priced=0),
        )
        row["trials"] += 1
        if r["status"] == "keep":
            row["kept"] += 1
            before = best.get(run)
            if before and score is not None:
                row["gain_pct"] += abs(score - before) / abs(before) * 100
            best[run] = score
        elif r["status"] in ("discard", "veto"):
            row["not_kept"] += 1
        else:
            row["no_result"] += 1
        if type(r.get("elapsed_s")) in (int, float):
            row["times"].append(r["elapsed_s"])
        if type(r.get("cost_usd")) in (int, float):
            row["cost_usd"] += r["cost_usd"]
            row["priced"] += 1
    result = []
    for row in table.values():
        times = sorted(row.pop("times"))
        priced = row.pop("priced")
        row.update(
            keep_rate=round(row["kept"] / row["trials"], 3),
            gain_pct=round(row["gain_pct"], 2),
            median_s=times[len(times) // 2] if times else None,
            cost_usd=round(row["cost_usd"], 4) if priced else None,
        )
        result.append(row)
    return sorted(
        result, key=lambda row: (-row["kept"], -row["gain_pct"], row["agent"])
    )


def cmd_compare(args):
    path = RUNS / "experiments.jsonl"
    rows = (
        [json.loads(x) for x in path.read_text().splitlines() if x]
        if path.exists()
        else []
    )
    if args.task:
        rows = [r for r in rows if r["task"] == load_task(args.task)["name"]]
    table = compare(rows)
    if args.json:
        print(json.dumps(table, indent=1))
        return
    if not table:
        print("No trials recorded yet. Run `chip loop <task>` first.")
        return
    head = (
        "AGENT",
        "TRIALS",
        "KEPT",
        "KEEP RATE",
        "NOT KEPT",
        "NO RESULT",
        "GAIN",
        "MEDIAN TIME",
        "COST",
    )
    lines = [head] + [
        (
            row["agent"],
            str(row["trials"]),
            str(row["kept"]),
            f"{row['keep_rate']:.0%}",
            str(row["not_kept"]),
            str(row["no_result"]),
            f"{row['gain_pct']:.1f}%",
            "-" if row["median_s"] is None else f"{row['median_s']:.0f} s",
            "-" if row["cost_usd"] is None else f"${row['cost_usd']:.2f}",
        )
        for row in table
    ]
    lines = i18n.cells(lines)
    widths = [max(len(line[i]) for line in lines) for i in range(len(head))]
    for line in lines:
        print("  ".join(cell.ljust(w) for cell, w in zip(line, widths)).rstrip())
    print(
        "\nGain adds up each kept trial's improvement over the best passing design before it."
        "\nNo result counts trials with no change, a timeout, a blocked edit or no provider."
    )


def cmd_tasks(args):
    from harness import scaffold

    rows = scaffold.listing()
    broken = [r for r in rows if r["problems"]]
    if args.json:
        print(json.dumps(rows, indent=1))
        sys.exit(1 if broken else 0)
    rows = [r for r in rows if not r["problems"]]
    table = [("TASK", "DOMAIN", "PDK", "OBJECTIVE", "LIMITS")] + [
        (
            r["name"],
            r["domain"],
            r["pdk"],
            f"{r['objective']['direction']} {r['objective']['metric']}",
            " · ".join(scaffold.limit_text(c) for c in r["constraints"]) or "none",
        )
        for r in rows
    ]
    table = i18n.cells(table)
    widths = [max(len(row[i]) for row in table) for i in range(4)]
    for row in table:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)) + "  " + row[4])
    for r in broken:
        print(f"\n{r['path']}/task.toml needs attention")
        for line in r["problems"]:
            print("  " + line)
    if broken:
        sys.exit(1)
    print("\nMeasure one with `chip eval <task>`. Add your own with `chip new-task`.")


def cmd_doctor(args):
    from harness import doctor

    doctor.main(as_json=args.json)


def cmd_audit(args):
    from harness import audit

    audit.cmd_audit(args)


def cmd_die(args):
    from harness import die

    die.cmd_die(args)


def cmd_ring(args):
    from harness import ring

    ring.cmd_ring(args)


def cmd_shuttle(args):
    from harness import shuttle

    shuttle.cmd_shuttle(args)


def cmd_workspace(args):
    print(ROOT)
    if args.all:
        for path in installation.other_workspaces(ROOT):
            print(path)


def cmd_new_task(args):
    from harness import scaffold

    folder = scaffold.create(args.target, args.template)
    name = folder.name
    print(f"Created {folder.relative_to(ROOT)}/")
    print(f"Folder: {folder.resolve()}")
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        print("  " + str(path.relative_to(folder)))
    print(
        f"""
Next
  1. chip eval {name}
     Measure the starter design in the container. No model is used.
  2. Edit design/, eval/ and spec.md for your own block.
  3. Set the objective and limits in task.toml."""
    )
    if (ROOT / ".git").exists():
        print(f"  4. Commit the task, then chip loop {name} --agents local --iters 3")
        print(f"     The loop needs a clean checkout and keeps improvements on auto/{name}.")
    else:
        print(f"  4. Run chip eval {name} again to compare the changes.")
    print("\nStudio lists the task under Examples after a page reload.")


WORKFLOW = """\
typical workflow:
  chip demo                    catch a known RTL bug with Icarus Verilog
  chip doctor                  check Git, Docker, the tool image and Gitleaks
  chip tasks                   list the designs you can measure
  chip eval ota                measure the current design, no model needed
  chip loop ota --agents local --iters 5   use a model on this computer
  chip audit ota               check specs the score does not cover, advisory only
  chip log ota                 read the experiment history
  chip die mul16               pad ring, seal ring, fill and whole-die checks on GF180MCU
  chip shuttle crc32           a Tiny Tapeout project, with its tile built locally
  chip ring ota                guard rings around the analog layout, with DRC and LVS
  chip compare                 compare models by trials kept, gain, time and cost
  chip ui                      open Studio at http://127.0.0.1:8765
  chip new-task analog/bias    start your own task from a working template
  chip tune bias --evals 24    size the numbers in design/tune.json, no model needed

Every trial runs the same fixed evaluator in a container with networking
disabled. A model run sends the task sources to the provider you choose.
Guide: docs/START.md
"""


def main(*, studio=False):
    os.umask(0o077)
    if not studio:
        # Studio's own workers always speak English: their output is read by programs.
        i18n.setup(sys.argv)
    parser = argparse.ArgumentParser(
        prog="chip",
        description="Silicø: test chip design changes against a fixed evaluator and keep what measures better.",
        epilog=WORKFLOW,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"Silicø {VERSION}")
    parser.add_argument(
        "--lang",
        choices=tuple(i18n.LANGUAGES),
        help="language of the messages: en or es. Works anywhere on the line."
        " SILICO_LANG sets the default",
    )
    sub = parser.add_subparsers(required=True, metavar="command")
    p = sub.add_parser("doctor", help="check that this computer is ready")
    p.add_argument("--json", action="store_true", help="print the checks as JSON")
    p.set_defaults(fn=cmd_doctor)
    from harness import exports, packages, rtl_demo

    p = sub.add_parser("verify-export", help="check a digital, OTA or Verilog layout ZIP offline")
    p.add_argument("archive", type=Path, help="original Silicø layout ZIP")
    p.add_argument("--sha256", help="expected SHA-256 from a trusted source")
    check = p.add_mutually_exclusive_group()
    check.add_argument("--compare", type=Path, help="another ZIP of the same design, settings and image")
    check.add_argument("--rerun", type=Path, help="compare outputs with out or out-layout from README.txt")
    p.add_argument("--json", action="store_true", help="print the checks as JSON")
    p.set_defaults(fn=exports.command)

    p = sub.add_parser("demo", help="simulate a faulty buffer and its correction with Icarus Verilog")
    p.add_argument("--json", action="store_true", help="print the measured outcomes and source hashes as JSON")
    p.set_defaults(fn=rtl_demo.demo)

    p = sub.add_parser(
        "packages",
        help="list, install or remove the optional tools",
        description="Silicø is a few megabytes. The tools it drives are large and optional. Install only"
        " the ones your designs need, and remove them when you stop using them. Projects and"
        " results are never removed.",
    )
    p.add_argument(
        "action", nargs="?", default="list", choices=("list", "install", "remove")
    )
    p.add_argument("name", nargs="?", help=", ".join(packages.PACKAGES))
    p.add_argument("--yes", action="store_true", help="remove without asking")
    p.set_defaults(fn=packages.command)
    p = sub.add_parser("workspace", help="show the source folder with tasks and local runs")
    p.add_argument("--all", action="store_true", help="also list previous wheel workspaces")
    p.set_defaults(fn=cmd_workspace)
    p = sub.add_parser("tasks", help="list tasks with PDK, objective and limits")
    p.add_argument("--json", action="store_true", help="print the list as JSON")
    p.set_defaults(fn=cmd_tasks)
    p = sub.add_parser("eval", help="run a task's evaluator on the current design")
    p.add_argument("task")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(fn=cmd_eval)
    p = sub.add_parser(
        "tune",
        help="size the numbers a search space names, with no model",
        description="Try values for the numbers named in design/tune.json and report the set that"
        " measures best under the fixed evaluator. Candidates run side by side. No model is"
        " called and Git is not touched.",
    )
    p.add_argument("task")
    p.add_argument(
        "--evals", type=int, default=24, help="evaluations to spend (default 24)"
    )
    p.add_argument("--seed", type=int, default=0, help="same seed, same candidates")
    p.add_argument(
        "--space", help="search space file to use instead of design/tune.json"
    )
    p.add_argument(
        "--apply", action="store_true", help="write the best values into the design"
    )
    p.add_argument("--json", action="store_true", help="print the report as JSON")
    p.set_defaults(fn=cmd_tune)
    p = sub.add_parser("loop", help="run the keep/discard research loop")
    p.add_argument("task")
    p.add_argument(
        "--allow-remote", action="store_true",
        help="allow the selected hosted models to receive design files and results and use account quota",
    )
    p.add_argument(
        "--postgres", action="store_true",
        help="also send metrics, hypotheses and design changes to the database in DATABASE_URL",
    )
    p.add_argument(
        "--agents",
        help="round-robin, e.g. claude,codex,antigravity. local[:model] uses a model served on this computer",
    )
    p.add_argument("--iters", type=int, help="proposals per approval, 1–500 (default 1). Resume reuses the saved limit or accepts a smaller batch")
    p.add_argument(
        "--resume",
        action="store_true",
        help="verify the checkpoint before extending this run",
    )
    p.add_argument("--branch", help="default: auto/<task>")
    p.add_argument("--agent-timeout", type=int, help="seconds per provider invocation (default 1800)")
    p.add_argument("--calls-only", action="store_true", help="limit hosted tool invocations by proposal and review count without a USD cap")
    p.add_argument("--show-plan", action="store_true", help="inspect the saved allowance with --resume without starting a run or contacting providers")
    p.add_argument(
        "--budget",
        type=allowance.dollars,
        metavar="USD",
        help="stop before a model call that would pass this spending cap. Needs --call-cost",
    )
    p.add_argument(
        "--call-cost",
        type=allowance.dollars,
        metavar="USD",
        help="what one model call costs you. Silicø cannot read your provider bill",
    )
    p.add_argument(
        "--tune",
        type=int,
        metavar="N",
        help="after each model change, try up to N sets of values for the numbers in design/tune.json",
    )
    p.set_defaults(fn=cmd_loop)
    p = sub.add_parser(
        "audit",
        help="run a task's advisory checks on the current design",
        description="Measure specs the task's evaluator does not, such as slow-corner timing,"
        " noise or linearity, and compare each with an advisory bound. Nothing is kept,"
        " discarded or recorded.",
    )
    p.add_argument("task")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(fn=cmd_audit)
    p = sub.add_parser(
        "die",
        help="put a digital design in a pad ring and check the whole die",
        description="Wrap the current design of a digital task for one wafer.space GF180MCU"
        " slot: pads, power ring, seal ring and fill. Then run design rules, density,"
        " antenna, layout against schematic and timing on the whole die."
        " Run chip packages install ring once first. A full build takes about 20 minutes.",
    )
    p.add_argument("task")
    p.add_argument("--slot", default="0p5x0p5", help="1x1, 0p5x1, 1x0p5 or 0p5x0p5")
    p.add_argument(
        "--clock", type=float, default=40.0, metavar="NS", help="clock period"
    )
    p.add_argument(
        "--plan",
        action="store_true",
        help="stop after the pad plan and the wrapper simulation, under a minute",
    )
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(fn=cmd_die)
    p = sub.add_parser(
        "shuttle",
        help="write a Tiny Tapeout project for a digital design and build its tile",
        description="Wrap the current design of a digital task for Tiny Tapeout's pin list,"
        " write a project folder in their layout with a replay test, build the tile"
        " locally with their configuration and run their precheck on it."
        " Run chip packages install shuttle once first.",
    )
    p.add_argument("task")
    p.add_argument("--pdk", default="sky130A", help="sky130A, ihp-sg13g2 or gf180mcuD")
    p.add_argument("--tiles", default="1x1", help="tile size, such as 1x1, 1x2 or 2x2")
    p.add_argument(
        "--name", metavar="TOP", help="top module, tt_um_<your GitHub name>_<design>"
    )
    p.add_argument(
        "--clock",
        type=float,
        metavar="NS",
        help="clock period the tile is timed at; Tiny Tapeout's default is 20 ns",
    )
    p.add_argument(
        "--plan",
        action="store_true",
        help="write the project and run its simulations, but do not build the tile",
    )
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(fn=cmd_shuttle)
    p = sub.add_parser(
        "ring",
        help="add guard rings to an analog layout and check it",
        description="Draw the task's layout from its current design, add a p+ ring around"
        " the NMOS devices and an n+ ring in the well around the PMOS devices, tie each to"
        " its supply, then run design rules and layout against schematic on the result."
        " The task's files are not changed. Today the OTA task has a layout to ring.",
    )
    p.add_argument("task")
    p.add_argument("--json", action="store_true", help="print the full result as JSON")
    p.set_defaults(fn=cmd_ring)
    p = sub.add_parser("log", help="show the experiment history of a task")
    p.add_argument("task")
    p.add_argument("--json", action="store_true", help="print every record as JSON")
    p.set_defaults(fn=cmd_log)
    p = sub.add_parser(
        "compare",
        help="compare models by trials kept, gain, time and cost",
        description="Summarize the experiment history per model. Give a task to narrow it to one.",
    )
    p.add_argument("task", nargs="?")
    p.add_argument("--json", action="store_true", help="print the table as JSON")
    p.set_defaults(fn=cmd_compare)
    from harness.studio import serve

    p = sub.add_parser("ui", help="open local chip design workspace")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(fn=serve)
    p = sub.add_parser(
        "new-task",
        help="create a starter task you can measure and then edit",
        description="Write tasks/<domain>/<name>/ with task.toml, spec.md, a starting design and a"
        " fixed evaluator. The starter runs as written. Nothing existing is overwritten.",
    )
    p.add_argument(
        "target", metavar="domain/name", help="for example analog/bias or digital/fifo"
    )
    p.add_argument(
        "--template",
        choices=("rtl", "spice"),
        help="rtl: Verilog, Icarus, Yosys and OpenSTA. spice: ngspice on SKY130."
        " Default: rtl for the digital domain, spice otherwise",
    )
    p.set_defaults(fn=cmd_new_task)
    args = i18n.localize(parser).parse_args()
    if (not studio and Path(sys.argv[0]).name == "__main__.py"
            and args.fn in (cmd_tasks, cmd_doctor, cmd_new_task) and not getattr(args, "json", False)):
        print("From source, replace `chip` in the commands below with `python3 -m harness`.")
    if not studio:
        try:
            if installation.prepare(ROOT):
                others = installation.other_workspaces(ROOT)
                if others:
                    print(f"New workspace: {ROOT}", file=sys.stderr)
                    print("Previous workspaces are unchanged. List them with chip workspace --all.", file=sys.stderr)
                    for folder in others:
                        print(folder, file=sys.stderr)
        except (OSError, ValueError) as error:
            sys.exit(str(error))
    if args.fn == cmd_loop:
        try:
            loop_permissions(args, studio)
        except (ValueError, OSError) as exc:
            sys.exit(str(exc))
    if args.fn == cmd_loop and not studio:
        if args.postgres:
            load_env()
            if not os.environ.get("DATABASE_URL"):
                sys.exit("Set DATABASE_URL for --postgres, or omit --postgres for a local log.")
            try:
                import psycopg  # noqa: F401
            except ImportError:
                sys.exit("Use uv run --extra postgres chip loop to enable the optional database log.")
    try:
        args.fn(args)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
