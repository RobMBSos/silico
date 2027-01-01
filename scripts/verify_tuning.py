"""Read the seven saved ngspice measurement sets independently of the sizing trace."""

import json
import math

from harness import context
from scripts import benchmark

CORNERS = ("tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125")
SCORED = {
    "ota5t": {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max},
    "miller": {"gain_db": min, "ugb_mhz": min, "pm_deg": min, "fom": min, "power_uw": max, "slew_vus": min},
    "ldo": {"iq_ua": max, "vout_err_mv": max, "load_reg_mv": max, "pm_deg": min, "step_mv": max,
            "line_reg_mv": max, "dropout_mv": max, "psrr_db": min, "noise_uv": max},
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def device_area(name, p):
    """Sum the explicit instance dimensions in the three fixed topologies."""
    # Add each physical instance separately, with the compensated sum of the pinned evaluator.
    # Regrouping products can flip the last printed digit at a .0005 µm² rounding boundary.
    terms = [p["w1"] * p["l1"]] * 2 + [p["w3"] * p["l3"]] * 2
    if name == "ota5t":
        terms.extend((4 * p["l5"], p["w5"] * p["l5"]))
    elif name == "miller":
        terms.extend((2, p["w5"], p["w6"] * p["l3"], p["w7"], 20 * p["w8"], 0.35 * 4))
    else:
        terms.extend((2, p["w5"], 5 * 0.15 * p["m1"]))
    return round(math.fsum(terms), 3)


def raw(path):
    lines = path.read_text().splitlines()
    require(lines and lines[0] == "exit 0", f"Missing or failed ngspice run in {path}")
    values = {}
    seen = set()
    for line in lines[1:]:
        words = line.split()
        require(len(words) >= 2 and words[0] == "METRIC" and words[1] not in seen,
                f"Unexpected or duplicate reading in {path}")
        seen.add(words[1])
        if len(words) == 3:
            try:
                value = float(words[2])
            except ValueError:
                continue  # ngspice could not measure this quantity
            if math.isfinite(value):
                values[words[1]] = value
    return values


def amplifier(task, values):
    found = {}
    if "gain_db" in values:
        found["gain_db"] = values["gain_db"]
    if task["name"] == "ota5t" and "vout_dc" in values:
        found["output_v"] = values["vout_dc"]
    if values.get("idd", 0) > 0:
        found["power_uw"] = values["idd"] * 1.8 * 1e6
        if {"ugb", "phase_rad"} <= values.keys():
            found["ugb_mhz"] = values["ugb"] / 1e6
            found["pm_deg"] = math.degrees(values["phase_rad"]) + 180
            found["fom"] = found["ugb_mhz"] * task["test"]["load_pf"] / (values["idd"] * 1000)
    if task["name"] == "miller" and {"low", "high", "slew_rise", "slew_fall"} <= values.keys():
        slew = min(values["slew_rise"], values["slew_fall"])
        if slew > 0 and abs(values["low"] - 0.8) < 0.05 and abs(values["high"] - 1.2) < 0.05:
            found["slew_vus"] = slew / 1e6
    return found


def regulator(v):
    found = {}
    if {"vout_hi", "vout_lo"} <= v.keys():
        found["vout_err_mv"] = max(abs(v["vout_hi"] - 1.2), abs(v["vout_lo"] - 1.2)) * 1000
        found["load_reg_mv"] = abs(v["vout_lo"] - v["vout_hi"]) * 1000
    if min(v.get("iq_hi", 0), v.get("iq_lo", 0)) > 0:
        found["iq_ua"] = max(v["iq_hi"], v["iq_lo"]) * 1e6
    if {"ph0_hi", "ph0_lo", "ph_hi", "ph_lo"} <= v.keys() and max(abs(v["ph0_hi"]), abs(v["ph0_lo"])) < 0.5:
        found["pm_deg"] = 180 + math.degrees(min(v["ph_hi"], v["ph_lo"]))
    if {"vmin", "vmax", "vstart", "vend"} <= v.keys() and abs(v["vstart"] - v["vend"]) < 0.002:
        found["step_mv"] = (v["vmax"] - v["vmin"]) * 1000
    if {"line_lo", "line_mid", "line_hi"} <= v.keys():
        line = [v[k] for k in ("line_lo", "line_mid", "line_hi")]
        found["line_reg_mv"] = (max(line) - min(line)) * 1000
        if "vin_drop" in v:
            found["dropout_mv"] = (v["vin_drop"] - v["line_mid"]) * 1000
    if {"psrr_lo", "psrr_hi"} <= v.keys():
        found["psrr_db"] = min(v["psrr_lo"], v["psrr_hi"])
    if {"noise_lo", "noise_hi"} <= v.keys():
        found["noise_uv"] = max(v["noise_lo"], v["noise_hi"]) * 1e6
    return found


def metrics(task, values, directory):
    name = task["name"]
    corners = {}
    for key in CORNERS:
        data = raw(directory / f"tb_{key}.measures")
        corners[key] = regulator(data) if name == "ldo" else amplifier(task, data)
    summary = {"illegal_lines": 0, "area_um2": device_area(name, values)}
    for metric, choose in SCORED[name].items():
        if all(metric in row for row in corners.values()):
            summary[metric] = choose(row[metric] for row in corners.values())

    def rounded(row):
        return {key: round(value, 4) for key, value in row.items()}

    result = dict(rounded(summary), corners={key: rounded(row) for key, row in corners.items()})
    saved = json.loads((directory / "metrics.json").read_text())
    require(saved == result and context.digest(saved) == context.digest(result),
            f"Reported measurements disagree with raw readings or geometry in {directory}")
    return result


def files(directory):
    expected = {"log.txt", "metrics.json"}
    expected.update(f"tb_{key}.{ext}" for key in CORNERS for ext in ("spice", "measures"))
    require({x.name for x in directory.iterdir()} == expected, f"Incomplete evidence in {directory}")
    sums = {}
    for key in sorted(expected):
        path = directory / key
        require(path.resolve() == path and path.is_file() and path.stat().st_size > 0, f"Bad evidence file {path}")
        sums[key] = benchmark.sha(path)
    return sums
