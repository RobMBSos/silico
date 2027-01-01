"""A small, live first result with Icarus. Only run the three reviewed source files."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from harness.flows.verilog import run as flow

FAULT = "FAIL: 60 checks"
FAILURE = "SILICO_RESULT FAIL"
SUCCESS = "SILICO_RESULT PASS 671/671"
BENCH = "frame_guard_tb.v"
HASHES = {
    BENCH: "ff470dfbdb6fa3bb386b13c58145a610f7145d4d938b699a0da1c8967810380d",
    "frame_guard_wrong.v": "c62fd0a2eed28c836b802a1eb91fb7c8c47d39500addfc216273fba6cde13ce4",
    "frame_guard.v": "f439428c228c5c2e4664e4d56410a12a690606d47ed504cfc2c4998a9e47ad93",
}
INSTALL = "Install Icarus Verilog with brew install icarus-verilog on macOS or sudo apt install iverilog on Debian or Ubuntu."


def available():
    return bool(shutil.which("iverilog") and shutil.which("vvp"))


def run(root):
    """Compile separate fresh binaries, with an identical bench and strict expected outcomes."""
    if not available():
        raise ValueError(INSTALL)
    started = time.monotonic()
    sources = root / "examples/rtl/frame_guard"
    results = []
    with tempfile.TemporaryDirectory(prefix="silico-frame-") as directory:
        for name, digest in HASHES.items():
            data = (sources / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"{name} has changed. Use the original release files for this demo.")
            (Path(directory) / name).write_bytes(data)

        # Some local toolchains ship libvvp alongside the compiler in a non-system directory.
        env = {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C", "TMPDIR": directory}
        if "LD_LIBRARY_PATH" in os.environ:
            env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH"]

        def command(*args):
            try:
                result = subprocess.run(
                    args, cwd=directory, text=True, capture_output=True, timeout=30, errors="replace",
                    env=env,
                )
            except subprocess.TimeoutExpired as exc:
                raise ValueError(f"{args[0]} took longer than 30 seconds. Check your Icarus Verilog installation.") from exc
            if result.returncode or (args[0] == "vvp" and result.stderr):
                raise ValueError(f"{args[0]} failed. {(result.stderr or result.stdout)[-500:].strip()}")
            return result.stdout

        version = command("iverilog", "-V").splitlines()
        for design, expected in (("frame_guard_wrong.v", FAULT), ("frame_guard.v", SUCCESS)):
            binary = design + ".vvp"
            command("iverilog", "-g2012", "-s", "frame_guard_tb", "-o", binary, BENCH, design)
            raw = flow.transcript(command("vvp", "-N", binary), BENCH, None)
            outcome = raw.split("\n")
            if ((expected == SUCCESS and outcome != [SUCCESS]) or
                    (expected == FAULT and (len(outcome) != 12 or outcome[-2:] != [FAULT, FAILURE]
                                            or not all(s.startswith("FAIL at ") for s in outcome[:-2])))):
                raise ValueError(f"{design} did not reproduce the expected test result. Check the simulator output.\n"
                                 + "\n".join(outcome[-5:]))
            results.append(dict(design=design, expected=expected, observed=outcome[-2 if expected == FAULT else -1],
                                first_message=outcome[0], result=flow.report(flow.judged(raw), outcome)))
    return dict(stage="RTL simulation", model_calls=0, simulator=version[0] if version else "Icarus Verilog",
                elapsed_s=round(time.monotonic() - started, 3), sources=HASHES, runs=results)


def demo(args):
    from harness import cli

    report = run(cli.ROOT)
    if args.json:
        print(json.dumps(report, indent=2))
        return
    print("Live RTL simulation with Icarus Verilog. No synthesis or layout.")
    for row in report["runs"]:
        print(row["design"], "·", row["observed"])
    print("250 frames arrived intact, 419 were dropped and reset cleared 2 more.")
    print("The faulty buffer leaks bytes into the next frame. The fix restores the write pointer after a bad frame.")
    print("Both outcomes matched the same testbench. See docs/release/RTL.md for the layout exercise.")
