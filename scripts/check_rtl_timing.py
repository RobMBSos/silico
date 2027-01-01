#!/usr/bin/env python3
"""Recompute the timing of a trusted Studio Verilog ZIP with standalone OpenSTA.

Use --out once with a local image whose ID you trust. Use --verify later
to recheck the recording without Docker. Neither mode runs the ZIP's code.
"""

import argparse
import hashlib
import io
import json
import math
import re
import struct
import sys
import tarfile
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("Use Python 3.11 or newer for timing replay.")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import exports, rtl_evidence, rtl_views
from harness.export_checks import document, require
from scripts import replay_handoff as replay

# Select every library independently of the files listed in the ZIP.
LIBRARIES = {
    "sky130A": (("min", "nom", "max"), ("ff_n40C_1v95", "ss_100C_1v60", "tt_025C_1v80"),
                "sky130_fd_sc_hd/lib/sky130_fd_sc_hd__", "0.033442"),
    "ihp-sg13g2": (("nom",), ("fast_1p32V_m40C", "slow_1p08V_125C", "typ_1p20V_25C"),
                   "sg13g2_stdcell/lib/sg13g2_stdcell_", "0.006"),
}
LIMIT = 256 << 20
SLACK_TOLERANCE_NS = 0.000002
# The endpoint-filtered statistic differed by up to 0.000012 ns in the
# minimum-RC views of the SKY130 frame buffer with identical delay files.
# Keep its allowance well below one printed SDF step (0.001 ns).
ENDPOINT_TOLERANCE_NS = 0.000020
# LibreLane picks the worst path to each endpoint before filtering out
# ports. A slower input path can hide the register path to that endpoint.
# Reproduce that statistic and also search register paths directly.
REGISTER_CHECKS = """puts START_R2R
foreach sense {max min} {
    set sampled none
    foreach p [find_timing_paths -path_delay $sense -unique_paths_to_endpoint -sort_by_slack -group_path_count 999999999 -slack_max 1e30] {
        set a [get_property $p startpoint]
        set b [get_property $p endpoint]
        if {[get_nets -of_object $a] ne "NULL" && [get_nets -of_object $b] ne "NULL"} {
            set sampled [get_property $p slack]
            break
        }
    }
    puts "ENDPOINTS $sense $sampled"
    set regs [all_registers]
    set paths [find_timing_paths -path_delay $sense -from $regs -to $regs -sort_by_slack -group_path_count 1]
    puts "GROUPS $sense [llength $paths]"
    foreach p $paths {
        puts "REGISTERS $sense [get_property [get_property $p endpoint] full_name] [get_property $p slack]"
    }
    report_checks -from $regs -to $regs -path_delay $sense -group_path_count 1 -format end -no_line_splits -digits 9
}
puts END_R2R"""
SCRIPT = """set -e
export HOME=/tmp
source /etc/profile > /tmp/profile.log 2>&1 || exit 19
cd /tmp
tar -xf - --no-same-owner
sta -version
for item in *.tcl; do
    echo BEGIN-STA "$item"
    sta -no_init -exit "$item"
    echo END-STA "$item"
    echo BEGIN-SDF "$item"
    cat "$item.sdf"
    echo END-SDF "$item"
done
"""


def sha(data):
    return hashlib.sha256(data).hexdigest()


def constraints(job, ports):
    """Regenerate the recipe from the verified ports and original settings."""
    require("$" not in job["top"] + job["clock"], "Use plain module and clock names for replay")
    clock = job["clock"] or rtl_evidence.VIRTUAL
    pin = job["clock"]
    if pin and ports[pin][1] is not None:
        pin += f"[{ports[pin][1][0]}]"
    period = Decimal(str(job["period_ns"]))
    create = f"create_clock -name {clock} -period {period:f}" + (f" [get_ports {{{pin}}}]" if pin else "")
    delay = f"{period * rtl_evidence.IO_DELAY:f}"
    commands = rtl_evidence._recipe(job, ports, clock, pin, create, delay)
    # write_sdc rounded the output load. Use the actual library setting.
    load = LIBRARIES[job["kit"]][3]
    commands.append(f"set_load -pin_load {load} [all_outputs]")
    return ("\n".join(commands) + "\n").encode("ascii")


def prepare(archive, expected, image):
    """Check all the files and the original measurements before starting any tools."""
    require(re.fullmatch(r"[a-fA-F0-9]{64}", expected), "Supply the original ZIP SHA-256")
    receipt = exports.verify(archive, expected=expected)
    require(receipt["kind"] == "verilog", "Choose a Studio Verilog layout ZIP")
    require(image is None or image == receipt["image_id"], "The approved image differs from the recorded image")
    with archive.open("rb") as stream:
        data = stream.read(exports.FILE_LIMIT + 1)
    require(sha(data) == receipt["sha256"], "The ZIP changed during the check")
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        job = document(z.read("job.json"))
        top, kit = job["top"], job["kit"]
        design = z.read(f"layout/nl/{top}.nl.v")
        ports, cells, pins, _ = rtl_evidence._netlist(design, job, "Routed netlist")
        candidates = set(rtl_evidence._bits(ports, "input", "inout"))
        candidates.update(unused_ties(cells, pins))
        files = {"routed.v": design, "clock.sdc": constraints(job, ports)}
        metrics = document(z.read("layout/metrics.json"), routed=True)
        sdfs = {}
        wires, libraries, prefix, _ = LIBRARIES[kit]
        for rc in wires:
            files[rc + ".spef"] = z.read(f"layout/spef/{rc}/{top}.{rc}.spef")
            for lib in libraries:
                corner = rc + "_" + lib
                sdfs[corner] = z.read(f"layout/sdf/{corner}/{top}__{corner}.sdf")
                path = f"/foss/pdks/{kit}/libs.ref/{prefix}{lib}.lib.gz"
                commands = [
                    f"read_liberty {path}", "read_verilog routed.v", f"link_design {top}", "read_sdc clock.sdc",
                    f"read_spef {rc}.spef", *(["set_propagated_clock [all_clocks]"] if job["clock"] else []),
                    "report_parasitic_annotation -report_unannotated",
                    # The normal text report rounds to float32 before formatting.
                    'puts "worst slack max [sta::worst_slack -max]"', 'puts "worst slack min [sta::worst_slack -min]"',
                    "report_check_types -max_fanout -max_slew -max_capacitance -violators -digits 6",
                ]
                if job["clock"]:
                    commands.append(REGISTER_CHECKS)
                commands += [f"write_sdf -divider . -include_typ -digits 3 -no_timestamp -no_version {corner}.tcl.sdf", "exit"]
                files[corner + ".tcl"] = ("\n".join(commands) + "\n").encode("ascii")
    return receipt, files, metrics, sdfs, (candidates, job["clock"])


def capture(image, files):
    replay.check_image(image)
    with tempfile.TemporaryFile() as staging:
        with tarfile.open(fileobj=staging, mode="w", format=tarfile.GNU_FORMAT) as tar:
            for name, value in files.items():
                replay.add(tar, name, value)
        staging.seek(0)
        status, log, notes = replay.isolated(image, staging, (), SCRIPT, LIMIT)
    require(status is not None, "OpenSTA replay timed out")
    require(len(log) <= LIMIT, "OpenSTA output exceeded the limit")
    require(status == 0 and not notes.strip(), "OpenSTA or Docker reported a problem during replay")
    return log


def unused_ties(cells, pins):
    """A two-output SKY130 constant cell has no input-to-output delay arcs."""
    return {name + "/" + terminal for name, kind in cells.items() if kind == "sky130_fd_sc_hd__conb_1"
            for terminal in ("LO", "HI") if terminal not in pins[name]}


def unloaded_pins(sdf, candidates):
    """Only unused input ports or cell outputs without a driven wire may lack parasitics."""
    drives = {pin.decode().replace("\\", "") for pin in re.findall(rb"\(INTERCONNECT (\S+) ", sdf)}
    unloaded = {name for name in candidates if name.replace("/", ".") not in drives}
    for cell in sdf.split(b"\n (CELL\n")[2:]:
        name = re.search(rb"\(INSTANCE ([^)]+)\)", cell)[1].decode().replace("\\", "")
        for pin in re.findall(rb"\(IOPATH \S+ (\S+) ", cell):
            output = pin.decode()
            if name + "." + output not in drives:
                unloaded.add(name + "/" + output)
    return unloaded


NUMBER = r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?"


def timing_pins(sdf):
    """Match the report's endpoints with the sequential checks in this view."""
    pins = {}
    for part in sdf.split(b"\n (CELL\n")[2:]:
        kind = re.search(rb'\(CELLTYPE "([^"]+)"\)', part)[1].decode()
        cell = re.search(rb"\(INSTANCE ([^)]+)\)", part)[1].decode().replace("\\", "")
        for check, pin in re.findall(rb"\((SETUP|HOLD|RECOVERY|REMOVAL) \((?:pos|neg)edge (\S+?)\)", part):
            pins[cell + "/" + pin.decode(), check.decode()] = kind
    return pins


def register_reading(take, corner, mode, sense, reference, worst, clock, pins):
    """Keep the worst path across clock and asynchronous recovery/removal groups."""
    sampled = take(rf"ENDPOINTS {sense} (none|{NUMBER})")[1]
    sampled = None if sampled == "none" else float(sampled)
    tol = SLACK_TOLERANCE_NS
    require((sampled is None and reference is None) or (
            sampled is not None and reference is not None and sampled >= 0 and reference >= 0
            and abs(sampled - reference) <= ENDPOINT_TOLERANCE_NS),
            f"Register {mode} differs at {corner}. OpenSTA found {sampled}, recorded {reference}")
    count = int(take(rf"GROUPS {sense} ([0-9]+)")[1])
    require(count <= 3, f"Unexpected path groups at {corner}")
    if not count:
        take(r"No paths found\.")
        require(sampled is None, f"Missing register {mode} path at {corner}")
        return sampled, None, {}
    # The property query is sorted by slack. The endpoint tables are in
    # group order, so match their measured pins instead of their positions.
    expected = []
    for _ in range(count):
        pin, slack = take(rf"REGISTERS {sense} (\S+) ({NUMBER})").groups()
        expected.append((pin, float(slack)))
    groups = {}
    for _ in range(count):
        group = take(rf"{sense}_delay/{mode} group (.+)")[1]
        require(group in {clock, "asynchronous", "gated clock"} and group not in groups,
                f"Unexpected register group at {corner}")
        take(r"Required +Actual")
        take(r"Endpoint +Delay +Delay +Slack")
        take(r"-+")
        end = take(rf"(\S+) \((\S+)\) +({NUMBER}) +({NUMBER}) +({NUMBER}) \(MET\)")
        pin, cell = end[1], end[2]
        check = ("RECOVERY" if sense == "max" else "REMOVAL") if group == "asynchronous" else mode.upper()
        require(pins.get((pin, check)) == cell, f"Unexpected {mode} endpoint at {corner}")
        required, actual, slack = map(float, end.groups()[2:])
        match = next((p for p in expected if p[0] == pin and abs(p[1] - slack) <= tol), None)
        require(match, f"Changed register {mode} path at {corner}")
        expected.remove(match)
        # The table uses binary32 nanoseconds. Compare like units at the
        # printed precision without relaxing the full-precision global check.
        overall = struct.unpack("f", struct.pack("f", worst))[0]
        delta = required - actual if sense == "max" else actual - required
        require(all(math.isfinite(x) for x in (required, actual, slack, delta))
                and abs(delta - slack) <= tol + 0.0000005 * max(abs(actual), abs(required))
                and slack >= 0 and slack >= overall - tol, f"Inconsistent register {mode} path at {corner}")
        groups[group] = dict(pin=pin, slack_ns=slack)
    minimum = min(g["slack_ns"] for g in groups.values())
    require(sampled is None or minimum <= sampled + tol, f"Inconsistent register {mode} minimum at {corner}")
    return sampled, minimum, groups


def paired_groups(groups, clock, pins, corner):
    """A register path with two checks needs both reports in this single-clock flow."""
    # Latches can borrow time. A gated clock or a library pin with only
    # one check need not have symmetric reports either. For a flip-flop
    # with both checks, the worst endpoints in the two groups can differ.
    if any(rtl_views.LATCH.search(kind) for kind in pins.values()):
        return
    for mode, other in (("setup", "hold"), ("hold", "setup")):
        for group, row in groups[mode].items():
            if group not in (clock, "asynchronous") or group in groups[other]:
                continue
            check = ("RECOVERY" if other == "setup" else "REMOVAL") if group == "asynchronous" else other.upper()
            kind = pins.get((row["pin"], check))
            require(not kind or not rtl_views.REGISTER.search(kind),
                    f"Missing register {other} group {group} at {corner}")


def report(block, corner, metrics, allowed, version, clock, pins):
    """Consume the complete report. A clean electrical report prints no rows."""
    lines = iter(s.strip() for s in block.splitlines() if s.strip())

    def take(pattern):
        line = next(lines, "")
        match = re.fullmatch(pattern, line)
        require(match, f"Unexpected or missing OpenSTA line at {corner}. {line[:160]}")
        return match

    take(rf"OpenSTA {re.escape(version)} [0-9a-f]+ Copyright .*")
    take(r"License GPLv3: GNU GPL version 3 .*")
    take(r"This is free software, .*")
    take(r"under certain conditions; .*")
    take(r"This program comes with ABSOLUTELY NO WARRANTY; .*")
    row = next(lines, "")
    while row.startswith("Warning"):
        require(re.fullmatch(r"Warning 198: routed\.v line \d+, module sky130_fd_sc_hd__(?:fill|tapvpwrvgnd|decap)_\d+ "
                             r"not found\. Creating black box for \S+\.", row), f"Unexpected warning at {corner}")
        row = next(lines, "")
    count = re.fullmatch(r"Found (\d+) unannotated drivers\.", row)
    require(count and int(count[1]) <= len(allowed), f"Missing parasitics on a loaded driver at {corner}")
    listed = [take(r"\S+")[0] for _ in range(int(count[1]))]
    require(len(listed) == len(set(listed)) and set(listed) == allowed,
            f"Missing parasitics on a loaded driver at {corner}")
    take(r"Found 0 partially unannotated drivers\.")
    result = dict(unannotated_drivers=len(listed), unloaded=sorted(listed))
    modes = (("setup", "max"), ("hold", "min"))
    for mode, sense in modes:
        value = float(take(rf"worst slack {sense} ({NUMBER})")[1])
        reference = metrics[f"timing__{mode}__ws__corner:{corner}"]
        require(math.isfinite(value) and value >= 0 and abs(value - reference) <= SLACK_TOLERANCE_NS,
                f"{mode} differs at {corner}. OpenSTA found {value} ns, recorded {reference} ns")
        result[mode + "_ns"] = value
        result[mode + "_delta_ns"] = value - reference
    if clock:
        take("START_R2R")
        sampled, direct, differences, groups = {}, {}, {}, {}
        for mode, sense in modes:
            reference = metrics[f"timing__{mode}_r2r__ws__corner:{corner}"]
            sampled[mode], direct[mode], groups[mode] = register_reading(
                take, corner, mode, sense, reference, result[mode + "_ns"], clock, pins)
            differences[mode] = None if reference is None else sampled[mode] - reference
        paired_groups(groups, clock, pins, corner)
        result.update(endpoint_register_ns=sampled, endpoint_register_delta_ns=differences,
                      register_paths_ns=direct, register_groups=groups)
        take("END_R2R")
    require(next(lines, None) is None, f"Unexpected trailing output at {corner}")
    return result


def remeasure(log, metrics, sdfs, clocked, scope):
    candidates, clock = scope
    require(bool(clock) == clocked, "Inconsistent clock declaration")
    require(log and len(log) <= LIMIT and not re.search(rb"^\s*Error\b", log, re.M), "Missing, oversized or failed OpenSTA report")
    version, _, rest = log.partition(b"\n")
    require(re.fullmatch(rb"\d+\.\d+\.\d+", version), "Expected an OpenSTA version")
    result = {}
    for corner, original in sorted(sdfs.items()):
        key = (corner + ".tcl\n").encode("ascii")
        before, begin, rest = rest.partition(b"BEGIN-STA " + key)
        header, end, rest = rest.partition(b"END-STA " + key)
        require(not before and begin and end, f"Missing or out-of-order OpenSTA report at {corner}")
        require(header.count(b"START_R2R\n") == header.count(b"END_R2R\n") == int(clocked),
                f"Incomplete register report at {corner}")
        row = report(header.decode(), corner, metrics, unloaded_pins(original, candidates), version.decode("ascii"), clock, timing_pins(original))
        before, begin, rest = rest.partition(b"BEGIN-SDF " + key)
        data, end, rest = rest.partition(b"END-SDF " + key)
        require(not before and begin and end and data, f"Missing regenerated SDF at {corner}")
        # Keep every number, pin, condition and instance. The embedded timing
        # engine and the standalone program have different version headers.
        head, boundary, body = original.partition(b"\n (CELL\n")
        head = re.sub(rb'^ \((?:DATE|VERSION) "[^"\n]*"\)\n', b"", head, flags=re.M)
        require(boundary and data == head + boundary + body, f"Regenerated SDF differs at {corner}")
        row.update(interconnect=data.count(b"(INTERCONNECT "), cell_arcs=data.count(b"(IOPATH "),
                   timing_checks=sum(data.count(b"(" + k + b" ") for k in (b"HOLD", b"SETUP", b"RECOVERY", b"REMOVAL", b"WIDTH")),
                   sdf_sha256=sha(data))
        result[corner] = row
    require(result and not rest, "Unexpected output after the last timing view")
    return version.decode("ascii"), result


def check(archive, expected, image, directory, *, launch):
    require(not launch or image, "Use --expect-image with the full trusted local image ID")
    receipt, files, metrics, sdfs, scope = prepare(archive, expected, image)
    if launch:
        require(not directory.exists(), "Use a new directory for the timing replay")
        log = capture(image, files)
        directory.mkdir(mode=0o700, parents=True, exist_ok=False)
        with (directory / "opensta.log").open("xb") as target:
            target.write(log)
    else:
        require(not directory.is_symlink() and directory.is_dir(), "Choose a saved replay directory")
        log = exports.local_file(directory.resolve(), "opensta.log", LIMIT)
    clocked = "clock_ns" in receipt["checks"]
    version, results = remeasure(log, metrics, sdfs, clocked, scope)
    saved = dict(archive_sha256=receipt["sha256"], image_id=receipt["image_id"], opensta=version,
                 kit=receipt["checks"]["kit"], top=receipt["name"], output_load_ff=receipt["checks"]["output_load_ff"],
                 inputs={name: sha(raw) for name, raw in files.items()}, log_sha256=sha(log), corners=results)
    data = (json.dumps(saved, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()
    if launch:
        with (directory / "timing.json").open("xb") as target:
            target.write(data)
    else:
        require(exports.local_file(directory.resolve(), "timing.json", 1 << 20) == data, "Timing record changed")
    return saved


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("--sha256", required=True, help="separately retained ZIP SHA-256")
    cli.add_argument("--expect-image", help="trusted local image ID including sha256: (required with --out)")
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="run OpenSTA and save the report in this new directory")
    mode.add_argument("--verify", type=Path, help="check the saved report without running Docker")
    args = cli.parse_args(argv)
    try:
        record = check(args.archive, args.sha256, args.expect_image, args.out or args.verify, launch=bool(args.out))
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError, replay.Problem, zipfile.BadZipFile) as exc:
        print(f"Timing replay failed. {exc}", file=sys.stderr)
        return 1
    print("Replayed timing" if args.out else "Verified saved timing", "for", record["top"], "on", record["kit"])
    rows = record["corners"].values()
    delta = max(abs(row[k + "_delta_ns"]) for row in rows for k in ("setup", "hold"))
    print(len(rows), "matching delay files. Largest overall slack difference", f"{delta:.8g}", "ns.")
    if "register_paths_ns" in next(iter(rows)):
        offsets = [abs(v) for row in rows for v in row["endpoint_register_delta_ns"].values() if v is not None]
        if offsets:
            print("Largest register difference after selecting endpoints", f"{max(offsets):.8g}", "ns.")
        for mode in ("setup", "hold"):
            paths = [row["register_paths_ns"][mode] for row in rows if row["register_paths_ns"][mode] is not None]
            print("Direct register", mode, "slack", f"{min(paths):.9g} ns" if paths else "unavailable")
    print("Unannotated drivers per view, at most", max(r["unannotated_drivers"] for r in rows))
    if args.verify:
        print("Use --out on a trusted local image to take new measurements.")
    print("This checks the supplied netlist and extracted wires. It does not re-extract the layout.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
