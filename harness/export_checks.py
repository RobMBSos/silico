"""Cross-check a layout summary against the supporting files in the download."""

import json
import math
import re
from bisect import bisect_right
from itertools import accumulate

from harness.flows.verilog import run as layout_flow

TEXT_LIMIT = 4_000_000
WORST = {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max}
FLOW_COUNTS = (
    "design__xor_difference__count", "design__power_grid_violation__count", "design__critical_disconnected_pin__count",
    "magic__illegal_overlap__count", "design__instance_unmapped__count", "synthesis__check_error__count",
    "timing__setup_vio__count", "timing__hold_vio__count",
    "timing__setup_r2r_vio__count", "timing__hold_r2r_vio__count",
)
TIMING = {k: k.replace("_vio__count", "__ws") for k in FLOW_COUNTS if k.startswith("timing__")}
SLACK_ROUNDING = 1e-6  # Register-to-register slack is reported to six decimals.
SIGNOFF = {
    "drc_errors": "magic__drc_error__count",
    "klayout_errors": "klayout__drc_error__count",
    "lvs_errors": "design__lvs_error__count",
    "route_errors": "route__drc_errors",
    "antenna_errors": "route__antenna_violation__count",
    "slew_errors": "design__max_slew_violation__count",
    "fanout_errors": "design__max_fanout_violation__count",
    "cap_errors": "design__max_cap_violation__count",
    "setup_ns": "timing__setup__ws",
    "hold_ns": "timing__hold__ws",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def document(data, *, routed=False):
    """JSON with a single meaning for each key, including nested measurements."""
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "Duplicate JSON key")
        return obj

    def decimal(text):
        # A numeric overflow such as 1e309 is not LibreLane's Infinity token.
        amount = float(text)
        require(number(amount), "JSON number out of range")
        return amount

    require(len(data) <= TEXT_LIMIT, "Oversized JSON document")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_float=decimal)
    require(isinstance(value, dict), "Expected a JSON object")
    if routed:
        # LibreLane writes +Infinity for some auxiliary register-path groups,
        # even beside a finite worst slack. They cannot establish a pass.
        for key, amount in value.items():
            if re.fullmatch(r"timing__(?:setup|hold)_r2r__ws(?:__corner:[\w.-]+)?", key):
                require(amount is not None, "Missing register-to-register slack")
                if amount == float("inf"):
                    value[key] = None
    json.dumps(value, allow_nan=False)
    return value


def rtl_pins(netlist, job, probe):
    """Match the checked outputs to the flat OpenROAD netlist.

    OpenROAD can reorder the ports. Use the width list in the original Yosys
    order to find the start of each sampled group, then check its name, width
    and bit direction against the routed declarations. A wide design can have
    entire unsampled ports. Their widths must still be accounted for.
    """
    error = "The output test does not match the routed ports"
    text = re.sub(r"//[^\n]*|/\*.*?\*/", " ", netlist.decode(), flags=re.S)
    text = re.sub(r"\\([A-Za-z_][\w$]*)(?=\s)", r"\1", text, flags=re.A)
    header, _, body = text.partition(";")
    match = re.fullmatch(r"\s*module\s+" + re.escape(job["top"]) + r"\s*\(([^()]*)\)\s*", header)
    require(match and re.search(r"\bendmodule\s*\Z", body), error)
    ports = [name.strip() for name in match[1].split(",")]
    pending = set(ports)
    require(len(pending) == len(ports), error)
    inputs, outputs = {}, {}
    declaration = re.compile(
        r"\s*(input|output)\s+(?:wire\s+)?(?:signed\s+)?"
        r"(?:\[\s*(-?\d+)\s*:\s*(-?\d+)\s*\]\s*)?([a-zA-Z_][\w$]*)\s*;"
    )
    position = 0
    while pending:
        port = declaration.match(body, position)
        require(port and port[4] in pending, error)
        pending.remove(port[4])
        left, right = int(port[2] or 0), int(port[3] or 0)
        width = abs(left - right) + 1
        if port[1] == "input":
            inputs[port[4]] = width
        else:
            outputs[port[4]] = (width, right, 1 if left >= right else -1)
        position = port.end()
    extra = re.compile(r"(?:^|;)\s*(?:module|input|output|inout|endmodule)\b")
    require(not extra.search(body, position - 1, body.rfind("endmodule")), error)
    require(not job["clock"] or inputs.get(job["clock"]) == 1, error)
    for reset in probe["resets"]:
        # A tap introduced by the test wrapper is absent from the real chip.
        require(inputs.get(reset) == 1 or reset not in ports and re.fullmatch(r"internal_reset_[0-9]+_*", reset), error)
    widths = probe["widths"]
    require(widths and sorted(widths) == sorted(port[0] for port in outputs.values()) and sum(widths) == probe["bits"], error)
    ends, groups = list(accumulate(widths)), {}
    for trial in probe["trials"]:
        bit, signal = trial["bit"], trial["signal"]
        group = bisect_right(ends, bit)
        name = signal.partition("[")[0]
        require(0 <= bit < ends[-1] and name in outputs and groups.setdefault(group, name) == name, error)
        width, right, direction = outputs[name]
        index = right + direction * (bit - (ends[group] - width))
        expected = name if width == 1 and right == 0 else f"{name}[{index}]"
        require(width == widths[group] and expected == signal, error)
    require(len(set(groups.values())) == len(groups), error)


def flow_counts(final, clocked=True, *, clean=True):
    """Add up the required counts. Only a diagnosis (clean=False) may read timing violations, and none may be missing."""
    required = [k for k in FLOW_COUNTS if clocked or k not in TIMING or k in final]
    required.extend(k for k in final if k.partition("__corner:")[0] in FLOW_COUNTS and "__corner:" in k)
    for source in required:
        value = final.get(source)
        diagnostic = not clean and source.partition("__corner:")[0] in TIMING
        require(type(value) is int and (value == 0 or diagnostic and value > 0),
                f"Missing or failed physical flow check: {source}")
    # The per-corner and register-to-register counts are included in the
    # overall setup and hold totals. Do not count those paths twice.
    return sum(final[k] for k in required if "__corner:" not in k and "_r2r_" not in k)


def timing_agrees(final):
    """A violation count and the worst slack come from the same paths, overall and in each corner."""
    for count, slack in TIMING.items():
        corners = {k.partition("__corner:")[2] for k in final
                   if "__corner:" in k and k.partition("__corner:")[0] in (count, slack)}
        readings = []
        summary = final.get(slack)
        for suffix in ("", *("__corner:" + c for c in sorted(corners))):
            violations, worst = final.get(count + suffix), final.get(slack + suffix)
            # document() normalizes LibreLane's +Infinity to None. Only a
            # reported register subset with zero violations can be empty.
            if "_r2r_" in count and slack + suffix in final and worst in (None, math.inf):
                require(type(violations) is int and violations == 0,
                        f"Timing violations and slack disagree: {count + suffix}")
                worst = math.inf
                if not suffix:
                    summary = worst
            elif slack + suffix in final:
                require(number(worst), f"Timing violations and slack disagree: {count + suffix}")
            if suffix:
                require(type(violations) is int and slack + suffix in final,
                        f"Timing violations and slack disagree: {count + suffix}")
                readings.append(worst)
            if "_r2r_" in count and violations:
                total = final.get(count.replace("_r2r_", "_") + suffix)
                require(type(total) is int and violations <= total,
                        f"Timing violations and slack disagree: {count + suffix}")
            # Without a finite slack there is no path that could be violated.
            low, high = (worst - SLACK_ROUNDING, worst + SLACK_ROUNDING) if number(worst) else (0, math.inf)
            require(low < 0 if violations else high >= 0,
                    f"Timing violations and slack disagree: {count + suffix}")
        split = [final[k] for k in final if k.startswith(count + "__corner:")]
        require(not split or final.get(count) == sum(split), f"Timing violations differ from the corner total: {count}")
        require(not readings or min(readings) == summary,
                f"Timing violations and slack disagree: {slack}")


def electrical_corners(metrics, final):
    """Recheck the worst corner and any reported nominal corner against raw counts."""
    seen = None
    for kind in ("slew", "cap", "fanout"):
        key = SIGNOFF[kind + "_errors"]
        counts = {name.split("__corner:", 1)[1]: value for name, value in final.items()
                  if name.startswith(key + "__corner:")}
        if counts:
            require(all(name and type(n) is int and n >= 0 for name, n in counts.items())
                    and type(final.get(key)) is int and final[key] == max(counts.values()),
                    f"Electrical violation count differs from the worst corner: {key}")
        require(seen is None or seen == counts.keys(), "Electrical checks cover different corners")
        seen = counts.keys()
        typical = [v for k, v in counts.items() if k.startswith("nom_t")]
        label = kind + "_typical"
        if label in metrics:
            require(type(metrics[label]) is int and typical == [metrics[label]],
                    f"Electrical violation count differs from the typical corner: {label}")


def signoff(metrics, final, clocked=True, *, clean=True):
    flow_counts(final, clocked, clean=clean)
    electrical_corners(metrics, final)
    for key, source in SIGNOFF.items():
        value = final.get(source)
        if not clocked and key.endswith("_ns") and metrics.get(key) is None and not (
            number(value) and abs(value) < 1e12
        ):
            continue
        valid = (type(value) is int and value >= 0 and (not clean or value == 0)
                 if key.endswith("_errors") else number(value) and abs(value) <= 1e6)
        require(valid and number(metrics[key]) and value == metrics[key],
                "Layout summary differs from the routed timing or violation report")
    timing_agrees(final)


def outline(final):
    """Derive dimensions from the routed box, not the rounded labels in Studio."""
    x0, y0, x1, y1 = map(float, final["design__die__bbox"].split())
    width, height = x1 - x0, y1 - y0
    require(width > 0 and height > 0 and number(final["design__die__area"])
            and math.isclose(width * height, final["design__die__area"], rel_tol=1e-5),
            "The routed dimensions and area disagree")
    return width, height


def rtl_layout(metrics, final, clocked=True, *, clean=True, kit=None):
    signoff(metrics, final, clocked, clean=clean)
    require(not metrics.get("unmeasured"), "Missing or failed physical flow check")
    require(type(metrics.get("flow_errors")) is int and metrics["flow_errors"] == flow_counts(final, clocked, clean=clean),
            "Layout summary differs from the physical flow check counts")
    width, height = outline(final)
    require(metrics["area_um2"] == final["design__die__area"]
            and metrics["width_um"] == round(width, 2) and metrics["height_um"] == round(height, 2),
            "The Verilog outline differs from the routed layout")
    power = final.get("power__total")
    require((power is None or number(power) and power >= 0)
            and metrics.get("power_w") == power, "Estimated power differs from the routed layout")
    if kit is not None:
        issue = next(layout_flow.report_problems(final, kit, clocked), None)
        require(issue is None, f"Missing or inconsistent physical flow check: {issue}")


def rtl_primary(top):
    return f"gds/{top}.gds", f"nl/{top}.nl.v", f"pnl/{top}.pnl.v", f"sdc/{top}.sdc"


def rtl_artifacts(files, job, found, *, clean=True):
    """Read the same bytes whose hashes were checked, in Studio, the ZIP and a rerun."""
    from harness import rtl_evidence, rtl_views

    names = rtl_primary(job["top"])
    require(all(files.get(k) for k in (*names, "metrics.json")), "Incomplete Verilog layout files")
    rtl_pins(files[names[1]], job, found["gates"]["output_test"])
    raw = document(files["metrics.json"], routed=True)
    rtl_layout(found["layout"], raw, bool(job["clock"]), kit=job["kit"], clean=clean)
    # Synthesis and physical optimization need not leave equal cell counts.
    # A purely combinational circuit cannot acquire state in placement.
    if not found["synthesis"]["flops"] and not found["synthesis"]["latches"]:
        require(not raw.get("design__instance__count__class:sequential_cell", 0),
                "The routed circuit has registers missing from the synthesis result")
    wiring = rtl_evidence.check(job, *(files[name] for name in names), wiring=True, dimensions=outline(raw))
    rtl_views.check(files, job, raw, found["layout"], found["synthesis"], *wiring)


def digital(task, metrics, final, gate_log):
    signoff(metrics, final)
    width, height = outline(final)
    require(all(number(metrics.get(k)) and math.isclose(metrics[k], expected, rel_tol=1e-9)
                for k, expected in (("width_mm", width / 1000), ("height_mm", height / 1000),
                                    ("footprint_mm2", width * height / 1e6))),
            "The footprint differs from the routed layout")
    delay = "tmin_ns" if task == "mul16" else "delay_ns"
    require(all(number(metrics[k]) and metrics[k] > 0 for k in ("area_um2", delay, "adp"))
            and metrics["adp"] == round(metrics["area_um2"] * metrics[delay] / 1000, 4),
            "Inconsistent area and delay product")
    require(metrics["tests_passed"] == metrics["gate_pass"] == 1
            and gate_log.splitlines().count("TB PASS") == 1 and "TB FAIL" not in gate_log and "ERROR:" not in gate_log,
            "The routed testbench did not confirm a pass")
    if task == "mul16":
        latency = metrics["latency_cycles"]
        require(type(latency) is int and 0 <= latency <= 8
                and re.findall(r"^METRIC latency_cycles (\d+)$", gate_log, re.M) == [str(latency)],
                "The routed testbench reports another latency")


def count_proof(files):
    """Read the all-word result without executing either the saved model or the solver."""
    header = files["results/word.aig"].partition(b"\n")[0]
    fields = re.fullmatch(rb"aig \d+ (\d{1,7}) 0 1 \d+", header)
    require(fields and int(fields[1]) > 64, "Missing count comparison inputs")
    inputs = int(fields[1])
    require(files["results/reduced.aig"].startswith(f"aig {inputs} {inputs} 0 1 0\n0\n".encode()),
            "The count comparison did not reduce to zero")
    text = files["results/proof.log"].decode()
    require(re.findall(r"^(\w+)\s+Time =", text, re.M) == ["UNSATISFIABLE"]
            and not re.search(r"\berror\b|timeout|aborted|failed", text, re.I),
            "Missing proof of the mapped count")
    expected = files["task/eval/obligation.v"].replace(b"STATE_BITS = 6", f"STATE_BITS = {inputs - 64}".encode())
    require(files["results/obligation.v"] == expected and b"module popcount32(" in files["results/netlist.v"],
            "Different count specification or netlist")
    return dict(words=2**32, state_bits=inputs - 64)


def ota_row(row, supply):
    if not all(number(row.get(k)) for k in (*WORST, "vdd_ua", "input_ua", "output_v", "bias_v")):
        return False
    current, fed = row["vdd_ua"], row["input_ua"]
    return (current > 0 and fed >= 0 and 0 <= row["bias_v"] <= supply
            and math.isclose(supply * current + 0.9 * fed, row["power_uw"], rel_tol=1e-9)
            and math.isclose(2000 * row["ugb_mhz"] / (current + fed), row["fom"], rel_tol=1e-9))


def amplifier(metrics, task, files):
    conditions = task.get("conditions", {})
    supplies = dict.fromkeys(("tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125"), 1.8)
    supplies.update({f"tt_{temp}": 1.8 for temp in conditions.get("temperatures", [])})
    supply = conditions.get("extra_supply")
    if supply is not None:
        require(number(supply) and supply > 0, "Invalid OTA supply")
        supplies[f"tt_27_{supply}V"] = supply
    for stage in (metrics["pre_layout"], metrics):
        corners = stage["corners"]
        require(corners.keys() == supplies.keys() and all(ota_row(row, supplies[k]) for k, row in corners.items())
                and all(number(stage[k]) and stage[k] == pick(row[k] for row in corners.values())
                        for k, pick in WORST.items()), "Inconsistent OTA corner measurements")

    spread = metrics["mismatch"]
    samples, count = spread["samples"], spread["count"]
    require(type(count) is int and 2 <= count <= 100 and task["implementation"]["samples"] == count
            and spread["corner"] == "tt_mm" and spread["temperature"] == 27
            and set(samples) == {str(seed) for seed in range(101, 101 + count)}
            and all(ota_row(row, 1.8) for row in samples.values())
            and len({row["output_v"] for row in samples.values()}) > 1, "Invalid OTA mismatch samples")
    limits = task["constraints"]
    passed = sum(all(c.get("min", -math.inf) <= row[c["metric"]] <= c.get("max", math.inf)
                     for c in limits if c["metric"] in WORST) for row in samples.values())
    require(type(spread["passed"]) is int and spread["passed"] == passed
            and metrics["sample_pass_pct"] == 100 * passed / count, "Inconsistent OTA mismatch count")

    circuit, lvs = files["results/extracted.spice"], files["results/lvs.log"]
    require(b"Final result: Circuits match uniquely." in lvs and b"Cell pin lists are equivalent." in lvs
            and b".subckt ota vinp vinn vout vdd vss ibias\n" in circuit
            and len(re.findall(rb"^C\d+ ", circuit, re.M)) == metrics["parasitic_caps"] > 0,
            "Missing OTA match or extracted capacitors")
    minimum = max((c.get("min", 0) for c in limits if c["metric"] == "sample_pass_pct"), default=0)
    return dict(passed=passed, count=count, minimum_pct=minimum, advisory=minimum == 0)
