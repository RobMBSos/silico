#!/usr/bin/env python3
"""Frozen evaluator for the 10 GHz PA task. Runs inside the EDA container.

Large signal (transient, -10 dBm available input power): output power at the
fundamental, second harmonic, DC power, PAE. Small signal: input match, stability.
Worst case over process and temperature.
"""

import json
import os
import math
import re
import subprocess
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
OSDI = "/foss/pdks/ihp-sg13g2/libs.tech/ngspice/osdi"
PIN_W = 1e-4  # -10 dBm available from the 50 ohm source
CORNERS = [
    ("mos_tt", 27),
    ("mos_ss", 27),
    ("mos_ff", 27),
    ("mos_tt", -40),
    ("mos_tt", 85),
]
ALLOWED = {"sg13_lv_nmos", "sg13_lv_pmos", "rhigh", "rppd", "rsil", "cap_cmim", "ind"}
SUFFIX = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3}
L_PARAM = re.compile(r"\bl\s*=\s*([0-9.eE+-]+)([fpnumk]?)")


def check_netlist(text):
    """Only PDK devices, the testbench inductor and local subcircuits are allowed."""
    lines = []
    for raw in text.splitlines():
        line = raw.split("$")[0].strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and lines:
            lines[-1] += " " + line[1:]
        else:
            lines.append(line)
    local = {ln.split()[1].lower() for ln in lines if ln.lower().startswith(".subckt")}
    illegal = []
    inductors = []
    for ln in lines:
        low = ln.lower()
        if low.startswith((".subckt", ".ends")):
            continue
        tokens = low.split()
        model = next(
            (t for t in tokens[1:] if "=" not in t and (t in ALLOWED or t in local)),
            None,
        )
        if not low.startswith("x") or model is None:
            illegal.append(ln)
        elif model == "ind":
            m = L_PARAM.search(low)
            if m is None:
                illegal.append(ln)
            else:
                inductors.append(float(m.group(1)) * SUFFIX.get(m.group(2), 1) * 1e9)
    return illegal, sum(inductors), min(inductors, default=None)


def ngspice(template, mos, temp):
    deck = (
        (TASK / "eval" / template)
        .read_text()
        .replace("@MOS@", mos)
        .replace("@TEMP@", str(temp))
    )
    path = OUT / f"{template[:-6]}_{mos}_{temp}.spice"
    path.write_text(deck.replace("@RUN@", f"{mos}_{temp}"))
    proc = subprocess.run(
        ["ngspice", "-b", str(path)],
        capture_output=True,
        text=True,
        cwd=OUT,
        env=dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1"),
        check=True,
    )
    print(f"--- {template} {mos} {temp}C\n{proc.stdout[-2500:]}\n{proc.stderr[-1500:]}")
    raw = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if (
            len(parts) == 3
            and parts[1] == "="
            and parts[0]
            in ("s11", "s21", "mumin", "pout", "p2", "pdc", "pdc_a", "pdc_b")
        ):
            try:
                raw["mu" if parts[0] == "mumin" else parts[0]] = float(parts[2])
            except ValueError:
                pass
    return raw


def simulate(mos, temp):
    large = ngspice("tb_large.spice", mos, temp)
    small = ngspice("tb_small.spice", mos, temp)
    if len(large) < 5 or len(small) < 3 or large["pout"] <= 0 or large["pdc"] <= 0:
        return {}
    return {
        "pout_dbm": 10 * math.log10(large["pout"] / 1e-3),
        "pdc_mw": large["pdc"] * 1e3,
        "pae_pct": 100 * (large["pout"] - PIN_W) / large["pdc"],
        "h2_dbc": 10 * math.log10(max(large["p2"], 1e-30) / large["pout"]),
        # Above a few percent the bias had not settled and the numbers are not steady state.
        "settle_pct": 100 * abs(large["pdc_a"] - large["pdc_b"]) / large["pdc"],
        "s11_db": small["s11"],
        "s21_db": small["s21"],
        "mu": small["mu"],
    }


def main():
    (OUT / ".spiceinit").write_text(
        "".join(
            f"osdi '{OSDI}/{m}.osdi'\n"
            for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
        )
    )
    illegal, l_total, l_min = check_netlist((TASK / "design" / "pa10.spice").read_text())
    metrics = {"illegal_lines": len(illegal), "l_total_nh": round(l_total, 3)}
    if l_min is not None:
        metrics["l_min_nh"] = float(f"{l_min:.12g}")
    for ln in illegal:
        print(f"ILLEGAL: {ln}")
    if not illegal:
        runs = {f"{c}_{t}": simulate(c, t) for c, t in CORNERS}
        metrics["corners"] = runs
        worst = {
            "pout_dbm": min,
            "pdc_mw": max,
            "pae_pct": min,
            "h2_dbc": max,
            "settle_pct": max,
            "s11_db": max,
            "s21_db": min,
            "mu": min,
        }
        for key, pick in worst.items():
            # A metric missing in any corner stays missing: that corner failed.
            if all(key in r for r in runs.values()):
                metrics[key] = pick(r[key] for r in runs.values())
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))


main()
