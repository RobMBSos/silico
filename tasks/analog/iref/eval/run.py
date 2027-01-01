#!/usr/bin/env python3
"""Fixed evaluator for the iref task. Runs inside the tool container, never on the host.

Each run ramps the supply from 0 V and reads the output current at 1.6 V, 1.8 V and
2.0 V. Seven runs cover five process corners at 27 C and tt at -40 C and 125 C.
"""

import spice

TOP = "iref"
PROCESS = [("tt", 27), ("ss", 27), ("ff", 27), ("sf", 27), ("fs", 27)]
TEMPERATURE = [("tt", -40), ("tt", 27), ("tt", 125)]


def corner(name, temp):
    raw = spice.simulate("tb.spice", f"tb_{name}_{temp}", corner=name, temp=temp)
    levels = [raw.get(key) for key in ("i16", "i18", "i20")]
    # The current counts only when it flows out of iout and has settled at 1.8 V.
    if any(x is None or x <= 0 for x in levels) or "i18early" not in raw or "isupply" not in raw:
        return {}
    if abs(raw["i18early"] - raw["i18"]) > 0.01 * raw["i18"] or raw["isupply"] >= 0:
        return {}
    return {
        "iout_ua": raw["i18"] * 1e6,
        "supply_pct": 100 * (max(levels) - min(levels)) / raw["i18"],
        "power_uw": -raw["isupply"] * 1.8e6,
    }


def spread(rows, nominal):
    values = [row.get("iout_ua") for row in rows]
    if nominal is None or any(v is None for v in values):
        return None
    return 100 * (max(values) - min(values)) / nominal


def main():
    illegal, area = spice.check_netlist((spice.TASK / "design" / f"{TOP}.spice").read_text(), TOP)
    metrics, rows = {"illegal_lines": len(illegal)}, {}
    if illegal:
        print("Not allowed in the design file:\n" + "\n".join(illegal))
    else:
        metrics["area_um2"] = area
        rows = spice.each(corner, list(dict.fromkeys(PROCESS + TEMPERATURE)))
        for case, row in rows.items():
            print(case, {k: round(v, 4) for k, v in row.items()})
        nominal = rows["tt", 27].get("iout_ua")
        metrics["iout_ua"] = nominal
        metrics["supply_pct"] = spice.worst(rows.values(), "supply_pct", max)
        metrics["power_uw"] = spice.worst(rows.values(), "power_uw", max)
        metrics["temp_pct"] = spread([rows[c] for c in TEMPERATURE], nominal)
        metrics["process_pct"] = spread([rows[c] for c in PROCESS], nominal)
    spice.write(metrics, rows)


main()
