#!/usr/bin/env python3
"""Compare the two guided OTA endpoints in ngspice and Xyce at tt, 27 °C. See OTA_SEARCH.md."""

import argparse
import cmath
import csv
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness import cli, context, trials  # noqa: E402
from scripts import benchmark, verify_ota  # noqa: E402
from scripts.verify_ota import require  # noqa: E402

TRIALS = (0, 4)
OUTPUTS = {"ng.log", "ng-ac.txt", "dc.log", "ac.log", "dc.sp.csv", "ac.sp.FD.csv"}
COMMAND = """set -eu
timeout 120 ngspice -b ng.sp > ng.log 2>&1
timeout 120 Xyce dc.sp > dc.log 2>&1
timeout 120 Xyce ac.sp > ac.log 2>&1
"""


def inputs(index, ref):
    task = cli.load_task("ota")["dir"]
    with tempfile.TemporaryDirectory() as work:
        bench = (task / "eval/tb.spice").read_text()
        name = "design/ota.spice"
        context.materialize({name: (task / name).read_text()}, Path(work))
        if index:
            trials.size_ota(Path(work), index - 1)
        source = (Path(work) / name).read_text()
    require(context.digest({name: source}) == ref["ota"][index]["design"], "Different OTA design")
    bench = bench.replace("@CORNER@", "tt").replace("@TEMP@", "27").replace("/task/design/ota.spice", "ota.spice")
    # Keep the original .meas commands. Export the complex response for a second calculation.
    extra = "set wr_singlescale\nset wr_vecnames\nset numdgt=16\nwrdata ng-ac.txt v(vout)\n"
    ng = bench.replace("quit\n.endc", extra + "quit\n.endc")
    # Xyce ignores .temp. State the same temperature in its device options.
    base = bench.split(".control")[0].replace(".temp 27", ".OPTIONS DEVICE TEMP=27")
    dc = base + ".DC Vdd 1.8 1.8 .001\n.PRINT DC FORMAT=CSV PRECISION=12 V(ibias) V(vout) I(Vdd) I(Vin)\n.END\n"
    ac = base + ".AC DEC 50 1 10G\n.PRINT AC FORMAT=CSV PRECISION=12 VR(vout) VI(vout)\n.END\n"
    return {"ota.spice": source, "ng.sp": ng, "dc.sp": dc, "ac.sp": ac}


def sweep(rows):
    """Use the first falling 0 dB crossing. Reject missing points and additional crossings."""
    curve = []
    for i, (f, x, y) in enumerate(rows):
        value = complex(x, y)
        require(i <= 500 and math.isclose(f, 10 ** (i / 50), rel_tol=1e-9)
                and math.isfinite(abs(value)) and abs(value) > 0, "Invalid AC point or frequency grid")
        phase = cmath.phase(value)
        if curve:
            phase = curve[-1][2] + math.remainder(phase - curve[-1][2], math.tau)
        curve.append((f, 20 * math.log10(abs(value)), phase))
    require(len(curve) == 501 and curve[0][1] > 0 and abs(curve[0][2]) < math.pi / 2, "Incomplete or inverted sweep")
    crossings = [(a, b) for a, b in zip(curve, curve[1:]) if (a[1] >= 0) != (b[1] >= 0)]
    require(len(crossings) == 1, "Expected one falling unity-gain crossing")
    a, b = crossings[0]
    fraction = a[1] / (a[1] - b[1])
    return dict(gain_db=curve[0][1], phase_dc_rad=curve[0][2], ugb=a[0] + fraction * (b[0] - a[0]),
                phase_rad=a[2] + fraction * (b[2] - a[2]))


def readings(folder):
    """Read both simulators' original numerical output independently of the comparison report."""
    ng_text = (folder / "ng.log").read_text()
    entries = [line.split()[1:] for line in ng_text.splitlines() if line.startswith("METRIC ")]
    require(all(len(row) == 2 for row in entries) and len(entries) == len(dict(entries)), "Ambiguous ngspice log")
    raw = {k: float(v) for k, v in entries}
    ng = verify_ota.figures(raw)
    header, *points = (folder / "ng-ac.txt").read_text().splitlines()
    require(header.split() == ["frequency", "v(vout)", "v(vout)"], "Missing ngspice AC columns")
    grid = sweep([list(map(float, s.split())) for s in points])
    require(all(math.isclose(raw[k], v, rel_tol=1e-5) for k, v in grid.items()),
            "ngspice measurements do not match its saved sweep")
    header, dc = list(csv.reader((folder / "dc.sp.csv").read_text().splitlines()))
    require(header == ["V(IBIAS)", "V(VOUT)", "I(VDD)", "I(VIN)"], "Unexpected Xyce DC columns")
    vbias, output, current, supplied = map(float, dc)
    header, *points = csv.reader((folder / "ac.sp.FD.csv").read_text().splitlines())
    require(header == ["FREQ", "VR(VOUT)", "VI(VOUT)"], "Unexpected Xyce AC columns")
    ac = sweep([list(map(float, s)) for s in points])
    xy = verify_ota.figures(dict(ac, vbias=vbias, vout_dc=output, idd=-current, iin=-supplied))
    require(abs(raw["iin"]) < 1e-12 and abs(supplied) < 1e-12, "Input current is no longer negligible")
    warning_counts = {}
    for kind in ("dc", "ac"):
        log = (folder / f"{kind}.log").read_text()
        require("Xyce Release 7.10-opensource" in log and "Unrecognized dot line" not in log
                and "BSIM4 version 4.5" in log and "(4.6.1)." in log and "Using oldest version available" in log
                and "Pbswgd is set to 0.1" in log and "conductance reset" in log,
                "Unexpected Xyce version or model warnings. Inspect both logs")
        warning_counts[kind] = log.count("Netlist warning in file")
    return ng, xy, warning_counts


def differences(ng, xy):
    """Use a linear ratio for gain. Signed offsets in dB and degrees remain available."""
    delta = {k: 100 * (xy[k] / ng[k] - 1) for k in ng if k not in ("gain_db", "input_ua")}
    delta["gain_linear"] = 100 * (10 ** ((xy["gain_db"] - ng["gain_db"]) / 20) - 1)
    return delta


def display(values):
    # Trig and log functions can differ by a last bit across host math
    # libraries. Keep the unrounded CSV and hash it. Round only the report.
    return {k: round(v, 10) for k, v in values.items()}


def compare(out, ref, tools):
    require(ref["image"] in tools["digests"] and tools["platform"] == ref["platform"]
            and re.fullmatch("sha256:[a-f0-9]{64}", tools["id"])
            and "ngspice-47" in tools["versions"]["ngspice"], "Different simulator image")
    rows = {}
    for index in TRIALS:
        folder = out / f"ota-{index}"
        files = inputs(index, ref)
        require(folder.resolve() == folder and {p.name for p in folder.iterdir()} == set(files) | OUTPUTS,
                "Missing or unexpected simulator files")
        checks = {}
        for p in sorted(folder.iterdir()):
            require(p.resolve() == p and p.is_file() and 0 < p.stat().st_size <= 2_000_000, "Invalid simulator evidence")
            if p.name in files:
                require(p.read_bytes() == files[p.name].encode(), "Simulation input changed")
            checks[p.name] = benchmark.sha(p)
        ng, xy, warnings = readings(folder)
        reference = ref["ota"][index]["metrics"]["corners"]["tt_27"]
        require(not benchmark.differences(reference, ng), "ngspice differs from the reference at tt, 27 °C")
        delta = differences(ng, xy)
        rows[str(index)] = dict(ngspice=display(ng), xyce=display(xy), delta_pct=display(delta),
                                gain_delta_db=round(xy["gain_db"] - ng["gain_db"], 10),
                                phase_margin_delta_deg=round(xy["pm_deg"] - ng["pm_deg"], 10),
                                xyce_warnings_printed=warnings,
                                files=checks, within_one_percent=all(abs(d) <= 1 for d in delta.values()))
    limits = cli.load_task("ota")["constraints"]
    for row in rows.values():
        for sim in ("ngspice", "xyce"):
            require(all(rule.get("min", -math.inf) <= row[sim][rule["metric"]] <= rule.get("max", math.inf)
                        for rule in limits if rule["metric"] in verify_ota.WORST),
                    f"{sim} missed a single-corner performance limit")
    better = {sim: rows["4"][sim]["fom"] > rows["0"][sim]["fom"] for sim in ("ngspice", "xyce")}
    return dict(simulations=rows, higher_fom_on_trial_4=better, tools=tools, source=benchmark.sha(Path(__file__)),
                inputs=ref["task_inputs"]["ota"], corner="tt_27")


def run(out, ref):
    out.mkdir(parents=True)
    tools = benchmark.toolchain()
    require(ref["image"] in tools["digests"] and tools["platform"] == ref["platform"], "Use the reference image")
    for index in TRIALS:
        folder = out / f"ota-{index}"
        folder.mkdir()
        for name, value in inputs(index, ref).items():
            (folder / name).write_text(value)
        subprocess.run(["docker", "run", "--rm", "--pull=never", "--network", "none", "--memory=5g", "--cpus=2",
                        *cli.run_as(), "-v", f"{folder}:/out", "-w", "/out", "--entrypoint", "/bin/bash",
                        tools["id"], "-lc", COMMAND], check=True, timeout=420)
    report = compare(out, ref, tools)
    benchmark.write(out / "comparison.json", report)
    (out / "SHA256SUMS").write_text(benchmark.sha(out / "comparison.json") + "  comparison.json\n")


def verify(out, ref):
    path = out / "comparison.json"
    require(path.is_file() and path.resolve() == path and (out / "SHA256SUMS").resolve() == out / "SHA256SUMS"
            and (out / "SHA256SUMS").read_text() == benchmark.sha(path) + "  comparison.json\n",
            "The saved comparison changed")
    saved = json.loads(path.read_text())
    actual = compare(out, ref, saved["tools"])
    require(context.digest(actual) == context.digest(saved), "Simulator evidence or results changed")
    return actual


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--out", type=Path, help="new directory for two schematics and simulator output")
    action.add_argument("--verify", type=Path, help="check the raw readings without Docker")
    args = parser.parse_args()
    out = (args.out or args.verify).resolve()
    try:
        ref = json.loads(benchmark.REFERENCE.read_text())
        benchmark.check_reference(ref, ["ota"])
        if args.out:
            run(out, ref)
        data = verify(out, ref)
        for key, row in data["simulations"].items():
            print(f"Trial {key} at tt, 27 °C · ngspice FOM {row['ngspice']['fom']:.4f} · "
                  f"Xyce FOM {row['xyce']['fom']:.4f} · largest change "
                  f"{max(map(abs, row['delta_pct'].values())):.3f}%")
        print("Xyce substitutes BSIM4 4.6.1 and adjusts device parameters. See dc.log and ac.log.")
        require(all(r["within_one_percent"] for r in data["simulations"].values())
                and all(data["higher_fom_on_trial_4"].values()), "Difference above 1% or unexpected ranking")
    except (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, ArithmeticError, csv.Error,
            subprocess.SubprocessError) as err:
        print(f"Simulator check failed: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
