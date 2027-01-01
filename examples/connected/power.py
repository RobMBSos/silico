#!/usr/bin/env python3
"""Compare switching on the two connected layouts that met 50 MHz. See docs/release/SEARCH.md."""

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from examples.connected import run, switching
from harness import cli, verilog
from scripts import benchmark, interface_stress, verify_routes
from scripts.verify_routes import require, text

SKY = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd"
CASES = " ".join(switching.CASES)
LIB = interface_stress.MODEL + "tt_025C_1v80.lib.gz"
LIB_SHA = "37e5f11048b0983c57266cac9e5d42c168697bd370c9d832bbdf5e8f68beb915"


def tools(image, design, folder, script, name):
    """Use only the two routed input files and a new output directory."""
    args = ["docker", "run", "--rm", "-i", "--network", "none", "--pull=never", "--cpus=1", "--memory=3g",
            "--cap-drop=ALL", "--security-opt=no-new-privileges", *cli.run_as(), "--entrypoint", "/bin/bash",
            "-v", f"{design['netlist']}:/tmp/circuit.v:ro", "-v", f"{design['spef']}:/tmp/nom.spef:ro",
            "-v", f"{folder}:/out", "-w", "/out", image, "-lc", "exec /bin/bash -s"]
    with (folder / (name + ".log")).open("xb") as log:
        proc = subprocess.run(args, input=("set -eu\nexport OMP_NUM_THREADS=1\n" + script).encode(),
                              stdout=log, stderr=subprocess.STDOUT, timeout=600)
    require(proc.returncode == 0, f"{name} stopped. See the logs under {folder}")


def simulate(image, design, folder):
    tools(image, design, folder, f"""
iverilog -g2012 -DFUNCTIONAL '-DUNIT_DELAY=#0.01' -s stress -o /tmp/sim bench.v /tmp/circuit.v \
    {SKY}/verilog/primitives.v {SKY}/verilog/sky130_fd_sc_hd.v > compile.log 2>&1
for k in {CASES}; do
    (cd "$k" && timeout 60 vvp -n /tmp/sim > gate.log 2>&1)
done
""", "simulation")


def analyze(image, design, folder):
    tools(image, design, folder, f"""
sta -version > version.txt
sha256sum /tmp/circuit.v /tmp/nom.spef {LIB} > files.sha256
for k in {CASES}; do
    (cd "$k" && timeout 60 sta -no_init -no_splash -exit ../power.tcl > power.log 2>&1)
done
""", "analysis")


def commands():
    # Preserve the resolved 33.442 fF load. The exported SDC rounds it to 33.4.
    constraints = sorted(s.replace("current_design mul16", "current_design mul_pair")
                         for s in verify_routes.interface(load="0.033442"))
    return "\n".join([f"read_liberty {LIB}", "read_verilog /tmp/circuit.v", "link_design mul_pair",
                      "read_spef /tmp/nom.spef", *constraints, "check_setup -verbose",
                      "report_parasitic_annotation -report_unannotated",
                      "read_vcd -scope stress/dut settled.vcd", "report_activity_annotation -report_unannotated",
                      "report_power -digits 9", "exit", ""])


def read_power(log, circuit):
    """Require complete pin activity and independently add the reported components."""
    # The only physical cells without a timing model are taps and fillers.
    for line in log.splitlines():
        if line.startswith(("Warning", "Error")):
            require(re.fullmatch(r"Warning 198: /tmp/circuit.v line \d+, module sky130_fd_sc_hd__"
                                 r"(fill_[12]|tapvpwrvgnd_1) not found. Creating black box for (FILLER_|TAP_)\w+\.", line),
                    "Unexpected timing diagnostic. Inspect power.log")
    n = len(circuit.unused)
    header, groups = log.split("Group ")
    expected = (f"Found {n} unannotated drivers.", *sorted(circuit.unused), "Found 0 partially unannotated drivers.",
                f"Annotated {circuit.pins} pin activities.", f"vcd {circuit.pins}", f"unannotated {n}",
                "Unannotated pins:", *sorted(circuit.unused))
    lines = tuple(" ".join(line.split()) for line in header.splitlines() if line.strip() and not line.startswith("Warning"))
    require(lines == expected, "Missing or unexpected activity or parasitic data")
    require("Power (Watts)" in groups, "Missing power units")
    rows = {}
    for name in ("Sequential", "Combinational", "Clock", "Macro", "Pad", "Total"):
        record, = re.findall(rf"^{name}\s+((?:\S+\s+){{4}})\d+\.\d+%$", groups, re.M)
        values = list(map(float, record.split()))
        require(all(math.isfinite(x) and x >= 0 for x in values)
                and math.isclose(sum(values[:3]), values[3], rel_tol=1e-5), "Inconsistent power components")
        rows[name] = values
    total = rows.pop("Total")
    # Group totals use separate single-precision accumulators over thousands of cells.
    require(all(math.isclose(sum(parts), value, rel_tol=1e-4)
                for parts, value in zip(zip(*rows.values()), total)), "Inconsistent power groups")
    require(all(x > 0 for x in total) and rows["Clock"][3] > 0, "Empty activity estimate")
    return dict(zip(("internal_w", "switching_w", "leakage_w", "total_w"), total))


def match(path, data, live):
    if live:
        with path.open("xb") as stream:
            stream.write(data)
    else:
        require(path.resolve() == path and path.stat().st_size == len(data) and path.read_bytes() == data,
                f"Changed input or waveform at {path.name}")


def measure(folder, design, image, live):
    circuit = switching.inspect(text(design["netlist"]))
    if live:
        folder.mkdir()
    match(folder / "bench.v", switching.bench(circuit).encode(), live)
    match(folder / "power.tcl", commands().encode(), live)
    for case in switching.CASES:
        home = folder / case
        if live:
            home.mkdir()
        words = "".join(f"{a:04x}{b:04x}\n" for a, b in switching.words(case))
        match(home / "words.hex", words.encode(), live)
    if live:
        simulate(image, design, folder)
    require(not text(folder / "compile.log").strip(), "Inspect the simulation compiler log")
    for case in switching.CASES:
        home = folder / case
        log = text(home / "gate.log").splitlines()
        require(len(log) == 2 and log[0] == "COMPLETE 512 periods" and "$finish" in log[1],
                f"{case} did not complete cleanly")
        data = switching.samples(circuit, case, text(home / "states.hex").splitlines())
        match(home / "settled.vcd", switching.waveform(circuit, data), live)
    if live:
        analyze(image, design, folder)
    require(text(folder / "version.txt").strip() == "3.2.0", "Expected the reference OpenSTA 3.2.0")
    netlist, spef, lib = text(folder / "files.sha256").splitlines()
    require(netlist == benchmark.sha(design["netlist"]) + "  /tmp/circuit.v" and
            spef == benchmark.sha(design["spef"]) + "  /tmp/nom.spef" and
            lib == LIB_SHA + "  " + LIB, "Different timing inputs")
    results = {c: read_power(text(folder / c / "power.log"), circuit) for c in switching.CASES}
    files = {}
    for path in sorted(folder.rglob("*")):
        require(not path.is_symlink(), "Unexpected link in recorded files")
        if path.is_file():
            files[path.relative_to(folder).as_posix()] = benchmark.sha(path)
    return dict(connected_pins=circuit.pins, open_outputs=sorted(circuit.unused), cases=results,
                library_sha256=lib[:64], files=files)


def comparison(rows):
    a, b = rows["original"], rows["registered-3"]
    require(a["library_sha256"] == b["library_sha256"], "Mismatched libraries")
    results = {}
    for group in ("full", "narrow", "zero", "toggle"):
        pairs = {}
        for case in switching.CASES:
            if case.startswith(group):
                left, right = [row["cases"][case]["total_w"] * 1000 for row in (a, b)]
                pairs[case] = dict(original_mw=left, registered_mw=right, change_pct=100 * (right / left - 1))
        averages = {k: mean(v[k] for v in pairs.values()) for k in ("original_mw", "registered_mw", "change_pct")}
        results[group] = dict(pairs=pairs, mean=averages)
    return results


def study(base, retry, out, live):
    checked = run.verify(retry, base)
    run.expected(checked)
    image = checked["image_id"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid image identifier")
    if live:
        require(not out.exists(), "Use a fresh output directory")
        chain = benchmark.toolchain()
        ref = run.read(benchmark.REFERENCE)
        require(ref["image"] in chain["digests"] and chain["platform"] == ref["platform"] and chain["id"] == image,
                "Use the same installed reference image as the connected layouts")
        out.mkdir(mode=0o700, parents=True)
    records = {}
    for label in run.CASES:
        print("Checking", label, flush=True)
        layout, = verilog.runs(retry / label)
        _, path = run.primary(layout)
        netlist = path / "final/nl/mul_pair.nl.v"
        spef = path / "final/spef/nom/mul_pair.nom.spef"
        records[label] = measure(out / label, dict(netlist=netlist, spef=spef), image, live)
    report = dict(retry_sha256=benchmark.sha(retry / "report.json"), image=image,
                  sources={name: benchmark.sha(HERE / name) for name in ("power.py", "switching.py")},
                  corner="nom_tt_025C_1v80", period_ns=20, cycles=switching.PERIODS,
                  designs=records, comparison=comparison(records))
    target = out / "report.json"
    if live:
        benchmark.write(target, report)
        (out / "SHA256SUMS").write_text(benchmark.sha(target) + "  report.json\n")
    require(text(out / "SHA256SUMS") == benchmark.sha(target) + "  report.json\n"
            and json.dumps(json.loads(text(target)), sort_keys=True) == json.dumps(report, sort_keys=True),
            "Changed power study")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True, help="first connected experiment")
    parser.add_argument("--retry", type=Path, required=True, help="accepted corner retry")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--out", type=Path, help="new directory for the simulation")
    group.add_argument("--verify", type=Path, help="check the recorded traces and reports offline")
    args = parser.parse_args(argv)
    try:
        result = study(args.base.resolve(), args.retry.resolve(), (args.out or args.verify).resolve(), bool(args.out))
        print("Settled switching at 50 MHz, 1.8 V and 25 °C. Power estimates exclude glitches.")
        print("Inputs          Original     Registered 3     Mean paired change")
        labels = {"full": "16-bit", "narrow": "8-bit", "zero": "Steady zeros", "toggle": "All bits flip"}
        for group, row in result["comparison"].items():
            m = row["mean"]
            print(f"{labels[group]:14}  {m['original_mw']:.4f} mW     {m['registered_mw']:.4f} mW        {m['change_pct']:+.2f}%")
        print("Checked all 16 traces. See report.json for each input sequence and every component.")
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Unverified power study. {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
