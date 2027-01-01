#!/usr/bin/env python3
"""Fixed evaluator for the ota5t task. Runs inside the tool container, never on the host.

Simulates the open-loop AC response at seven corners and reports the worst case
of every metric, so a design tuned to one corner does not win.
"""

import math
import tomllib

import spice

TOP = "ota5t"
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
    if "vout_dc" in raw:
        row["output_v"] = raw["vout_dc"]
    if "ugb" in raw and "phase_rad" in raw and "power_uw" in row:
        row["ugb_mhz"] = raw["ugb"] / 1e6
        row["pm_deg"] = 180 + math.degrees(raw["phase_rad"])
        row["fom"] = row["ugb_mhz"] * CL_PF / (raw["idd"] * 1e3)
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
        for key, pick in dict(gain_db=min, ugb_mhz=min, pm_deg=min, fom=min, power_uw=max).items():
            metrics[key] = spice.worst(rows.values(), key, pick)
    spice.write(metrics, rows)


main()
