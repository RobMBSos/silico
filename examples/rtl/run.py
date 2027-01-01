#!/usr/bin/env python3
"""Test an RTL example, and lay it out, with the same code and recipe as Studio.

    python3 examples/rtl/run.py                     # test: simulation, gates and timing
    python3 examples/rtl/run.py --layout            # place, route and check. Inspect open limits
    python3 examples/rtl/run.py --wrong             # the wrong version: it has to fail
    python3 examples/rtl/run.py --kit ihp-sg13g2 --mhz 40 --layout

It needs Docker and the chip tools image, and makes no model call. The exit code is 0 only when
the circuit passes and, with --layout, when the layout has no open check. Everything stays in
runs/rtl-examples, or in the folder given with --home. It never touches the files of Studio.
"""

import argparse
import base64
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if sys.version_info < (3, 11):
    print("Use Python 3.11 or newer for this example.", file=sys.stderr)
    sys.exit(2)
sys.path.insert(0, str(HERE.parents[1]))

from harness import context, verilog  # noqa: E402
from harness.rtl_demo import FAILURE, FAULT, SUCCESS  # noqa: E402

NAME = "frame_guard"


def expected_fault(run):
    simulation = run["result"].get("simulation") or {}
    lines = simulation.get("lines") or []
    return (run["verdict"] == "fails" and simulation.get("verdict") == "fail"
            and len(lines) == 12 and lines[-2:] == [FAULT, FAILURE]
            and all(line.startswith("FAIL at ") for line in lines[:-2]))


def draft(wrong=False, mhz=50, kit="sky130A"):
    """The example as Studio keeps it."""
    return verilog.frame_example(wrong, mhz, kit)


def build(home, files, layout=False, *, optimize_corners=False):
    """Run one test, or the layout of a version that passed its test, and wait for it. Returns the run as the page gets it."""
    began, said = time.monotonic(), ""
    verilog.start(home, files, layout, optimize_corners=optimize_corners)
    try:
        while verilog.running():
            time.sleep(1)
            now = verilog.state(verilog.runs(home)[0])
            step = next((r["label"] for r in now.get("stages", []) if not r["finished"]), "")
            if step and step != said:
                said = step
                print(f"  {time.monotonic() - began:6.0f} s  {step}", flush=True)
    except KeyboardInterrupt:
        verilog.stop(home)
        raise
    run = verilog.state(verilog.runs(home)[0])
    run["seconds"] = round(time.monotonic() - began, 1)
    return run


def accepted(run, layout=False):
    """A functional pass alone is insufficient when the caller asked for layout."""
    if (run["state"] != "Done" or run["verdict"] != "pass" or run.get("historical")
            or verilog.layout_flow.test_count(run["result"]) != 671):
        return False
    made = run["result"].get("layout")
    return not layout or (bool(made) and run.get("open") == [] and verilog.layout_flow.routed_count(made) == 671
                          and verilog.layout_state(made, bool(run["job"]["clock"])) == "clean")


def summary(run):
    """The numbers of a run, short enough to paste in a report."""
    found = run.get("result", {})
    timing = found.get("timing") or {}
    gates = found.get("gates") or {}
    fault_test = gates.get("output_test") or {}
    return dict(
        run=run["id"], job=run["job"], state=run["state"], verdict=run.get("verdict"), error=run.get("error"), seconds=run["seconds"],
        image_id=run.get("image_id"), recipe_sha256=run.get("recipe_sha256"),
        repair=found.get("repair"), chosen_attempt=found.get("chosen_attempt", 1), first_layout=found.get("first_layout"),
        second_layout=found.get("second_layout"), repair_error=found.get("repair_error"),
        before_layout=run.get("before_layout"), simulation=(found.get("simulation") or {}).get("lines", [])[-12:],
        testbench_checks=verilog.layout_flow.test_count(found),
        mixed_startup={seed: row.get("verdict") for seed, row in (gates.get("mixed") or {}).items()},
        output_bits=fault_test.get("bits"),
        detected=[row["signal"] for row in fault_test.get("trials", []) if row.get("outcome") == "rejected"],
        input_events=fault_test.get("events"),
        reset_levels=fault_test.get("resets"),
        width_check=gates.get("width_check"),
        detected_later=[row["signal"] for row in fault_test.get("trials", []) if row.get("delayed") == "rejected"],
        gates=(found.get("gates") or {}).get("verdict"), stopped=found.get("stopped"),
        **({"gates_start": found["gates"]["start"]} if (found.get("gates") or {}).get("start") else {}),
        startup=(found.get("gates") or {}).get("startup"), loose=timing.get("loose", []),
        synthesis=found.get("synthesis"), slow=timing.get("slow"), layout=found.get("layout"), open=run.get("open"),
    )  # fmt: skip


def check_export(data, run, files=None):
    """Check every archive member, including the actual layout and its recipe."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = archive.namelist()
        hashes = {n: hashlib.sha256(archive.read(n)).hexdigest() for n in names if n != "SHA256SUMS"}
        expected = "".join(f"{h}  {n}\n" for n, h in hashes.items()).encode()
        if (len(names) != len(set(names)) or archive.read("SHA256SUMS") != expected
                or not {"design.v", "tb.v", "job.json", "README.txt", "result.json", "run.py"} <= hashes.keys()
                or hashes["run.py"] != run["recipe_sha256"]):
            raise ValueError("Invalid exported files or checksums")
        if files is not None and (set(names) != set(files) or expected != files["SHA256SUMS"]):
            raise ValueError("The export does not match the saved run")
        layout = run["result"].get("layout")
        if layout and layout.get("gds_sha256") and hashes.get(f"layout/gds/{NAME}.gds") != layout["gds_sha256"]:
            raise ValueError("Missing or changed layout in export")
        if layout and "output_sha256" in layout:
            outputs = {n.removeprefix("layout/"): h for n, h in hashes.items() if n.startswith("layout/")}
            if outputs != layout["output_sha256"]:
                raise ValueError("Missing or changed layout in export")
    return dict(sha256=hashlib.sha256(data).hexdigest(), checked_files=len(hashes))


def verified_export(home, run):
    """Check the bytes a reader would get, then save them for later readback."""
    data = base64.b64decode(verilog.export(home, run["id"]), validate=True)
    checked = check_export(data, run)
    (home / f"{NAME}.zip").write_bytes(data)
    return checked


def main(argv=None):
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--layout", action="store_true")
    args.add_argument("--wrong", action="store_true")
    args.add_argument("--mhz", type=float, default=50)
    args.add_argument("--kit", choices=verilog.KITS, default="sky130A")
    args.add_argument("--home", type=Path, default=HERE.parents[1] / "runs/rtl-examples")
    args = args.parse_args(argv)
    root = args.home.resolve()
    label = f"{NAME}{'-wrong' if args.wrong else ''}-{args.kit}"
    home = root / label
    try:
        home.mkdir(parents=True, mode=0o700)
    except FileExistsError:
        # A failed second invocation must never appear to have the previous run's files.
        home = Path(tempfile.mkdtemp(prefix=label + "-", dir=root))
    result = home / "summary.json"
    print(f"Summary: {result}", flush=True)
    said = dict(accepted=False, state="Running", layout_requested=args.layout, wrong=args.wrong)
    context.save(result, json.dumps(said, indent=1))
    try:
        files = draft(args.wrong, args.mhz, args.kit)
        print("Test")
        run = build(home, files)
        done = accepted(run)
        if args.layout and (done or run.get("verdict") == "slow"):
            print("Layout")
            run = build(home, files, layout=True)
            done = accepted(run, layout=True)
        said.update(summary(run))
        if run["state"] != "Done" or run.get("verdict") == "stopped":
            raise ValueError(run.get("error") or "The run did not finish")
        if args.wrong and not expected_fault(run):
            raise ValueError("The testbench did not detect the expected fault")
        if done and (said["simulation"] != [SUCCESS] or run["result"]["gates"]["lines"] != [SUCCESS]):
            raise ValueError("The test did not reproduce the expected frame counts")
        said["archive"] = verified_export(home, run)
        said["accepted"] = done
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        said.update(state="Incomplete", accepted=False, error=str(error))
        context.save(result, json.dumps(said, indent=1))
        print(f"Not verified: {error}", file=sys.stderr)
        return 2
    context.save(result, json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))
    print(f"Files: {home / (NAME + '.zip')}")
    if not done and said["open"]:
        print("Open layout checks: " + ", ".join(said["open"]))
    print("ACCEPTED" if done else "NOT ACCEPTED")
    return 0 if done else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        # Reserve exit 1 for a completed run with a genuine test or layout rejection.
        print(f"Could not finish the example. {error}", file=sys.stderr)
        sys.exit(2)
