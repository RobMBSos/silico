#!/usr/bin/env python3
"""Reproduce the two guided SKY130 experiments in isolated, network-free runs."""

import argparse
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import sys
import time
import tomllib
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import build, cli, context, provenance, trials, usage  # noqa: E402
from scripts import verify_ota  # noqa: E402

REFERENCE = ROOT / "docs/release/reference.json"
CHECKER_SHA = "0b46104d6e1c79287af490db034b54a8b372108659f0e6a1c5ff30d403ff1b95"
TASKS = ("mul16", "ota")
# Regression bands only. Never apply them to the task's pass/fail limits.
RELATIVE = 0.001
EXACT = {"tests_passed", "latency_cycles", "illegal_lines", "gate_area_um2",
         "gate_pass", "parasitic_caps", "clock_ns", "sample_pass_pct", *build.DIGITAL}
LAYOUT_BANDS = {"width_mm": 0.01, "height_mm": 0.01, "footprint_mm2": 0.02}
SLACK_NS = {"setup_ns": 0.25, "hold_ns": 0.025}
DECISIONS = ("baseline", "keep", "discard", "keep", "keep")
OTA_DECISIONS = ("baseline", "keep", "keep", "discard", "keep")
SEEDS = {"mul16_vectors": 20261208, "mul16_reset": 7, "ota_mismatch": list(range(101, 109))}
WORST = {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max}
# Where the evaluator finds each routed result in the final report of LibreLane.
SIGNOFF = {
    "drc_errors": "magic__drc_error__count",
    "klayout_errors": "klayout__drc_error__count",
    "lvs_errors": "design__lvs_error__count",
    "route_errors": "route__drc_errors",
    "antenna_errors": "route__antenna_violation__count",
    "slew_errors": "design__max_slew_violation__count",
    "fanout_errors": "design__max_fanout_violation__count",
    "cap_errors": "design__max_cap_violation__count",
    "setup_ns": "timing__setup__ws",
    "hold_ns": "timing__hold__ws",
}
PROBE = r"""
set -eo pipefail
printf 'open_pdks='; awk '$1=="open_pdks" {print $2}' /foss/pdks/sky130A/SOURCES
printf 'yosys='; yosys -V
printf 'sta='; sta -version
printf 'iverilog='; iverilog -V 2>/dev/null | sed -n '1p'
printf 'ngspice='; ngspice -v | sed -n '/ngspice-/ {p;q;}'
printf 'librelane='; librelane --version | sed -n '1p'
printf 'openroad='; openroad -version
"""


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, data):
    context.save(path, json.dumps(data, indent=2, allow_nan=False) + "\n")


def checksums(out):
    """Keep the rendered result and its metadata together. This detects drift, not authorship."""
    return "".join(f"{sha(out / name)}  {name}\n" for name in ("report.json", "report.md"))


def check_reports(out):
    if (out / "SHA256SUMS").read_text() != checksums(out):
        raise ValueError("The saved reports do not match SHA256SUMS")


def source_hashes(names):
    sources = [Path(__file__).resolve(), REFERENCE, ROOT / "pyproject.toml", ROOT / "uv.lock"]
    if "ota" in names:
        sources.append(Path(verify_ota.__file__).resolve())
    sources.extend(ROOT / "harness" / f"{m}.py" for m in ("cli", "trials", "build", "context", "usage", "provenance"))
    for name in names:
        tree = cli.load_task(name)["dir"]
        sources.extend(tree / f for f in context.inputs(tree))
    return {p.relative_to(ROOT).as_posix(): sha(p) for p in sources}


def check_manifest(root):
    """Check all distributed files, including the evaluator. Allow new, unrelated local files."""
    manifest = root / "MANIFEST.sha256"
    if not manifest.exists() and not manifest.is_symlink():
        return  # A development checkout has no public archive manifest.
    if manifest.resolve() != manifest or not manifest.is_file():
        raise ValueError("Invalid source manifest")
    listed = set()
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        path = root / name
        if (not re.fullmatch("[0-9a-f]{64}", digest) or not name or name in listed
                or name == manifest.name or "\\" in name or ":" in name or ".." in Path(name).parts
                or Path(name).is_absolute() or Path(name).as_posix() != name
                or path.resolve() != path or not path.is_file() or sha(path) != digest):
            raise ValueError(f"Invalid source manifest or changed source file: {name}")
        listed.add(name)
    if "scripts/source-files.txt" not in listed:
        raise ValueError("Incomplete source manifest")
    selection = (root / "scripts/source-files.txt").read_text(encoding="utf-8")
    if listed != {"sbom.cdx.json", *(s[2:] for s in selection.splitlines() if s.startswith("+ "))}:
        raise ValueError("Source manifest does not cover the public file list")


def check_reference(reference, names, *, strict=True):
    """Always pin task files. A strict comparison also needs an intact source archive."""
    if strict:
        check_manifest(ROOT)
    for name in names:
        inputs = context.inputs(cli.load_task(name)["dir"])
        if reference["task_inputs"].get(name) != context.digest(inputs):
            raise ValueError(f"{name}: task inputs differ from the reference")


def docker(*args):
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=60, check=True
    ).stdout.strip()


def toolchain():
    try:
        info = json.loads(docker("image", "inspect", cli.IMAGE))[0]
        fingerprint = info["Id"]
        text = docker(
            "run", "--pull=never", "--rm", "--network", "none",
            "--entrypoint", "/bin/bash", fingerprint, "-lc", PROBE,
        )
        tools = {}
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key in {"open_pdks", "yosys", "sta", "iverilog", "ngspice", "librelane", "openroad"} and value.strip():
                tools[key] = value.strip()
        if len(tools) != 7:
            raise ValueError(f"Incomplete toolchain fingerprint: {sorted(tools)}")
        resources = docker("info", "--format", "{{.NCPU}} {{.MemTotal}}").split()
        return dict(
            tag=cli.IMAGE, id=fingerprint, digests=info.get("RepoDigests") or [],
            platform=info["Os"] + "/" + info["Architecture"], versions=tools,
            docker=docker("version", "--format", "{{.Server.Version}}"),
            image_bytes=info["Size"], docker_cpus=int(resources[0]), docker_memory_bytes=int(resources[1]),
            trial_cpus=4, trial_memory_gib=8,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(
            f"Cannot inspect or run {cli.IMAGE}. Start Docker and check the full "
            "chip tools image with bash scripts/start.sh --check. No download attempted."
        ) from exc


def differences(expected, actual, path="metrics"):
    """All reference fields must still exist. Fail on non-numeric substitutes."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return [f"{path} missing or invalid"]
        return [
            issue for key, value in expected.items()
            for issue in differences(value, actual.get(key), f"{path}.{key}")
        ]
    if isinstance(expected, (list, str)):
        # ADC codes and their transition voltages are discrete. Reject booleans and floats, too.
        return [] if json.dumps(actual) == json.dumps(expected) else [f"{path} changed"]
    key = path.split(".")[-1]
    if type(actual) not in (float, int) or not abs(actual) <= sys.float_info.max:
        return [f"{path} missing or invalid"]
    if key in EXACT:
        same = actual == expected
    else:
        same = math.isclose(actual, expected, rel_tol=LAYOUT_BANDS.get(key, RELATIVE),
                            abs_tol=SLACK_NS.get(key, 0))
    if same:
        return []
    return [f"{path}: expected {expected}, got {actual}"]


def verify_archive(path, result):
    """Read back the bytes a user would receive. Reject missing or extra entries."""
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        names = archive.namelist()
        hashes = manifest["hashes"]
        task = manifest["task"]
        inputs = context.inputs(path.parent / "task")
        expected_names = {"README.txt", "manifest.json", *("task/" + file for file in inputs)}
        expected_names.update("results/" + file for file in build.OUTPUTS[task] if file != "violations.tsv")
        if (len(names) != len(set(names)) or set(names) != set(hashes) | {"manifest.json"}
                or set(names) != expected_names or manifest["image_id"] != result["image_id"]
                or manifest["run_id"] != result["run_id"] or context.digest(inputs) != result["snapshot"]
                or manifest["passed"] is not True or manifest["state"] != "Passed"
                or manifest["metrics"] != result["metrics"]
                or manifest["snapshot"] != result["snapshot"]):
            raise ValueError("Incomplete or inconsistent verified layout archive")
        for name, digest in hashes.items():
            member = archive.getinfo(name)
            if not 0 < member.file_size <= 100_000_000:
                raise ValueError(f"Incorrect archive size for {name}")
            content = archive.read(name)
            if hashlib.sha256(content).hexdigest() != digest:
                raise ValueError(f"Incorrect archive hash for {name}")
            if name.startswith("task/") and content != inputs[name[5:]].encode():
                raise ValueError(f"Incorrect source in archive: {name}")
            if name.startswith("results/") and sha(path.parent / "runs" / task / result["run_id"] / name[8:]) != digest:
                raise ValueError(f"Incorrect output in archive: {name}")
        gds = [n for n in names if n.startswith("results/") and n.endswith(".gds")]
        if len(gds) != 1 or archive.getinfo(gds[0]).file_size < 100:
            raise ValueError("Missing GDSII")
        return dict(sha256=sha(path), checked_files=len(hashes), gds_sha256=hashes[gds[0]])


def measure(name, files, folder, image):
    context.materialize(files, folder / "task")
    spec = tomllib.loads(files["task.toml"])
    task = dict(spec, name=name, dir=folder / "task", image_id=image["id"])
    result = cli.evaluate(task, runs=folder / "runs")
    raw = folder / "runs" / name / result["run_id"]
    result.pop("log_tail", None)  # Keep full logs local, out of the shareable summary.
    result["snapshot"] = context.digest(files)
    result["evidence"] = {file: sha(raw / file) for file in raw_files(name, spec) if (raw / file).is_file()}
    write(folder / "result.json", result)
    return result, raw


def arithmetic(out, image, source, latency, checker_path):
    """Use a separate two-state simulator and a C++ arithmetic oracle on the selected RTL."""
    if type(latency) is not int or not 0 <= latency <= 8:
        raise ValueError("Invalid pipeline latency.")
    folder = out / "arithmetic"
    folder.mkdir()
    checker = checker_path.read_bytes()
    if hashlib.sha256(checker).hexdigest() != CHECKER_SHA:
        raise ValueError("check.cpp is not the recorded checker. Restore examples/proposals.")
    (folder / "check.cpp").write_bytes(checker)
    (folder / "mul16.v").write_text(source)
    recipe = (
        "set -eo pipefail; cd /tmp; verilator --version; "
        "verilator --cc --exe --build -j 2 --top-module mul16 "
        "-CFLAGS -O3 /inputs/mul16.v /inputs/check.cpp && "
        f"obj_dir/Vmul16 {latency}"
    )
    profile, command = usage.wrap("arithmetic", "timeout 1800 /bin/bash -c '" + recipe + "'")
    start = time.monotonic()
    output = subprocess.run(
        ["docker", "run", "--pull=never", "--rm", "--network", "none",
         "--cpus=2", "--memory=4g", "-v", f"{folder}:/inputs:ro",
         *profile, "--entrypoint", "/bin/bash", image, "-lc", command],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1860,
    )
    (folder / "log.txt").write_text(output.stdout)
    passed = output.returncode == 0 and output.stdout.splitlines()[-1:] == [f"PASS 4294967296 pairs, latency {latency}"]
    result = dict(passed=passed, latency_cycles=latency, pairs=2**32 if passed else None,
                  seconds=round(time.monotonic() - start, 1), source=sha(folder / "mul16.v"), recipe=recipe,
                  checker=hashlib.sha256(checker).hexdigest(), log=sha(folder / "log.txt"), image_id=image,
                  verilator=next((s for s in output.stdout.splitlines() if s.startswith("Verilator ")), None))
    write(folder / "result.json", result)
    return result


def check_arithmetic(folder, result, image, source_hash, latency):
    """Verify the two-state run using the checker, selected RTL and final line of the saved log."""
    data = json.loads((folder / "result.json").read_text())
    log = folder / "log.txt"
    if (result != data or data["passed"] is not True or data["pairs"] != 2**32
            or type(data["latency_cycles"]) is not int or data["latency_cycles"] != latency
            or data["image_id"] != image or data["log"] != sha(log)
            or data["source"] != source_hash or sha(folder / "mul16.v") != source_hash
            or data["checker"] != CHECKER_SHA or sha(folder / "check.cpp") != CHECKER_SHA
            or log.read_text().splitlines()[-1:] != [f"PASS 4294967296 pairs, latency {latency}"]):
        raise ValueError("Incomplete arithmetic sweep")


def check_ota_rows(rows, keys, rules):
    """Recompute the current-based FOM and apply the circuit limits to each raw row."""
    if not isinstance(rows, dict) or set(rows) != set(keys):
        return False
    for row in rows.values():
        if not isinstance(row, dict) or not all(
            type(row.get(k)) in (int, float) and abs(row[k]) <= sys.float_info.max
            for k in (*WORST, "output_v", "vdd_ua", "input_ua", "bias_v")
        ):
            return False
        current = row["vdd_ua"] + row["input_ua"]
        power = 1.8 * row["vdd_ua"] + 0.9 * row["input_ua"]
        if (not 0 <= row["bias_v"] <= 1.8 or row["input_ua"] < 0 or row["vdd_ua"] <= 0
                or not math.isclose(row["power_uw"], power, rel_tol=1e-9)
                or not math.isclose(row["fom"], 2000 * row["ugb_mhz"] / current, rel_tol=1e-9)):
            return False
        if any(not c.get("min", -math.inf) <= row[c["metric"]] <= c.get("max", math.inf)
               for c in rules if c["metric"] in WORST):
            return False
    return True


def check_layout(name, measurements, reference, trial=4):
    target = reference["ota_comparisons"][str(trial)] if name == "ota" and trial != 4 else reference["layout"][name]
    issues = differences(target, measurements, f"{name} trial {trial} layout")
    if name == "ota":
        schematic = reference[name][trial]["metrics"]
        corners = measurements.get("corners", {})
        rules = cli.load_task(name)["constraints"]
        if not check_ota_rows(corners, schematic["corners"], rules):
            issues.append("ota layout: invalid corner data or failed limit")
        elif any(pick(row[k] for row in corners.values()) != measurements.get(k)
                 for k, pick in WORST.items()):
            issues.append("ota layout: reported worst case does not match the extracted corners")
        for k, expected in schematic.items():
            if k not in ("illegal_lines", "gate_area_um2"):
                issues.extend(differences(expected, measurements.get("pre_layout", {}).get(k), f"pre_layout.{k}"))
        mismatch = measurements.get("mismatch")
        samples = mismatch.get("samples") if isinstance(mismatch, dict) else None
        if (not check_ota_rows(samples, map(str, SEEDS["ota_mismatch"]), rules)
                or len({row["output_v"] for row in samples.values()}) < 2
                or mismatch.get("count") != 8 or mismatch.get("passed") != 8
                or measurements.get("sample_pass_pct") != 100):
            issues.append("ota layout: the eight fixed mismatch samples did not all pass")
        adc = measurements.get("adc")
        codes = adc.get("codes") if isinstance(adc, dict) else None
        if (not isinstance(codes, list) or len(codes) != 161 or any(type(c) is not int for c in codes)
                or sorted(set(codes)) != list(range(8)) or sorted(codes) != codes
                or adc.get("transitions_mv") != [820 + codes.index(n) for n in range(1, 8)]):
            issues.append("ota layout: missing or invalid ADC transfer curve")
    return issues


def layout(name, files, folder, image):
    config = build.config_for(files["task.toml"], name, {"clock": 20, "samples": 8})
    files = dict(files, **{"task.toml": config})
    result, raw = measure(name, files, folder, image)
    if result["passed"]:
        info = dict(result, state="Passed", task=name, image=image["id"],
                    clock=20 if name == "mul16" else None,
                    **provenance.describe(image.get("tag"), image.get("platform"), image["digests"]))
        build.package(folder, raw, info)
        result["archive"] = verify_archive(folder / "verified.zip", result)
    return result


def sequence(name, folder, image, reference, physical, all_ota_layouts=False):
    task = cli.load_task(name)
    original = context.inputs(task["dir"])
    if context.digest(original["task.toml"]) != reference["task_toml"][name]:
        raise ValueError(f"{name}: task configuration differs from the reference")
    files = original.copy()
    decisions = DECISIONS if name == "mul16" else OTA_DECISIONS
    rows, issues = [], []
    selected = None
    for i, decision in enumerate(decisions):
        step = folder / f"trial-{i}"
        if i:
            # Just like Studio, start each proposal from the last retained design.
            context.materialize(files, step / "proposal")
            trials.propose(step / "proposal", i - 1)
            candidate = context.inputs(step / "proposal")
        else:
            candidate = original
        design = context.digest({k: v for k, v in candidate.items() if k.startswith("design/")})
        expected = reference[name][i]
        if design != expected["design"]:
            raise ValueError(f"{name} trial {i}: design differs from the reference")
        result, _ = measure(name, candidate, step, image)
        status = "baseline" if not i else "keep" if result["rank"] > rows[selected]["rank"] else "discard"
        if status != "discard":
            selected, files = i, candidate
        result.update(status=status, design=design)
        rows.append(result)
        if not result["passed"] or status != decision:
            issues.append(f"{name} trial {i}: expected a passing {decision}, got {status} {result['failed']}")
        issues.extend(differences(expected["metrics"], result["metrics"], f"{name} trial {i}"))
        print(f"  {name} {i}  {status:8} {result['score']}  {result['duration_s']}s", flush=True)
    data = dict(task=name, pdk=task["pdk"], objective=task["objective"],
                constraints=task["constraints"], trials=rows, selected=selected, issues=issues,
                evaluator=context.digest({k: v for k, v in original.items() if not k.startswith("design/")}))
    if physical and not issues:
        # Select on schematic results only. Compare the others without changing which one won.
        if name == "ota" and all_ota_layouts:
            data["comparisons"] = {}
            for i in range(selected):
                print(f"  ota extracting comparison {i}", flush=True)
                other = context.inputs(folder / f"trial-{i}" / "task")
                made = layout(name, other, folder / f"layout-{i}", image)
                data["comparisons"][str(i)] = made
                if made["passed"]:
                    issues.extend(check_layout(name, made["metrics"], reference, i))
                else:
                    issues.append(f"ota layout {i}: {made['failed']}")
        print(f"  {name} building trial {selected} and checking the ZIP", flush=True)
        data["layout"] = layout(name, files, folder / "layout", image)
        if not data["layout"]["passed"]:
            issues.append(f"{name} layout: {data['layout']['failed']}")
        else:
            issues.extend(check_layout(name, data["layout"]["metrics"], reference))
    return data


def raw_files(name, spec):
    yield "log.txt"
    yield "metrics.json"
    if name == "popcount32":
        yield from ("netlist.v", "cells.lib", "yosys.log", "sta.tcl", "mapped.json", "step.json", "obligation.v",
                    "word.aig", "proof.log", "reduced.aig")
    if name == "ota":
        yield from verify_ota.required_files("implementation" in spec)
    if name == "mul16":
        yield "yosys.log"
        yield "netlist.v"
        if spec.get("implementation", {}).get("layout"):
            yield "layout.json"
            yield from (path for path in build.OUTPUTS["mul16"] if path != "metrics.json")


def check_multiplier(metrics):
    """ADP is computed from the exact rounded terms stored by the evaluator."""
    if (any(type(metrics.get(k)) not in (int, float) or not math.isfinite(metrics[k]) or metrics[k] <= 0
            for k in ("area_um2", "tmin_ns", "adp"))
            or type(metrics.get("latency_cycles")) is not int or not 1 <= metrics["latency_cycles"] <= 8
            or type(metrics.get("tests_passed")) is not int or metrics["tests_passed"] != 1
            or metrics["adp"] != round(metrics["area_um2"] * metrics["tmin_ns"] / 1000, 4)):
        raise ValueError("Invalid multiplier measurements or area-delay product")


def check_multiplier_logs(raw, metrics, clock=None):
    check_multiplier(metrics)
    log = (raw / "log.txt").read_text(errors="replace")
    cycles = re.findall(r"^METRIC latency_cycles (\d+)$", log, re.M)
    slack = re.findall(r"^METRIC wns (-?[0-9.eE+-]+)$", log, re.M)
    area = re.findall(r"Chip area for .*?:\s*(\S+)", (raw / "yosys.log").read_text(errors="replace"))
    latency = str(metrics["latency_cycles"])
    if (log.splitlines().count("TB PASS") != 2 or "TB FAIL" in log
            or cycles != [latency] * 2 or len(slack) != 1 or not area
            or round(20 - float(slack[0]), 4) != metrics["tmin_ns"]
            or round(float(area[-1]), 2) != metrics["area_um2"]):
        raise ValueError(f"{raw.name}: logs do not support the metrics")
    if clock is not None:
        gate = (raw / "gate.log").read_text()
        if (json.loads((raw / "layout.json").read_text()).get("CLOCK_PERIOD") != clock
                or metrics.get("clock_ns") != clock or metrics.get("gate_pass") != 1
                or gate.splitlines().count("TB PASS") != 1 or "TB FAIL" in gate or "ERROR:" in gate
                or re.findall(r"^METRIC latency_cycles (-?\d+)$", gate, re.M) != [latency]):
            raise ValueError(f"{raw.name}: missing or inconsistent routed simulation or layout clock")
        check_physical(raw, metrics, log)


def check_physical(raw, metrics, log):
    """Read the layout tool's report and DEF directly, including runs rejected for timing or slew."""
    final = raw / build.FINAL
    report = json.loads((final / "metrics.json").read_text())
    for key, source in SIGNOFF.items():
        value = report[source]
        if (type(value) is not type(metrics[key]) or value != metrics[key]
                or (key.endswith("_errors") and (type(value) is not int or value < 0))
                or type(value) not in (int, float) or not math.isfinite(value)):
            raise ValueError(f"{raw.name}: the final layout report has other results for {key}")
    outline = (final / "def/mul16.def").read_text()
    box = re.findall(r"^DIEAREA \( 0 0 \) \( (\d+) (\d+) \) ;", outline, re.M)
    if re.findall(r"^UNITS DISTANCE MICRONS (\d+) ;", outline, re.M) != ["1000"] or len(box) != 1:
        raise ValueError(f"{raw.name}: no layout outline")
    width, height = map(int, box[0])
    sizes = [metrics[k] for k in ("width_mm", "height_mm", "footprint_mm2")]
    if min(width, height) <= 0 or sizes != [width / 10**6, height / 10**6, width * height / 10**12]:
        raise ValueError(f"{raw.name}: the layout outline has another size")
    # The only expected flow stop is a known setup failure in the negative controls.
    _, stopped, detail = log.partition("deferred errors were encountered:")
    causes = re.findall(r"(\w[\w ]*) violations found", detail)
    if (type(metrics["flow_errors"]) is not int or metrics["flow_errors"] != int(bool(stopped))
            or causes != ["Setup"] * bool(stopped) or stopped and metrics["setup_ns"] >= 0):
        raise ValueError(f"{raw.name}: the layout flow stopped for another reason")


def rejudge(folder, name, files, result, image):
    """Rejudge the raw output against the shipped evaluator inputs without running any code from the report."""
    run_id = result["run_id"]
    if not re.fullmatch(cli.RUN_ID_PATTERN, run_id):
        raise ValueError("Invalid run ID")
    raw = folder / "runs" / name / run_id
    expected = json.loads((folder / "result.json").read_text())
    saved = {k: v for k, v in result.items() if k not in ("status", "design", "archive")}
    if (expected != saved or result["snapshot"] != context.digest(files)
            or context.inputs(folder / "task") != files or result["image_id"] != image):
        raise ValueError(f"{name} {run_id}: inputs or result changed")
    spec = tomllib.loads(files["task.toml"])
    if set(result["evidence"]) != set(raw_files(name, spec)):
        raise ValueError(f"{name} {run_id}: incomplete or unexpected evidence")
    for file in raw_files(name, spec):
        path = raw / file
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"{name} {run_id}: {file} is missing or a link")
        if sha(path) != result["evidence"][file]:
            raise ValueError(f"{name} {run_id}: {file} changed")
    measured = json.loads((raw / "metrics.json").read_text())
    judged = cli.judge(spec, measured)
    if result["metrics"] != measured or any(result[k] != v for k, v in judged.items()):
        raise ValueError(f"{name} {run_id}: raw output does not substantiate the reported result")
    if name == "mul16":
        check_multiplier_logs(raw, measured, spec.get("implementation", {}).get("clock"))
    return judged, measured, spec


def verify_result(folder, name, files, result, image):
    judged, measured, spec = rejudge(folder, name, files, result, image)
    run_id = result["run_id"]
    if not judged["passed"]:
        raise ValueError(f"{name} {run_id}: raw output does not substantiate the reported result")
    if name == "ota":
        verify_ota.check_evidence(folder / "runs" / name / run_id, measured, files, "implementation" in spec)
        for values in [measured] + ([measured["pre_layout"]] if "implementation" in spec else []):
            corners = values["corners"]
            if (not check_ota_rows(corners, ("tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125"), spec["constraints"])
                    or any(pick(row[k] for row in corners.values()) != values.get(k)
                           for k, pick in WORST.items())):
                raise ValueError(f"{name} {run_id}: invalid current, power, FOM or corner measurements")


def verify(out, data, reference):
    """Check all run identities, measurements, selection decisions and export bytes."""
    tasks, repeats = data["tasks"], data["repetitions"]
    if (tasks not in ([TASKS[0]], [TASKS[1]], list(TASKS)) or type(repeats) is not int or not 1 <= repeats <= 10
            or type(data["all_ota_layouts"]) is not bool or data["all_ota_layouts"] and ("ota" not in tasks or not data["layout"])
            or type(data["layout"]) is not bool or data["issues"] or data["model_calls"] != 0
            or data["source_sha256"] != source_hashes(tasks)):
        raise ValueError("Invalid settings, reported issues or changed benchmark sources")
    check_reference(reference, tasks, strict=data["require_reference"])
    chain = data["toolchain"]
    if (data["schema"] != 1 or data["silico"] != cli.VERSION
            or data["seeds"] != SEEDS or data["relative_tolerance"] != RELATIVE
            or data["exact_fields"] != sorted(EXACT) or data["layout_relative_tolerance"] != LAYOUT_BANDS
            or data["absolute_slack_ns"] != SLACK_NS or not re.fullmatch("sha256:[0-9a-f]{64}", chain["id"])
            or data["reference_digest_present"] is not (reference["image"] in chain["digests"])
            or data["reference_platform"] is not (reference["platform"] == chain["platform"])
            or type(data["require_reference"]) is not bool
            or data["require_reference"] and not (data["reference_digest_present"] and data["reference_platform"])):
        raise ValueError("Inconsistent benchmark settings or image reference")
    expected = [(i, name) for i in range(1, repeats + 1) for name in tasks]
    if [(r["repeat"], r["task"]) for r in data["runs"]] != expected:
        raise ValueError("Incomplete benchmark runs")
    for run in data["runs"]:
        name, rows = run["task"], run["trials"]
        folder = out / f"run-{run['repeat']}" / name
        task = cli.load_task(name)
        origin = context.inputs(task["dir"])
        if (any(run[field] != task[field] for field in ("pdk", "objective", "constraints"))
                or run["evaluator"] != context.digest({k: v for k, v in origin.items() if not k.startswith("design/")})
                or context.digest(origin["task.toml"]) != reference["task_toml"][name]):
            raise ValueError(f"{name}: task or evaluator differs")
        choices = DECISIONS if name == "mul16" else OTA_DECISIONS
        if len(rows) != len(choices) or run["issues"] or ("layout" in run) != data["layout"]:
            raise ValueError(f"{name}: incomplete experiment")
        selected = 0
        for i, row in enumerate(rows):
            step = folder / f"trial-{i}"
            files = context.inputs(step / "task")
            design = {k: v for k, v in files.items() if k.startswith("design/")}
            target = reference[name][i]
            if (context.digest(design) != target["design"] or row["design"] != target["design"]
                    or files != {**origin, **design} or differences(target["metrics"], row["metrics"])):
                raise ValueError(f"{name} trial {i}: inputs or measurements differ")
            verify_result(step, name, files, row, data["toolchain"]["id"])
            status = "baseline" if not i else "keep" if row["rank"] > rows[selected]["rank"] else "discard"
            if row["status"] != status or status != choices[i]:
                raise ValueError(f"{name} trial {i}: incorrect selection decision")
            if status == "keep":
                selected = i
        if run["selected"] != selected:
            raise ValueError(f"{name}: winner does not match the scores")
        compare = name == "ota" and data["all_ota_layouts"]
        if compare != ("comparisons" in run) or compare and (
                not isinstance(run["comparisons"], dict) or set(run["comparisons"]) != set(reference["ota_comparisons"])):
            raise ValueError(f"{name}: wrong comparison layouts")
        if not data["layout"]:
            continue
        layouts = [(int(k), folder / f"layout-{k}", m) for k, m in run.get("comparisons", {}).items()]
        layouts.append((selected, folder / "layout", run["layout"]))
        for i, built, made in layouts:
            files = context.inputs(folder / f"trial-{i}" / "task")
            files["task.toml"] = build.config_for(files["task.toml"], name, {"clock": 20, "samples": 8})
            verify_result(built, name, files, made, data["toolchain"]["id"])
            if check_layout(name, made["metrics"], reference, i) or made["archive"] != verify_archive(built / "verified.zip", made):
                raise ValueError(f"{name} trial {i}: layout failed readback")


def summary(data):
    def show(value):
        return str(round(value, 4)) if type(value) is float else str(value)

    lines = ["# Silicø benchmark", "", f"**{data['state']}** · {data['duration_s']} s", "",
             "Simulated examples, no provider calls. Physical checks apply only where shown.", "",
             ("The reference image and platform were required." if data["require_reference"] else
              "Comparison only. Use `--require-reference` for the release check."), "",
             "| Run | Task | Baseline | Selected trial | Selected score | Layout |",
             "| --- | --- | ---: | ---: | ---: | --- |"]
    for row in data["runs"]:
        build_result = row.get("layout")
        label = "not run" if not build_result else ("checked" if build_result.get("archive") else "failed")
        trials_run, selected = row["trials"], row["selected"]
        lines.append(f"| {row['repeat']} | {row['task']} | {show(trials_run[0]['score'])} | {selected} | {show(trials_run[selected]['score'])} | {label} |")
    lines += ["", "Multiplier ADP is minimised. OTA figure of merit is maximised.", ""]
    for row in data["runs"]:
        start, end = [row["trials"][k].get("metrics") or {} for k in (0, row["selected"])]
        fields = (("latency_cycles", "cycles"), ("area_um2", "µm²"), ("tmin_ns", "ns pre-layout")) if row["task"] == "mul16" else (
            ("gain_db", "dB gain"), ("ugb_mhz", "MHz"), ("pm_deg", "° phase margin"), ("power_uw", "µW"))
        changes = [f"{show(start.get(k, '?'))} → {show(end.get(k, '?'))} {unit}" for k, unit in fields]
        lines.append(f"- Run {row['repeat']}, {row['task']} · " + " · ".join(changes))
        if row.get("comparisons") and not row["issues"] and row.get("layout"):
            lines += ["", "| OTA trial | Extracted FOM | Footprint, µm² | Gain, dB | Power, µW |",
                      "| --- | ---: | ---: | ---: | ---: |"]
            layouts = row["comparisons"] | {str(row["selected"]): row["layout"]}
            for i, item in sorted(layouts.items()):
                m = item["metrics"]
                label = " (selected before layout)" if int(i) == row["selected"] else ""
                lines.append(f"| {i}{label} | {m['fom']:.4f} | {m['footprint_mm2'] * 1e6:.1f} | "
                             f"{m['gain_db']:.4f} | {m['power_uw']:.4f} |")
            lines.append("")
    lines += ["", "Scores apply to these exact sources. See report.json for the raw measurements and limits.", ""]
    lines.extend("- " + issue for issue in data["issues"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="new directory for inputs, logs and reports")
    mode.add_argument("--verify", type=Path, help="check an existing benchmark directory offline, without Docker")
    parser.add_argument("--task", choices=TASKS, help="default: both")
    parser.add_argument("--repeat", type=int, default=1, choices=range(1, 11))
    parser.add_argument("--layout", action="store_true", help="also route or extract every winner")
    parser.add_argument("--all-ota-layouts", action="store_true",
                        help="include --layout and extract all five OTA designs, keeping the schematic selection")
    parser.add_argument("--require-reference", action="store_true",
                        help="also require the reference image, platform and intact archive manifest when present")
    args = parser.parse_args(argv)
    if args.all_ota_layouts:
        if args.task == "mul16":
            parser.error("--all-ota-layouts requires the ota task")
        args.layout = True
    if args.verify:
        if args.task or args.repeat != 1 or args.layout or args.require_reference:
            parser.error("--verify takes its settings from the saved report")
        try:
            out = args.verify.resolve()
            report = json.loads((out / "report.json").read_text())
            if report["state"] != "PASSED":
                raise ValueError("Only a completed passing report can be verified")
            verify(out, report, json.loads(REFERENCE.read_text()))
            check_reports(out)
            if (out / "report.md").read_text() != summary(report):
                raise ValueError("The written summary does not match the measurements")
        except (OSError, ValueError, TypeError, KeyError, AttributeError, zipfile.BadZipFile) as exc:
            print(f"Verification failed. {exc}", file=sys.stderr)
            return 1
        if not (report["reference_digest_present"] and report["reference_platform"]):
            print("Different image digest or platform. Only the measurements were compared.")
        print(f"Verified {len(report['runs'])} experiments, including saved decisions and raw output.")
        return 0
    out = args.out.resolve()
    if any(out.is_relative_to(ROOT / n) for n in ("harness", "tasks", "docs", "scripts", "tests", "examples", ".git")):
        parser.error("Use a new folder under runs/ or outside this project.")
    try:
        out.mkdir(mode=0o700, parents=True)
    except OSError as exc:
        parser.error(f"Cannot create fresh output directory: {exc}")
    start = time.monotonic()
    report = dict(
        schema=1, state="running", silico=cli.VERSION, started=datetime.now(UTC).isoformat(),
        host=dict(system=platform.system(), architecture=platform.machine(), python=platform.python_version()),
        tasks=[args.task] if args.task else list(TASKS), repetitions=args.repeat, layout=args.layout,
        all_ota_layouts=args.all_ota_layouts,
        model_calls=0, relative_tolerance=RELATIVE, exact_fields=sorted(EXACT),
        layout_relative_tolerance=LAYOUT_BANDS, absolute_slack_ns=SLACK_NS,
        seeds=SEEDS, require_reference=args.require_reference,
        runs=[], issues=[],
    )
    try:
        report["source_sha256"] = source_hashes(report["tasks"])
        reference = json.loads(REFERENCE.read_text())
        check_reference(reference, report["tasks"], strict=args.require_reference)
        image = report["toolchain"] = toolchain()
        report["reference_digest_present"] = reference["image"] in image["digests"]
        report["reference_platform"] = reference["platform"] == image["platform"]
        if not (report["reference_digest_present"] and report["reference_platform"]):
            if args.require_reference:
                raise ValueError("The installed image digest or platform differs from the reference")
            print("Different image digest or platform. Comparing measurements only.", flush=True)
        for i in range(1, args.repeat + 1):
            for name in report["tasks"]:
                run = sequence(name, out / f"run-{i}" / name, image, reference, args.layout, args.all_ota_layouts)
                report["runs"].append(dict(run, repeat=i))
                report["issues"].extend(run["issues"])
                write(out / "report.json", report)
        if not report["issues"]:
            verify(out, report, reference)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        report["issues"].append(str(exc))
    report["state"] = "FAILED" if report["issues"] else "PASSED"
    report["duration_s"] = round(time.monotonic() - start, 1)
    write(out / "report.json", report)
    context.save(out / "report.md", summary(report))
    context.save(out / "SHA256SUMS", checksums(out))
    print(report["state"], out / "report.md")
    for issue in report["issues"][:10]:
        print(issue, file=sys.stderr)
    return int(bool(report["issues"]))


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
