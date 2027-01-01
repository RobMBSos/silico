#!/usr/bin/env python3
"""Compare installed images. Run with Python 3.11+ and Node.js on the host."""

import hashlib
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import cli, workbench as bench

FULL = "hpretl/iic-osic-tools:2026.11"
SMALL = "silico-analog:1"
SYMBOLS = {
    "sky130A": "sky130_fd_pr/nfet_01v8",
    "gf180mcuD": "gf180mcu_fd_pr/nfet_03v3",
    "ihp-sg13g2": "sg13g2_pr/sg13_lv_nmos",
}


def examples():
    js = (ROOT / "harness/bench.js").read_text()
    data = js.split("const benchExamples=", 1)[1].split("const benchDraft", 1)[0]
    return json.loads(subprocess.check_output(["node", "-p", f"JSON.stringify({data})"]))


def simulate(example, kind):
    sources = bench.read(example["text"])["sources"]
    source = next((s for s in sources if s not in ("vdd", "vcm")), "vdd")
    # The ring has only a DC supply. Measure its supply response and noise.
    if sources == ["vdd"] and kind in ("ac", "noise"):
        text = example["text"].replace("Vdd vdd 0 1.2", "Vdd vdd 0 dc 1.2 ac 1")
        example = dict(example, text=text)
    params = {
        "op": {},
        "dc": dict(source=source, start="0", stop="1.8"),
        "ac": dict(start="1k", stop="10g"),
        "tran": dict(stop="20u" if example["kit"] == "ideal" else "2n"),
        "noise": dict(source=source, node=example["probes"][0], start="1k", stop="10g"),
    }
    analysis = dict(kind=kind, **params[kind])
    if example["analysis"]["kind"] == kind:
        analysis.update(example["analysis"])
    # Ideal parts have no process variation. Request each corner explicitly.
    corners = bench.CORNERS if example["kit"] == "ideal" else ["all"]
    results = {}
    for corner in corners:
        response = bench.run(dict(example, analysis=analysis, corner=corner))
        if "error" in response:
            raise ValueError(response["error"] + "\n" + response.get("log", "")[-700:])
        for row in response["results"]:
            if "error" in row:
                raise ValueError(row)
            results[row["corner"]] = row
    if tuple(results) != bench.CORNERS:
        raise ValueError("Missing corners")
    return results


def evaluate(task):
    # Same evaluator and judge as chip eval. Keep runs out of the project.
    with tempfile.TemporaryDirectory() as work:
        result = cli.evaluate(cli.load_task(task), runs=Path(work).resolve())
        if not result["metrics"].get("corners"):
            raise ValueError(result.get("log_tail", result))
        return dict(metrics=result["metrics"], passed=result["passed"])


def schematic(kit):
    symbol = SYMBOLS[kit]
    text = "v {xschem version=3.4.8RC file_version=1.2}\nG {}\nK {}\nV {}\nS {}\nE {}\n"
    text += f"C {{{symbol}.sym}} 200 200 0 0 {{name=M1 model={symbol.split('/')[1]} L=1 W=2 nf=1 mult=1}}\n"
    result = bench.schematic(dict(text=text, kit=kit))
    if "M1" not in result["netlist"] or not len(ElementTree.fromstring(result["svg"])):
        raise ValueError("Missing transistor or SVG")
    return {k: hashlib.sha256(v.encode()).hexdigest() for k, v in result.items()}


def checksums(image):
    command = """set -eo pipefail; cd /foss/pdks && find -L versions.txt sky130A/libs.ref/sky130_fd_pr/spice \
        {sky130A,gf180mcuD,ihp-sg13g2}/libs.tech/{ngspice,xschem} -type f -print0 | xargs -0 sha256sum"""
    data = subprocess.check_output(
        ["docker", "run", "--rm", "--pull=never", "--network=none", "--cpus=4",
         "--entrypoint", "bash", image, "-c", command], text=True)
    return {path: digest for digest, path in (line.split(None, 1) for line in data.splitlines())}


def compare(label, left, right):
    if isinstance(left, dict) and isinstance(right, dict) and left.keys() == right.keys():
        return max((compare(f"{label}.{k}", v, right[k]) for k, v in left.items()), default=0)
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        # Check all samples. Print every summary reading and any differing samples.
        if ".curve." in label and left == right:
            return 0
        return max((compare(f"{label}[{i}]", a, b) for i, (a, b) in enumerate(zip(left, right))), default=0)
    if ".curve." in label and left == right:
        return 0
    print(label, str(left)[:160], str(right)[:160], sep="\t")
    if left == right:
        return 0
    if type(left) in (float, int) and type(right) in (float, int):
        return abs(left - right) / abs(left) if left else math.inf
    return math.inf


def cases():
    for task in ("ota", "lna10", "pa10", "lna24"):
        yield task, evaluate, (task,)
    for task in ("lna", "pa", "spdt"):
        if (ROOT / "tasks/rf" / task / "task.toml").is_file():
            yield task, evaluate, (task,)
    for kit in SYMBOLS:
        yield kit, schematic, (kit,)
    for example in examples():
        for kind in bench.KINDS:
            yield f"{example['name']}/{kind}", simulate, (example, kind)


def main():
    print("reading", FULL, SMALL, sep="\t")
    reference, small = map(checksums, (FULL, SMALL))
    errors = 0
    required = {
        path for path in reference
        if path.endswith((".sym", "/xschemrc")) or "/spice/" in path
        or ("/ngspice/" in path and not path.endswith("/install.py"))
    }
    for name in sorted(required | small.keys()):
        digest = small.get(name)
        if reference.get(name) != digest:
            print("SHA256", name, reference.get(name), digest)
            errors += 1
    print("PDK files", len(small), "differences", errors, flush=True)
    worst = 0
    for label, func, args in cases():
        try:
            pair = []
            for image in (FULL, SMALL):
                cli.IMAGE = image
                pair.append(func(*args))
            diff = compare(label, *pair)
            worst = max(worst, diff)
            print("RESULT", label, "max relative difference", diff, flush=True)
        except Exception as exc:
            print("ERROR", label, cli.IMAGE, exc, flush=True)
            errors += 1
    print("Largest relative difference", worst, "errors", errors)
    return int(bool(errors or worst))


if __name__ == "__main__":
    sys.exit(main())
