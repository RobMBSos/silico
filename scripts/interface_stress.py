"""Separate OpenSTA replay of routed multipliers under two input timing assumptions.

First reproduce the original 20 ns setup and hold reports using the final netlist and SPEF.
Then change *only* earliest input arrival from 4 ns to 0 ns. This does not reselect designs.
"""

import re
import subprocess

from harness import cli, usage
from scripts import verify_routes as vr
from scripts.verify_routes import require

MODEL = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__"
BANNER = "SILICO_CORNER "
SPLIT = "SILICO_MIN_INPUT "
GROUP = "SILICO_GROUP "
VERSION = "3.2.0"
SKEW_NS = 0.25
INPUTS = {"reset": {"rst"}, "valid": {"in_valid"}, "operands": vr.PORTS["input"] - {"rst", "in_valid"}}
OUTPUTS = {"product": vr.PORTS["output"] - {"out_valid"}, "out_valid": {"out_valid"}}
REPORT = ["report_checks -path_delay min -digits 6", "report_checks -path_delay max -digits 6",
          "report_worst_slack -min -digits 6", "report_worst_slack -max -digits 6"]


def groups(early):
    """Keep control signals separate from the data. Min and max stay in the same PVT/RC corner."""
    for group, pins in (INPUTS | OUTPUTS).items():
        which = "-from" if group in INPUTS else "-to"
        for mode, delay in (("hold", "min"), ("setup", "max")):
            if early and (group in OUTPUTS or mode == "setup"):
                continue  # These constraints and delays do not change.
            ports = " ".join(sorted(pins))
            yield (group, mode, f"report_checks -path_delay {delay} {which} [get_ports {{{ports}}}] "
                                "-digits 6 -format full_clock_expanded")


def reports(early):
    extra = [line for name, mode, cmd in groups(early) for line in (f'puts "{GROUP}{name} {mode}"', cmd)]
    return [f'puts "{SPLIT}{0 if early else 4}"', *REPORT, *extra]


def program():
    """Only these generated commands run. Never source Tcl supplied by an experiment."""
    commands = ["set -e", "printf 'SILICO_STA '", "sta -version",
                "sha256sum /circuit.v /max.spef /min.spef /nom.spef"]
    # write_sdc rounds to 0.0334 pF. Preserve the actual 33.442 fF used for the routed output paths.
    interface = sorted(vr.interface(load="0.033442"))
    changes = [line for line in interface if line.startswith("set_input_delay ")]
    for corner in vr.CORNERS:
        wire, process = corner.split("_", 1)
        commands.extend([f"echo '{BANNER}{corner}'", "cat > /tmp/inputs.tcl <<'SCRIPT'",
                         f"read_liberty {MODEL}{process}.lib.gz", "read_verilog /circuit.v",
                         "link_design mul16", f"read_spef /{wire}.spef", *interface,
                         'puts "SILICO_CHECK"', "check_setup -verbose",
                         "report_parasitic_annotation -report_unannotated", *reports(False)])
        # -min without -add_delay replaces the delay. Restore the original maximum explicitly.
        commands.extend(c.replace("delay 4.0000", "delay -min 0.0000").replace(" -add_delay", "") for c in changes)
        commands.extend(c.replace("delay 4.0000", "delay -max 4.0000") for c in changes)
        commands.extend([*reports(True), "exit", "SCRIPT",
                         "sta -no_init -no_splash -exit /tmp/inputs.tcl"])
    return "\n".join(commands) + "\n"


def same_path(actual, prior, corner, shift=0):
    """Use a nonzero shift only for a change in the external launch time."""
    for key in ("from", "to", "from_type", "to_type"):
        require(actual[key] == prior[key], f"Different {key} endpoint at {corner}")
    for key in ("slack_ns", "arrival_ns", "required_ns", "capture_clock_ns"):
        delta = shift if key in ("slack_ns", "arrival_ns") else 0
        require(abs(actual[key] - prior[key] - delta) <= vr.ROUNDING_NS + 1e-12,
                f"Different {key} at {corner}")


def parse_groups(sections, early, corner, case):
    requested = list(groups(early))
    require(len(sections) == len(requested), f"Missing interface group at {corner}")
    by_group = {}
    for (group, mode, _), part in zip(requested, sections, strict=True):
        title, _, body = part.partition("\n")
        require(title == f"{group} {mode}" and body.count("Startpoint: ") == 1,
                f"Invalid {group} {mode} report at {corner}")
        slack = re.findall(r"^ +(-?\d+\.\d+) +slack \(", body, re.M)
        require(len(slack) == 1, f"Missing {group} {mode} slack at {corner}")
        path = vr.critical(f"=== {corner} Corner ===\n{body}", mode, corner, float(slack[0]),
                           external=0 if early else 4)
        if group in INPUTS:
            require(path["from"] in INPUTS[group] and path["to_type"] == "register",
                    f"Wrong {group} input path at {corner}")
        else:
            require(path["to"] in OUTPUTS[group] and path["from_type"] == "register",
                    f"Wrong {group} output path at {corner}")
        require(path["slack_ns"] >= case[mode]["slack_ns"] - vr.ROUNDING_NS,
                f"The {group} path is worse than the reported worst {mode} at {corner}")
        by_group.setdefault(group, {})[mode] = path
    return by_group


def interface_bounds(paths, corner):
    """A same-corner comparison of pin timings, with no delay assigned to a hypothetical wire."""
    original, early = paths["4"]["groups"], paths["0"]["groups"]
    bounds = {}
    for name in INPUTS:
        minimum, maximum = original[name]["hold"], original[name]["setup"]
        zero = early[name]["hold"]
        same_path(zero, minimum, corner, shift=-4)
        bounds[name] = dict(min_ns=round(-zero["slack_ns"], 6), max_ns=round(4 + maximum["slack_ns"], 6))
    for name, sink in (("product", "operands"), ("out_valid", "valid")):
        first, last = (original[name][kind]["arrival_ns"] for kind in ("hold", "setup"))
        require(first <= last, f"Impossible {name} output window at {corner}")
        bounds[name] = dict(first_ns=first, last_ns=last, sink=sink, skew_ns=SKEW_NS,
                            hold_margin_ns=round(first - bounds[sink]["min_ns"] - SKEW_NS, 6),
                            setup_margin_ns=round(bounds[sink]["max_ns"] - last - SKEW_NS, 6))
    return bounds


def parse_corner(log, corner, original, disconnected):
    """Reproduce the two original worst paths, and also the path for each interface group."""
    parts = log.split(SPLIT)
    require(len(parts) == 3 and parts[1].startswith("4\n") and parts[2].startswith("0\n"),
            f"Missing input delay scenario at {corner}")
    inspection = parts[0].strip().splitlines()
    require(inspection[:3] == [corner, "SILICO_CHECK", f"Found {len(disconnected)} unannotated drivers."]
            and sorted(line.strip() for line in inspection[3:-1]) == disconnected
            and inspection[-1] == "Found 0 partially unannotated drivers.",
            f"Incomplete setup or parasitic annotation at {corner}")
    paths = {}
    for delay, section in zip((4, 0), parts[1:], strict=True):
        overall, *extra = section.split(GROUP)
        slacks = re.findall(r"^worst slack (min|max) +(-?\d+\.\d+)$", overall, re.M)
        reports = overall.split("Startpoint: ")
        require([key for key, _ in slacks] == ["min", "max"] and len(reports) == 3,
                f"Missing minimum or maximum path at {corner}")
        case = {}
        for mode, (_, amount), body in zip(("hold", "setup"), slacks, reports[1:], strict=True):
            path = vr.critical(f"=== {corner} Corner ===\nStartpoint: {body}", mode, corner, float(amount),
                               external=delay if mode == "hold" else 4)
            if delay == 4 or mode == "setup":
                same_path(path, original[mode], corner)
            case[mode] = path
        case["groups"] = parse_groups(extra, delay == 0, corner, case)
        for mode in ("hold", "setup"):
            path = case[mode]
            for group, sub in case["groups"].items():
                if mode in sub and (path["from"] in INPUTS.get(group, ()) or path["to"] in OUTPUTS.get(group, ())):
                    same_path(sub[mode], path, corner)
        paths[str(delay)] = case
    # An internal register path can be worse than any input at 4 ns. It does not
    # move when the inputs change. The new worst must be the minimum of the two.
    expected = min(paths["4"]["hold"]["slack_ns"],
                   *(p["hold"]["slack_ns"] for p in paths["0"]["groups"].values()))
    require(abs(paths["0"]["hold"]["slack_ns"] - expected) <= vr.ROUNDING_NS,
            f"Unexpected worst hold shift at {corner}")
    paths["bounds"] = interface_bounds(paths, corner)
    return paths


def parse(log, route):
    """Ignore disconnected filler and tap cells. Refuse other black boxes or missing parasitics."""
    warnings = set()
    body = []
    for line in log.splitlines():
        if line.startswith(("Warning", "Error", "[ERROR", "[WARNING")):
            match = re.fullmatch(r"Warning 198: /circuit\.v line \d+, module sky130_fd_sc_hd__"
                                 r"(fill_\d+|tapvpwrvgnd_\d+) not found\. Creating black box for \S+\.", line)
            require(match, "Unexpected warning or error in the STA log")
            warnings.add(match[1])
        elif not line.startswith(("[INFO] Final PATH variable:", "[INFO] Final PYTHONPATH variable:")):
            body.append(line)
    header, *sections = "\n".join(body).split(BANNER)
    files = route["inputs"]
    require(header.splitlines() == [f"SILICO_STA {VERSION}",
                                     *(f"{value}  /{key}" for key, value in sorted(files["sha256"].items()))],
            "Unexpected OpenSTA version or changed netlist or wire model")
    require([s.partition("\n")[0] for s in sections] == list(vr.CORNERS), "Missing or duplicate STA corner")
    require(log.count("unannotated drivers") == 2 * len(vr.CORNERS), "Unexpected annotation diagnostics")
    cases = {corner: parse_corner(section, corner, route["corners"][corner], files["unconnected_outputs"])
             for corner, section in zip(vr.CORNERS, sections, strict=True)}
    worst = min(cases, key=lambda c: cases[c]["0"]["hold"]["slack_ns"])
    return dict(tool=f"OpenSTA {VERSION}", earliest_input_ns=0, latest_input_ns=4, worst_corner=worst,
                physical_only_cells=sorted(warnings), corners=cases)


def run(label, folder, directory, image, profiles=None):
    """Run one network-disabled container per routed design. The four measured files mount read-only."""
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "The timing check needs the measured image ID")
    directory.mkdir(parents=True)
    source = program()
    (directory / "inputs.sh").write_text(source)
    for index, (name, base, run) in enumerate(vr.cases(label, folder)):
        print(f"  OpenSTA input timing check · {name}", flush=True)
        files = vr.replay_files(base / "runs/mul16" / run["run_id"])
        command = ["docker", "run", "--rm", "-i", "--network", "none", "--pull=never", *cli.run_as(),
                   "--cpus=2", "--memory=3g", "--entrypoint", "/bin/bash", "-w", "/tmp"]
        for file, path in files.items():
            command.extend(["-v", f"{path}:/{file}:ro"])
        profile, shell = usage.wrap(f"interface-{index}", "exec /bin/bash -s", directory=profiles)
        with (directory / (name + ".log")).open("xb") as output:
            result = subprocess.run([*command, *profile, image, "-lc", shell], stdout=output,
                                    stderr=subprocess.STDOUT, input=source.encode(), timeout=240)
        require(result.returncode == 0, f"OpenSTA replay failed for {name}. See {name}.log")


def verify(routes, directory):
    """Offline readback. A changed script, incomplete replay or inconsistent report blocks verification."""
    require(vr.text(directory / "inputs.sh") == program(), "Changed OpenSTA replay recipe")
    require({p.name for p in directory.iterdir()} == {"inputs.sh", *(name + ".log" for name in routes)},
            "Unexpected or missing OpenSTA results")
    return {name: parse(vr.text(directory / (name + ".log")), route) for name, route in routes.items()}


def table(rows):
    if not rows:
        return []
    lines = ["", "## Timing at the multiplier pins", "",
             "A separate OpenSTA replay uses the same netlist, parasitics, libraries and nine corners.",
             "It first reproduces the routed paths. Only the earliest input delay then changes from 4 ns to 0 ns.",
             "The three minimum delays are relative to the ideal rising clock edge, before the assumed port drivers.",
             "Each is the largest requirement over nine corners, with 0.25 ns uncertainty and 5% timing derating.",
             "The internal clock delay accounts for much of the required time. Earlier inputs can violate hold.",
             "Design selection still uses the original 4 ns constraints. The registered baseline repeats the original.", "",
             "| Stage | Design | Original hold (ns) | Operand min (ns) | Valid min (ns) | Reset min (ns) | Worst source | Capture clock delay there (ns) |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- | ---: |"]
    screens = ["", "### Connecting two copies", "",
               "This arithmetic check compares output arrival with the required input window of an identical copy",
               "in each corner. It pairs product with operands and output valid with input valid. It assumes zero wire",
               f"delay and an extra {SKEW_NS} ns of adverse skew on top of the original uncertainty.",
               "Each column shows the smallest margin across corners. Negative values need investigation.",
               "Using different bits or edges can overstate the risk. The 33.442 fF output load and the assumed",
               "input driver can make hold look better than on a short connection. A small positive margin is inconclusive.",
               "No connected pair was timed. Actual loading, skew and interconnect can change the result.", "",
               "| Stage | Design | Product hold (ns) | Product setup (ns) | Valid hold (ns) | Valid setup (ns) |",
               "| --- | --- | ---: | ---: | ---: | ---: |"]
    for label, name, test in rows:
        original = min(c["4"]["hold"]["slack_ns"] for c in test["corners"].values())
        corner = test["worst_corner"]
        hold = test["corners"][corner]["0"]["hold"]
        bounds = [c["bounds"] for c in test["corners"].values()]
        required = " | ".join(f"{max(row[group]['min_ns'] for row in bounds):.3f}"
                              for group in ("operands", "valid", "reset"))
        lines.append(f"| {label} | {name} | {original:+.3f} | {required} | {hold['from']} | {hold['capture_clock_ns']:.3f} |")
        margins = " | ".join(f"{min(row[group][key] for row in bounds):+.3f}"
                             for group in ("product", "out_valid") for key in ("hold_margin_ns", "setup_margin_ns"))
        screens.append(f"| {label} | {name} | {margins} |")
    return [*lines, *screens, ""]
