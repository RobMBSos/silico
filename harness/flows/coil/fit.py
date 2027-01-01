"""fit.py coil.s2p carrierGHz stopGHz coil.json, inside the design image.

A small circuit that behaves as the simulated coil, for ngspice, and the coil's own curves.
"""

import json
import sys

import numpy as np
from scipy.optimize import least_squares

NH, FF = 1e-9, 1e-15
LOW = [0.005, 0.02, 1e-4, 0.01, 1e-4, 0.01, 0.01, 0.5, 0.5, 0.1, 5, 5]
HIGH = [20, 60, 8, 600, 8, 8000, 80, 400, 400, 900, 4e4, 4e4]


def read(path):
    rows = [list(map(float, x.split())) for x in open(path) if x.strip() and x[0] not in "#!"]
    a = np.array(rows)
    c = a[:, 1::2] + 1j * a[:, 2::2]
    s = np.array([[c[:, 0], c[:, 2]], [c[:, 1], c[:, 3]]]).transpose(2, 0, 1)
    one = np.eye(2)
    good = a[:, 0] >= 1e9
    return a[good, 0], np.array([np.linalg.solve(one + x, one - x) / 50 for x in s[good]])


def circuit(p, w):
    l0, r0, l1, r1, l2, r2, c, ca, cb, cs, ra, rb = np.exp(p)
    s = 1j * w
    z = r0 + s * l0 * NH + 1 / (1 / r1 + 1 / (s * l1 * NH)) + 1 / (1 / r2 + 1 / (s * l2 * NH))
    y = 1 / z + s * c * FF

    def side(cap, res):
        return 1 / (1 / (s * cap * FF) + 1 / (1 / res + s * cs * FF))

    return np.array([[side(ca, ra) + y, -y], [-y, side(cb, rb) + y]]).transpose(2, 0, 1)


def across(y, w):
    """Inductance in nH and Q seen between the two ends."""
    z = np.linalg.inv(y)
    d = z[:, 0, 0] - z[:, 0, 1] - z[:, 1, 0] + z[:, 1, 1]
    return d.imag / w / NH, d.imag / d.real


def fit(f, y, start):
    w = 2 * np.pi * f
    scale = np.abs(y[:, 0, 1])[:, None, None]

    def miss(p):
        e = (circuit(p, w) - y) / scale
        return np.concatenate([e.real.ravel(), e.imag.ravel()])

    best = None
    for share in (0.7, 1):
        for cap in (5, 25):
            p = [start * share, start * 4, start / 20, 1, start / 20, 5, 3, cap, cap, 10, 300, 300]
            p = np.log(np.clip(p, np.multiply(LOW, 1.01), np.multiply(HIGH, 0.99)))
            found = least_squares(miss, p, bounds=(np.log(LOW), np.log(HIGH)))
            if best is None or found.cost < best.cost:
                best = found
    return best.x, float(np.abs((circuit(best.x, w) - y) / scale).max())


def netlist(p):
    l0, r0, l1, r1, l2, r2, c, ca, cb, cs, ra, rb = (f"{x:.6g}" for x in np.exp(p))
    # The metal gains 0.35% of resistance per degree. The part set by the skin effect gains half of it.
    return f""".subckt @NAME@ a b
L0 a 1 {l0}n
R0 1 2 {r0} tc1=0.0035
L1 2 3 {l1}n
R1 2 3 {r1} tc1=0.00175
L2 3 b {l2}n
R2 3 b {r2}
C0 a b {c}f
Ca a sa {ca}f
Rsa sa 0 {ra}
Csa sa 0 {cs}f
Cb b sb {cb}f
Rsb sb 0 {rb}
Csb sb 0 {cs}f
.ends @NAME@
"""


def main():
    f, y = read(sys.argv[1])
    carrier, stop = float(sys.argv[2]) * 1e9, float(sys.argv[3]) * 1e9
    keep = f <= stop
    f, y = f[keep], y[keep]
    w = 2 * np.pi * f
    henry, q = across(y, w)
    turned = np.nonzero(henry <= 0)[0]
    resonance = float(f[turned[0]] / 1e9) if len(turned) else None
    # Past the resonance it is no longer a coil. The fit needs the part below it.
    use = f <= min(0.9 * resonance * 1e9 if resonance else stop, 2 * carrier)
    i = int(np.argmin(abs(f - carrier)))
    if not use[i]:
        raise SystemExit("This coil resonates below the carrier")
    p, worst = fit(f[use], y[use], float(henry[0]))
    mine, quality = across(circuit(p, w), w)
    step = max(1, len(f) // 120)
    result = {
        "l_nh": float(henry[i]), "q": float(q[i]), "low_l_nh": float(henry[0]),
        "resonance_ghz": resonance, "fit": {"l_nh": float(mine[i]), "q": float(quality[i]), "worst": worst},
        "ghz": [round(float(v), 4) for v in f[use][::step] / 1e9],
        "curve_l": [float(f"{v:.5g}") for v in henry[use][::step]],
        "curve_q": [float(f"{v:.4g}") for v in q[use][::step]],
        "spice": netlist(p),
    }  # fmt: skip
    with open(sys.argv[4], "w") as out:
        json.dump(result, out, allow_nan=False)


main()
