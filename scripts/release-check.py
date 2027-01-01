#!/usr/bin/env python3
"""Run the four preview demonstrations with the installed reference image, or verify a saved run offline."""

import argparse
import json
import os
import platform
import re
import runpy
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import benchmark, check_installed, check_usage, controls, interface_stress, registered, verify_routes
from scripts.compare_release import compare_release
from scripts.verify_search import verify_search
from harness import cli, exports, installation, places, usage, verilog

ROOT = benchmark.ROOT
SEEDS = (0, 1, 2)
verify_sizing = runpy.run_path(str(ROOT / "scripts/compare-ota.py"))["verify_sizing"]
rtl = runpy.run_path(str(ROOT / "examples/rtl/run.py"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def steps(repeat, search):
    """Paths here are relative to the evidence directory. The negative control must exit exactly 1."""
    comparisons = ["--all-ota-layouts"] if search else []
    yield "guided", 0, ["scripts/benchmark.py", "--layout", *comparisons, "--repeat", str(repeat), "--require-reference", "--out", "guided"]
    for i in range(1, repeat + 1):
        for label, option, status in (("fault", "--wrong", 1), ("frame", "--layout", 0)):
            yield f"{label}-{i}", status, ["examples/rtl/run.py", option, "--home", f"rtl-{i}"]
        yield f"guard-{i}", 0, ["scripts/compare-search.py", "replay", "--out", f"guard-{i}"]
        yield f"recorded-{i}", 0, [
            "scripts/compare-search.py", "replay", "--recorded", "--exhaustive", "--layout", "--out", f"recorded-{i}"
        ]
    if search:
        yield "controls", 0, ["scripts/controls.py", "--layout", "--exhaustive", "--out", "controls"]
        yield "registered", 0, ["scripts/registered.py", "--out", "registered"]
        for seed in SEEDS:
            yield f"search-{seed}", 0, ["scripts/compare-search.py", "compare", "--seed", str(seed), "--out", f"search-{seed}"]
        yield "sizing", 0, ["scripts/compare-ota.py", "--workers", "1", "--out", "sizing"]


def source():
    """Identify the files used for the experiments, even outside a Git working tree."""
    inputs = benchmark.source_hashes(benchmark.TASKS)
    for name in ("examples", "harness/flows/verilog", "scripts", "harness"):
        base = ROOT / name
        paths = base.glob("*.py") if name == "harness" else base.rglob("*")
        for path in paths:
            if path.is_file() and path.suffix in {".v", ".py", ".cpp", ".json"} and "__pycache__" not in path.parts:
                inputs[path.relative_to(ROOT).as_posix()] = benchmark.sha(path)
    for name in ("program.md", "MANIFEST.sha256", "harness/frame-sample.json", "harness/sample-run.json"):
        if (ROOT / name).is_file():
            inputs[name] = benchmark.sha(ROOT / name)
    return inputs


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def evidence(out, folder=None):
    """Discard tool scratch paths. Cover the actual reports, logs, metrics, designs and exported files."""
    names = {"report.json", "results.json", "result.json", "metrics.json", "summary.json", "log.txt", "task.toml",
             "report.md", "REPORT.md", "SHA256SUMS", "layout.json", "gate.log", "yosys.log", "job.json",
             "draft.json", "info.json", "before.json", "run.py", "resolved.sdc", "test.log", "wave.vcd",
             "cells.lib", "typical.lib", "slow.lib", "drc.klayout.json", "magic.log", "lvs.log", "ota.gds"}
    saved = {}
    for path in (folder or out).rglob("*"):
        if path.parent == out and path.suffix != ".log":
            continue
        interface = path.is_relative_to(out / "interfaces") and (path.name == "inputs.sh" or path.suffix == ".log")
        config = path.parent.name == verify_routes.REPORTS.name and path.name == "config.json"
        profile = path.is_relative_to(out / "profiles") and path.suffix == ".json"
        layout = path.parent.parts[-2:] == ("final", "gds") and path.suffix == ".gds"
        if not (profile or config or interface or layout or path.name in names
                or path.suffix in {".zip", ".v", ".cpp", ".spice", ".spef", ".rpt"} or path.parent == out):
            continue
        if path.is_symlink() or path.resolve() != path or not path.is_file():
            raise ValueError(f"Unexpected link or missing evidence in {path.relative_to(out)}")
        saved[path.relative_to(out).as_posix()] = benchmark.sha(path)
    return dict(sorted(saved.items()))


def frame_sample(path, data):
    """Public placement and electrical data from the frame example, without logs or local paths."""
    final = path / "layout/runs/full/final"
    design, bench = path / "task/design/design.v", path / "task/tb.v"
    top = data["job"]["top"]
    drawing, netlist = final / f"def/{top}.def", final / f"nl/{top}.nl.v"
    mapping = places.sort(drawing.read_text(), netlist.read_text(), (path / "typical.lib").read_text())
    return dict(
        recorded=True, image=data["image_id"], job=data["job"],
        sources={"frame_guard.v": benchmark.sha(design), "frame_guard_tb.v": benchmark.sha(bench)},
        placement=mapping, before_power_w=data["first_layout"]["power_w"],
        layout={key: data["layout"][key] for key in ("power_w", "setup_ns", "hold_ns")},
    )


def verify_frame_sample(expected, measured):
    # Routed coordinates can change with scheduling. Check the named registers and reported measurements.
    for key in ("recorded", "image", "job", "sources"):
        require(expected[key] == measured[key], f"Different {key} for recorded layout")
    for key in ("before_power_w", "layout"):
        require(not benchmark.differences(expected[key], measured[key], key), f"Recorded {key} differs")
    def named(record):
        return {r["name"]: r["cells"] for r in record["placement"]["groups"] if r["kind"] == "register"}
    require(named(expected) == named(measured), "The recorded frame registers differ")


def frame_log(path, expected):
    """Compare Icarus commands and raw results with the prescribed sequence."""
    require(path.is_file() and path.resolve() == path, f"Missing frame transcript {path.name}")
    commands = []
    for block in re.split(r"^--- ", path.read_text(errors="replace"), flags=re.M)[1:]:
        cmd, _, text = block.partition("\n")
        if not cmd.startswith("vvp "):
            continue
        # The runner prints one newline after each tool's stdout.
        dump = "wave.vcd" if cmd == "vvp -i -N /out/sim" else None
        output = verilog.layout_flow.transcript(text.removesuffix("\n"), Path("/task/tb.v"), dump)
        if output == rtl["SUCCESS"]:
            outcome = "pass"
        else:
            lines = output.splitlines()
            require(lines[-1:] == [rtl["FAILURE"]] and all("SILICO_RESULT" not in s for s in lines[:-1]),
                    f"Unexpected simulator output for {cmd}")
            outcome = "fail"
            if cmd == "vvp -i -N /out/sim":
                require(lines[-2:] == [rtl["FAULT"], rtl["FAILURE"]] and sum(line.startswith("FAIL at ") for line in lines) == 10,
                        "Unexpected diagnostic count in the faulty frame transcript")
        commands.append((cmd, outcome))
    require(commands == [("vvp -i -N /out/" + name, status) for name, status in expected],
            f"Missing or changed simulator runs in {path.name}")


def frame_trials(events, last):
    require(type(events) is int and events >= 4, "Missing frame input activity")
    require(type(last) is int and 4 <= last <= events, "Invalid frame activity outside reset")
    positive = ["sim", "sim_gates", "sim_start0", "sim_start1", "sim_mixed17", "sim_mixed73",
                "sim_mixed211", "sim_output"]
    return ([(name, "pass") for name in positive]
            + [(f"sim_output +silico_flip={i}{delay}", "fail")
               for delay in ("", f" +silico_after={last // 4}") for i in range(19)])


def frame(folder, image, wrong):
    label = "frame_guard-wrong-sky130A" if wrong else "frame_guard-sky130A"
    home = folder / label
    data = read(home / "summary.json")
    require(data["state"] == "Done" and data["wrong"] is wrong and data["layout_requested"] is (not wrong)
            and data["image_id"] == image and data["accepted"] is (not wrong)
            and data.get("gates_start") is None and data["startup"] == (None if wrong else {"0": "pass", "1": "pass"}),
            f"{label} did not finish as requested")
    require(benchmark.sha(home / "frame_guard.zip") == data["archive"]["sha256"], f"{label} export changed")
    if wrong:
        require(data["verdict"] == "fails" and data["simulation"][-2:] == [rtl["FAULT"], rtl["FAILURE"]], "Expected 60 failed checks")
    path = verilog.one(home, data["run"])
    require(verilog.runs(home) == [path], "Unexpected runs in frame example")
    wave = path / "wave.vcd"
    require(wave.resolve() == wave and wave.is_file() and wave.stat().st_size > 0, "Missing frame waveform")
    info = verilog.run_info(path)
    job = path / "task/job.json"
    draft = rtl["draft"](wrong)
    require(info["draft"] == read(home / "draft.json") == draft and verilog.job(draft) == info["job"]
            and info["mark"] == verilog.mark(draft) and info["layout"] is not wrong
            and read(job) == dict(info["job"], layout=not wrong) and info["image_id"] == image
            and info["recipe_sha256"] == benchmark.sha(verilog.RECIPE / "run.py"), "Changed frame inputs or recipe")
    verilog.check_inputs(path, info)
    run = verilog.state(path)
    require(verilog.number(data["seconds"]) and data["seconds"] > 0, "Invalid frame duration")
    run["seconds"] = data["seconds"]
    require(all(data.get(k) == v for k, v in rtl["summary"](run).items()), "Changed frame measurements or summary")
    exported = verilog.export_files(home, data["run"])
    checked = rtl["check_export"]((home / "frame_guard.zip").read_bytes(), run, exported)
    require(checked == data["archive"], "Frame export metadata differs")
    if wrong:
        require(rtl["expected_fault"](run) and not (path / "layout").exists()
                and "synthesis" not in run["result"], "The known fault did not stop the run")
        frame_log(path / "log.txt", [("sim", "fail")])
        return "Known fault detected in 60 checks"
    made = data["layout"]
    before = read(path / "result.json")
    signals = ["in_ready", "out_valid", "out_last", *(f"{bus}[{i}]" for bus in ("out_data", "dropped") for i in range(8))]
    require(data.get("output_bits") == 19 and data.get("detected") == data.get("detected_later") == signals
            and data.get("reset_levels") == {"rst_n": 0} and data.get("width_check") == "checked"
            and data.get("mixed_startup") == {"17": "pass", "73": "pass", "211": "pass"},
            "The frame test must detect every output inversion and pass all three mixed starts")
    probes = before["gates"]["output_test"]
    require(all(t.get("reset") == "rst_n" for t in probes["trials"]), "Missing frame reset on a sampled bit")
    frame_log(path / "test.log", frame_trials(data["input_events"], probes["last_active"]["rst_n"]))
    frame_log(path / "log.txt", [("sim_layout", "pass")] * 2)
    require(before == read(path / "task/before.json") and all(run["result"].get(k) == v for k, v in before.items()),
            "The layout does not use this test result")
    require(data["verdict"] == data["gates"] == "pass" and not data["open"] and data["job"]["period_ns"] == 20
            and before["gates"].get("startup") == {"0": "pass", "1": "pass"}
            and data["simulation"] == before["gates"]["lines"] == [rtl["SUCCESS"]]
            and verilog.layout_flow.test_count(before) == verilog.layout_flow.routed_count(made) == data["testbench_checks"] == 671
            and rtl["accepted"](run, layout=True)
            and run["result"]["simulation"]["verdict"] == "pass"
            and verilog.layout_state(made, True) == "clean", "Frame checks incomplete")
    require(data["repair"] == "clock" and data["chosen_attempt"] == 2 and data["second_layout"] == made
            and data["first_layout"]["cap_errors"] == data["first_layout"]["fanout_errors"] == 1
            and data["first_layout"]["clock_buffer_spacing_um"] == 150 and made["clock_buffer_spacing_um"] == 50,
            "The frame example did not reproduce the clock repair")
    require(not benchmark.differences(dict(setup_ns=8.90377, hold_ns=0.10635, power_w=0.00190825,
                                           area_um2=25322.3), made), "Frame layout measurements changed")
    verify_frame_sample(read(ROOT / "harness/frame-sample.json"), frame_sample(path, data))
    return f"250 delivered, 419 dropped, 2 cleared by reset. Setup {made['setup_ns']:.3f} ns, hold {made['hold_ns']:.3f} ns"


def check_recording(recording, trials):
    """Compare the numbers and the keep/discard decisions a new user sees with a fresh run."""
    require(recording["recorded"] is True and recording["selection"]["task"] == "mul16"
            and recording["checkpoint"] == "Recorded" and len(recording["records"]) == len(benchmark.DECISIONS),
            "Incomplete multiplier recording")
    for i, (saved, run) in enumerate(zip(recording["records"], trials, strict=True)):
        require(saved["status"] == run["status"] and saved["passed"] is run["passed"]
                and saved["score"] == saved["metrics"]["adp"] and saved["failed"] == run["failed"]
                and set(saved["metrics"]) == set(run["metrics"])
                and not benchmark.differences(saved["metrics"], run["metrics"]),
                f"The Studio multiplier recording disagrees with trial {i}")


def inspect(out, label, directory, image):
    folder = out / directory
    if label == "guided":
        data = read(folder / "report.json")
        require(data["state"] == "PASSED" and data["require_reference"] is True and data["layout"] is True
                and data["tasks"] == list(benchmark.TASKS), "Both guided layouts and the reference image are required")
        benchmark.verify(folder, data, read(benchmark.REFERENCE))
        benchmark.check_reports(folder)
        recording = read(ROOT / "harness/sample-run.json")
        for experiment in data["runs"]:
            if experiment["task"] == "mul16":
                check_recording(recording, experiment["trials"])
        require((folder / "report.md").read_text() == benchmark.summary(data), "The guided summary changed")
        count = sum(1 + len(r.get("comparisons", {})) for r in data["runs"])
        return f"{len(data['runs'])} guided experiments and {count} verified layout archives"
    if label.startswith(("fault-", "frame-")):
        return frame(folder, image, label.startswith("fault-"))
    data = read(folder / "results.json")
    require(data["model_calls"] == 0, "Expected no model calls")
    if "toolchain" in data:
        guided = read(out / "guided/report.json")["toolchain"]
        for field in ("id", "versions", "platform"):
            require(data["toolchain"][field] == guided[field], f"Different {field} in {label}")
    if label == "controls":
        controls.verify(folder, data, image, True, True)
        require((folder / "REPORT.md").read_text() == controls.report(data), "The control summary changed")
        return "Reproduced source sensitivity and rejected the registered control for missing setup at 20 ns"
    if label == "registered":
        registered.verify_registered(folder, data, image)
        return "Same 33 registered outputs. Designs 1 and 2 failed layout. Design 3 passed all 2^32 products"
    if label == "sizing":
        verify_sizing(folder, data, image)
        return "Five sizing searches. Infeasible trials retained"
    if label.startswith("guard-"):
        require([r["status"] for r in data["trials"]] == ["keep", "violation"], "Testbench edit was not blocked")
    verify_search(folder, data, image, label)
    if label.startswith("guard-"):
        return "Kept design change and blocked testbench edit"
    if label.startswith("recorded-"):
        return "Proposal 3 kept, 2 and 4 discarded. All 2^32 products on RTL. Both layouts passed at 20 ns"
    return "Four methods, four trials each"


def saved_exports(label, folder):
    """Recheck the files a reader receives against each raw run."""
    records = []
    if label == "guided":
        for experiment in read(folder / "report.json")["runs"]:
            name, number = experiment["task"], experiment["repeat"]
            root = folder / f"run-{number}" / name
            layouts = {"layout": experiment["layout"]}
            layouts.update({"layout-" + i: row for i, row in experiment.get("comparisons", {}).items()})
            for key, row in layouts.items():
                home = root / key
                proof = exports.verify(home / "verified.zip", expected=row["archive"]["sha256"],
                                       rerun=home / "runs" / name / row["run_id"])
                records.append(dict(series=f"{name}/{key}", repeat=number, proof=proof))
    elif label.startswith("frame-"):
        home = folder / "frame_guard-sky130A"
        row = read(home / "summary.json")
        proof = exports.verify(home / "frame_guard.zip", expected=row["archive"]["sha256"],
                               rerun=verilog.one(home, row["run"]) / "layout")
        records.append(dict(series="frame_guard", repeat=int(label.split("-")[1]), proof=proof))
    return records


def compare_exports(steps):
    """Repeated reference runs must match each other, even when both pass the tolerances."""
    first = {}
    for step in steps:
        for record in step.get("exports", []):
            proof = record["proof"]
            key = record["series"]
            if key in first:
                # compare writes the outcome on its first argument. Preserve the raw-run comparison.
                exports.compare(dict(proof), first[key])
            else:
                first[key] = proof
    return first


def summary(report):
    lines = [f"# Silicø {cli.VERSION} · {report['state']}", "",
             f"{report['repeat']} requested repetition(s). No model calls. All results are simulations.",
             "", "| Step | Seconds | Evidence |", "| --- | ---: | --- |"]
    for row in report["steps"]:
        lines.append(f"| {row['label']} | {row['seconds']} | {row.get('result', 'Incomplete')} |")
    if report.get("engine", {}).get("mode") == "installed":
        lines += ["", f"The installed package matched all {report['engine']['package_files']} files in its source bundle.",
                  "Each step loaded the installed package in an isolated Python process."]
    lines += ["", "See `guided/report.md` for the measurements. Each recorded replay has a separate `REPORT.md`.",
              "The multiplier score is pre-layout. The recorded winner moves logic after a register.",
              "Eight OTA mismatch samples cannot establish manufacturing yield.", ""]
    if report["state"] == "PASSED" and (first := compare_exports(report["steps"])):
        lines += ["## Exported layouts", "",
                  "Each ZIP matches its raw reports, GDS and any routed netlist. See the full file hashes in `report.json`."]
        if report["repeat"] > 1:
            lines += ["Across repetitions, inputs, image IDs and measurements match exactly.",
                      "The GDS comparison ignores only the library and structure dates."]
        lines += ["", "| Design | GDS SHA-256 with dates zeroed |", "| --- | --- |"]
        lines += [f"| {key} | `{row['gds_without_dates_sha256']}` |" for key, row in first.items()]
        lines.append("")
    lines += verify_routes.table([(row["label"], name, route) for row in report["steps"]
                                  for name, route in row.get("routed", {}).items()])
    lines += interface_stress.table([(row["label"], name, test) for row in report["steps"]
                                     for name, test in row.get("earlier_inputs", {}).items()])
    lines += check_usage.table([step for step in report["steps"] if step.get("resources")])
    if report.get("error"):
        lines += ["Review `report.json` and the last step log before repeating in a new directory.", ""]
    return "\n".join(lines)


def save(out, report, started):
    report["elapsed_s"] = round(time.monotonic() - started, 1)
    benchmark.write(out / "report.json", report)
    benchmark.context.save(out / "report.md", summary(report))


def verify(out, report):
    benchmark.check_reference(read(benchmark.REFERENCE), benchmark.TASKS)
    require(report["schema"] == 1 and report["state"] == "PASSED" and not report.get("error")
            and report["silico"] == cli.VERSION and report["model_calls"] == 0, "Incomplete release check")
    require(type(report["repeat"]) is int and 1 <= report["repeat"] <= 3 and type(report["search"]) is bool,
            "Invalid check settings")
    require(report["inputs"] == source(), "Release sources have changed")
    engine = report.get("engine")
    if engine != {"mode": "workspace"}:
        manifest = ROOT / "MANIFEST.sha256"
        require(manifest.is_file(), "Missing installation manifest")
        files = sum("  harness/" in line for line in manifest.read_text().splitlines())
        require(files > 0 and isinstance(engine, dict) and type(engine.get("package_files")) is int
                and engine == dict(mode="installed", manifest_sha256=benchmark.sha(manifest), package_files=files),
                "Changed installation record")
    guided = read(out / "guided/report.json")
    require(guided["repetitions"] == report["repeat"] and guided["toolchain"]["id"] == report["image_id"]
            and guided["all_ota_layouts"] is report["search"], "Repetition count, image or OTA comparison differs")
    for row, (label, expected, args) in zip(report["steps"], steps(report["repeat"], report["search"]), strict=True):
        require(row["label"] == label and row["command"] == args and row["exit"] == expected, f"Unexpected step {label}")
        with (out / f"{label}.log").open("rb") as log:
            header = log.readline(512).rstrip()
        if engine["mode"] == "installed":
            require(header == check_installed.stamp(engine, args[0]).encode(),
                    f"Missing installed package record for {label}")
        else:
            require(not header.startswith(check_installed.PREFIX.encode()),
                    f"Unexpected installed package record for {label}")
        require(row["result"] == inspect(out, label, args[-1], report["image_id"]), f"Changed result for {label}")
        require(row.get("exports") == saved_exports(label, out / args[-1]), f"Changed export evidence for {label}")
        require(row["routed"] == verify_routes.stage(label, out / args[-1]), f"Changed routed timing for {label}")
        if row["routed"] and report["search"]:
            require(row.get("earlier_inputs") == interface_stress.verify(row["routed"], out / "interfaces" / label),
                    f"Changed input delay experiment for {label}")
        else:
            require("earlier_inputs" not in row, f"Unexpected input delay experiment for {label}")
        observed = check_usage.stage(label, out / args[-1], out / "profiles" / label, row.get("earlier_inputs", {}))
        require(row.get("resources") == observed, f"Changed resource measurements for {label}")
    compare_exports(report["steps"])
    require(report["evidence"] and report["evidence"] == evidence(out), "Changed or missing evidence")


def run(out, repeat, search):
    benchmark.check_reference(read(benchmark.REFERENCE), benchmark.TASKS)
    installed = Path(cli.__file__).resolve().parent != ROOT / "harness"
    engine = check_installed.engine(ROOT, installation) if installed else {"mode": "workspace"}
    launcher = [sys.executable, "-B"]
    if installed:
        launcher.extend(["-I", "scripts/check_installed.py", "--stage"])
    start = time.monotonic()
    report = dict(schema=1, silico=cli.VERSION, state="RUNNING", started=datetime.now(UTC).isoformat(),
                  host=f"{platform.system()} {platform.machine()}", python=platform.python_version(),
                  model_calls=0, repeat=repeat, search=search, inputs=source(), engine=engine, steps=[], evidence={})
    save(out, report, start)
    try:
        for label, expected, args in steps(repeat, search):
            print(f"{label} · {label}.log", flush=True)
            before = time.monotonic()
            profiles = out / "profiles" / label
            profiles.mkdir(mode=0o700, parents=True)
            with (out / f"{label}.log").open("xb") as log:
                # The last argument of every command is its output directory.
                code = subprocess.run([*launcher, *args[:-1], str(out / args[-1])],
                                      cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                      env={**os.environ, usage.VARIABLE: str(profiles)}).returncode
            item = dict(label=label, command=args, exit=code, seconds=round(time.monotonic() - before, 1))
            report["steps"].append(item)
            require(code == expected, f"{label} exited {code}, expected {expected}. See {label}.log")
            if label == "guided":
                report["image_id"] = read(out / "guided/report.json")["toolchain"]["id"]
            item["result"] = inspect(out, label, args[-1], report["image_id"])
            item["exports"] = saved_exports(label, out / args[-1])
            compare_exports(report["steps"])
            item["routed"] = verify_routes.stage(label, out / args[-1])
            # A later step must never ratify a change to an already completed step.
            files = evidence(out, out / args[-1])
            if item["routed"] and search:
                directory = out / "interfaces" / label
                interface_stress.run(label, out / args[-1], directory, report["image_id"], profiles)
                item["earlier_inputs"] = interface_stress.verify(item["routed"], directory)
                files.update(evidence(out, directory))
            item["resources"] = check_usage.stage(label, out / args[-1], profiles, item.get("earlier_inputs", {}))
            files.update(evidence(out, profiles))
            item["seconds"] = round(time.monotonic() - before, 1)
            files[f"{label}.log"] = benchmark.sha(out / f"{label}.log")
            for name, digest in files.items():
                require(report["evidence"].setdefault(name, digest) == digest, f"Changed evidence: {name}")
            save(out, report, start)
        report["state"] = "PASSED"
        verify(out, report)
    except (Exception, KeyboardInterrupt) as exc:
        report.update(state="FAILED", error=str(exc) or type(exc).__name__)
        raise
    finally:
        save(out, report, start)


def check_saved(out):
    report = read(out / "report.json")
    verify(out, report)
    benchmark.check_reports(out)
    require((out / "report.md").read_text() == summary(report), "The release summary changed")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="new directory for raw files, logs and summary")
    mode.add_argument("--verify", type=Path, help="check the existing directory with the original code, without Docker")
    parser.add_argument("--compare", type=Path, help="with --verify, check a second run and compare engineering results")
    parser.add_argument("--repeat", type=int, choices=(1, 2, 3), help="full repetitions (default 1)")
    parser.add_argument("--search", action="store_true", help="also run multiplier controls and both search comparisons once")
    args = parser.parse_args(argv)
    if args.verify and (args.repeat or args.search):
        parser.error("--verify uses the saved experiment settings")
    if args.compare and not args.verify:
        parser.error("--compare requires --verify and two completed runs")
    out = (args.verify or args.out).resolve()
    try:
        if args.verify:
            check_saved(out)
            if args.compare:
                other = args.compare.resolve()
                check_saved(other)
                counts = compare_release(out, other)
                print("Matched {measurements} evaluations, {decisions} trial decisions and "
                      "{routed_checks} timing checks.".format(**counts))
                print("Compared {gds} GDS files, {spef} SPEF files and {netlists} routed netlists.".format(**counts))
                print("Frame waveforms match apart from dates. Tool logs are checked within each run.")
                print("A match cannot establish that the runs used different machines.")
            print("Verified saved experiments and evidence")
        else:
            if out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / "runs"):
                parser.error("Choose a new directory under runs/ or outside this project")
            out.mkdir(mode=0o700, parents=True)
            run(out, args.repeat or 1, args.search)
            benchmark.context.save(out / "SHA256SUMS", benchmark.checksums(out))
            print("PASSED", out / "report.md")
    except (OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, OverflowError, zipfile.BadZipFile) as exc:
        print(f"Release check failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
