#!/usr/bin/env python3
"""Reproduce the two connected failures, then optionally retry with more optimization corners."""

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from examples.connected import timing
from examples.rtl import run as rtl
from harness import cli, context, export_checks, exports, verilog
from scripts import benchmark
from scripts.verify_routes import require, text

CASES = {"original": "tasks/digital/mul16/design/mul16.v", "registered-3": "examples/registered/3.v"}
RESULT = ["SILICO_RESULT PASS 4164/4164"]


def draft(label):
    """Use one unmodified core source twice. Keep the ports between stages internal."""
    return verilog.checked(dict(verilog.EMPTY, top="mul_pair", tb="pair_tb", clock="clk", mhz=50, kit="sky130A",
                                design=text(HERE / "pair.v") + "\n" + text(ROOT / CASES[label]),
                                bench=text(HERE / "tb.v"), expected_checks=4164))


def sources():
    files = [*CASES.values(), "examples/rtl/run.py", "harness/verilog.py", "harness/flows/verilog/run.py",
             "harness/export_checks.py", "harness/exports.py", "harness/rtl_evidence.py", "harness/rtl_views.py",
             "harness/places.py", "scripts/verify_routes.py", "scripts/interface_stress.py", "docs/release/reference.json"]
    files += ["examples/connected/" + name for name in ("run.py", "timing.py", "pair.v", "tb.v", "PROTOCOL.md")]
    return {name: benchmark.sha(ROOT / name) for name in files}


def read(path):
    return json.loads(text(path))


def primary(run):
    """If the optional repair won, use the retained initial attempt."""
    row = read(run / "layout/result.json")
    require("layout" in row, "No usable physical result. Inspect the retained run.")
    first = row.get("first_layout", row["layout"])
    which = "first" if row.get("chosen_attempt") == 2 else "full"
    return first, run / "layout/runs" / which


def check_settings(actual, reference):
    """Only placement and resizing corners may differ from the original run."""
    wanted = verilog.corner_settings(True)
    require(all(reference.get(k) is None for k in wanted) and actual == {**reference, **wanted},
            "The retry changed more than optimization corners")


def check_case(base, label, image, retry=None):
    home = base / label
    run, = verilog.runs(home)
    info = verilog.run_info(run)
    saved = draft(label)
    corners = retry is not None
    require(info["draft"] == saved == read(home / "draft.json") and info["image_id"] == image
            and info["job"] == verilog.job(saved) and info["mark"] == verilog.mark(saved)
            and info["optimize_corners"] is corners and read(run / "task/job.json") == verilog.layout_job(info["job"], corners)
            and info["layout"] is True and not verilog.historical(info), "Changed sources, recipe or settings")
    verilog.check_inputs(run, info)
    before = read(run / "result.json")
    layout = read(run / "layout/result.json")
    require(before == read(run / "task/before.json") and all(layout[k] == v for k, v in before.items())
            and verilog.verdict(before, info) in ("pass", "slow")
            and before["synthesis"]["flops"] == 66 and not before["synthesis"]["latches"]
            and before["simulation"]["lines"] == before["gates"]["lines"] == RESULT
            and before["gates"]["startup"] == {"0": "pass", "1": "pass"}, "Missing functional or synthesis proof")
    made, root = primary(run)
    resolved = read(root / "resolved.json")
    if corners:
        old, = verilog.runs(retry / label)
        _, baseline = primary(old)
        check_settings(resolved, read(baseline / "resolved.json"))
        require(before == read(old / "result.json") and made.get("optimizer") == verilog.corner_settings(True),
                "Different functional result or missing optimization evidence")
    else:
        require(all(resolved.get(k) is None for k in verilog.corner_settings(True)) and "optimizer" not in made,
                "Expected default optimization corners")
    final = root / "final"
    outputs = made["output_sha256"]
    require(made["gates"] == "pass" and made.get("gates_start") != "known" and made["gds_sha256"] == outputs["gds/mul_pair.gds"]
            and made["clock_buffer_spacing_um"] == 150, "Incomplete first layout")
    require({"metrics.json", "sdc/mul_pair.sdc", "nl/mul_pair.nl.v"} <= outputs.keys(), "Incomplete files")
    evidence = {}
    total = 0
    for name, digest in outputs.items():
        path = final / name
        require(path.resolve() == path and path.is_relative_to(final) and ".." not in path.parts
                and path.is_file() and path.stat().st_size < verilog.PART, "Changed physical output")
        total += path.stat().st_size
        require(total <= 256_000_000, "Oversized export")
        evidence[name] = path.read_bytes()
        require(hashlib.sha256(evidence[name]).hexdigest() == digest, "Changed physical output")
    gate_log = text(run / "log.txt").split("--- vvp -i -N /out/sim_layout\n")
    require(len(gate_log) >= 2 and gate_log[1].splitlines()[:1] == RESULT
            and verilog.layout_flow.routed_count(made) == 4164, "Missing routed gate simulation")
    # Even the expected failure must use the specified clock, circuit and
    # process. Allow real late paths here and check them against the report.
    export_checks.rtl_artifacts(evidence, info["job"], dict(layout, layout=made), clean=False)
    analysis = timing.analyze(final, text(run / "typical.lib"), text(home / "boundary.log"))
    errors = verilog.still_open(dict(layout, layout=made), info["job"], corners)
    measured = {key: made[key] for key in ("setup_ns", "hold_ns", "slew_errors", "power_w", "area_um2",
                                           "width_um", "height_um", "finished")}
    if not errors:
        proof = exports.verify(home / "layout.zip", rerun=run / "layout")
        # A different zlib may encode the same bytes differently.
        with zipfile.ZipFile(home / "layout.zip") as archive:
            require(exports.contents(archive) == verilog.export_files(home, run.name),
                    "The downloadable layout differs from the measured files")
        require(proof["checks"]["optimize_corners"] is corners and proof["image_id"] == image
                and proof["gds_sha256"] == made["gds_sha256"], "Layout archive does not describe the primary run")
    return dict(pre_layout_setup_ns=before["timing"]["slow"]["setup"], layout=measured, open=errors,
                accepted=not errors, automatic_retry=layout.get("repair"), analysis=analysis)


def report(base, image, retry=None):
    """The machine-readable report keeps every corner, failing pin and input hash."""
    cases = {label: check_case(base, label, image, retry) for label in CASES}
    files = {}
    for label in CASES:
        run, = verilog.runs(base / label)
        _, root = primary(run)
        paths = [base / label / "boundary.log", base / label / "draft.json", root / "resolved.json"]
        if cases[label]["accepted"]:
            paths.append(base / label / "layout.zip")
        paths.extend(run / name for name in ("info.json", "log.txt", "result.json", "typical.lib", "layout/result.json",
                                             "task/before.json", "task/design/design.v", "task/job.json", "task/run.py", "task/tb.v"))
        paths.extend(file for file in (root / "final").rglob("*") if file.is_file())
        for path in paths:
            require(path.resolve() == path, "Unexpected evidence path")
            files[path.relative_to(base).as_posix()] = benchmark.sha(path)
    return dict(silico=cli.VERSION, **inputs(image, retry), files=files, cases=cases)


def inputs(image, retry):
    return dict(sources=sources(), image_id=image, baseline_sha256=benchmark.sha(retry / "report.json") if retry else None)


def expected(data):
    """Require the reference failures as well as successful internal paths."""
    require(data["cases"].keys() == CASES.keys(), "Both connected layouts are required")
    for name, row in data["cases"].items():
        if data.get("baseline_sha256"):
            require(row["analysis"]["boundary_passed"] and row["accepted"] is True and not row["open"]
                    and row["automatic_retry"] is None and row["layout"]["slew_errors"] == 0
                    and row["layout"]["setup_ns"] > 0 and row["layout"]["hold_ns"] > 0,
                    f"{name}: corner retry differed from the reference, review report.json")
            continue
        # The flow counts the setup violations as well, so the same late paths also leave flow_errors open.
        require(row["analysis"]["boundary_passed"] and row["accepted"] is False
                and set(row["open"]) == {"setup_ns", "slew_errors", "flow_errors"}
                and row["analysis"]["worst"]["all"]["setup"]["from_type"] == "input"
                and row["layout"]["slew_errors"] == {"original": 2, "registered-3": 4}[name],
                f"{name}: result differs from the reference, review report.json")


def describe(data):
    for label, row in data["cases"].items():
        print(f"{label} · " + ("Accepted" if row["accepted"] else "Rejected · " + ", ".join(row["open"])))
        for key in ("all", "product", "valid"):
            result = row["analysis"]["worst"][key]
            print(f"  {key:8} setup {result['setup']['slack_ns']:+.6f} ns, hold {result['hold']['slack_ns']:+.6f} ns")


def execute(base, retry=None):
    require(not base.exists(), "Use a fresh output directory")
    chain = benchmark.toolchain()
    reference = read(benchmark.REFERENCE)
    require(reference["image"] in chain["digests"] and chain["platform"] == reference["platform"],
            "Install the reference image and platform in docs/release/REPRODUCIBILITY.md first")
    if retry:
        original = verify(retry)
        expected(original)
        require(original["image_id"] == chain["id"], "Different tool images")
    base.mkdir(mode=0o700, parents=True)
    context.save(base / "inputs.json", json.dumps(inputs(chain["id"], retry), indent=2))
    for label in CASES:
        print(label, flush=True)
        home = base / label
        home.mkdir()
        files = draft(label)
        before = rtl.build(home, files)
        # A negative pre-layout slack is one of the recorded outcomes to investigate.
        require(before.get("verdict") in ("pass", "slow") and before["result"]["gates"]["lines"] == RESULT
                and before.get("image_id") == chain["id"],
                "The two-block functional test did not complete as expected")
        result = rtl.build(home, files, layout=True, optimize_corners=retry is not None)
        run, = verilog.runs(home)
        if result.get("result", {}).get("layout") and not result["open"]:
            (home / "layout.zip").write_bytes(base64.b64decode(verilog.export(home, run.name), validate=True))
        _, root = primary(run)
        final = root / "final"
        ranks, _ = timing.partition(text(final / "nl/mul_pair.nl.v"), text(run / "typical.lib"))
        timing.replay(final, ranks, chain["id"], home / "boundary.log")
    data = report(base, chain["id"], retry)
    context.save(base / "report.json", json.dumps(data, indent=2, allow_nan=False))
    context.save(base / "SHA256SUMS", benchmark.sha(base / "report.json") + "  report.json\n")
    return data


def verify(base, retry=None):
    recorded = read(base / "report.json")
    require(text(base / "SHA256SUMS") == benchmark.sha(base / "report.json") + "  report.json\n",
            "The connected report changed")
    if retry:
        original = verify(retry)
        expected(original)
        require(original["image_id"] == recorded["image_id"], "Different tool images")
    require(read(base / "inputs.json") == inputs(recorded["image_id"], retry),
            "The inputs differ from the original run")
    require(report(base, recorded["image_id"], retry) == recorded, "Changed connected measurement or evidence")
    return recorded


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path, help="fresh folder for two new layouts")
    group.add_argument("--verify", type=Path, help="recheck existing results offline")
    parser.add_argument("--retry", type=Path, metavar="BASELINE", help="use slow and fast corners during routing and compare with this original run")
    args = parser.parse_args(argv)
    try:
        retry = args.retry.resolve() if args.retry else None
        if args.out:
            execute(args.out.resolve(), retry)
        data = verify((args.out or args.verify).resolve(), retry)
        describe(data)
        expected(data)
        if retry:
            print("Both retries passed with unchanged clock and final checks. See each layout.zip for the measured files.")
        else:
            print("Reproduced both rejections. Neither complete design meets the requested clock and electrical limits.")
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Unverified connected experiment. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
