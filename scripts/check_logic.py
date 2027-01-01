#!/usr/bin/env python3
"""Check one-step logic equivalence after synthesis, before layout. See docs/release/RTL.md."""

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from examples.rtl import run as frame  # noqa: E402
from harness import cli, context, rtl_demo, trials, verilog  # noqa: E402
from scripts import benchmark, logic_step  # noqa: E402
from scripts.logic_step import require  # noqa: E402

STARTERS = {
    "mul16": "97643be45b7f5ad6a7952c67c3ff42faa1db0f21ff8e18c575d7ff2d055fa3ad",
    "crc32": "8577c77a36dff03b91fa2bd8432a2d52518bb5b4a882d319b6b2f4f6a5514b25",
    "popcount32": "375513d07252c662e93d272b2e6e43e6378f553db165f212d70cfd5acb6b716d",
}
ALTERNATIVES = {
    "guided-7": "09d1349e87403ba14211366a73dca8ad9ebaa1da048d3c2d4b8397fa6a4f4add",
    "registered-3": "fad25dad3bff36a21eb8893c29c403a3c2222480768f96eb163823e8d40773a3",
}
CASES = (*logic_step.STATE, *ALTERNATIVES)
PARTS = dict(valid=1, part_0=23, part_7=23, part_14=18)
FRONTEND = """read_verilog -sv design.v
hierarchy -check -top {top}
proc
flatten
opt
memory_map
opt
dffunmap
opt_clean
check -assert
write_json rtl.json
design -reset
read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch cells.lib
read_verilog gates.v
hierarchy -check -top {top}
flatten
proc
opt
dffunmap
opt_clean
check -assert
write_json gates.json
"""
LOGIC = """read_json {tag}-logic.json
hierarchy -check -top {top}
opt_clean
check -assert
techmap
opt -fast
aigmap
opt_clean
check -assert
"""
SAT = """design -copy-from rtl rtl
design -copy-from {tag} {tag}
miter -equiv -flatten -make_outputs rtl {tag} comparison
hierarchy -check -top comparison
opt_clean
check -assert
sat -enable_undef -set-def-inputs -prove trigger 0 -show-inputs -show-outputs -dump_json {tag}-witness.json comparison
"""


def design(name, case):
    files = context.inputs(cli.load_task(name)["dir"])
    require(context.digest(files) == STARTERS[name], f"Use the unmodified {name} example")
    if case in ALTERNATIVES:
        files["design/mul16.v"] = (trials.multiplier(7) if case == "guided-7" else
                                  (ROOT / "examples/registered/3.v").read_text())
        require(hashlib.sha256(files["design/mul16.v"].encode()).hexdigest() == ALTERNATIVES[case],
                f"Use the original {case} design")
    return files


def sources(home, name, tools, case):
    """Rejudge the original test and locate the exact netlist that passed it."""
    if name == "frame_guard":
        raw, = verilog.runs(home)
        meta = verilog.run_info(raw)
        found = verilog.result(raw)
        verilog.check_records(raw, meta, found)
        rtl, lib = raw / "task/design/design.v", raw / "typical.lib"
        require(not meta["layout"] and meta["image_id"] == tools["id"] and
                meta["mark"] == verilog.mark(frame.draft()) and
                benchmark.sha(rtl) == rtl_demo.HASHES["frame_guard.v"] and
                benchmark.sha(raw / "task/tb.v") == rtl_demo.HASHES[rtl_demo.BENCH] and
                not verilog.historical(meta) and verilog.verdict(found, meta) == "pass" and
                verilog.layout_flow.test_count(found) == 671 and
                found["simulation"]["lines"] == [rtl_demo.SUCCESS], "Frame test, source or image changed")
    else:
        result = json.loads((home / "result.json").read_text())
        benchmark.verify_result(home, name, design(name, case), result, tools["id"])
        raw = home / "runs" / name / result["run_id"]
        rtl, lib = home / f"task/design/{name}.v", raw / "cells.lib"
    return {"design.v": rtl, "gates.v": raw / "netlist.v", "cells.lib": lib}


def synthesize(home, name, tools, case):
    if name == "frame_guard":
        home.mkdir(parents=True)
        run = frame.build(home, frame.draft())
        require(frame.accepted(run), "Frame simulation, gates or timing failed")
    else:
        benchmark.measure(name, design(name, case), home, tools)
    return sources(home, name, tools, case)


def container(folder, tools, commands):
    command = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--memory=5g", "--cpus=2",
               *cli.run_as(), "-v", f"{folder}:/out", "-w", "/out", "--entrypoint", "/bin/bash", tools["id"],
               "-lc", "set -eu\n" + "\n".join(commands)]
    with (folder / "container.log").open("a") as log:
        subprocess.run(command, timeout=360, stdout=log, stderr=subprocess.STDOUT, check=True)


def circuits(folder, name, extra=None):
    nets = {}
    for kind in ("rtl", "gates"):
        nets[kind], labels = logic_step.expose(json.loads((folder / f"{kind}.json").read_text()), name, extra)
    ports = logic_step.interface(nets["rtl"], name)
    require(ports == logic_step.interface(nets["gates"], name), "Port mismatch")
    output, register = logic_step.PROBES[name]
    bit = labels.index(f"{register}[{logic_step.STATE[name][register] - 1}]")
    probes = {"gates": None, "changed_output": (output, 0), "changed_state": ("step_following", bit)}
    for tag, probe in probes.items():
        if probe:
            nets[tag] = logic_step.invert(nets["gates"], name, *probe)
    return ports, labels, probes, nets


def instructions(name, nets):
    scripts, commands = {}, []
    for tag in nets:
        text = LOGIC.format(top=name, tag=tag)
        if name == "mul16":
            text += f"write_aiger -symbols {tag}.aig\n"
        else:
            text += f"rename {name} {tag}\ndesign -stash {tag}\n"
        scripts[f"{tag}.ys"] = text
        if name == "mul16":
            commands.append(f"timeout 60 yosys -Q -T -s {tag}.ys > {tag}-aig.log 2>&1")
            if tag != "rtl":
                commands.append(f"timeout 60 yosys-abc -c 'cec -T 55 rtl.aig {tag}.aig' > {tag}.log 2>&1")
        elif tag != "rtl":
            check = "script rtl.ys\n" + f"script {tag}.ys\n" + SAT.format(tag=tag)
            scripts[f"{tag}-compare.ys"] = check
            commands.append(f"timeout 60 yosys -Q -T -s {tag}-compare.ys > {tag}.log 2>&1")
    return scripts, commands


def inspect(folder, name, ports, probes):
    for tag, probe in probes.items():
        log = (folder / f"{tag}.log").read_text()
        require("ERROR:" not in log, "Solver error")
        if name == "mul16":
            symbols = logic_step.aiger_ports(folder / "rtl.aig", ports)
            require(symbols == logic_step.aiger_ports(folder / f"{tag}.aig", ports), "AIG port order changed")
            logic_step.abc_verdict(log, probe)
        else:
            complete = "SAT proof finished - no model found: SUCCESS!"
            different = "SAT proof finished - model found: FAIL!"
            require(log.count(complete) == int(not probe) and log.count(different) == int(bool(probe)),
                    f"Unexpected or incomplete proof for {name}, {tag}")
            if probe:
                logic_step.witness(json.loads((folder / f"{tag}-witness.json").read_text()), *probe)
    if name == "popcount32":
        verify_count(folder)


def verify_count(folder):
    """This starter also has an independent functional specification and six mapped registers."""
    raw, = (folder.parent / "simulation/runs/popcount32").iterdir()
    tests = (raw / "log.txt").read_text().splitlines()
    require(tests.count("TB PASS") == 2 and
            tests.count("All 2^32 words checked at the mapped gates. 6 state bits and the next word were free.") == 1,
            "Missing simulation or all-word check")
    require((raw / "obligation.v").read_bytes() == (ROOT / "tasks/digital/popcount32/eval/obligation.v").read_bytes(),
            "The count reference changed")
    # Each invocation of read_verilog records the local filename in source locations.
    mapped = (raw / "mapped.json").read_bytes().replace(b"netlist.v:", b"gates.v:")
    require(mapped == (folder / "gates.json").read_bytes(), "The count checks used different mapped cells")
    model = json.loads((raw / "step.json").read_text())["modules"]["popcount32"]
    ports = model["ports"]
    reference = json.loads((folder / "gates-logic.json").read_text())["modules"]["popcount32"]["ports"]
    require(ports["a"] == reference["a"] and ports["count"] == reference["count"]
            and ports["prior"] == reference["step_current"] and ports["following"] == reference["step_following"],
            "Different register cut in the count specification")
    logic_step.aiger_ports(raw / "word.aig", dict(a=("input", 32), next_word=("input", 32),
                                                 state=("input", 6), diff=("output", 1)))
    replies = re.findall(r"^(UNSATISFIABLE|SATISFIABLE)\s+Time =", (raw / "proof.log").read_text(), re.M)
    require(replies == ["UNSATISFIABLE"] and (raw / "reduced.aig").read_bytes().startswith(b"aig 70 70 0 1 0\n0\n"),
            "Missing population-count proof")


def check(case, out, tools):
    start = time.monotonic()
    name = "mul16" if case in ALTERNATIVES else case
    measured = synthesize(out / case / "simulation", name, tools, case)
    folder = out / case / "logic"
    folder.mkdir()
    for dest, path in measured.items():
        require(path.resolve() == path and path.is_file() and path.stat().st_size, f"Missing or linked {dest}")
        shutil.copyfile(path, folder / dest)
    (folder / "prepare.ys").write_text(FRONTEND.format(top=name))
    container(folder, tools, ["timeout 60 yosys -Q -T -s prepare.ys > prepare.log 2>&1"])
    ports, labels, probes, nets = circuits(folder, name, PARTS if case == "guided-7" else None)
    scripts, commands = instructions(name, nets)
    for tag, logic in nets.items():
        benchmark.write(folder / f"{tag}-logic.json", logic)
    for filename, text in scripts.items():
        (folder / filename).write_text(text)
    container(folder, tools, commands)
    inspect(folder, name, ports, probes)
    require(all(benchmark.sha(path) == benchmark.sha(folder / dest) for dest, path in measured.items()),
            "The measured files changed")
    return outcome(folder, name, ports, labels, probes, round(time.monotonic() - start, 3))


def outcome(folder, name, ports, labels, probes, seconds):
    return dict(name=name, state_bits=len(labels), register_order=labels, compared_bits=sum(
        width for direction, width in ports.values() if direction == "output"),
        solver="ABC cec" if name == "mul16" else "Yosys SAT", equivalent=True, counterexamples=2,
        probes=probes, files={p.name: benchmark.sha(p) for p in sorted(folder.iterdir())},
        seconds=seconds)


def comparable(data):
    """Compare the exact designs, cells, logic, decisions and tool image. Timings and log dates may vary."""
    require(data["state"] == "passed" and set(data["designs"]) == set(CASES), "Incomplete logic comparison")
    stable = ("design.v", "gates.v", "cells.lib", "rtl-logic.json", "gates-logic.json",
              "changed_output-logic.json", "changed_state-logic.json")
    cases = {k: {field: value for field, value in row.items() if field not in ("seconds", "files")}
             | {"inputs": {name: row["files"][name] for name in stable}}
             for k, row in data["designs"].items()}
    return context.digest([data["scripts"], data["tools"]["id"], cases])


def fingerprints():
    return {p.name: benchmark.sha(p) for p in (Path(__file__), Path(logic_step.__file__),
                                               Path(frame.__file__), Path(benchmark.__file__))}


def verify(root, reference):
    """Reconstruct the state cut and controls from saved Yosys JSON. Never run files from evidence."""
    root = root.resolve()
    require(root.is_dir() and not any(p.is_symlink() or not (p.is_dir() or p.is_file())
                                      for p in root.rglob("*")), "Use a directory without links or devices")
    path = root / "report.json"
    require((root / "SHA256SUMS").read_text() == benchmark.sha(path) + "  report.json\n",
            "Report checksum changed")
    data = json.loads(path.read_text())
    digest = comparable(data)
    tools = data["tools"]
    require(data["scripts"] == fingerprints() and reference["image"] in tools["digests"]
            and tools["platform"] == reference["platform"], "Different checks or toolchain")
    for case in CASES:
        row = data["designs"][case]
        name = "mul16" if case in ALTERNATIVES else case
        folder = root / case / "logic"
        measured = sources(root / case / "simulation", name, tools, case)
        require(all(benchmark.sha(path) == benchmark.sha(folder / dest) for dest, path in measured.items()),
                f"{case}: different simulation and comparison inputs")
        ports, labels, probes, nets = circuits(folder, name, PARTS if case == "guided-7" else None)
        scripts, _ = instructions(name, nets)
        scripts["prepare.ys"] = FRONTEND.format(top=name)
        for file, text in scripts.items():
            require((folder / file).read_text() == text, f"{case}: {file} changed")
        for tag, logic in nets.items():
            saved = json.loads((folder / f"{tag}-logic.json").read_text())
            require(context.digest(logic) == context.digest(saved), f"{case}: inconsistent {tag} logic")
        inspect(folder, name, ports, probes)
        seconds = row["seconds"]
        require(type(seconds) in (float, int) and math.isfinite(seconds) and seconds >= 0, "Invalid runtime")
        expected = outcome(folder, name, ports, labels, probes, seconds)
        require(context.digest(expected) == context.digest(row), f"{case}: different evidence or conclusion")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="new directory for local evidence")
    action.add_argument("--verify", type=Path, help="recheck saved results without invoking any design tools")
    parser.add_argument("--compare", type=Path, help="require the same netlists and conclusions as a previous run")
    args = parser.parse_args()
    errors = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError,
              subprocess.SubprocessError)
    try:
        ref = json.loads(benchmark.REFERENCE.read_text())
        benchmark.check_reference(ref, ["mul16"])
        previous = verify(args.compare, ref) if args.compare else None
        if args.verify:
            current = verify(args.verify, ref)
            require(previous is None or previous == current, "Different netlists, tools or conclusions")
            print("Checked six saved comparisons and twelve counterexamples. No solvers were run.")
            return 0
    except errors as err:
        parser.error(f"Cannot verify inputs or evidence ({err})")
    out = args.out.resolve()
    data = dict(state="incomplete", designs={})
    try:
        out.mkdir(parents=True, mode=0o700)
    except OSError as err:
        parser.error(f"Choose a fresh output directory ({err})")
    try:
        tools = benchmark.toolchain()
        require(ref["image"] in tools["digests"] and tools["platform"] == ref["platform"], "Use the reference image")
        data.update(tools=tools, scripts=fingerprints())
        for name in CASES:
            print(f"{name} · running the supplied circuit and both controls", flush=True)
            row = check(name, out, tools)
            data["designs"][name] = row
            benchmark.write(out / "report.json", data)
            print(f"Matched {row['state_bits']} state bits and checked {row['compared_bits']} bits. "
                  f"Both changes detected. {row['seconds']} s", flush=True)
        data["state"] = "passed"
        if previous:
            require(previous == comparable(data), "The netlists, tools or conclusions differ between runs")
            print("All six comparisons match the earlier run.")
    except errors as err:
        print(f"Logic check incomplete: {err}", file=sys.stderr)
        data["state"] = "incomplete"
        data["error"] = str(err)
    benchmark.write(out / "report.json", data)
    (out / "SHA256SUMS").write_text(benchmark.sha(out / "report.json") + "  report.json\n")
    return 0 if data["state"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
