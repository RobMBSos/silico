"""Trace both register ranks in a flat SKY130 netlist, then replay extracted paths."""

import hashlib
import json
import re
import subprocess
from collections import Counter
from functools import lru_cache

from harness import cli, places
from scripts import interface_stress, verify_routes as vr
from scripts.verify_routes import require

INSTANCE = re.compile(r"^ (sky130_fd_sc_hd__\w+)\s+(\S+)\s+\((.*?)\);", re.M | re.S)
PIN = re.compile(r"\.(\w+)\(\s*(\S+?)\s*\)")
INPUTS = vr.PORTS["input"]
MODES = {"setup": "max", "hold": "min"}


def partition(text, lib):
    """Trace connections, never infer a signal's purpose from a flattened cell name."""
    cells = INSTANCE.findall(text)
    require(len(cells) == text.count(" sky130_fd_sc_hd__") and "assign " not in text,
            "Unexpected form of the final SKY130 netlist")
    driver, registers, counts, areas = {}, {}, Counter(), Counter()
    area = places.widths(lib, 1)
    for kind, name, pins in cells:
        if places.EMPTY.search(kind):
            continue
        ports = dict(PIN.findall(pins))
        outputs = ports.keys() & {"Q", "X", "Y"}
        require(len(outputs) == 1 or not outputs and name.startswith("clkload"), f"Unexpected outputs of {kind}")
        if "Q" in outputs:
            require(set(ports) == {"D", "Q", "CLK"} and re.fullmatch(r"_\d+_", name)
                    and "__dfxtp_" in kind and name not in registers, f"Unexpected register {name}")
            registers[name] = ports["D"]
            category = "register"
        elif name.startswith("hold"):
            category = "hold"
        elif name.startswith("clk"):
            category = "clock"
        else:
            category = "buffer" if places.BUFFER.search(kind) else "logic"
        if outputs:
            net = ports.pop(next(iter(outputs)))
            require(net not in driver and net not in INPUTS, "Multiple net drivers")
            driver[net] = name, tuple(ports.values())
        counts[category] += 1
        areas[category] += area[kind]

    @lru_cache(maxsize=None)
    def sources(net):
        if net in INPUTS:
            return {net}
        name, inputs = driver[net]
        if name in registers:
            return {name}
        return set().union(*(sources(signal) for signal in inputs))

    def flop(port):
        drivers = sources(port)
        require(len(drivers) == 1 and drivers <= registers.keys(), f"Missing output register for {port}")
        return next(iter(drivers))

    def inputs(group):
        return set().union(*(sources(registers[reg]) for reg in group))

    v2 = {flop("out_valid")}
    v1 = inputs(v2) - {"rst"}
    p2 = {flop(f"p[{i}]") for i in range(32)}
    p1 = inputs(p2)
    require(len(v1) == 1 and inputs(v2) == v1 | {"rst"} and inputs(v1) == {"in_valid", "rst"},
            "The two valid registers are not connected as expected")
    require(len(p2) == len(p1) == 32 and inputs(p1) == INPUTS - {"in_valid", "rst"}
            and len(registers) == 66 and registers.keys() == p1 | p2 | v1 | v2,
            "Expected two ranks of 33 registers")
    low = inputs({flop("p[0]")})
    bit_zero = {reg for reg in p1 if inputs({reg}) == {"a[0]", "b[0]"}}
    require(len(low) == 2 and len(bit_zero) == 1 and bit_zero <= low,
            "Wrong connections to the low product bit")
    ranks = {k: (sorted(left), sorted(right)) for k, left, right in (("valid", v1, v2), ("product", p1, p2))}
    return ranks, dict(cells=dict(counts), area_um2={k: round(v, 4) for k, v in areas.items()},
                       total_um2=round(sum(areas.values()), 4))


def replay_files(final):
    return {"circuit.v": final / "nl/mul_pair.nl.v",
            **{f"{wire}.spef": final / f"spef/{wire}/mul_pair.{wire}.spef" for wire in ("min", "nom", "max")}}


def commands(ranks):
    """Use only the frozen constraints and numeric register names verified above."""
    sdc = sorted(line.replace("current_design mul16", "current_design mul_pair")
                 for line in vr.interface(load="0.033442"))
    script = ["set -e", "sha256sum /circuit.v /min.spef /nom.spef /max.spef"]
    for corner in vr.CORNERS:
        wire, process = corner.split("_", 1)
        script.extend([f"echo 'SILICO_CORNER {corner}'", "cat > /tmp/paths.tcl <<'SCRIPT'",
                       f"read_liberty {interface_stress.MODEL}{process}.lib.gz", "read_verilog /circuit.v",
                       "link_design mul_pair", f"read_spef /{wire}.spef", *sdc,
                       "check_setup -verbose", "report_parasitic_annotation -report_unannotated"])
        for mode, delay in MODES.items():
            script.extend([f'puts "SILICO_PATH all {mode}"',
                           f"report_checks -path_delay {delay} -digits 6 -format full_clock_expanded"])
        for group, (left, right) in ranks.items():
            src = " ".join(cell + "/CLK" for cell in left)
            dst = " ".join(cell + "/D" for cell in right)
            for mode, delay in MODES.items():
                script.extend([f'puts "SILICO_PATH {group} {mode}"',
                               f"report_checks -from [get_pins {{{src}}}] -to [get_pins {{{dst}}}] "
                               f"-path_delay {delay} -digits 6 -format full_clock_expanded"])
        script.extend(['puts "SILICO_SLEW"', "report_check_types -max_slew -violators -digits 6",
                       "exit", "SCRIPT", "sta -no_init -no_splash -exit /tmp/paths.tcl"])
    return "\n".join(script) + "\n"


def replay(final, ranks, image, target):
    require(re.fullmatch(r"sha256:[a-f0-9]{64}", image), "Need the measured tool image")
    mounts = [v for k, f in replay_files(final).items() for v in ("-v", f"{f}:/{k}:ro")]
    cmd = ["docker", "run", "--rm", "-i", "--network", "none", "--pull=never",
           "--cpus=2", "--memory=3g", *cli.run_as(), *mounts, "--entrypoint", "/bin/bash",
           "-w", "/tmp", image, "-lc", "exec /bin/bash -s"]
    with target.open("xb") as log:
        subprocess.run(cmd, input=commands(ranks).encode(), stdout=log, stderr=subprocess.STDOUT, check=True, timeout=240)


def slack_path(report, group, mode, corner, ranks):
    slack = re.findall(r"^ +(-?\d+\.\d+) +slack \(", report, re.M)
    require(report.count("Startpoint: ") == len(slack) == 1, f"Missing {group} {mode} path at {corner}")
    path = vr.critical(f"=== {corner} Corner ===\n{report}", mode, corner, float(slack[0]))
    if group != "all":
        left, right = ranks[group]
        require(path["from"] in left and path["to"] in right, "Unexpected register path")
        rows = vr.path_rows(report.split("data arrival time")[0], 0, path["arrival_ns"], corner)
        launch = next(total for label, _, total in rows if f" {path['from']}/CLK " in label)
        delayed = [row for row in rows if re.match(r"[v^] hold\d+/", row[0])]
        credit = re.findall(r"^ +(-?\d+\.\d+) +[-\d.]+ +clock reconvergence pessimism$", report, re.M)
        require(len(credit) == 1, "Missing clock reconvergence adjustment")
        path.update(launch_clock_ns=launch, skew_ns=round(path["capture_clock_ns"] - launch, 6),
                    pessimism_adjustment_ns=float(credit[0]), hold_cells=len(delayed),
                    hold_cell_increments_ns=round(sum(d for _, d, _ in delayed), 6))
    return path


def corner_paths(chunk, corner, ranks, metrics, unloaded):
    section, slew = chunk.split("SILICO_SLEW\n")
    pins = re.findall(r"^(\S+) +0.750000 +(\d+\.\d+) +(-\d+\.\d+) \(VIOLATED\)$", slew, re.M)
    require(len(pins) == slew.count("VIOLATED") == metrics["design__max_slew_violation__count__corner:" + corner]
            and all(abs(0.75 - float(value) - float(margin)) <= vr.ROUNDING_NS for _, value, margin in pins),
            f"Different slew report at {corner}")
    header, *parts = section.split("SILICO_PATH ")
    clean = [s.strip() for s in header.strip().splitlines() if not re.match(
        r"Warning 198: /circuit.v line \d+, module sky130_fd_sc_hd__(?:fill|tapvpwrvgnd)_\d+ not found\. ", s)]
    require(clean[:2] == [corner, f"Found {len(unloaded)} unannotated drivers."]
            and sorted(clean[2:-1]) == unloaded and clean[-1] == "Found 0 partially unannotated drivers.",
            f"Unexpected warning or incomplete parasitics at {corner}")
    expected = [(group, mode) for group in ("all", *ranks) for mode in MODES]
    paths = {group: {} for group in ("all", *ranks)}
    for (group, mode), body in zip(expected, parts, strict=True):
        label, report = body.split("\n", 1)
        require(label == f"{group} {mode}", "Unexpected timing report order")
        paths[group][mode] = slack_path(report, group, mode, corner, ranks)
    for mode in MODES:
        whole = paths["all"][mode]["slack_ns"]
        boundary = min(paths[group][mode]["slack_ns"] for group in ranks)
        require(whole <= boundary + vr.ROUNDING_NS
                and abs(whole - metrics[f"timing__{mode}__ws__corner:{corner}"]) <= vr.ROUNDING_NS
                and abs(boundary - metrics[f"timing__{mode}_r2r__ws__corner:{corner}"]) <= vr.ROUNDING_NS,
                f"Different {mode} slack at {corner}")
    return dict(paths, slew_violations={name: float(value) for name, value, _ in pins})


def analyze(final, lib, log):
    """Check all six reports per corner. A passing internal path cannot approve the whole design."""
    net = vr.text(final / "nl/mul_pair.nl.v")
    ranks, cells = partition(net, lib)
    vr.constraints(vr.text(final / "sdc/mul_pair.sdc").replace("current_design mul_pair\n", "current_design mul16\n"))
    config = json.loads(vr.text(final.parent / "resolved.json"))
    require(config.get("DESIGN_NAME") == "mul_pair" and config.get("OUTPUT_CAP_LOAD") == 33.442
            and config.get("FP_CORE_UTIL") == 40 and config.get("CTS_DISTANCE_BETWEEN_BUFFERS") == 150,
            "Expected the first attempt at the fixed layout settings")
    metrics = json.loads(vr.text(final / "metrics.json"))
    header, *segments = log.split("SILICO_CORNER ")
    recorded = re.findall(r"^([a-f0-9]{64})  /(\S+)$", header, re.M)
    require(len(recorded) == 4, "Missing input digest")
    for name, path in replay_files(final).items():
        with path.open("rb") as stream:
            require((hashlib.file_digest(stream, "sha256").hexdigest(), name) in recorded, f"Changed {name}")
    unloaded = sorted(x + "/X" for x in re.findall(
        r"^ sky130_fd_sc_hd__clkbuf_\d+ (clkload\d+) \(\.A\([\w$]+\)\);$", net, re.M))
    rows = {c: corner_paths(chunk, c, ranks, metrics, unloaded)
            for c, chunk in zip(vr.CORNERS, segments, strict=True)}
    worst = {}
    for group in ("all", *ranks):
        worst[group] = {}
        for mode in MODES:
            corner = min(rows, key=lambda c: rows[c][group][mode]["slack_ns"])
            path = rows[corner][group][mode]
            if group == "all":
                require(abs(path["slack_ns"] - metrics[f"timing__{mode}__ws"]) <= vr.ROUNDING_NS,
                        "Inconsistent aggregate slack")
            worst[group][mode] = dict(path, corner=corner, after_extra_skew_ns=round(path["slack_ns"] - 0.25, 6))
    return dict(area=cells, corners=rows, worst=worst,
                boundary_passed=all(worst[group][mode]["slack_ns"] >= 0 for group in ranks for mode in MODES))
