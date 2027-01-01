"""Repeat the reference models at three spatial resolutions. No cross-solver comparison."""

import csv
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime

from harness import cli, context, lab, providers

ACTIVE = None


def status(start=False):
    global ACTIVE
    running = ACTIVE is not None and ACTIVE.poll() is None
    if start:
        if running:
            raise ValueError("A mesh sweep is already running")
        env = providers.environment()

        for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "CHIP_IMAGE"):
            if key in os.environ:
                env[key] = os.environ[key]
        ACTIVE = subprocess.Popen(
            [sys.executable, "-m", "harness.mesh"],
            cwd=cli.ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return dict(running=True)
    for path in sorted((cli.RUNS / "mesh").glob("*/report.json"), reverse=True):
        if path.resolve() == path:
            report = json.loads(path.read_text())
            return dict(running=running, id=path.parent.name, report=report)
    return dict(running=running)


def summarize(tool, folder):
    log = (folder / "log.txt").read_text(errors="replace")
    if tool == "openems":
        _, l, r, q = next(
            row for row in lab.sweep(folder / "spiral.s1p") if row[0] == 5.8
        )
        return dict(L_nH=l, R_ohm=r, Q=q), "end-criteria of" not in log
    with (folder / "port-S.csv").open() as f:
        header, data = list(csv.reader(f))
    if float(data[0]) != 5.8 or "S[2][1]" not in header[3]:
        raise ValueError("Unexpected port data")
    return dict(
        S11_dB=float(data[1]), S21_dB=float(data[3]), S22_dB=float(data[7])
    ), bool(re.search(r"Warning.*ill-shaped", log))


def compare(tool, rows):
    if len(rows) != 3 or any("values" not in row for row in rows):
        return {"state": "incomplete"}
    old, new = (row["values"] for row in rows[-2:])
    if tool == "openems":
        delta = {k: abs(new[k] - old[k]) / abs(new[k]) * 100 for k in old}
        unit, limit = "%", 2
    else:
        delta = {k: abs(new[k] - old[k]) for k in old}
        unit, limit = "dB", 0.1
    stable = all(d <= limit for d in delta.values())
    warning = any(r["warning"] for r in rows[-2:])
    return dict(
        state="within tolerance" if stable and not warning else "review required",
        delta=delta,
        unit=unit,
        threshold=limit,
        warning=warning,
    )


def main():
    root = cli.RUNS / "mesh" / datetime.now().strftime("%Y%m%d-%H%M%S")
    root.mkdir(parents=True)
    print(root, flush=True)
    report = {"image": cli.IMAGE, "GHz": 5.8}
    for tool, sizes in [
        ("openems", ("2.0", "1.5", "1.0")),
        ("palace", ("5", "3", "2")),
    ]:
        rows = []
        for size in sizes:
            folder = root / (tool + "-" + size)
            folder.mkdir()
            row = {"cell_um": float(size)}
            try:
                with (folder / "log.txt").open("w") as stream:
                    subprocess.run(
                        [
                            "docker",
                            "run",
                            "--rm",
                            "--pull=never",
                            "--network",
                            "none",
                            *cli.run_as(),
                            "--cpus=4",
                            "--memory=8g",
                            "-v",
                            f"{folder}:/out",
                            "-v",
                            f"{lab.FLOWS}:/recipes:ro",
                            "--entrypoint",
                            "/bin/bash",
                            cli.IMAGE,
                            "-lc",
                            'timeout 1700 bash /recipes/passive.sh "$0" "$1"',
                            tool,
                            size,
                        ],
                        check=True,
                        stdout=stream,
                        stderr=subprocess.STDOUT,
                        timeout=1800,
                    )
                values, warning = summarize(tool, folder)
                if not all(math.isfinite(v) and v != 0 for v in values.values()):
                    raise ValueError("Invalid reference result")
                row.update(values=values, warning=warning)
            except (
                OSError,
                ValueError,
                StopIteration,
                subprocess.SubprocessError,
            ) as exc:
                row["error"] = type(exc).__name__
            rows.append(row)
            report[tool] = dict(rows=rows, **compare(tool, rows))
            context.save(
                root / "report.json", json.dumps(report, indent=2, allow_nan=False)
            )
            print(tool, row, flush=True)
    if any(report[t]["state"] != "within tolerance" for t in ("openems", "palace")):
        raise SystemExit("Mesh study requires review. See report.json.")


def load_model():
    """Recheck the raw sweeps. Never substitute Palace results for the series model."""

    current = status()
    report = current.get("report", {})
    if (
        current["running"]
        or report.get("image") != cli.IMAGE
        or report.get("GHz") != 5.8
    ):
        raise ValueError(
            "Complete the reference mesh study with this tool image first."
        )
    root = cli.RUNS / "mesh" / current["id"]
    rows = []
    hashes = []
    for size in ("2.0", "1.5", "1.0"):
        folder = root / ("openems-" + size)
        for name in ("log.txt", "spiral.s1p", "spiral.gds"):
            p = folder / name
            if p.resolve() != p or not p.is_file():
                raise ValueError("Missing or linked openEMS input")
        values, warning = summarize("openems", folder)
        if not all(math.isfinite(v) and v > 0 for v in values.values()):
            raise ValueError("Invalid reference spiral")
        rows.append(dict(values=values, warning=warning))
        hashes.append(hashlib.sha256((folder / "spiral.gds").read_bytes()).hexdigest())
    if len(set(hashes)) != 1 or compare("openems", rows)["state"] != "within tolerance":
        raise ValueError("The openEMS spiral has not converged")
    return dict(study=current["id"], gds_sha256=hashes[-1], **rows[-1]["values"])


if __name__ == "__main__":
    main()
