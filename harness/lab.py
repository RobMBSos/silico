"""Optional local tools. Only fixed recipes run, in fresh output directories."""

import csv
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from harness import cli

DEPS = cli.RUNS / "deps"
LAB = cli.RUNS / "lab"
FLOWS = Path(__file__).with_name("flows")
ACTIVE = {}
NAMES = ("openems", "palace", "digital", "schematic")


def key(tool, task):
    if tool not in NAMES or task not in ("mul16", *cli.RF_TASKS):
        raise ValueError("Unknown lab recipe")
    if (task == "mul16") != (tool == "digital"):
        raise ValueError("Unsupported design")
    return tool if tool != "schematic" else f"{tool}-{task}"


def source(task):
    return (
        cli.load_task(task)["dir"]
        / "design"
        / (task + (".v" if task == "mul16" else ".spice"))
    )


def run(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, timeout=1800, stdin=subprocess.DEVNULL)


def container(folder, script, *args):
    mounts = ["-v", f"{folder}:/out", "-v", f"{FLOWS}:/recipes:ro"]
    if script == "digital":
        if not (DEPS / "chipleap/src/chipleap").is_dir():
            raise ValueError("Install ChipLeap first.")
        mounts += ["-v", f"{DEPS}/chipleap:/opt/chipleap:ro"]
    run(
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
            *mounts,
            "--entrypoint",
            "/bin/bash",
            cli.IMAGE,
            "-lc",
            'timeout 1700 bash "/recipes/$0.sh" "$@"',
            script,
            *args,
        ],
        folder,
    )


def sweep(path):
    # The PDK example emits one 50-ohm port, real and imaginary values in Hz.
    rows = []
    header = False
    for line in path.read_text().splitlines():
        line = line.partition("!")[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            header = line.lower().split() == ["#", "hz", "s", "ri", "r", "50"]
            continue
        if not header:
            raise ValueError("Expected Hz S RI R 50")
        hz, real, imag = map(float, line.split())
        if hz <= 0 or hz > 15e9:
            continue
        s = complex(real, imag)
        z = 50 * (1 + s) / (1 - s)
        if z.real <= 0:
            raise ValueError("Nonpositive series resistance")
        rows.append(
            [hz / 1e9, z.imag * 1e9 / (2 * math.pi * hz), z.real, z.imag / z.real]
        )
    if not all(math.isfinite(v) for row in rows for v in row):
        raise ValueError("Nonfinite S-parameters")
    if not any(r[0] == 5.8 for r in rows):
        raise ValueError("5.8 GHz missing")
    return rows


def digital(folder):
    sf = DEPS / "sf-env/bin/siliconforge"
    for name in ("contract.sby", "contract.sv", "project.yaml"):
        shutil.copy(FLOWS / name, folder)
    (folder / "rtl").mkdir()
    shutil.copy(folder / "input.v", folder / "rtl/mul16.v")
    run(
        [
            sf,
            "flow",
            "init",
            ".",
            "--top",
            "mul16",
            "--sources",
            "rtl/*.v",
            "--clock",
            "clk",
            "--period",
            "20",
            "--pdk",
            "ihp-sg13g2",
        ],
        folder,
    )
    run([sf, "flow", "check", "."], folder)
    report = folder / "build/verify/verify.json"
    try:
        container(folder, "digital")
    except subprocess.CalledProcessError:
        # The IHP runner reads versions.txt one level above ChipLeap's allowed
        # PDK directory. Retry only this precise tool error in a fresh container.
        if not report.exists() or not needs_antenna_retry(
            json.loads(report.read_text())
        ):
            raise
        print(
            "Retrying the IHP antenna check independently on the final GDS", flush=True
        )
    container(folder, "antenna")
    return digital_result(folder)


def needs_antenna_retry(report):
    steps = {s["step"]: s for s in report["steps"]}
    error = steps["pnr"].get("error", "")
    return (
        steps["pnr"]["status"] == "fail"
        and error.startswith("IHP's antenna deck did not finish")
        and "Permission denied: '/foss/pdks/versions.txt'" in error
        and all(steps[k]["status"] == "pass" for k in ("lint", "synth"))
    )


def digital_result(folder):
    report = json.loads((folder / "build/verify/verify.json").read_text())
    steps = {s["step"]: s for s in report["steps"]}
    retry = needs_antenna_retry(report)
    if not retry and any(
        steps[n]["status"] != "pass" for n in ("lint", "synth", "pnr")
    ):
        raise ValueError("Missing or unsuccessful digital check")
    if (folder / "contract/status").read_text().split()[0] != "PASS":
        raise ValueError("Missing formal proof")
    doc = ET.parse(folder / "antenna/mul16_mul16_antenna.lyrdb")
    if (
        doc.findtext("top-cell") != "mul16"
        or "antenna.drc" not in doc.findtext("generator", "")
        or doc.find("items") is None
        or doc.findall(".//item")
    ):
        raise ValueError("IHP antenna verification failed")
    final = folder / "build/pnr/runs/chipleap/final"
    metrics = json.loads((final / "metrics.json").read_text())
    for name in (
        "klayout__drc_error__count",
        "design__lvs_error__count",
        "route__drc_errors",
        "route__antenna_violation__count",
        "design__max_slew_violation__count",
        "design__max_fanout_violation__count",
        "design__max_cap_violation__count",
    ):
        if metrics[name] != 0:
            raise ValueError(f"{name} = {metrics[name]}")
    setup, hold = (metrics[f"timing__{check}__ws"] for check in ("setup", "hold"))
    if not all(math.isfinite(v) and v >= 0 for v in (setup, hold)):
        raise ValueError("Timing violation or invalid slack")
    for file in ("gds/mul16.gds", "render/mul16.png"):
        if not (final / file).stat().st_size:
            raise ValueError("Empty layout artifact")
        shutil.copy(final / file, folder)
    return {
        "cells": metrics["design__instance__count__stdcell"],
        "die_um2": metrics["design__die__area"],
        "setup_slack_ns": round(setup, 3),
        "hold_slack_ns": round(hold, 3),
        "drc_errors": metrics["klayout__drc_error__count"],
        "lvs_errors": metrics["design__lvs_error__count"],
        "antenna_nets": metrics["route__antenna_violation__count"],
        "antenna_retry": retry,
    }


# Device subcircuits the drawing tool has no symbol for, as the plain part it does draw.
# Only the name of the part changes. Every pin keeps its net, except a body or substrate pin
# in the rows marked True: the plain symbol of a resistor or a bipolar transistor has none.
PARTS = (
    (r"X(\w+)\s+(\S+)\s+(\S+)\s+ind\s+l=(\S+)", "L", r"\2 \3 \4", False),
    (r"X(\w+)((?:\s+\S+){4})\s+sky130_fd_pr__([np]fet\w*)(.*)", "M", r"\2 \3\4", False),
    (r"X(\w+)((?:\s+\S+){2})\s+\S+\s+sky130_fd_pr__(res\w*)(.*)", "R", r"\2 \3\4", True),
    (r"X(\w+)((?:\s+\S+){2})\s+sky130_fd_pr__(cap\w*)(.*)", "C", r"\2 \3\4", False),
    (r"X(\w+)((?:\s+\S+){4})\s+(sg13_[lh]v_[np]mos)(.*)", "M", r"\2 \3\4", False),
    (r"X(\w+)((?:\s+\S+){2})\s+(cap_cmim)(.*)", "C", r"\2 \3\4", False),
    # These two lose their last pin only when it is tied to ground, which is the usual case.
    (r"X(\w+)((?:\s+\S+){2})\s+0\s+(rppd|rhigh|rsil)(.*)", "R", r"\2 \3\4", True),
    (r"X(\w+)((?:\s+\S+){3})\s+0\s+(npn13G2\w*)(.*)", "Q", r"\2 \3\4", True),
)
# A size at its default says nothing, and long labels run into each other.
DEFAULTS = r"\s(?:m=1|b=0)(?=\s|$)"
# The tool draws a ground symbol for the net 0 only. Kits and testbenches use these names.
GROUNDS = ("0", "gnd", "vss", "gnd!", "vssa", "avss", "agnd")


def part(line):
    """(the line as the tool draws it, True when a body or substrate pin was left out)."""
    for pattern, letter, rest, hidden in PARTS:
        match = re.fullmatch(pattern, line.strip(), re.IGNORECASE)
        if match:
            name = match[1] if match[1][0].upper() == letter else letter + match[1]
            return re.sub(DEFAULTS, "", name + " " + match.expand(rest).strip()), hidden
    return line.strip(), False


def display(line):
    return part(line)[0]


def grounded(lines):
    """(the lines with the ground net written as 0, the name it had). Nothing changes when
    the circuit already uses 0, or none of the usual names for ground."""
    rows = [line.split() for line in lines]

    def nets(row):
        # The words after the name of a part and before its first size. A model name among
        # them does no harm: it is none of the names for ground.
        stop = next((i for i, word in enumerate(row) if "=" in word), len(row))
        return range(1, stop) if row and row[0][:1].isalpha() else range(0)

    used = {row[i].lower() for row in rows for i in nets(row)}
    name = next((g for g in GROUNDS if g in used), "0")
    if name == "0":
        return list(lines), ""
    for row in rows:
        for i in nets(row):
            if row[i].lower() == name:
                row[i] = "0"
    return [" ".join(row) for row in rows], name


def prepared(body):
    """What the tool reads for one circuit: (lines, old name of the ground net, pins left out)."""
    lines, ground = grounded(numbered(body))
    parts = [part(line) for line in lines]
    return [text for text, _ in parts], ground, sum(hidden for _, hidden in parts)


def circuits(text):
    """Each subcircuit of a netlist as (name, lines to draw). Loose top-level parts come last."""
    groups, name, body, loose = [], "", [], []
    for raw in text.splitlines():
        line = raw.split("$")[0].strip()
        if line.startswith("+") and (body if name else loose):
            (body if name else loose)[-1] += " " + line[1:].strip()
            continue
        low = line.lower()
        if low.startswith(".subckt "):
            name, body = line.split()[1], []
        elif low.startswith(".ends"):
            if name:
                groups.append((name, body))
            name = ""
        elif low.startswith(".param") or line[:1].isalpha():
            # Every other directive is left out: the drawing reads no other file.
            (body if name else loose).append(line)
    if any(not line.lower().startswith(".param") for line in loose):
        groups.append(("top level", loose))
    return groups[::-1]


def numbered(lines):
    """The same lines with each size written as its number, so that a drawing shows w=4 and not w={w1}."""
    sizes = {}
    for line in lines:
        if line.lower().startswith(".param"):
            sizes |= dict(re.findall(r"(\w+)\s*=\s*([-+.\w]+)(?=\s|$)", line))
    return [re.sub(r"\{\s*(\w+)\s*\}", lambda m: sizes.get(m[1], m[0]), line) for line in lines]


def draw(text):
    """Draw a SPICE netlist with aispice. The picture follows the netlist, nothing else."""
    binary = DEPS / "bin/aispice"
    if not binary.is_file():
        raise ValueError(
            "Drawing needs the package Drawing and 3D viewers. Install it under Tools, Packages."
        )
    if not isinstance(text, str) or not 1 <= len(text.encode()) <= 250000:
        raise ValueError("Choose a SPICE netlist of up to 250 KB.")
    groups = circuits(text)
    if not 1 <= len(groups) <= 12 or any(len(body) > 400 for _, body in groups):
        raise ValueError("This file has no SPICE circuit of a size that can be drawn.")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "TMPDIR")}
    drawings = []
    with tempfile.TemporaryDirectory(prefix="silico-draw-") as work:
        for index, (name, body) in enumerate(groups):
            folder = Path(work) / str(index)
            folder.mkdir()
            lines, ground, hidden = prepared(body)
            (folder / "view.cir").write_text("\n".join(["* Display only", *lines, ".end", ""]))
            try:
                for args in (
                    ["draw", "view.cir", "-o", "view.asc"],
                    ["render", "view.asc", "-o", "view.svg"],
                ):
                    subprocess.run(
                        [binary, *args],
                        cwd=folder,
                        env=env,
                        check=True,
                        timeout=60,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                    )
                sheet = (folder / "view.asc").read_text()
                picture = (folder / "view.svg").read_text()
            except (OSError, subprocess.SubprocessError) as exc:
                raise ValueError("This netlist could not be drawn.") from exc
            drawings.append(
                {
                    "name": name,
                    "svg": picture,
                    "symbols": sheet.count("SYMBOL "),
                    # Calls the tool has no symbol for stay on the sheet as text lines.
                    "text": len(re.findall(r"(?m)^TEXT .*!(?!\.)", sheet)),
                    # The page says which net the ground symbols stand for and what is not drawn.
                    "ground": ground,
                    "hidden": hidden,
                }
            )
    if not any(d["symbols"] for d in drawings):
        raise ValueError("This file has no SPICE circuit of a size that can be drawn.")
    return drawings


def schematic(folder):
    binary = DEPS / "bin/aispice"
    groups = [g for g in circuits((folder / "input.spice").read_text()) if g[0] != "top level"]
    if len(groups) != 1:
        raise ValueError("Drawing supports one subcircuit only")
    # The testbench defines "ind" externally: the drawing shows the nominal L.
    lines, ground, hidden = prepared(groups[0][1])
    (folder / "view.cir").write_text("\n".join(["* Display only", *lines, ".end", ""]))
    run([binary, "draw", "view.cir", "-o", "view.asc"], folder)
    run([binary, "render", "view.asc", "-o", "view.png"], folder)
    return {
        "symbols": (folder / "view.asc").read_text().count("SYMBOL "),
        "ground": ground,
        "hidden": hidden,
    }


def execute(tool, task, folder):
    if tool == "schematic":
        return schematic(folder)
    if tool == "digital":
        return digital(folder)
    container(folder, "passive", tool)
    if tool == "openems":
        return {"sweep": sweep(folder / "spiral.s1p")}
    with (folder / "port-S.csv").open() as f:
        header, data = list(csv.reader(f))
    if "S[2][1]" not in header[3] or float(data[0]) != 5.8:
        raise ValueError("Unexpected Palace port data")
    return {
        "s11": float(data[1]),
        "s21": float(data[3]),
        "s22": float(data[7]),
        "mesh_warning": bool(
            re.search(
                r"Warning.*ill-shaped", (folder / "log.txt").read_text(errors="replace")
            )
        ),
    }


def status(tool, task):
    name = key(tool, task)
    path = LAB / name / "latest"
    if not path.is_file():
        return {"state": "idle"}
    job = path.read_text()
    if not re.fullmatch("[a-f0-9]{12}", job):
        raise ValueError("Invalid run ID")
    folder = path.parent / job
    result = folder / "result.json"
    if result.exists():
        data = json.loads(result.read_text())
        if (
            data.get("digest")
            and data["digest"] != hashlib.sha256(source(task).read_bytes()).hexdigest()
        ):
            data["state"] = "outdated"
        # A drawing from before the ground symbols is drawn again on request.
        if tool == "schematic" and data.get("state") == "done" and "ground" not in data:
            data["state"] = "outdated"
    else:
        running = name in ACTIVE and ACTIVE[name].poll() is None
        data = {"state": "running" if running else "interrupted"}
    data["job"] = job
    if data["state"] != "done":
        data["log"] = (folder / "log.txt").read_text(errors="replace")[-1000:]
    return data


def start(tool, task):
    name = key(tool, task)
    if any(p.poll() is None for p in ACTIVE.values()):
        raise ValueError("A lab run is already in progress.")
    job = uuid.uuid4().hex[:12]
    folder = LAB / name / job
    folder.mkdir(parents=True)
    if tool in ("schematic", "digital"):
        path = source(task)
        shutil.copy(path, folder / ("input" + path.suffix))
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in (
            "PATH",
            "HOME",
            "USER",
            "TMPDIR",
            "LANG",
            "DOCKER_HOST",
            "DOCKER_CONTEXT",
            "CHIP_IMAGE",
        )
    }
    with (folder / "log.txt").open("w") as log:
        ACTIVE[name] = subprocess.Popen(
            [sys.executable, "-u", "-m", "harness.lab", tool, task, job],
            cwd=cli.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
    (folder.parent / "latest").write_text(job)
    return status(tool, task)


if __name__ == "__main__":
    tool, task, job = sys.argv[1:]
    folder = LAB / key(tool, task) / job
    begin = time.monotonic()
    try:
        result = dict(state="done", **execute(tool, task, folder))
        if tool in ("digital", "schematic"):
            result["digest"] = hashlib.sha256(
                next(folder.glob("input.*")).read_bytes()
            ).hexdigest()
        result["seconds"] = round(time.monotonic() - begin, 1)
        payload = json.dumps(result, allow_nan=False)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ArithmeticError,
        ET.ParseError,
        subprocess.SubprocessError,
    ) as exc:
        print(exc)
        payload = json.dumps({"state": "failed"})
    tmp = folder / "result.tmp"
    tmp.write_text(payload)
    tmp.replace(folder / "result.json")
    sys.exit(0 if json.loads(payload)["state"] == "done" else 1)
