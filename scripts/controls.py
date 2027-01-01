#!/usr/bin/env python3
"""Check two potential confounders in the multiplier experiment, including a known timing failure."""

import argparse
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import build, cli, context, trials  # noqa: E402
from scripts import benchmark  # noqa: E402

DESIGN = "design/mul16.v"
CHECKER = ROOT / "examples/proposals/check.cpp"
CONTROL = ROOT / "examples/controls/registered.v"
# The follow-up was designed after observing proposal 3. It never takes a place in the four-trial replay.
REGISTERED = "2bb2ebb4bbc0f2c7bdfac7aa1955c75154cfc643a4cc23e681584c8a11848b3b"
EXPECTED = {"original": (62.4085, 33), "proposal": (38.8241, 7), "control": (45.643, 33)}
WIDTHS = {6: (57.5877, 57.6822), 7: (52.4036, 48.8107), 8: (63.4483, 50.0907), 10: (54.2025, 55.5628)}
# These are measurements of a rejected layout. Every electrical, physical and timing rule stays in force.
REJECTED = dict(clock_ns=20, gate_pass=1, flow_errors=1, setup_ns=-0.931432735, hold_ns=2.218451707,
                drc_errors=0, klayout_errors=0, lvs_errors=0, route_errors=0, antenna_errors=0,
                slew_errors=0, fanout_errors=0, cap_errors=0)


def cases():
    """Give every comparison the same, unchanged task, testbench, recipe and analysis settings."""
    base = context.inputs(cli.load_task("mul16")["dir"])
    if benchmark.sha(CONTROL) != REGISTERED:
        raise ValueError("Restore the recorded output-register control")
    rtl = {"original": base[DESIGN], "proposal": (ROOT / "examples/proposals/3.v").read_text(),
           "control": CONTROL.read_text()}
    for width in WIDTHS:
        source = trials.multiplier(width)
        if source.count("(part_0 << 0)") != 1:
            raise ValueError("The guided source no longer has the expected zero shift")
        rtl[f"slices-{width}"] = source
        rtl[f"no-shift-{width}"] = source.replace("(part_0 << 0)", "part_0")
    return {name: {**base, DESIGN: text} for name, text in rtl.items()}


def direct_outputs(netlist):
    """Count direct SKY130 flip-flop Q connections in the flattened netlist, including out_valid."""
    pins = set()
    for ports in re.findall(r"\bsky130_fd_sc_hd__dfxtp_\d+\s+\S+\s*\((.*?)\);", netlist, re.S):
        if re.search(r"\.CLK\(\s*clk\s*\)", ports):
            pins.update(re.findall(r"\.Q\(\s*(p\[\d+\]|out_valid)\s*\)", ports))
    return len(pins & {"out_valid", *(f"p[{n}]" for n in range(32))})


def reject_layout(out, files, run, image, before):
    """A missing tool, crash, or broken testbench cannot stand in for the measured setup violation."""
    config = build.config_for(files["task.toml"], "mul16", {"clock": 20})
    verdict, metrics, _ = benchmark.rejudge(out, "mul16", {**files, "task.toml": config}, run, image)
    if (verdict["passed"] or "archive" in run or (out / "verified.zip").exists()
            or benchmark.differences({**before, **REJECTED}, metrics)
            or not any(msg.startswith("setup_ns=") for msg in verdict["failed"])):
        raise ValueError("Expected the registered control to miss setup at 20 ns. Review the new measurements")


def verify(out, data, image, physical, exhaustive):
    sources = cases()
    if (data["state"] != "COMPLETE" or data["toolchain"]["id"] != image or data["model_calls"] != 0
            or set(data["cases"]) != set(sources) or ("layout" in data) != physical
            or ("arithmetic" in data) != exhaustive):
        raise ValueError("Incomplete multiplier controls")
    for name, files in sources.items():
        row = data["cases"][name]
        result = row["result"]
        benchmark.verify_result(out / name, "mul16", files, result, image)
        netlist = out / name / "runs" / "mul16" / result["run_id"] / "netlist.v"
        count = direct_outputs(netlist.read_text())
        if row["registered"] != count or row["netlist"] != benchmark.sha(netlist):
            raise ValueError(f"{name} netlist changed")
        if name in EXPECTED:
            adp, required = EXPECTED[name]
            latency = 1
        else:
            adp = WIDTHS[int(name.rsplit("-", 1)[1])][int(name.startswith("no-shift-"))]
            required, latency = 33, 2
        if count != required or benchmark.differences(
                dict(adp=adp, latency_cycles=latency, tests_passed=1), result["metrics"]):
            raise ValueError(f"{name} score, cycle count or output boundary changed")
    if physical:
        reject_layout(out / "layout", sources["control"], data["layout"], image,
                      data["cases"]["control"]["result"]["metrics"])
    if exhaustive:
        benchmark.check_arithmetic(out / "arithmetic", data["arithmetic"], image, REGISTERED, 1)


def report(data):
    lines = ["# Multiplier controls", "", "Scores are pre-layout. A lower score is better.", "",
             "| Design | Direct Q outputs / 33 | Cycles | Cell area (µm²) | Minimum period (ns) | ADP |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for name, row in data["cases"].items():
        m = row["result"]["metrics"]
        lines.append(f"| {name} | {row['registered']} | {m['latency_cycles']} | {m['area_um2']} | "
                     f"{m['tmin_ns']} | {m['adp']} |")
    lines += ["", "The control moves proposal 3's register back to the output. It was added after the replay.",
              "The other pairs remove a zero shift from the guided source. The tool can map equivalent RTL differently."]
    if "arithmetic" in data:
        lines += ["", "The registered control passed every unsigned pair in a two-state RTL simulation."]
    if "layout" in data:
        lines += ["", f"**Layout rejected.** Setup slack was {data['layout']['metrics']['setup_ns']:.3f} ns at 20 ns.",
                  "The control reproduces the failure. There is no verified layout ZIP for this design."]
    return "\n".join(lines) + "\n"


def run(out, physical, exhaustive):
    start = time.monotonic()
    sources = cases()
    chain = benchmark.toolchain()
    data = dict(state="RUNNING", toolchain=chain, model_calls=0, cases={})
    try:
        for name, files in sources.items():
            result, raw = benchmark.measure("mul16", files, out / name, chain)
            if not result["passed"]:
                raise ValueError(f"{name} failed its fixed evaluator. See {name}/result.json")
            netlist = raw / "netlist.v"
            count = direct_outputs(netlist.read_text())
            data["cases"][name] = dict(result=result, registered=count, netlist=benchmark.sha(netlist))
            print(name, result["score"], f"{count}/33 direct outputs", flush=True)
        if exhaustive:
            data["arithmetic"] = benchmark.arithmetic(out, chain["id"], sources["control"][DESIGN], 1, CHECKER)
        if physical:
            data["layout"] = benchmark.layout("mul16", sources["control"], out / "layout", chain)
        data["state"] = "COMPLETE"
        verify(out, data, chain["id"], physical, exhaustive)
        context.save(out / "REPORT.md", report(data))
    except (Exception, KeyboardInterrupt):
        data["state"] = "FAILED"
        raise
    finally:
        data["seconds"] = round(time.monotonic() - start, 1)
        benchmark.write(out / "results.json", data)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="a new folder under runs/ or outside this project")
    parser.add_argument("--layout", action="store_true", help="reproduce the rejected 20 ns layout")
    parser.add_argument("--exhaustive", action="store_true", help="check the registered RTL on all unsigned pairs")
    args = parser.parse_args(argv)
    out = args.out.resolve()
    if out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / "runs"):
        parser.error("Choose a new directory under runs/ or outside this project")
    try:
        out.mkdir(mode=0o700, parents=True)
        run(out, args.layout, args.exhaustive)
        print("Verified multiplier controls.", out / "REPORT.md")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        print(f"Multiplier controls failed. {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
