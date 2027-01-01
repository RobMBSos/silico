#!/usr/bin/env python3
"""Fixed evaluator for the ldo task. Runs inside the tool container, never on the host.

Each corner measures the output voltage, the quiescent current and the loop phase margin
at 10 mA and 0.1 mA, then a 1 mA to 10 mA load step and a sweep of the input at 10 mA.
With the loop closed it also reads the supply rejection and the output noise at 1 mA and 10 mA.
Every metric is the worst case over seven corners.
"""

import math
import tomllib

import spice

TOP = "ldo"
TARGET_V = 1.2
# The output capacitor of the test, in pF. A request can choose it.
CO_PF = float(tomllib.loads((spice.TASK / "task.toml").read_text())["test"]["load_pf"])
CORNERS = [("tt", 27), ("ss", 27), ("ff", 27), ("sf", 27), ("fs", 27), ("tt", -40), ("tt", 125)]


def corner(name, temp):
    raw = spice.simulate("tb.spice", f"tb_{name}_{temp}", corner=name, temp=temp, load=CO_PF)
    row = {}
    if "vout_hi" in raw and "vout_lo" in raw:
        row["vout_err_mv"] = 1e3 * max(abs(raw[k] - TARGET_V) for k in ("vout_hi", "vout_lo"))
        row["load_reg_mv"] = 1e3 * abs(raw["vout_lo"] - raw["vout_hi"])
    if raw.get("iq_hi", 0) > 0 and raw.get("iq_lo", 0) > 0:
        row["iq_ua"] = 1e6 * max(raw["iq_hi"], raw["iq_lo"])
    # The margin counts only when the loop is negative feedback at 1 Hz at both loads.
    phases = [raw.get(k) for k in ("ph0_hi", "ph0_lo", "ph_hi", "ph_lo")]
    if None not in phases and abs(phases[0]) < 0.5 and abs(phases[1]) < 0.5:
        row["pm_deg"] = 180 + math.degrees(min(phases[2:]))
    # The step counts only when the output returns to where it started.
    if all(k in raw for k in ("vstart", "vend", "vmin", "vmax")):
        if abs(raw["vend"] - raw["vstart"]) < 0.002:
            row["step_mv"] = 1e3 * (raw["vmax"] - raw["vmin"])
    levels = [raw.get(k) for k in ("line_lo", "line_mid", "line_hi")]
    if None not in levels:
        row["line_reg_mv"] = 1e3 * (max(levels) - min(levels))
        # How far the input must stay above the output, so that the output holds within 2 %.
        if "vin_drop" in raw:
            row["dropout_mv"] = 1e3 * (raw["vin_drop"] - raw["line_mid"])
    # Supply rejection and noise count at the worse of the two loads.
    for key, name, pick, scale in (("psrr_db", "psrr", min, 1), ("noise_uv", "noise", max, 1e6)):
        both = [raw.get(f"{name}_{load}") for load in ("lo", "hi")]
        if None not in both:
            row[key] = pick(both) * scale
    return row


def main():
    illegal, area = spice.check_netlist((spice.TASK / "design" / f"{TOP}.spice").read_text(), TOP)
    metrics, rows = {"illegal_lines": len(illegal)}, {}
    if illegal:
        print("Not allowed in the design file:\n" + "\n".join(illegal))
    else:
        metrics["area_um2"] = area
        rows = spice.each(corner, CORNERS)
        for case, row in rows.items():
            print(case, {k: round(v, 4) for k, v in row.items()})
        worst = dict(iq_ua=max, vout_err_mv=max, load_reg_mv=max, pm_deg=min, step_mv=max,
                     line_reg_mv=max, dropout_mv=max, psrr_db=min, noise_uv=max)
        for key, pick in worst.items():
            metrics[key] = spice.worst(rows.values(), key, pick)
    spice.write(metrics, rows)


main()
