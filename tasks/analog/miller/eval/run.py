#!/usr/bin/env python3
"""Fixed evaluator for the miller task. Runs inside the tool container, never on the host.

Each corner simulates the open-loop AC response and a 0.4 V step in unity-gain
feedback. Every metric is the worst case over seven corners.
"""

import math
import tomllib

import spice

TOP = "miller"
VDD = 1.8
# The load in pF. A request can choose it, so it comes from the task file.
CL_PF = float(tomllib.loads((spice.TASK / "task.toml").read_text())["test"]["load_pf"])
CORNERS = [("tt", 27), ("ss", 27), ("ff", 27), ("sf", 27), ("fs", 27), ("tt", -40), ("tt", 125)]


def corner(name, temp):
    raw = spice.simulate("tb.spice", f"tb_{name}_{temp}", corner=name, temp=temp, load=CL_PF)
    row = {}
    if raw.get("idd", 0) > 0:
        row["power_uw"] = raw["idd"] * VDD * 1e6
    if "gain_db" in raw:
        row["gain_db"] = raw["gain_db"]
    if "ugb" in raw and "phase_rad" in raw and "power_uw" in row:
        row["ugb_mhz"] = raw["ugb"] / 1e6
        row["pm_deg"] = 180 + math.degrees(raw["phase_rad"])
        row["fom"] = row["ugb_mhz"] * CL_PF / (raw["idd"] * 1e3)
    # The slew rate counts only when the buffer reached both levels of the step.
    settled = abs(raw.get("high", 0) - 1.2) < 0.05 and abs(raw.get("low", 0) - 0.8) < 0.05
    if settled and raw.get("slew_rise", 0) > 0 and raw.get("slew_fall", 0) > 0:
        row["slew_vus"] = min(raw["slew_rise"], raw["slew_fall"]) / 1e6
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
        worst = dict(gain_db=min, ugb_mhz=min, pm_deg=min, fom=min, slew_vus=min, power_uw=max)
        for key, pick in worst.items():
            metrics[key] = spice.worst(rows.values(), key, pick)
    spice.write(metrics, rows)


main()
