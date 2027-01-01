"""Starter files for a new task, and the task listing behind `chip tasks`.

Each starter is a complete task: `chip eval <name>` measures it as written.
Replace the design, the testbench and the limits with your own.

The evaluators do not trust the design file. They refuse what a design may not
contain, measure the circuit and not what it prints, and write no numbers when a
measurement is missing. Keep those three steps when you adapt one.
"""

import errno
import os
from pathlib import Path
import re
import sys
import tempfile
import tomllib

from harness import cli

NAME = re.compile(r"[a-z][a-z0-9_]{1,23}")

TOML = """# Task definition read by the harness. Models can read this file, never edit it.

# Process kit named in prompts and reports. Keep it in step with the evaluator.
pdk = "sky130A"
# Optional. How Studio names this task and the example request it suggests.
title = "@TITLE@"
short = "@SHORT@"
hint = "@HINT@"

[eval]
# Runs inside the tool container with networking disabled. This folder is
# mounted read-only at /task and the working folder is /out.
# The command must write /out/metrics.json, a JSON object. The objective and
# every limit below must be finite numbers in it.
cmd = "python3 /task/eval/run.py"
# Seconds before the evaluation stops and the trial counts as failed.
timeout_s = 300

[metrics]
# Optional. Plain names for the numbers eval/run.py writes. Studio shows them
# beside the codes and lets a run add a limit on any of them.
@METRICS@
[goals]
# Optional. Other objectives a run may choose in place of [objective].
# Each must be a number the evaluator writes.
@GOALS@
[objective]
# The one number a run improves once every limit below passes.
metric = "@OBJECTIVE@"
direction = "@DIRECTION@"   # "minimize" or "maximize"

# Limits. Each is pass or fail. Give min, max or both. A design that misses
# one ranks below every passing design. A metric absent from metrics.json
# makes the trial invalid. Studio adds more limits below these per run.
@LIMITS@"""

RTL = {
    "title": "8-bit registered adder",
    "short": "Adder",
    "hint": "Try a different adder structure to reduce cell area. Keep the one-cycle latency.",
    "metrics": {
        "tests_passed": "functional tests passed",
        "area_um2": "cell area",
        "delay_ns": "minimum clock period",
        "cells": "standard cells",
    },
    "goals": {"delay_ns": "minimize"},
    "objective": ("area_um2", "minimize"),
    "limits": [("tests_passed", "min", 1), ("delay_ns", "max", 5)],
    "spec.md": """Design an 8-bit adder with a registered output in synthesizable Verilog for sky130_fd_sc_hd.

- Edit or add `.v` files in `design/`. The top module must stay
  `@NAME@(clk, a[7:0], b[7:0], sum[8:0])`.
- `sum` must equal `a + b` one clock cycle after the inputs are sampled.
- Each input is valid for one rising edge of `clk` and changes right after it. Use
  registers on the rising edge of `clk` itself: no latches, gated or divided clocks.
- The evaluator (`eval/run.py`) simulates `eval/tb.v` with Icarus Verilog over all 65,536
  input pairs, synthesizes with a fixed Yosys script and runs the same testbench on the
  synthesized netlist. Only a netlist that passes is measured.
- OpenSTA times the netlist at tt, 25 C, 1.8 V without wire parasitics.
- System tasks such as `$display` and `$finish`, and `` `include ``, are refused in `design/`.
  `$signed`, `$unsigned`, `$clog2` and `$bits` are allowed.
- Objective: minimize `area_um2`, the synthesized standard-cell area.
- `delay_ns` is the minimum clock period. `cells` is reported for information.

This is the starter task from `chip new-task`. Replace the design, the testbench
and this text with your own block.
""",
    "design/@NAME@.v": """// Starting design. A run may edit or add files in design/ only.
// Keep the module name and ports: eval/tb.v depends on them.
module @NAME@ (
    input  wire       clk,
    input  wire [7:0] a,
    input  wire [7:0] b,
    output reg  [8:0] sum
);
    always @(posedge clk) sum <= a + b;
endmodule
""",
    "eval/tb.v": """// Fixed testbench. It tries every pair of inputs and prints TB PASS once, or TB FAIL.
// It runs twice: on the Verilog in design/ and on the netlist made from it.
`timescale 1ns / 1ps
module tb;
    reg clk = 0;
    reg [7:0] a = 0, b = 0;
    wire [8:0] sum;
    reg [8:0] expected = 0;
    reg [15:0] pair;
    integer i, checks = 0, errors = 0;

    @NAME@ dut (.clk(clk), .a(a), .b(b), .sum(sum));

    always #5 clk = ~clk;

    // !== also counts an unknown output (x) as wrong.
    task check;
        begin
            checks = checks + 1;
            if (sum !== expected) begin
                errors = errors + 1;
                if (errors < 10) $display("ERROR: sum is %0d, expected %0d", sum, expected);
            end
        end
    endtask

    initial begin
        @(negedge clk);
        for (i = 0; i < 65536; i = i + 1) begin
            // An odd step visits all 65,536 pairs once, in a mixed order.
            pair = i * 40503;
            a = pair[15:8];
            b = pair[7:0];
            // Just before the rising edge the last sum must still be there.
            // Without a register it has already changed.
            #4 if (i > 0) check;
            expected = a + b;
            @(posedge clk);
            // Other values after the edge must not reach the output.
            #2 a = ~a;
            b = ~b;
            // Read well after the edge: the cell models add a delay of their own.
            @(negedge clk);
            check;
        end
        if (errors == 0) $display("TB PASS");
        else $display("TB FAIL (%0d errors in %0d checks)", errors, checks);
        $finish;
    end
endmodule
""",
    "eval/run.py": r'''#!/usr/bin/env python3
"""Fixed evaluator. Runs inside the tool container, never on the host.

/task is this task folder, read-only. /out is the working folder.
The last step writes /out/metrics.json, a JSON object of measurements.
task.toml names which of them is the objective and which are limits.

The design is not trusted. Its text is checked first, and what counts is the
synthesized netlist: it must hold library cells only and pass the testbench.
"""

import gzip
import json
import math
import re
import subprocess
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
TOP = "@NAME@"
CELLS = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd"
LIB_GZ = f"{CELLS}/lib/sky130_fd_sc_hd__tt_025C_1v80.lib.gz"
LIB = OUT / "cells.lib"
PERIOD_NS = 20.0
# Everything else that starts with $ talks to the simulator, not to the circuit.
ALLOWED_CALLS = {"$signed", "$unsigned", "$clog2", "$bits"}
# Escaped names, strings and comments: text that is not code.
NOT_CODE = re.compile(r'\\\S+|"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)


def run(*cmd):
    proc = subprocess.run(cmd, capture_output=True, text=True)
    # Everything printed here lands in log.txt next to the metrics.
    print(f"--- {' '.join(cmd)}\n{proc.stdout[-4000:]}\n{proc.stderr[-2000:]}")
    proc.check_returncode()
    return proc.stdout


def refuse(problems):
    """Stop with the reasons in the log. No metrics.json means no score."""
    print("\n".join(f"ERROR: {text}" for text in problems), flush=True)
    raise SystemExit(1)


def check_source(path, text):
    """Lines of one design file that address the simulator instead of describing a circuit."""
    # Blank out what is not code and keep the line breaks, so line numbers stay right.
    code = NOT_CODE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    problems = []
    for number, line in enumerate(code.split("\n"), 1):
        for word in re.findall(r"\$\w*|`include\b", line):
            if word not in ALLOWED_CALLS:
                problems.append(f"{path}:{number}: {word} is not allowed in a design")
    return problems


def check_netlist(text):
    """What makes a synthesized netlist unfit to measure. Empty when it is sound."""
    problems = []
    statements = [s.split() for s in re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S).split(";")]
    first = [words[0] for words in statements if words]
    # "endmodule" has no semicolon, so a second module would start inside its statement.
    if first.count("module") != 1 or first.count("endmodule") != 1 or statements[-1] != ["endmodule"]:
        problems.append("the netlist must be one flat module")
    for word in first:
        if word not in ("module", "input", "output", "wire", "assign", "endmodule"):
            if not word.startswith("sky130_fd_sc_hd__"):
                problems.append(f"the netlist has {word}, which is not a library cell")
    # The period below is 20 ns minus the slack. That holds only from one rising edge
    # of clk to the next, so latches and derived clocks have no valid number here.
    for pin, net in re.findall(r"\.(CLK|CLK_N|GATE|GATE_N)\s*\(\s*([^)]*?)\s*\)", text):
        if (pin, net) != ("CLK", "clk"):
            problems.append(f"every register must use the rising edge of clk, found .{pin}({net})")
    return problems


def simulate(name, *sources):
    """True when the testbench passes on these files."""
    binary = str(OUT / name)
    # -s tb: another top module in design/ does not run beside the testbench.
    run("iverilog", "-g2012", "-DFUNCTIONAL", "-DUNIT_DELAY=#1", "-s", "tb", "-o", binary,
        str(TASK / "eval" / "tb.v"), *sources)
    sim = run("vvp", binary)
    return sim.splitlines().count("TB PASS") == 1 and "TB FAIL" not in sim and "ERROR:" not in sim


def cell_area(report):
    """Total cell area in the Yosys report, or None. A cell of unknown area is not free."""
    found = re.findall(r"Chip area for .*?:\s*(\S+)", report)
    if not found or re.search(r"Area for cell type .* is unknown", report):
        return None
    return positive(found[-1])


def positive(text):
    """The number in text, or None when it is not finite and above zero."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def save(metrics):
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, allow_nan=False))


def main():
    # 1. Source. Refuse code that could print a result or stop the simulation.
    paths = sorted((TASK / "design").glob("*.v"))
    sources = [str(p) for p in paths]
    problems = [x for p in paths for x in check_source(p, p.read_text(errors="replace"))]
    if problems:
        refuse(problems)

    # 2. Function. A design that fails the testbench reports nothing else.
    if not simulate("sim", *sources):
        return save({"tests_passed": 0})

    # 3. Synthesis. Map to sky130 standard cells.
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
    problems = check_netlist((OUT / "netlist.v").read_text())
    if problems:
        refuse(problems)

    # 4. Function again, on the netlist. Verilog can behave one way in the simulator
    #    and another in synthesis. The circuit that is measured is the one tested here.
    models = [f"{CELLS}/verilog/primitives.v", f"{CELLS}/verilog/sky130_fd_sc_hd.v"]
    if not simulate("sim_gate", str(OUT / "netlist.v"), *models):
        print("ERROR: the synthesized netlist does not behave like the Verilog", flush=True)
        return save({"tests_passed": 0})

    # 5. Speed. The minimum clock period is the target minus the worst slack.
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
    slack = re.findall(r"METRIC wns (\S+)", run("sta", "-no_init", "-exit", str(OUT / "sta.tcl")))

    # 6. Report. A number that was not measured stops here. Never write a default.
    area = cell_area(report)
    try:
        delay = positive(PERIOD_NS - float(slack[0])) if len(slack) == 1 else None
    except ValueError:
        delay = None
    if area is None or delay is None:
        refuse([f"no valid {what} in the tool output"
                for what, value in (("cell area", area), ("clock period", delay)) if value is None])
    metrics = {"tests_passed": 1, "area_um2": round(area, 2), "delay_ns": round(delay, 4)}
    cells = re.findall(r"^\s*(\d+)\s+[0-9.eE+-]+\s+cells$", report, re.M)
    if cells:
        metrics["cells"] = int(cells[-1])
    save(metrics)


if __name__ == "__main__":
    main()
''',
}

SPICE = {
    "title": "Single-stage amplifier",
    "short": "Amplifier",
    "hint": "Raise the gain with a current-source load. Keep power under the limit and explain the bias point.",
    "metrics": {
        "gain_db": "gain",
        "power_uw": "power",
        "bandwidth_mhz": "bandwidth",
        "output_v": "output bias voltage",
    },
    "goals": {"bandwidth_mhz": "maximize", "power_uw": "minimize"},
    "objective": ("gain_db", "maximize"),
    "limits": [("gain_db", "min", 0), ("power_uw", "max", 100), ("bandwidth_mhz", "min", 1)],
    "spec.md": """Design a single-stage voltage amplifier in SkyWater sky130A, 1.8 V supply.

- Edit `design/@NAME@.spice`. Keep the interface: `.subckt @NAME@ in out vdd vss`.
- The testbench (`eval/tb.spice`) holds `in` at 0.7 V, loads `out` with 1 pF and
  measures the small-signal response at the tt corner, 27 C.
- Use only `X` instances of the 1.8 V sky130 transistors, sizes in microns: `w=2 l=0.5`.
  Allowed: `sky130_fd_pr__nfet_01v8`, `sky130_fd_pr__nfet_01v8_lvt`, `sky130_fd_pr__pfet_01v8`,
  `sky130_fd_pr__pfet_01v8_lvt` (L >= 0.35) and `sky130_fd_pr__pfet_01v8_hvt`.
- W is 0.42 to 100 and L is 0.15 to 100. `w` is the total width of all `nf` fingers.
  `nf`, `m` and `mult` are whole numbers from 1 to 100.
- A size is a plain number or `{w1}`, a name set before it on a `.param` line. Names are
  `w`, `l`, `m` or `nf` with a number. No expressions, unit suffixes or nested subcircuits.
- Sources, includes, simulator commands and any other line are refused.
- `out` must rest between the supplies, and `in` may take at most 0.1 uA, so that all
  the power comes from `vdd`.
- Objective: maximize `gain_db`, the low-frequency gain at 1 kHz. Below 0 dB it is not an amplifier.
- `power_uw` is supply current times 1.8 V. `bandwidth_mhz` is the -3 dB frequency.
- Only this corner and the small signal are measured: no other corners, mismatch,
  distortion, noise or layout.
- `design/tune.json` names the numbers a sizing search may change and their ranges.
  `chip tune @NAME@` tries values for them with no model. Keep it in step with the netlist.

This is the starter task from `chip new-task`. Replace the design, the testbench
and this text with your own circuit.
""",
    "design/@NAME@.spice": """* Starting design. A run may edit or add files in design/ only.
* Keep the subcircuit name and pin order: eval/tb.spice depends on them.
* Common-source stage with a diode-connected PMOS load.
* The sizes on the .param line are the numbers `chip tune` searches. See design/tune.json.
* Name them w, l, m or nf with a number. Other names could change a transistor model and are refused.
.subckt @NAME@ in out vdd vss
.param w1=2 l1=1 w2=1 l2=1
XM1 out in  vss vss sky130_fd_pr__nfet_01v8 w={w1} l={l1}
XM2 out out vdd vdd sky130_fd_pr__pfet_01v8 w={w2} l={l2}
.ends @NAME@
""",
    "design/tune.json": """{
 "parameters": [
  {"name": "w1", "file": "@NAME@.spice", "min": 0.5, "max": 20, "step": 0.05, "log": true},
  {"name": "l1", "file": "@NAME@.spice", "min": 0.15, "max": 4, "step": 0.05, "log": true},
  {"name": "w2", "file": "@NAME@.spice", "min": 0.5, "max": 20, "step": 0.05, "log": true},
  {"name": "l2", "file": "@NAME@.spice", "min": 0.15, "max": 8, "step": 0.05, "log": true}
 ]
}
""",
    "eval/tb.spice": """* Fixed testbench. Lines that start with METRIC are read by eval/run.py.
.lib /foss/pdks/sky130A/libs.tech/ngspice/sky130.lib.spice tt
.include /task/design/@NAME@.spice
.temp 27

Vdd  vdd 0 1.8
Vss  vss 0 0
Vin  in  0 dc 0.7 ac 1
CL   out 0 1p
Xdut in out vdd vss @NAME@

.control
op
let idd = -i(Vdd)
echo METRIC idd $&idd
let iin = -i(Vin)
echo METRIC iin $&iin
echo METRIC vout_dc $&v(out)
ac dec 20 1k 100G
meas ac gain_db find vdb(out) at=1k
echo METRIC gain_db $&gain_db
let corner_db = gain_db - 3
meas ac f3db when vdb(out)=corner_db fall=1
echo METRIC f3db $&f3db
quit
.endc
.end
""",
    "eval/run.py": r'''#!/usr/bin/env python3
"""Fixed evaluator. Runs inside the tool container, never on the host.

/task is this task folder, read-only. /out is the working folder.
The last step writes /out/metrics.json, a JSON object of measurements.
task.toml names which of them is the objective and which are limits.

The design is not trusted. An ideal source would beat any transistor, so the
netlist is checked line by line before ngspice reads it.
"""

import itertools
import json
import re
import subprocess
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
TOP = "@NAME@"
PINS = ["in", "out", "vdd", "vss"]
VDD = 1.8

# The devices a design may use, with the smallest width and length in um.
# To allow another transistor, add its line. Other devices have other pins and sizes.
DEVICES = {
    "sky130_fd_pr__nfet_01v8": (0.42, 0.15),
    "sky130_fd_pr__nfet_01v8_lvt": (0.42, 0.15),
    "sky130_fd_pr__pfet_01v8": (0.42, 0.15),
    "sky130_fd_pr__pfet_01v8_lvt": (0.42, 0.35),
    "sky130_fd_pr__pfet_01v8_hvt": (0.42, 0.15),
}
MAX_UM = 100
MAX_COPIES = 100

# Every measurement the testbench prints, with the range a working circuit can give.
# A value outside it means a broken circuit or a broken test, not a good result.
RANGES = {
    "idd": (1e-9, 0.1),  # A from vdd
    "iin": (-1e-7, 1e-7),  # A from the input source, which power_uw does not count
    "vout_dc": (-0.001, VDD + 0.001),  # V, between the supplies
    "gain_db": (-120, 120),
    "f3db": (1e3, 1e11),  # Hz, the span of the AC sweep
}
NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?")
# Other names could replace a constant inside the transistor models.
PARAM = re.compile(r"(?:w|l|m|nf)\d+")


def device_problem(words, params):
    """Why one X line is not a transistor of a valid size, or None when it is."""
    names = list(itertools.takewhile(lambda w: "=" not in w, words[1:]))
    model = names[-1] if names else ""
    if model not in DEVICES:
        return "not a device this task allows"
    if len(names) != 5 or not all(re.fullmatch(r"\w+", net) for net in names[:4]):
        return "a transistor has four nets: drain, gate, source and body"
    size = {}
    for word in words[1 + len(names) :]:
        key, _, value = word.partition("=")
        if key not in ("w", "l", "nf", "m", "mult") or key in size:
            return f"{word} is unknown or repeated"
        if re.fullmatch(r"\{\w+\}", value):
            size[key] = params.get(value[1:-1])
        elif NUMBER.fullmatch(value):
            size[key] = float(value)
        if size.get(key) is None:
            return f"{word} is not a plain number or a known .param name"
    for key in ("nf", "m", "mult"):
        if not 1 <= size.get(key, 1) <= MAX_COPIES or size.get(key, 1) % 1:
            return f"{key} must be a whole number from 1 to {MAX_COPIES}"
    for key, least in zip(("w", "l"), DEVICES[model]):
        if not least <= size.get(key, 0) <= MAX_UM:
            return f"{key} must be {least} to {MAX_UM} um"
    if size["w"] / size.get("nf", 1) < DEVICES[model][0]:
        return f"each finger must be at least {DEVICES[model][0]} um wide"
    return None


def check_netlist(text):
    """Every line the design may not contain, with the reason. Empty when it is sound.

    Only what is listed here is accepted. A line that is not understood is refused.
    """
    problems, lines = [], []
    for raw in text.lower().split("\n"):
        # A comment starts with * on its own line, or with ; or a separate $ after code.
        line = re.split(r";|\s\$\s", raw)[0].strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and lines:
            lines[-1] += " " + line[1:]
        else:
            lines.append(line)

    params, devices, state = {}, 0, "before"
    for line in lines:
        words = re.sub(r"\s*=\s*", "=", line).split()
        problem = None
        if not re.fullmatch(r"[\w.+\-={} \t]+", line, re.ASCII):
            problem = "has a character this check does not read"
        elif state == "before" and words[0] == ".subckt":
            state = "inside"
            if words[1:] != [TOP, *PINS]:
                problem = f"must be .subckt {TOP} {' '.join(PINS)}"
        elif state == "inside" and words[0] == ".ends" and words[1:] in ([], [TOP]):
            state = "closed"
        elif state == "inside" and words[0] == ".param":
            for word in words[1:]:
                name, _, value = word.partition("=")
                if name in params or not PARAM.fullmatch(name) or not NUMBER.fullmatch(value):
                    problem = f"{word} must be a new name such as w1 and a plain number"
                    break
                params[name] = float(value)
        elif state == "inside" and words[0].startswith("x"):
            devices += 1
            problem = device_problem(words, params)
        else:
            problem = "not a transistor or a .param line inside the subcircuit"
        if problem:
            problems.append(f"{line}  <- {problem}")
    if state != "closed" or not devices:
        problems.append(f"needs one closed .subckt {TOP} with at least one transistor")
    return problems


def read_measurements(text):
    """The numbers the testbench printed as "METRIC name value", and what is wrong with them."""
    found = {}
    for line in text.splitlines():
        if line.startswith("METRIC "):
            name, _, value = line[7:].strip().partition(" ")
            found.setdefault(name, []).append(value.strip())
    raw, problems = {}, []
    for name, (low, high) in RANGES.items():
        values = found.get(name, [])
        try:
            value = float(values[0]) if len(values) == 1 else None
        except ValueError:
            value = None  # ngspice prints "failed" or nothing when there is no answer
        # A comparison with nan is false, so nan is refused here too.
        if value is not None and low <= value <= high:
            raw[name] = value
        else:
            shown = ", ".join(v or "no value" for v in values) or "nothing"
            problems.append(f"{name} must be one number from {low:g} to {high:g}, found {shown}")
    return raw, problems


def main():
    # 1. Netlist. Nothing that fails this check is simulated.
    design = TASK / "design" / f"{TOP}.spice"
    problems = check_netlist(design.read_text(encoding="utf-8", errors="replace"))
    if problems:
        print("Not allowed in the design file:\n" + "\n".join(problems) + "\n", flush=True)
        raise SystemExit(1)

    # 2. Simulation.
    proc = subprocess.run(
        ["ngspice", "-b", str(TASK / "eval" / "tb.spice")], capture_output=True, text=True
    )
    # Everything printed here lands in log.txt next to the metrics.
    print(f"{proc.stdout[-6000:]}\n{proc.stderr[-3000:]}")
    proc.check_returncode()

    # 3. Measurements. One that is missing or impossible stops here, without
    #    metrics.json, and the trial is invalid. Never write a default value.
    raw, problems = read_measurements(proc.stdout)
    if problems:
        print("\n".join(f"ERROR: {text}" for text in problems), flush=True)
        raise SystemExit(1)
    metrics = {
        "gain_db": round(raw["gain_db"], 4),
        "power_uw": round(raw["idd"] * VDD * 1e6, 4),
        "bandwidth_mhz": round(raw["f3db"] / 1e6, 4),
        "output_v": round(raw["vout_dc"], 4),
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, allow_nan=False))


if __name__ == "__main__":
    main()
''',
}

TEMPLATES = {"rtl": RTL, "spice": SPICE}


DIRECTIONS = ("minimize", "maximize")
# Optional fields a task may set so Studio can describe it without code changes.
DISPLAY = {"title": 80, "short": 24, "hint": 300}


def number(value):
    """A finite int or float. TOML also has nan, inf and integers too large for a float."""
    return type(value) in (int, float) and abs(value) <= sys.float_info.max


def problems(config):
    """What stops a task definition from running, in plain words. Empty when it is sound."""
    found = []
    if not isinstance(config.get("pdk"), str) or not config.get("pdk"):
        found.append("pdk must name the process kit")
    run = config.get("eval")
    if not isinstance(run, dict) or not isinstance(run.get("cmd"), str):
        found.append("[eval] needs cmd, the command that writes /out/metrics.json")
    elif not number(run.get("timeout_s")) or run["timeout_s"] <= 0:
        found.append("[eval] needs timeout_s, a positive number of seconds")
    goal = config.get("objective")
    if (
        not isinstance(goal, dict)
        or not isinstance(goal.get("metric"), str)
        or goal.get("direction") not in DIRECTIONS
    ):
        found.append(
            '[objective] needs metric and direction = "minimize" or "maximize"'
        )
    limits = config.get("constraints", [])
    if not isinstance(limits, list):
        limits = []
        found.append("constraints must be [[constraints]] tables")
    for rule in limits:
        if (
            not isinstance(rule, dict)
            or not isinstance(rule.get("metric"), str)
            or not any(bound in rule for bound in ("min", "max"))
            or not all(number(rule[b]) for b in ("min", "max") if b in rule)
        ):
            found.append("each [[constraints]] needs metric and a numeric min or max")
            break
    for key, size in DISPLAY.items():
        if key in config and (
            not isinstance(config[key], str) or not 0 < len(config[key]) <= size
        ):
            found.append(f"{key} must be text of up to {size} characters")
    names = config.get("metrics", {})
    if not isinstance(names, dict) or not all(
        isinstance(v, str) and 0 < len(v) <= 60 for v in names.values()
    ):
        names = {}
        found.append("[metrics] maps each metric code to a short plain name")
    goals = config.get("goals", {})
    if not isinstance(goals, dict) or not all(v in DIRECTIONS for v in goals.values()):
        found.append('[goals] maps a metric to "minimize" or "maximize"')
    elif names and isinstance(goal, dict):
        known = {
            goal.get("metric"),
            *names,
            *(r.get("metric") for r in limits if isinstance(r, dict)),
        }
        unknown = sorted(set(goals) - known)
        if unknown:
            found.append(
                f"[goals] names metrics missing from [metrics]: {', '.join(unknown)}"
            )
    return found


def listing():
    """Every task in the checkout with the fields a person or a script needs to choose one."""
    rows = []
    for path in sorted((cli.ROOT / "tasks").glob("*/*/task.toml")):
        row = {
            "name": path.parent.name,
            "domain": path.parent.parent.name,
            "path": str(path.parent.relative_to(cli.ROOT)),
        }
        try:
            task = tomllib.loads(path.read_text())
            row["problems"] = problems(task)
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            task, row["problems"] = {}, [f"task.toml cannot be read: {exc}"]
        if not row["problems"]:
            row.update(
                pdk=task["pdk"],
                title=task.get("title", ""),
                objective=task["objective"],
                goals=task.get("goals", {}),
                constraints=task.get("constraints", []),
                metrics=task.get("metrics", {}),
                timeout_s=task["eval"]["timeout_s"],
            )
        rows.append(row)
    return rows


def limit_text(rule):
    parts = [
        f"{sign} {rule[bound]:g}"
        for bound, sign in (("min", "≥"), ("max", "≤"))
        if bound in rule
    ]
    return f"{rule['metric']} {' and '.join(parts)}"


def _check_name(tasks, name):
    taken = sorted(p.parent.name for p in tasks.glob(f"*/{name}"))
    if taken:
        raise ValueError(
            f"A task named {name} already exists in tasks/{taken[0]}/. Task names are unique."
        )


def _publish(draft, folder):
    # Names are shared by all domains. Hold the directory lock just for the
    # final check and rename. An interrupted writer leaves no lock file.
    tasks = folder.parent.parent
    lock = None
    try:
        if os.name == "posix":
            import fcntl

            lock = os.open(tasks, os.O_RDONLY)
            fcntl.flock(lock, fcntl.LOCK_EX)
        _check_name(tasks, folder.name)
        draft.rename(folder)
    finally:
        if lock is not None:
            os.close(lock)


def create(target, template=None):
    """Write a starter task and return its folder. Nothing existing is overwritten."""
    domain, _, name = target.partition("/")
    if not NAME.fullmatch(domain) or not NAME.fullmatch(name):
        raise ValueError(
            "Use <domain>/<name>, for example analog/bias. Each part takes 2 to 24"
            " lowercase letters, digits or underscores and starts with a letter."
        )
    tasks = cli.ROOT / "tasks"
    _check_name(tasks, name)
    kind = template or ("rtl" if domain == "digital" else "spice")
    if kind not in TEMPLATES:
        raise ValueError("Choose the rtl or spice template.")
    files = dict(TEMPLATES[kind])
    metric, direction = files.pop("objective")
    table = {
        "@OBJECTIVE@": metric,
        "@DIRECTION@": direction,
        "@LIMITS@": "\n".join(
            f'[[constraints]]\nmetric = "{key}"\n{bound} = {value}\n'
            for key, bound, value in files.pop("limits")
        ),
        "@METRICS@": "".join(f'{k} = "{v}"\n' for k, v in files.pop("metrics").items()),
        "@GOALS@": "".join(f'{k} = "{v}"\n' for k, v in files.pop("goals").items()),
        **{f"@{key.upper()}@": files.pop(key) for key in DISPLAY},
    }
    text = TOML
    for mark, value in table.items():
        text = text.replace(mark, value)
    files["task.toml"] = text
    folder = tasks / domain / name
    try:
        folder.parent.mkdir(parents=True, exist_ok=True)
        # Stage on the destination filesystem, one level below the task
        # catalogue's */*/task.toml pattern, until every file has closed.
        with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".new-task-") as work:
            draft = Path(work) / "draft"
            for path, text in files.items():
                dest = draft / path.replace("@NAME@", name)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(text.replace("@NAME@", name))
            _publish(draft, folder)
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise ValueError(
                f"No space left on device. Free space in {tasks} and retry creating {target}."
            ) from exc
        raise
    return folder
