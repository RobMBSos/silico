#!/usr/bin/env python3
"""Frozen evaluator for the 10 GHz LNA task. Runs inside the EDA container.

Simulates S-parameters, noise figure, supply current and stability over process
and temperature and reports the worst case.
"""

import json
import os
import re
import subprocess
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
OSDI = "/foss/pdks/ihp-sg13g2/libs.tech/ngspice/osdi"
VDD = 1.2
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


def simulate(mos, temp):
    deck = (
        (TASK / "eval" / "tb.spice")
        .read_text()
        .replace("@MOS@", mos)
        .replace("@TEMP@", str(temp))
    )
    path = OUT / f"tb_{mos}_{temp}.spice"
    path.write_text(deck.replace("@RUN@", f"{mos}_{temp}"))
    proc = subprocess.run(
        ["ngspice", "-b", str(path)],
        capture_output=True,
        text=True,
        cwd=OUT,
        env=dict(os.environ, OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1"),
        check=True,
    )
    print(f"--- {mos} {temp}C\n{proc.stdout[-2500:]}\n{proc.stderr[-1500:]}")
    raw = {}
    for line in proc.stdout.splitlines():
        parts = line.split()
        if (
            len(parts) == 3
            and parts[1] == "="
            and parts[0] in ("idd", "s21", "s11", "s22", "nf", "mumin")
        ):
            try:
                raw["mu" if parts[0] == "mumin" else parts[0]] = float(parts[2])
            except ValueError:
                pass
    if len(raw) < 6:
        return {}
    return {
        "s21_db": raw["s21"],
        "s11_db": raw["s11"],
        "s22_db": raw["s22"],
        "nf_db": raw["nf"],
        "pdc_mw": raw["idd"] * VDD * 1e3,
        "mu": raw["mu"],
    }


def main():
    (OUT / ".spiceinit").write_text(
        "".join(
            f"osdi '{OSDI}/{m}.osdi'\n"
            for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
        )
    )
    illegal, l_total, l_min = check_netlist((TASK / "design" / "lna10.spice").read_text())
    metrics = {"illegal_lines": len(illegal), "l_total_nh": round(l_total, 3)}
    if l_min is not None:
        metrics["l_min_nh"] = float(f"{l_min:.12g}")
    for ln in illegal:
        print(f"ILLEGAL: {ln}")
    if not illegal:
        runs = {f"{c}_{t}": simulate(c, t) for c, t in CORNERS}
        metrics["corners"] = runs
        worst = {
            "s21_db": min,
            "s11_db": max,
            "s22_db": max,
            "nf_db": max,
            "pdc_mw": max,
            "mu": min,
        }
        for key, pick in worst.items():
            # A metric missing in any corner stays missing: that corner failed.
            if all(key in r for r in runs.values()):
                metrics[key] = pick(r[key] for r in runs.values())
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1))


main()
