#!/usr/bin/env python3
"""Frozen evaluator for the OTA task. Runs inside the EDA container.

Simulates the design over process and temperature corners and reports the worst
case of every metric, so a design tuned to one corner does not win.
"""

import itertools
import json
import math
import re
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import layout

TASK = Path("/task")
OUT = Path("/out")
CL_PF = 2.0
VDD = 1.8
VCM = 0.9  # DC level of the ideal source on vinp in tb.spice
CORNERS = [
    ("tt", 27),
    ("ss", 27),
    ("ff", 27),
    ("sf", 27),
    ("fs", 27),
    ("tt", -40),
    ("tt", 125),
]
NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?")
PRIMITIVE = "sky130_fd_pr__"


def logical_lines(text):
    """Lower-case lines without comments, + continuations joined, and the comments ngspice may read."""
    lines, unclear = [], []
    for raw in text.splitlines():
        if raw.strip().startswith("*"):
            continue
        line = raw.split(";")[0]
        # ngspice takes a "$" as a comment only between blanks. Anything else could hide a value here.
        if any(part and not part[0].isspace() for part in line.split("$")[1:]) or re.search(r"\S\$", line):
            unclear.append(raw.strip())
        line = line.split("$")[0].strip().lower()
        if not line:
            continue
        if line.startswith("+") and lines:
            lines[-1] += " " + line[1:]
        else:
            lines.append(line)
    return [re.sub(r"\s*=\s*", "=", line) for line in lines], unclear


def device(line, local):
    """Model, gate area and count of one X line, or None when its size cannot be read for certain."""
    tokens = [t for t in line.split()[1:] if t != "params:"]
    names = list(itertools.takewhile(lambda t: "=" not in t, tokens))
    # ngspice takes the last name before the parameters as the model. A net can have any name.
    model = names[-1] if names else ""
    size = {}
    for key, _, value in (t.partition("=") for t in tokens[len(names) :]):
        # Sizes are plain numbers in um. A suffix, an expression or a repeated key reads differently in ngspice.
        if key in size or not NUMBER.fullmatch(value):
            return None
        size[key] = float(value)
    if not all(math.isfinite(v) for v in size.values()):
        return None
    if any(size.get(k, 1) < 1 or size.get(k, 1) % 1 for k in ("m", "mult", "nf")):
        return None
    if model in local:
        return (model, 0.0, size.get("m", 1)) if set(size) <= {"m"} else None
    if not model.startswith(PRIMITIVE):
        return None
    area = 0.0
    if "fet" in model:
        area = size.get("w", 0) * size.get("l", 0) * size.get("mult", 1)
        if area <= 0:
            return None
    return model, area, size.get("m", 1)


def check_netlist(text, top="ota"):
    """Lines that are not allowed, and the gate area of every transistor under the subcircuit `top`.

    Only sky130 primitive devices and local subcircuits are allowed: no ideal elements. A subcircuit
    counts once for every time it is used.
    """
    lines, illegal = logical_lines(text)
    names = [ln.split()[1] for ln in lines if ln.startswith(".subckt ") and len(ln.split()) > 1]
    cells, inside = {name: [] for name in names}, None
    for ln in lines:
        words = ln.split()
        if words[0] == ".subckt":
            # A local cell named like a primitive would replace the foundry model.
            if inside or len(words) < 3 or "=" in ln or names.count(words[1]) != 1 or words[1].startswith(PRIMITIVE):
                illegal.append(ln)
            inside = words[1] if len(words) > 1 else None
        elif words[0] == ".ends" and inside:
            inside = None
        elif words[0].startswith("x") and inside and (found := device(ln, cells)):
            cells[inside].append(found)
        else:
            illegal.append(ln)
    if inside or top not in cells:
        illegal.append(f".subckt {top} missing or not closed")
    if illegal:
        return illegal, 0.0

    def area(name, path=()):
        if name in path:
            raise ValueError(f"Subcircuit {name} contains itself")
        return math.fsum(
            count * (area(model, (*path, name)) if model in cells else size)
            for model, size, count in cells[name]
        )

    return [], area(top)


def simulate(corner, temp, extracted=False, seed=0, supply=VDD):
    deck = (TASK / "eval" / "tb.spice").read_text()
    deck = deck.replace("@CORNER@", corner).replace("@TEMP@", str(temp))
    deck = deck.replace("Vdd  vdd  0 1.8", f"Vdd  vdd  0 {supply}")
    if extracted:
        deck = deck.replace("/task/design/ota.spice", "/out/extracted.spice")
    path = OUT / f"tb_{int(extracted)}_{corner}_{temp}_{seed}_{supply}.spice"
    path.write_text(deck)
    if seed:
        # Seed before loading the mismatch models, in a fresh process for every sample.
        wrapper = OUT / f"seed_{seed}.spice"
        wrapper.write_text(
            f"Mismatch run\n.control\nsetseed {seed}\nsource {path}\nquit\n.endc\n.end\n"
        )
        path = wrapper
    proc = subprocess.run(["ngspice", "-b", str(path)], capture_output=True, text=True)
    print(f"--- {corner} {temp}C\n{proc.stdout[-3000:]}\n{proc.stderr[-2000:]}")
    proc.check_returncode()
    raw = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "METRIC":
            if parts[1] in raw:
                raise ValueError(f"Duplicate measurement: {parts[1]}")
            try:
                raw[parts[1]] = float(parts[2])
            except ValueError:
                raise ValueError(f"Invalid measurement: {parts[1]}") from None
    m = {}
    if "vout_dc" in raw:
        m["output_v"] = raw["vout_dc"]
    # Ib is fed from VDD. Above the supply it would inject extra power from an
    # ideal current source that a single-supply bias circuit cannot provide.
    bias = raw.get("vbias", math.nan)
    if not 0 <= bias <= supply:
        raise ValueError("Missing or out-of-rail DC bias voltage at ibias")
    m["bias_v"] = bias
    # vinp is an ideal source too. Current it feeds into the circuit counts as supply current, at 0.9 V.
    # Leakage counts as measured. Current returned to vinp earns nothing: vdd already paid for it.
    current = math.nan
    if (0 < raw.get("idd", math.nan) < math.inf and math.isfinite(raw.get("iin", math.nan))):
        fed = max(0.0, raw["iin"])
        current = raw["idd"] + fed
        m["vdd_ua"] = raw["idd"] * 1e6
        m["input_ua"] = fed * 1e6
        m["power_uw"] = (raw["idd"] * supply + fed * VCM) * 1e6
    if "gain_db" in raw:
        m["gain_db"] = raw["gain_db"]
    # The margin counts from an output in phase with vinp. An inverted output would gain 180 degrees,
    # and its feedback is positive: the operating point that was simulated does not hold.
    if "phase_dc_rad" in raw and not abs(raw["phase_dc_rad"]) < math.pi / 2:
        raise ValueError("The output is inverted: vinp must drive vout in phase")
    if {"ugb", "phase_rad", "phase_dc_rad"} <= raw.keys() and current > 0:
        m["ugb_mhz"] = raw["ugb"] / 1e6
        m["pm_deg"] = 180 + math.degrees(raw["phase_rad"])
        m["fom"] = m["ugb_mhz"] * CL_PF / (current * 1e3)
    return m


WORST = {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max}
REQUIRED = {"output_v", "bias_v", "input_ua", "vdd_ua", *WORST}


def characterize(corners, extracted, extra_supply=None):
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {f"{c}_{t}": pool.submit(simulate, c, t, extracted) for c, t in corners}
        if extra_supply is not None:
            jobs[f"tt_27_{extra_supply}V"] = pool.submit(
                simulate, "tt", 27, extracted, 0, extra_supply
            )
        rows = {k: v.result() for k, v in jobs.items()}
    if not all(
        REQUIRED <= r.keys() and all(math.isfinite(x) for x in r.values())
        for r in rows.values()
    ):
        raise ValueError("Incomplete corner response")
    return dict(
        corners=rows,
        # Compare actual measurements to hard limits. Rounding belongs in the report.
        **{k: pick(r[k] for r in rows.values()) for k, pick in WORST.items()},
    )


def mismatch(count, extracted, limits):
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {
            i: pool.submit(simulate, "tt_mm", 27, extracted, i)
            for i in range(101, 101 + count)
        }
        samples = {i: f.result() for i, f in jobs.items()}
    # A sample without a finite value is no measurement. Refuse the run before looking at the spread:
    # a gap or a NaN beside identical outputs would otherwise read as variation.
    invalid = [i for i, s in samples.items() if not all(math.isfinite(s.get(k, math.nan)) for k in REQUIRED)]
    if invalid:
        raise ValueError(f"Incomplete mismatch run: no finite value in samples {invalid}")
    if len({s["output_v"] for s in samples.values()}) < 2:
        raise ValueError("Mismatch models did not produce varying outputs")
    passed = 0
    for sample in samples.values():
        passed += all(
            r.get("min", -math.inf) <= sample[r["metric"]] <= r.get("max", math.inf)
            for r in limits
            if r["metric"] in WORST
        )
    return dict(
        samples=samples, passed=passed, count=count, corner="tt_mm", temperature=27
    )


def main():
    config = tomllib.loads((TASK / "task.toml").read_text())
    opts = config.get("implementation", {})
    limits = config["constraints"]
    text = (TASK / "design/ota.spice").read_text()
    illegal, area = check_netlist(text)
    if illegal:
        print("Not allowed in the design file:\n" + "\n".join(illegal), flush=True)
        raise ValueError("Illegal devices")
    metrics = dict(illegal_lines=0, gate_area_um2=area)
    physical = opts.get("layout", False) or any(
        r["metric"] in ("width_mm", "height_mm", "footprint_mm2") for r in limits
    )
    if physical:
        metrics.update(layout.verify(OUT))
    corners = list(CORNERS)
    for t in config.get("conditions", {}).get("temperatures", []):
        if ("tt", t) not in corners:
            corners.append(("tt", t))
    extra_supply = config.get("conditions", {}).get("extra_supply")
    if physical and opts.get("comparison"):
        metrics["pre_layout"] = characterize(corners, False, extra_supply)
    metrics.update(characterize(corners, physical, extra_supply))
    if opts.get("adc"):
        if not physical:
            raise ValueError("ADC requires an extracted OTA")
        import adc

        metrics["adc"] = adc.simulate()
    count = opts.get("samples", 0)
    if count:
        if type(count) is not int or not 2 <= count <= 100:
            raise ValueError("Choose 2–100 mismatch samples")
        metrics["mismatch"] = mismatch(count, physical, limits)
        metrics["sample_pass_pct"] = 100 * metrics["mismatch"]["passed"] / count
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, allow_nan=False))


if __name__ == "__main__":
    main()
