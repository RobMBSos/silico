#!/usr/bin/env python3
"""Advisory timing audit for mul16. Runs inside the EDA container.

Synthesizes the design exactly as the task does (Yosys, typical library), then
times the same netlist with OpenSTA at typical, slow and fast SKY130 libraries.
The task itself only times the typical one. Slow and fast each take the worse of
the cold and hot library at the edge of the 1.8 V +/- 10 % supply range.
Ideal clock, no wire parasitics, zero external input and output delay, as in the task.
"""

import gzip
import json
import math
import re
import subprocess
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
TOP = "mul16"
LIBS = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd/lib"
CORNERS = {
    "tt": ["tt_025C_1v80"],
    "slow": ["ss_100C_1v60", "ss_n40C_1v60"],
    "fast": ["ff_n40C_1v95", "ff_100C_1v95"],
}
# Reference clock: the default of the task's own layout flow (50 MHz).
CLOCK_NS = 20.0


def run(*cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    print(f"--- {' '.join(cmd)}\n{proc.stdout[-4000:]}\n{proc.stderr[-2000:]}")
    proc.check_returncode()
    return proc.stdout


def library(name):
    return f"{LIBS}/sky130_fd_sc_hd__{name}.lib.gz"


def synthesize(sources, lib):
    (OUT / "synth.ys").write_text(
        "\n".join(f"read_verilog -sv {s}" for s in sources)
        + f"""
synth -top {TOP} -flatten
dfflibmap -liberty {lib}
abc -liberty {lib}
opt_clean -purge
stat -liberty {lib}
write_verilog -noattr {OUT}/netlist.v
"""
    )
    log = run("yosys", "-q", "-s", str(OUT / "synth.ys"), "-l", str(OUT / "yosys.log"))
    area = re.findall(
        r"Chip area for .*?:\s*([0-9.]+)", log + (OUT / "yosys.log").read_text()
    )
    return float(area[-1]) if area else None


def time_library(name):
    """Worst setup and hold slack of the netlist with one library."""
    lib = library(name)
    script = OUT / f"sta_{name}.tcl"
    script.write_text(f"""
read_liberty {lib}
read_verilog {OUT}/netlist.v
link_design {TOP}
create_clock -name clk -period {CLOCK_NS} [get_ports clk]
set data_in [lsearch -inline -all -not -exact [all_inputs] [get_ports clk]]
set_input_delay 0 -clock clk $data_in
set_output_delay 0 -clock clk [all_outputs]
report_checks -path_delay max
report_checks -path_delay min
puts "METRIC setup [sta::worst_slack -max]"
puts "METRIC hold [sta::worst_slack -min]"
""")
    text = run("sta", "-no_init", "-exit", str(script))
    found = {}
    for name, value in re.findall(r"METRIC (\w+) (-?[0-9.eE+-]+)", text):
        try:
            number = float(value)
        except ValueError:
            continue
        # OpenSTA prints a huge number when no path is constrained.
        if math.isfinite(number) and abs(number) < 1e6:
            found[name] = number
    return found


def main():
    sources = sorted(str(p) for p in (TASK / "design").glob("*.v"))
    metrics = {}
    # Yosys needs the library unpacked. OpenSTA reads the packed files directly.
    unpacked = OUT / "cells.lib"
    unpacked.write_bytes(gzip.open(library(CORNERS["tt"][0])).read())
    area = synthesize(sources, unpacked)
    unpacked.unlink()
    timing = {}
    for corner, names in CORNERS.items():
        rows = [time_library(name) for name in names]
        print(f"CORNER {corner}: {dict(zip(names, rows))}")
        # A slack missing in one library stays missing for the corner.
        timing[corner] = {
            key: min(row[key] for row in rows)
            for key in ("setup", "hold")
            if all(key in row for row in rows)
        }
    for corner in ("tt", "slow"):
        slack = timing[corner].get("setup")
        if slack is not None and slack < CLOCK_NS:
            metrics[f"tmin_{corner}_ns"] = round(CLOCK_NS - slack, 4)
    if "setup" in timing["slow"]:
        metrics["setup_slack_slow_ns"] = round(timing["slow"]["setup"], 4)
    if "hold" in timing["fast"]:
        metrics["hold_slack_fast_ns"] = round(timing["fast"]["hold"], 4)
    if "tmin_tt_ns" in metrics and "tmin_slow_ns" in metrics:
        metrics["slow_over_typical"] = round(
            metrics["tmin_slow_ns"] / metrics["tmin_tt_ns"], 3
        )
    if area and "tmin_slow_ns" in metrics:
        metrics["adp_slow"] = round(area * metrics["tmin_slow_ns"] / 1000, 4)
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, allow_nan=False))


main()
