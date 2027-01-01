#!/usr/bin/env python3
"""Fixed evaluator for the popcount32 task. Runs inside the tool container, never on the host.

1. Simulate the RTL against the testbench (Icarus Verilog).
2. Synthesize to sky130_fd_sc_hd cells (Yosys) and read the cell area.
3. Simulate the synthesized netlist against the same testbench, so the circuit
   that is measured is the circuit that was tested.
4. Prove the registered count at the mapped gates for every input word.
5. Find the minimum clock period of the netlist (OpenSTA, no wire parasitics).
6. Only when Studio builds the layout: place, route and check it (layout.py).
"""

import gzip
import json
import re
import subprocess
import tomllib
from pathlib import Path

import layout
import proof

TASK = Path("/task")
OUT = Path("/out")
TOP = "popcount32"
CELLS = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd"
LIB_GZ = f"{CELLS}/lib/sky130_fd_sc_hd__tt_025C_1v80.lib.gz"
LIB = OUT / "cells.lib"
PERIOD_NS = 20.0


def run(*cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    # Everything printed here lands in log.txt next to the metrics.
    print(f"--- {' '.join(cmd)}\n{proc.stdout[-4000:]}\n{proc.stderr[-2000:]}")
    proc.check_returncode()
    return proc.stdout


def passes(name, *sources):
    """Compile the testbench with the given sources and run it. True on exactly one TB PASS."""
    binary = str(OUT / name)
    run("iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=#1", "-o", binary,
        str(TASK / "eval" / "tb.v"), *sources)  # fmt: skip
    sim = run("vvp", binary)
    return sim.splitlines().count("TB PASS") == 1 and "TB FAIL" not in sim and "ERROR:" not in sim


def main():
    metrics = {"tests_passed": 0}
    sources = sorted(str(p) for p in (TASK / "design").glob("*.v"))

    if passes("sim_rtl", *sources):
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
        report += (OUT / "yosys.log").read_text()
        area = re.findall(r"Chip area for .*?:\s*([0-9.]+)", report)
        cells = re.findall(r"^\s*(\d+)\s+[0-9.eE+-]+\s+cells$", report, re.M)

        gate_ok = passes(
            "sim_gate",
            str(OUT / "netlist.v"),
            f"{CELLS}/verilog/primitives.v",
            f"{CELLS}/verilog/sky130_fd_sc_hd.v",
        )
        if gate_ok:
            try:
                gate_ok = proof.check(OUT)
            except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError) as error:
                print("ERROR: All-input check incomplete.", error)
                return
        metrics["tests_passed"] = int(gate_ok)

        if gate_ok:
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
            if cells:
                metrics["cells"] = int(cells[-1])
            if area and wns and float(area[-1]) > 0 and PERIOD_NS > float(wns.group(1)):
                metrics["area_um2"] = round(float(area[-1]), 2)
                metrics["delay_ns"] = round(PERIOD_NS - float(wns.group(1)), 4)
                metrics["adp"] = round(metrics["area_um2"] * metrics["delay_ns"] / 1000, 4)

    plan = tomllib.loads((TASK / "task.toml").read_text()).get("implementation", {})
    if "adp" in metrics and plan.get("layout"):
        metrics.update(layout.build(TOP, sources, OUT, plan["clock"]))
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))
    print(json.dumps(metrics, indent=1))


main()
