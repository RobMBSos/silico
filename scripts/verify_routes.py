"""Read the independent OpenROAD timing evidence behind the 20 ns multiplier layouts.

These constraints and report labels belong to the reference toolchain. Treat a change
as a reason to review the assumptions before comparing the numbers.
"""

import hashlib
import json
import math
import re
from pathlib import Path

CORNERS = tuple(f"{w}_{p}" for w in ("min", "nom", "max")
                for p in ("ff_n40C_1v95", "tt_025C_1v80", "ss_100C_1v60"))
REPORTS = Path("runs/full/55-openroad-stapostpnr")
PORTS = {
    "input": {"rst", "in_valid", *(f"{p}[{i}]" for p in "ab" for i in range(16))},
    "output": {"out_valid", *(f"p[{i}]" for i in range(32))},
}
CONSTRAINTS = {"current_design mul16", "create_clock -name clk -period 20.0000 [get_ports {clk}]",
               "set_clock_transition 0.1500 [get_clocks {clk}]", "set_clock_uncertainty 0.2500 clk",
               "set_propagated_clock [get_clocks {clk}]", "set_timing_derate -early 0.9500",
               "set_timing_derate -late 1.0500", "set_max_transition 0.7500 [current_design]",
               "set_max_capacitance 0.2000 [current_design]", "set_max_fanout 10.0000 [current_design]"}
KINDS = {"input port": "input", "output port": "output", "rising edge-triggered flip-flop": "register"}
# Arrival, required and slack each round independently to six places in ns. Allow one
# last-place unit apiece (3 fs) for report comparisons only. Acceptance still uses zero.
ROUNDING_NS = 0.000003


def require(ok, message):
    if not ok:
        raise ValueError(message)


def text(path):
    require(path.is_file() and path.absolute() == path.resolve(), f"Missing or redirected timing report {path.name}")
    return path.read_text(encoding="utf-8")


def interface(load="0.0334"):
    """Return all expected SDC commands including the drivers and output loads."""
    drives = {pin: "inv_2" for pin in PORTS["input"]} | {"clk": "clkinv_2"}
    return CONSTRAINTS | {
        f"set_{kind}_delay 4.0000 -clock [get_clocks {{clk}}] -add_delay [get_ports {{{port}}}]"
        for kind, names in PORTS.items() for port in names
    } | {
        f"set_driving_cell -lib_cell sky130_fd_sc_hd__{cell} -pin {{Y}} "
        f"-input_transition_rise 0.0000 -input_transition_fall 0.0000 [get_ports {{{pin}}}]"
        for pin, cell in drives.items()
    } | {f"set_load -pin_load {load} [get_ports {{{pin}}}]" for pin in PORTS["output"]}


def constraints(sdc):
    """Check all interface delays. A hold slack with a 4 ns input assumption is conditional."""
    actual = [line.strip() for line in sdc.splitlines() if line.strip() and not line.startswith("#")]
    require(sorted(actual) == sorted(interface()), "Changed 20 ns multiplier interface or timing constraints")


ROW = re.compile(r"(?:^| )(-?\d+\.\d{6}) +(-?\d+\.\d{6}) +([v^] .+|[a-z][a-z ]+(?:\(.*\))?)$")
EDGE = "clock clk (rise edge)"


def path_rows(part, initial, end, corner):
    """Re-add every incremental delay, including the expanded clock tree when present."""
    rows = []
    last = 0
    for line in part.splitlines():
        match = ROW.search(line)
        if not match:
            continue
        delay, total, label = match.groups()
        delay, total = float(delay), float(total)
        require(abs(last + delay - total) <= ROUNDING_NS + 1e-12, f"Bad delay sum at {corner}")
        rows.append((label, delay, total))
        last = total
    require(len(rows) >= 3 and rows[0] == (EDGE, initial, initial) and last == end,
            f"Missing or inconsistent path rows at {corner}")
    return rows


def check_path(path, mode, corner, result):
    """Require the printed pins, capture edge and timing assumptions to agree with the path title."""
    body = path.split("data arrival time", 1)
    data = path_rows(body[0], 0, result["arrival_ns"], corner)
    edge = 20 if mode == "setup" else 0
    check = path_rows(body[1].split("data required time", 1)[0], edge, result["required_ns"], corner)
    signals = [label.split()[1] for label, _, _ in data if label.startswith(("^ ", "v "))]
    start, stop = result["from"], result["to"]
    output = result["to_type"] == "output"
    require(signals and signals[-1] == (stop if output else stop + "/D"), f"Wrong data endpoint at {corner}")
    if result["from_type"] == "input":
        require(signals[:2] == ["input", start], f"Wrong input port at {corner}")
    else:
        require(start + "/CLK" in signals and start + "/Q" in signals, f"Wrong launch register at {corner}")
    uncertainties = [i for i, row in enumerate(check) if row[0] == "clock uncertainty"]
    require(len(uncertainties) == 1 and check[uncertainties[0]][1] == (-0.25 if edge else 0.25),
            f"Wrong clock uncertainty at {corner}")
    result["capture_clock_ns"] = round(check[uncertainties[0] - 1][2] - edge, 6)
    if output:
        require(check[-1][:2] == ("output external delay", -4) and result["capture_clock_ns"] == 0,
                f"Wrong output delay at {corner}")
    else:
        require(check[-1][0] == f"library {mode} time" and f" {stop}/CLK " in body[1],
                f"Wrong capture register at {corner}")


def critical(report, mode, corner, expected, *, external=4):
    """Check the worst path in one max/min report against the corner metric and the arrival/required times."""
    kind = {"setup": "max", "hold": "min"}[mode]
    first = report.split("Startpoint: ", 2)
    require(len(first) >= 2 and f" {corner} Corner " in first[0], f"Missing first {mode} path at {corner}")
    path = "Startpoint: " + first[1]
    require(f"Path Type: {kind}\n" in path and "Path Group: clk\n" in path, f"Unexpected path group at {corner}")
    result = {}
    for key, label in (("from", "Startpoint"), ("to", "Endpoint")):
        endpoint = re.search(rf"^{label}: (\S+) \((.+) clocked by clk\)$", path, re.M)
        require(endpoint and endpoint[2] in KINDS, f"Unknown {label} at {corner}")
        port, role = endpoint[1], KINDS[endpoint[2]]
        require(role == "register" or port in PORTS[role], f"Unexpected multiplier port at {corner}")
        result[key] = port
        result[key + "_type"] = role
    require(result["from_type"] != "output" and result["to_type"] != "input", f"Reversed path at {corner}")
    times = {}
    for field in ("arrival", "required"):
        value = re.search(rf"^ +(-?\d+\.\d+) +data {field} time\s*$", path, re.M)
        require(value, f"Missing {field} at {corner}")
        times[field] = float(value[1])
    slack = re.search(r"^ +(-?\d+\.\d+) +slack \((MET|VIOLATED)\)", path, re.M)
    calculated = (times["required"] - times["arrival"]) * (1 if mode == "setup" else -1)
    require(slack and math.isfinite(expected) and (float(slack[1]) >= 0) == (slack[2] == "MET")
            and abs(calculated - expected) <= ROUNDING_NS and abs(float(slack[1]) - expected) <= ROUNDING_NS,
            f"Conflicting {mode} slack at {corner}")
    result.update(arrival_ns=times["arrival"], required_ns=times["required"], slack_ns=expected)
    check_path(path, mode, corner, result)
    if result["from_type"] == "input":
        delay = re.findall(r"^ +(-?\d+\.\d+) +(-?\d+\.\d+) [\^v] input external delay", path, re.M)
        require(delay == [(f"{external:.6f}", f"{external:.6f}")], f"Different external input delay at {corner}")
        # This excludes external input delay. It is not a clock period.
        result["input_path_ns"] = round(times["arrival"] - external, 6)
    return result


def replay_files(raw):
    """Keep the saved, routed netlist and all three wire models tied to the same layout."""
    final = raw / "runs/full/final"
    files = {"circuit.v": final / "nl/mul16.nl.v"}
    files.update({f"{w}.spef": final / f"spef/{w}/mul16.{w}.spef" for w in ("min", "nom", "max")})
    for file, path in files.items():
        require(path.resolve() == path and path.is_file() and path.stat().st_size,
                f"Missing or redirected STA input {file}")
    return files


def replay_inputs(raw):
    files = replay_files(raw)
    hashes = {}
    for name, path in files.items():
        with path.open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    # Clock-tree synthesis adds load cells with just the A input. Their outputs
    # have no net and therefore no SPEF. No connected driver gets this exception.
    loads = re.findall(r"^\s*sky130_fd_sc_hd__clkbuf_\d+ (clkload\d+) \(\.A\([\w$]+\)\);$",
                       text(files["circuit.v"]), re.M)
    return dict(sha256=hashes, unconnected_outputs=sorted(f"{name}/X" for name in loads))


def read_layout(raw):
    """Check all 18 paths, including the ones in rejected layouts."""
    config = json.loads(text(raw / REPORTS / "config.json"))
    require(config.get("OUTPUT_CAP_LOAD") == 33.442, "Unexpected output load in fF")
    metrics = json.loads(text(raw / "runs/full/final/metrics.json"))
    area = metrics["design__instance__area__stdcell"]
    require(type(area) in (float, int) and math.isfinite(area) and area > 0, "Invalid placed standard-cell area")
    report = dict(clock_ns=20, external_input_ns=4, external_output_ns=4, uncertainty_ns=0.25,
                  output_load_ff=config["OUTPUT_CAP_LOAD"], placed_stdcell_um2=area,
                  inputs=replay_inputs(raw), corners={})
    for corner in CORNERS:
        root = raw / REPORTS / corner
        constraints(text(root / "resolved.sdc"))
        row = report["corners"][corner] = {}
        for mode, name in (("setup", "max.rpt"), ("hold", "min.rpt")):
            key = f"timing__{mode}__ws__corner:{corner}"
            value = metrics[key]
            require(type(value) in (float, int), f"Invalid {key}")
            row[mode] = critical(text(root / name), mode, corner, value)
            r2r = metrics[key.replace("__ws", "_r2r__ws")]
            # OpenROAD emits positive infinity for an empty register-to-register path group.
            require(type(r2r) in (float, int) and r2r >= value - ROUNDING_NS, f"Bad register path group at {corner}")
            row[mode]["register_slack_ns"] = r2r if math.isfinite(r2r) else None
    for mode in ("setup", "hold"):
        key = f"timing__{mode}__ws"
        require({k.split(":")[-1] for k in metrics if k.startswith(key + "__corner:")} == set(CORNERS),
                f"Incomplete {mode} corner set")
        worst = min(CORNERS, key=lambda c: report["corners"][c][mode]["slack_ns"])
        require(metrics[key] == report["corners"][worst][mode]["slack_ns"], f"Wrong worst {mode} in timing report")
        report[mode + "_corner"] = worst
    return report


def cases(label, folder):
    """Select the layouts that the verified stage reports. Ignore tool scratch folders."""
    if label == "guided":
        for run in json.loads(text(folder / "report.json"))["runs"]:
            if run["task"] == "mul16":
                yield f"guided {run['repeat']}", folder / f"run-{run['repeat']}/mul16/layout", run["layout"]
    elif label.startswith("recorded-"):
        study = json.loads(text(folder / "results.json"))
        yield "original", folder / "layout-baseline", study["baseline_layout"]
        yield "recorded 3", folder / "layout", study["layout"]
    elif label == "controls":
        yield "control", folder / "layout", json.loads(text(folder / "results.json"))["layout"]
    elif label == "registered":
        rows = json.loads(text(folder / "results.json"))["cases"]
        for key in ("baseline", "1", "2", "3", "4"):
            yield f"registered {key}", folder / f"layout-{key}", rows[key]["layout"]


def stage(label, folder):
    found = {}
    for name, base, run in cases(label, folder):
        raw = base / "runs/mul16" / run["run_id"]
        require(raw.resolve().parent == base.resolve() / "runs/mul16", "Unexpected multiplier location")
        report = read_layout(raw)
        for mode in ("setup", "hold"):
            worst = report["corners"][report[mode + "_corner"]][mode]
            require(worst["slack_ns"] == run["metrics"][mode + "_ns"], f"Changed {mode} in {name}")
        found[name] = dict(report, accepted=run["passed"])
    return found


def table(rows):
    if not rows:
        return []
    lines = ["", "## Routed multiplier paths", "",
             "All layouts target 20 ns with 4 ns input and output delays and 0.25 ns clock uncertainty.",
             "The input path column subtracts 4 ns from data arrival on the worst setup path, only for input launches.",
             "Hold from an input assumes the source respects that delay. A dash means the path starts at a register.",
             "These are timing checks at one target, not maximum clock rates. See report.json for all nine corners.", "",
             "| Stage | Design | Accepted | Standard cells (µm²) | Setup corner | Setup (ns) | Input path (ns) | Hold corner | Hold launch | Hold (ns) |",
             "| --- | --- | --- | ---: | --- | ---: | ---: | --- | --- | ---: |"]
    for label, name, report in rows:
        setup, hold = (report[k + "_corner"] for k in ("setup", "hold"))
        critical_path = report["corners"][setup]["setup"]
        minimum = report["corners"][hold]["hold"]
        delay = f"{critical_path['input_path_ns']:.3f}" if "input_path_ns" in critical_path else "—"
        launch = minimum["from"] if minimum["from_type"] == "input" else "register"
        lines.append(f"| {label} | {name} | {'yes' if report['accepted'] else 'no'} | {report['placed_stdcell_um2']:.1f} "
                     f"| {setup} | {critical_path['slack_ns']:+.3f} | {delay} | {hold} | {launch} | {minimum['slack_ns']:+.3f} |")
    return [*lines, ""]
