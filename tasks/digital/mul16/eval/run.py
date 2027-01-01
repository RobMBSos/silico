#!/usr/bin/env python3
"""Frozen evaluator for the mul16 task. Runs inside the EDA container.

1. Simulate the RTL against the testbench (Icarus Verilog).
2. Synthesize to sky130_fd_sc_hd cells (Yosys) and read the cell area.
3. Simulate the synthesized netlist against the same testbench, so the circuit
   that is measured is the circuit that was tested.
4. Find the minimum clock period of the netlist (OpenSTA, no wire parasitics).
"""

import gzip
import json
import math
import re
import subprocess
import tomllib
from pathlib import Path

from footprint import route

TASK = Path("/task")
OUT = Path("/out")
TOP = "mul16"
CELLS = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd"
LIB_GZ = f"{CELLS}/lib/sky130_fd_sc_hd__tt_025C_1v80.lib.gz"
LIB = OUT / "cells.lib"
PERIOD_NS = 20.0


def run(*cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    print(f"--- {' '.join(cmd)}\n{proc.stdout[-4000:]}\n{proc.stderr[-2000:]}")
    proc.check_returncode()
    return proc.stdout


def simulate(name, *sources):
    """Run the testbench on the given sources. The latency when every check passes, or None."""
    binary = str(OUT / name)
    run("iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=#1", "-s", "tb", "-o", binary,
        str(TASK / "eval" / "tb.v"), *sources)  # fmt: skip
    sim = run("vvp", binary)
    latency = re.findall(r"METRIC latency_cycles (-?\d+)", sim)
    if sim.splitlines().count("TB PASS") != 1 or "TB FAIL" in sim or "ERROR:" in sim:
        return None
    return int(latency[0]) if len(latency) == 1 and int(latency[0]) >= 0 else None


def cell_area(report):
    """Total cell area in the Yosys report. A cell with no known area would count as zero."""
    if re.search(r"Area for cell type .* is unknown", report):
        raise ValueError("The netlist has cells with no area in the library")
    found = re.findall(r"Chip area for .*?:\s*(\S+)", report)
    area = float(found[-1]) if found else 0.0
    if not (math.isfinite(area) and area > 0):
        raise ValueError("No cell area in the synthesis report")
    return area


def check_clocks(netlist):
    """The period is read as 20 ns minus the worst slack. That holds only from edge to same edge of clk."""
    if len(re.findall(r"^\s*module\s", netlist, re.M)) != 1:
        raise ValueError("The synthesized netlist must be one flat module")
    for pin, net in re.findall(r"\.(CLK|CLK_N|GATE|GATE_N)\s*\(\s*([^)]*?)\s*\)", netlist):
        if (pin, net) != ("CLK", "clk"):
            raise ValueError(f"Every register must use the rising edge of clk itself, found .{pin}({net})")


def main():
    metrics = {"tests_passed": 0}
    sources = sorted(str(p) for p in (TASK / "design").glob("*.v"))

    latency = simulate("sim", *sources)
    if latency is not None:
        LIB.write_bytes(gzip.open(LIB_GZ).read())
        (OUT / "synth.ys").write_text(
            "\n".join(f"read_verilog -sv {s}" for s in sources)
            + f"""
synth -top {TOP} -flatten
dfflibmap -liberty {LIB}
abc -liberty {LIB}
opt_clean -purge
stat -liberty {LIB}
write_verilog -noattr {OUT}/netlist.v
"""
        )
        report = run("yosys", "-q", "-s", str(OUT / "synth.ys"), "-l", str(OUT / "yosys.log"))
        area = cell_area(report + (OUT / "yosys.log").read_text())
        # RTL can tell the simulator and the synthesizer apart. Only the netlist is measured.
        gates = simulate(
            "sim_gate",
            str(OUT / "netlist.v"),
            f"{CELLS}/verilog/primitives.v",
            f"{CELLS}/verilog/sky130_fd_sc_hd.v",
        )
        if gates is None or gates != latency:
            print("ERROR: the synthesized netlist does not behave like the RTL", flush=True)
            latency = None
    if latency is not None:
        metrics.update(tests_passed=1, latency_cycles=latency)
        check_clocks((OUT / "netlist.v").read_text())
        (OUT / "sta.tcl").write_text(f"""
read_liberty {LIB}
read_verilog {OUT}/netlist.v
link_design {TOP}
create_clock -name clk -period {PERIOD_NS} [get_ports clk]
set data_in [lsearch -inline -all -not -exact [all_inputs] [get_ports clk]]
set_input_delay 0 -clock clk $data_in
set_output_delay 0 -clock clk [all_outputs]
report_checks -path_delay max
puts "METRIC wns [sta::worst_slack -max]"
""")
        wns = re.search(
            r"METRIC wns (-?[0-9.eE+-]+)",
            run("sta", "-no_init", "-exit", str(OUT / "sta.tcl")),
        )
        if wns and PERIOD_NS > float(wns.group(1)):
            metrics["area_um2"] = round(area, 2)
            metrics["tmin_ns"] = round(PERIOD_NS - float(wns.group(1)), 4)
            metrics["adp"] = round(metrics["area_um2"] * metrics["tmin_ns"] / 1000, 4)
    config = tomllib.loads((TASK / "task.toml").read_text())
    rules = config["constraints"]
    opts = config.get("implementation", {})
    full = opts.get("layout", False)
    if "adp" in metrics and (
        full
        or any(c["metric"] in {"width_mm", "height_mm", "footprint_mm2"} for c in rules)
    ):
        metrics.update(
            route(
                sources,
                OUT,
                full=full,
                clock=opts.get("clock", 20),
                latency=metrics.get("latency_cycles"),
            )
        )
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))


if __name__ == "__main__":
    main()
