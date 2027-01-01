#!/usr/bin/env python3
"""Compare five one-cycle population counters. Optionally route every design at 20 ns."""

import argparse
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import build, cli, context, export_checks, exports, provenance, structures  # noqa: E402
from scripts import benchmark, check_logic, logic_step  # noqa: E402
from scripts.logic_step import require  # noqa: E402

NAME = "popcount32"
TASKS = (
    check_logic.STARTERS[NAME],
    "1ddf8da10d7b38a8236f6e55d5cbf61cf459276484d968feba80e5fdb2deff3d",
    "07be16b34e7b007b2b2a33b5b5d59e36dc29417cc2f9ee3ccf9ccc5b8eb0c38b",
    "12daa2c40964dec828c541820ff418fb7372783bc95cd1af8375681dc4973299",
    "da8d7adc75c577d63699d37634bb9105088c0b6b1cb13597ef1ff03a3a7f54d9",
)
# First measurement per design. Apply the same bands as the other release examples.
FIELDS = ("cells", "area_um2", "delay_ns", "adp", "footprint_mm2", "setup_ns", "hold_ns")
REFERENCE = (
    (177, 1614.05, 5.9596, 9.6191, .008175101025, 4.478649, 3.760275),
    (128, 1146.10, 2.4927, 2.8569, .005852626500, 9.352881, 3.986262),
    (89, 1076.03, 3.5297, 3.7981, .006747029625, 8.305632, 3.962250),
    (87, 998.46, 2.7256, 2.7214, .005416234500, 9.290989, 3.924882),
    (84, 1007.22, 2.5423, 2.5607, .004918282625, 11.086552, 4.031561),
)


def designs(layout):
    choices = (("Starter", None), *structures.TRIALS[NAME])
    for (label, generate), digest in zip(choices, TASKS, strict=True):
        files = check_logic.design(NAME, NAME)
        if generate:
            files["design/popcount32.v"] = generate()
        require(context.digest(files) == digest, "The reference counter changed")
        if layout:
            files["task.toml"] = build.config_for(files["task.toml"], NAME, {"clock": 20})
        yield label, files


def read_score(synthesis, script, log):
    """Recalculate the objective from cell mapping and the pre-layout timing estimate."""
    require(log.splitlines().count("TB PASS") == 2 and "TB FAIL" not in log and "ERROR:" not in log
            and log.splitlines().count(
                "All 2^32 words checked at the mapped gates. 6 state bits and the next word were free.") == 1,
            "Missing tests or all-word proof")
    require(re.findall(r"^create_clock .*$", script, re.M) == ["create_clock -name clk -period 20.0 [get_ports clk]"],
            "Expected one 20 ns clock")
    count, = re.findall(r"^\s*(\d+)\s+[0-9.eE+-]+\s+cells$", synthesis, re.M)
    area, = re.findall(r"Chip area for module '\\popcount32':\s*([0-9.]+)", synthesis)
    slack, = re.findall(r"^METRIC wns (-?[0-9.eE+-]+)$", log, re.M)
    cell_area, period = round(float(area), 2), round(20.0 - float(slack), 4)
    return dict(cells=int(count), area_um2=cell_area, delay_ns=period, adp=round(cell_area * period / 1000, 4))


def confirm(folder, files, result, tool_id, index, layout):
    benchmark.verify_result(folder, NAME, files, result, tool_id)
    raw = folder / "runs" / NAME / result["run_id"]
    metric = result["metrics"]
    score = read_score(*((raw / name).read_text() for name in ("yosys.log", "sta.tcl", "log.txt")))
    require(context.digest(score) == context.digest({key: metric[key] for key in score}),
            "Synthesis or timing disagrees with reported score")
    expected = dict(zip(FIELDS, REFERENCE[index], strict=True))
    issues = benchmark.differences(expected if layout else {key: expected[key] for key in score}, metric)
    require(not issues, ", ".join(issues))
    proof = {"results/" + key: (raw / key).read_bytes() for key in
             ("word.aig", "reduced.aig", "netlist.v", "obligation.v", "proof.log")}
    proof["task/eval/obligation.v"] = files["eval/obligation.v"].encode()
    logic_step.aiger_ports(raw / "word.aig", dict(a=("input", 32), next_word=("input", 32),
                                                 state=("input", 6), diff=("output", 1)))
    row = dict(snapshot=result["snapshot"], netlist=benchmark.sha(raw / "netlist.v"),
               metrics=metric, **export_checks.count_proof(proof))
    if layout:
        path = folder / "verified.zip"
        archive = benchmark.verify_archive(path, result)
        check = exports.verify(path, expected=archive["sha256"], rerun=raw)
        require(metric["clock_ns"] == 20 and check["checks"]["count_proof"]["words"] == 2**32,
                "Incomplete routed case")
        row.update(archive=archive["sha256"], gds_without_dates=check["gds_without_dates_sha256"])
    return row


def decision(score, best):
    if best is None:
        return "baseline"
    return "keep" if score < best else "discard"


def study(out, tools, layout, *, run=False):
    """Use the same sequence and checks for live measurements and for offline review."""
    best = None
    rows = []
    for i, (label, files) in enumerate(designs(layout)):
        folder = out / str(i)
        if run:
            print(f"{i} · {label}", flush=True)
            result, raw = benchmark.measure(NAME, files, folder, tools)
            require(result["passed"] is True, f"Design {i} failed. Inspect {raw}")
            if layout:
                info = dict(result, state="Passed", task=NAME, image=tools["id"], clock=20,
                            **provenance.describe(tools["tag"], tools["platform"], tools["digests"]))
                build.package(folder, raw, info)
        else:
            result = json.loads((folder / "result.json").read_text())
        row = confirm(folder, files, result, tools["id"], i, layout)
        score = row["metrics"]["adp"]
        row.update(label=label, decision=decision(score, best), result=benchmark.sha(folder / "result.json"))
        if row["decision"] != "discard":
            best = score
        rows.append(row)
        if run:
            print(f'{row["decision"]} · ADP {score} · all 2^32 words checked at the mapped gates', flush=True)
    require(tuple(r["decision"] for r in rows) == benchmark.DECISIONS, "Trial decisions changed")
    sources = [Path(__file__), *(Path(m.__file__) for m in
                                (check_logic, logic_step, export_checks, exports, structures))]
    hashes = {p.resolve().relative_to(ROOT).as_posix(): benchmark.sha(p) for p in sources}
    return dict(layout=layout, tools=tools, cases=rows, scripts=benchmark.source_hashes([NAME]) | hashes)


def check_tools(ref, tools):
    require(isinstance(tools["digests"], list) and ref["image"] in tools["digests"]
            and tools["platform"] == ref["platform"] and re.fullmatch(r"sha256:[0-9a-f]{64}", tools["id"]),
            "Use the reference image")


def check_tree(out):
    """The router writes two XML aliases of its intermediate DRC database."""
    alias = re.compile(rf"[0-4]/runs/popcount32/{cli.RUN_ID_PATTERN}/runs/full/"
                       r"[0-9]+-openroad-detailedrouting/(drt-run-0/)?popcount32\.drc\.xml")
    require(out.is_dir(), "Missing comparison folder")
    for path in out.rglob("*"):
        if path.is_symlink():
            target = path.with_suffix(".lyrdb")
            require(alias.fullmatch(path.relative_to(out).as_posix()) and str(path.readlink()) == target.name
                    and not target.is_symlink() and target.is_file(), "Unexpected link in the comparison")
        else:
            require(path.is_file() or path.is_dir(), "Use a comparison folder without devices")


def verify(out, ref):
    out = out.resolve()
    check_tree(out)
    path = out / "report.json"
    require((out / "SHA256SUMS").read_text() == benchmark.sha(path) + "  report.json\n", "Report checksum changed")
    saved = json.loads(path.read_text())
    check_tools(ref, saved["tools"])
    require(type(saved["layout"]) is bool, "Invalid layout setting")
    checked = study(out, saved["tools"], saved["layout"])
    require(context.digest(saved) == context.digest(checked), "Counter report disagrees with the trials")
    # Run IDs, ZIP dates and elapsed seconds are not design differences.
    for row in checked["cases"]:
        row.pop("result")
        row.pop("archive", None)
    return context.digest([checked["scripts"], checked["tools"]["id"], checked["cases"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="new directory for the results")
    action.add_argument("--verify", type=Path, help="check the saved evidence offline")
    parser.add_argument("--layout", action="store_true", help="route all five in addition to mapping them")
    parser.add_argument("--compare", type=Path, help="require the same measurements, mapped gates and geometry")
    args = parser.parse_args()
    if args.layout and args.verify:
        parser.error("--verify reads the layout setting from the evidence")
    try:
        benchmark.check_manifest(ROOT)
        ref = json.loads(benchmark.REFERENCE.read_text())
        previous = verify(args.compare, ref) if args.compare else None
        if args.out:
            tools = benchmark.toolchain()
            check_tools(ref, tools)
            out = args.out.resolve()
            out.mkdir(parents=True, mode=0o700)
            report = study(out, tools, args.layout, run=True)
            path = out / "report.json"
            benchmark.write(path, report)
            context.save(out / "SHA256SUMS", benchmark.sha(path) + "  report.json\n")
        current = verify(args.verify if args.verify else out, ref)
        if previous:
            require(previous == current, "Designs, measurements, geometry or tools changed")
            print("Matched the earlier run.")
        print("Checked the saved results for all five counters.")
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError,
            subprocess.SubprocessError, zipfile.BadZipFile) as error:
        parser.error(f"Cannot confirm the comparison ({error})")


if __name__ == "__main__":
    main()
