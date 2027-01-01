"""Advisory audits: extra measurements on a task's current design.

A task's evaluator only measures what its objective and limits name, so a design
can win while missing a spec nobody checks. An audit lives in
audits/<domain>/<task>/, outside the task folder, so it can grow without changing
what a saved run was scored against. Its results never decide which design a run keeps.
"""

import json
import math
import subprocess
import sys
import time
import tomllib
import uuid
from datetime import datetime

from harness import cli, i18n

ADVISORY = "Audits are advisory. They do not change which design a run keeps."
SIGNS = (("min", "≥"), ("max", "≤"))


def folder(task):
    return cli.ROOT / "audits" / task["domain"] / task["name"]


def available():
    """Names of the tasks that have an audit."""
    return sorted(p.parent.name for p in (cli.ROOT / "audits").glob("*/*/audit.toml"))


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _rows(config, key, path, *, bounded):
    rows = config.get(key, [])
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"{path}: [[{key}]] must be a list of tables")
    for row in rows:
        name = row.get("metric")
        if not isinstance(name, str) or not name:
            raise ValueError(f"{path}: every [[{key}]] row needs a metric name")
        if not isinstance(row.get("label"), str) or not row["label"]:
            raise ValueError(f"{path}: {name} needs a label")
        if not isinstance(row.get("unit", ""), str):
            raise ValueError(f"{path}: {name} unit must be text")
        bounds = [b for b, _ in SIGNS if b in row]
        if not bounded:
            if bounds:
                raise ValueError(f"{path}: {name} is in [[info]], so it takes no bound")
            continue
        if not bounds:
            raise ValueError(f"{path}: {name} needs a min or a max")
        if not all(_number(row[b]) for b in bounds):
            raise ValueError(f"{path}: {name} bounds must be finite numbers")
        if len(bounds) == 2 and row["min"] > row["max"]:
            raise ValueError(f"{path}: {name} has min above max")
        if not isinstance(row.get("why"), str) or not row["why"]:
            raise ValueError(f"{path}: {name} needs a why")
    return rows


def load(task):
    """Read and check a task's audit.toml. Returns None when the task has no audit."""
    path = folder(task) / "audit.toml"
    if not path.is_file():
        return None
    shown = path.relative_to(cli.ROOT)
    try:
        config = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"{shown}: {exc}") from None
    run = config.get("eval")
    if (
        not isinstance(run, dict)
        or not isinstance(run.get("cmd"), str)
        or not run["cmd"]
    ):
        raise ValueError(f"{shown}: [eval] needs a cmd")
    if not _number(run.get("timeout_s")) or run["timeout_s"] <= 0:
        raise ValueError(f"{shown}: [eval] needs a positive timeout_s")
    checks = _rows(config, "checks", shown, bounded=True)
    if not checks:
        raise ValueError(f"{shown}: add at least one [[checks]] row")
    info = _rows(config, "info", shown, bounded=False)
    names = [row["metric"] for row in [*checks, *info]]
    if len(set(names)) != len(names):
        raise ValueError(f"{shown}: a metric is listed twice")
    return {"eval": run, "checks": checks, "info": info}


def bound_text(check):
    unit = f" {check['unit']}" if check.get("unit") else ""
    parts = [f"{sign} {check[b]:g}" for b, sign in SIGNS if b in check]
    return " and ".join(parts) + unit


def judge(config, metrics):
    """Compare each check with its bound. A metric that is missing fails its check."""
    checks = []
    for check in config["checks"]:
        value = metrics.get(check["metric"])
        ok = value is not None and all(
            sign * (check[b] - value) <= 0
            for b, sign in (("min", 1), ("max", -1))
            if b in check
        )
        checks.append(
            {
                "metric": check["metric"],
                "label": check["label"],
                "why": check["why"],
                "value": value,
                "unit": check.get("unit", ""),
                "bound": bound_text(check),
                "ok": ok,
            }
        )
    info = [
        {
            "metric": row["metric"],
            "label": row["label"],
            "value": metrics.get(row["metric"]),
            "unit": row.get("unit", ""),
        }
        for row in config["info"]
    ]
    return checks, info


def read_metrics(path):
    """The audit's metrics.json: a flat object of finite numbers."""

    def reject(_):
        raise ValueError

    data = json.loads(path.read_text(), parse_constant=reject)
    if not isinstance(data, dict) or not all(_number(v) for v in data.values()):
        raise ValueError
    return data


def container(task, config, out, name):
    """Run the audit's command in the tool container. Returns an error text or None.

    Same sandbox as an evaluation: no network, the task and the audit folder
    read-only, only /out writable.
    """
    cmd = [
        "docker", "run", "--rm", "--pull=never", "--name", name, "--network", "none", *cli.run_as(),
        "-v", f"{task['dir']}:/task:ro", "-v", f"{folder(task)}:/audit:ro",
        "-v", f"{out}:/out", "-w", "/out", "--cpus=4", "--memory=8g",
        "--entrypoint", "/bin/bash", cli.image_for(task["name"]), "-lc", config["eval"]["cmd"],
    ]  # fmt: skip
    timeout = config["eval"]["timeout_s"]
    with open(out / "log.txt", "w") as log:
        try:
            process = subprocess.run(
                cmd, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False
            )
        except FileNotFoundError:
            message = "Docker was not found. Install Docker, start it and run chip doctor"
            log.write(message + "\n")
            return message
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True, check=False)
            log.write(f"\nTIMEOUT after {timeout:.1f}s\n")
            return "audit timed out"
    if process.returncode:
        return f"audit exited with status {process.returncode}"
    return None


def run(task):
    """Audit a task's current design. `task` is a name or what cli.load_task returns."""
    if isinstance(task, str):
        task = cli.load_task(task)
    config = load(task)
    if config is None:
        raise ValueError(
            f"Task {task['name']!r} has no audit. Tasks with one: {', '.join(available()) or 'none'}"
        )
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out = cli.RUNS / task["name"] / f"audit-{run_id}"
    out.mkdir(parents=True)
    start = time.monotonic()
    error = container(task, config, out, f"chip-audit-{run_id}")
    metrics = {}
    if error is None:
        try:
            metrics = read_metrics(out / "metrics.json")
        except (OSError, ValueError):
            error = "missing or invalid metrics.json"
    checks, info = judge(config, metrics)
    result = {
        "task": task["name"],
        "run_id": run_id,
        "duration_s": round(time.monotonic() - start, 1),
        "metrics": metrics,
        "checks": checks,
        "info": info,
        "passed": all(check["ok"] for check in checks),
        "log": str(out / "log.txt"),
    }
    if error:
        result["error"] = error
        if (out / "log.txt").is_file():
            result["log_tail"] = "\n".join(
                (out / "log.txt").read_text().splitlines()[-25:]
            )
    return result


def _value(row):
    if row["value"] is None:
        return "-"
    return f"{row['value']:.4g}" + (f" {row['unit']}" if row["unit"] else "")


def table(result):
    """The report as lines of text."""
    rows = [("CHECK", "VALUE", "BOUND", "RESULT")]
    for check in result["checks"]:
        state = (
            "pass"
            if check["ok"]
            else "not measured"
            if check["value"] is None
            else "FAIL"
        )
        rows.append((check["label"], _value(check), check["bound"], state))
    for row in result["info"]:
        rows.append((row["label"], _value(row), "-", "info"))
    rows = i18n.cells(rows)
    widths = [max(len(row[i]) for row in rows) for i in range(4)]
    lines = [
        "  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip()
        for row in rows
    ]
    missed = [check for check in result["checks"] if not check["ok"]]
    if missed:
        lines.append("")
        lines += [f"{check['label']}: {check['why']}" for check in missed]
    return lines


def cmd_audit(args):
    task = cli.load_task(args.task)
    if load(task) is None:
        sys.exit(
            f"Task {task['name']!r} has no audit. Tasks with one: {', '.join(available()) or 'none'}"
        )
    result = run(task)
    if args.json:
        print(json.dumps(result, indent=1))
        sys.exit(0 if result["passed"] else 1)
    if "error" in result:
        print(f"The audit did not finish: {result['error']}.")
    print("\n".join(table(result)))
    count = sum(check["ok"] for check in result["checks"])
    print(f"\n{count} of {len(result['checks'])} checks pass [{result['duration_s']}s]")
    print(ADVISORY)
    print(f"log: {result['log']}")
    sys.exit(0 if result["passed"] else 1)
