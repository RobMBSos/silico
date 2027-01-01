#!/usr/bin/env python3
"""Advisory audit for the OTA task. Runs inside the EDA container.

Measures what the task's open-loop AC testbench does not: input-referred noise,
slew rate, supply rejection and output swing. Every number is the worst case over
the same seven process and temperature corners the task uses.
"""

import json
import math
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

AUDIT = Path("/audit")
OUT = Path("/out")
CORNERS = [
    ("tt", 27),
    ("ss", 27),
    ("ff", 27),
    ("sf", 27),
    ("fs", 27),
    ("tt", -40),
    ("tt", 125),
]
STEP_V = 0.4
NOISE_BAND_HZ = (10.0, 1e6)
SWING_DROP_DB = 3.0


def ngspice(deck, corner, temp):
    run = f"{corner}_{temp}"
    text = (AUDIT / f"{deck}.spice").read_text()
    text = text.replace("@CORNER@", corner).replace("@TEMP@", str(temp))
    path = OUT / f"{deck}_{run}.spice"
    path.write_text(text.replace("@RUN@", run))
    proc = subprocess.run(
        ["ngspice", "-b", str(path)],
        capture_output=True,
        text=True,
        cwd=OUT,
        # One thread each: the corners already run side by side.
        env=dict(os.environ, OMP_NUM_THREADS="1"),
    )
    print(f"--- {deck} {corner} {temp}C\n{proc.stdout[-2500:]}\n{proc.stderr[-1500:]}")
    return proc.stdout if proc.returncode == 0 else ""


def numbers(text, tag, count):
    """Rows of `count` floats printed after `tag`. Malformed rows are skipped."""
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == count + 1 and parts[0] == tag:
            try:
                row = [float(p) for p in parts[1:]]
            except ValueError:
                continue
            if all(math.isfinite(x) for x in row):
                rows.append(row)
    return rows


def named(text):
    """`METRIC name value` lines as a dict."""
    found = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "METRIC":
            try:
                value = float(parts[2])
            except ValueError:
                continue
            if math.isfinite(value):
                found[parts[1]] = value
    return found


def noise(run):
    """Integrate the input-referred noise density over the band. Returns volts RMS."""
    try:
        rows = [
            [float(x) for x in line.split()]
            for line in (OUT / f"{run}_noise.txt").read_text().splitlines()
        ]
    except (OSError, ValueError):
        return None, None
    rows = [r for r in rows if len(r) >= 2 and r[0] > 0 and r[1] > 0]
    if len(rows) < 10 or rows[0][0] > NOISE_BAND_HZ[0] * 1.01:
        return None, None
    if rows[-1][0] < NOISE_BAND_HZ[1] * 0.99:
        return None, None
    power = 0.0
    for (f0, d0, *_), (f1, d1, *_) in zip(rows, rows[1:]):
        power += 0.5 * (d0**2 + d1**2) * (f1 - f0)
    # Spot density at 100 kHz, from the nearest point of the sweep.
    spot = min(rows, key=lambda r: abs(math.log(r[0] / 1e5)))[1]
    return math.sqrt(power), spot


def buffer(corner, temp):
    raw = named(ngspice("buffer", corner, temp))
    m = {}
    if all(k in raw for k in ("r20", "r80", "f80", "f20")):
        rise, fall = raw["r80"] - raw["r20"], raw["f20"] - raw["f80"]
        if rise > 0 and fall > 0:
            # 60 % of the step, in volts per microsecond.
            m["slew_rise_v_per_us"] = 0.6 * STEP_V / rise * 1e-6
            m["slew_fall_v_per_us"] = 0.6 * STEP_V / fall * 1e-6
            m["slew_v_per_us"] = min(m["slew_rise_v_per_us"], m["slew_fall_v_per_us"])
    if "sup_db" in raw and "sig_db" in raw:
        m["psrr_db"] = raw["sig_db"] - raw["sup_db"]
    total, spot = noise(f"{corner}_{temp}")
    if total is not None:
        m["noise_uvrms"] = total * 1e6
        m["noise_100k_nv_rthz"] = spot * 1e9
        if "inoise_total" in raw:
            # ngspice's own integral of the same sweep, kept in the log as a cross-check.
            m["noise_ngspice_uvrms"] = raw["inoise_total"] * 1e6
    return m


def edge(inside, outside, floor):
    """Output voltage where the gain crosses `floor`, between two sweep points."""
    (v0, g0), (v1, g1) = inside, outside
    return v0 + (g0 - floor) / (g0 - g1) * (v1 - v0)


def swing(corner, temp):
    """Output range where the open-loop gain stays within 3 dB of its peak."""
    rows = numbers(ngspice("swing", corner, temp), "SWING", 2)
    if len(rows) < 50:
        return {}
    peak = max(range(len(rows)), key=lambda i: rows[i][1])
    floor = rows[peak][1] * 10 ** (-SWING_DROP_DB / 20)
    low = high = peak
    while low > 0 and rows[low - 1][1] >= floor:
        low -= 1
    while high < len(rows) - 1 and rows[high + 1][1] >= floor:
        high += 1
    if low == 0 or high == len(rows) - 1:
        # The gain never fell 3 dB inside the sweep, so there is no edge to report.
        return {}
    bottom = edge(rows[low], rows[low - 1], floor)
    top = edge(rows[high], rows[high + 1], floor)
    return {
        "swing_low_v": bottom,
        "swing_high_v": top,
        "swing_vpp": top - bottom,
        "peak_gain_db": 20 * math.log10(rows[peak][1]),
    }


def one(corner, temp):
    return {**buffer(corner, temp), **swing(corner, temp)}


WORST = {
    "noise_uvrms": max,
    "noise_100k_nv_rthz": max,
    "slew_v_per_us": min,
    "psrr_db": min,
    "swing_vpp": min,
}


def main():
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {f"{c}_{t}": pool.submit(one, c, t) for c, t in CORNERS}
        rows = {name: job.result() for name, job in jobs.items()}
    for name, row in rows.items():
        print(f"CORNER {name}: {json.dumps(row)}")
    metrics = {}
    for key, pick in WORST.items():
        # A metric missing in any corner stays missing: that corner failed.
        if all(key in row for row in rows.values()):
            metrics[key] = round(pick(row[key] for row in rows.values()), 4)
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, allow_nan=False))


main()
