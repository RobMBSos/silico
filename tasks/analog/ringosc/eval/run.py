#!/usr/bin/env python3
"""Fixed evaluator for the ringosc task. Runs inside the tool container, never on the host.

Each corner runs a start-up transient with a 10 uA control current and measures the
frequency, the supply power and the output swing. One more run at tt with 5 uA shows
that the control current sets the frequency.
"""

import spice

TOP = "ringosc"
VDD = 1.8
CORNERS = [("tt", 27), ("ss", 27), ("ff", 27), ("sf", 27), ("fs", 27), ("tt", -40), ("tt", 125)]


def corner(name, temp, ibias="10u"):
    raw = spice.simulate(
        "tb.spice", f"tb_{name}_{temp}_{ibias}", corner=name, temp=temp, ibias=ibias
    )
    row = {}
    if raw.get("freq", 0) > 0:
        row["freq_mhz"] = raw["freq"] / 1e6
    if raw.get("iavg", 0) < 0:
        row["power_uw"] = -raw["iavg"] * VDD * 1e6
    if "vmax" in raw and "vmin" in raw:
        row["swing_v"] = raw["vmax"] - raw["vmin"]
    if "freq_mhz" in row and "power_uw" in row:
        row["mhz_per_uw"] = row["freq_mhz"] / row["power_uw"]
    return row


def main():
    illegal, area = spice.check_netlist((spice.TASK / "design" / f"{TOP}.spice").read_text(), TOP)
    metrics, rows = {"illegal_lines": len(illegal)}, {}
    if illegal:
        print("Not allowed in the design file:\n" + "\n".join(illegal))
    else:
        metrics["area_um2"] = area
        rows = spice.each(corner, CORNERS + [("tt", 27, "5u")])
        for case, row in rows.items():
            print(case, {k: round(v, 4) for k, v in row.items()})
        half = rows.pop(("tt", 27, "5u"))
        worst = dict(freq_mhz=min, power_uw=max, swing_v=min, mhz_per_uw=min)
        for key, pick in worst.items():
            metrics[key] = spice.worst(rows.values(), key, pick)
        fastest = spice.worst(rows.values(), "freq_mhz", max)
        if fastest is not None:
            metrics["spread_pct"] = 100 * (fastest - metrics["freq_mhz"]) / metrics["freq_mhz"]
        if "freq_mhz" in half and "freq_mhz" in rows["tt", 27]:
            metrics["tuning_ratio"] = rows["tt", 27]["freq_mhz"] / half["freq_mhz"]
    spice.write(metrics, rows)


main()
