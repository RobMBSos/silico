"""Small, fixed local experiments with explicit assumptions and repeatable inputs."""

import json
import math
import os
import subprocess
import tempfile
import uuid
from datetime import datetime
from itertools import pairwise
from pathlib import Path

from harness import cli, context

# The reading of the oscillator that a system plan sets a limit on.
NOISE = "Phase noise at 100 kHz (dBc/Hz)"
PARAMS = {
    "vco": [
        ("target", "Target (GHz)", 5.8, 4.5, 10.075),
        ("cap", "Tank C per side (fF)", 497, 150, 1050),
        ("tail", "Tail current (mA)", 1, 0.6, 1.2),
    ],
    "mixer": [
        ("lo", "LO frequency (GHz)", 5.8, 5.8, 10),
        ("width", "Switch width (µm)", 24, 12, 64),
        ("swing", "LO swing per gate (Vpp)", 1, 0.6, 1),
        ("bias", "Gate bias (V)", 0.65, 0.6, 0.7),
        ("cap", "Load per side (pF)", 1, 0.5, 2),
    ],
    "baseband": [
        ("width", "Input pair width (µm)", 400, 100, 2000),
        ("length", "Input pair length (µm)", 1, 0.5, 4),
        ("tail", "Tail current (µA)", 400, 100, 1000),
        ("load", "Load resistor (kΩ)", 2, 0.5, 5),
    ],
    "adc": [
        ("pair", "Input pair width (µm)", 400, 40, 400),
        ("length", "Input pair length (µm)", 1, 0.5, 2),
        ("load", "Comparator load (pF)", 10, 1, 20),
        ("bits", "Counter bits", 14, 10, 16),
    ],
    "pll": [
        ("reference", "Reference (MHz)", 40, 1, 1000),
        ("divider", "Feedback divider N", 60, 1, 10000),
        ("natural", "Natural frequency (kHz)", 200, 1, 10000),
        ("damping", "Damping ratio", 0.707, 0.2, 0.99),
        ("step", "Reference step (ppm)", 100, 1, 1000),
    ],
    "mos": [
        ("width", "Width (µm)", 2, 0.3, 10),
        ("length", "Length (µm)", 0.13, 0.13, 5),
        ("vds", "Drain voltage (V)", 0.6, 0.05, 1.2),
    ],
}
# Studies that are judged against limits of their own. Each has a module of its name.
JUDGED = ("mixer", "baseband", "adc")


def judge(bench):
    """The module of a study with limits of its own, or None: its LIMITS, NEEDS, WATCH, metrics and rank."""
    if bench not in JUDGED:
        return None
    import importlib

    return importlib.import_module("harness." + bench)


def pll(reference, divider, natural, damping, step):
    if divider != int(divider):
        raise ValueError("Use a whole feedback divider.")
    if natural > reference * 100:
        raise ValueError("Use a natural frequency at most one tenth of the reference.")
    # Small-signal type-II second order loop. Closed-loop numerator includes the PI zero.
    w = math.tau * natural / 1000  # radians per microsecond
    a = damping * w
    b = w * math.sqrt(1 - damping**2)
    carrier = reference * divider
    shift = carrier * step / 1e6
    target = carrier + shift
    rows = []
    for i in range(801):
        t = i * 10 / (800 * a)
        error = math.exp(-a * t) * (math.cos(b * t) - a / b * math.sin(b * t))
        rows.append([t, carrier + shift * (1 - error), 100 * error])
    settled = 1 + max(i for i, row in enumerate(rows) if abs(row[2]) > 2)
    return {
        "model": "Linear type-II PLL · small frequency step",
        "labels": ["Time (µs)", "Output (MHz)", "Error (% of step)"],
        "readings": {
            "Starting frequency (MHz)": carrier,
            "Final target (MHz)": target,
            "2% settling (µs)": rows[settled][0],
        },
        "rows": rows,
    }


def spice(deck, names, limit=None):
    """Run one deck, or several at once in the same container, and read the files they write.

    limit ends each simulation after that many seconds, for a circuit that may never settle."""
    decks = [deck] if isinstance(deck, str) else deck
    with tempfile.TemporaryDirectory() as work:
        path = Path(work).resolve()
        for i, text in enumerate(decks):
            (path / f"device{i}.spice").write_text(text)
        engine = f"timeout {limit} ngspice" if limit else "ngspice"
        runs = " & ".join(
            f"{engine} -b device{i}.spice > log{i} 2>&1" for i in range(len(decks))
        )
        (path / ".spiceinit").write_text(
            "".join(
                f"osdi '/foss/pdks/ihp-sg13g2/libs.tech/ngspice/osdi/{m}.osdi'\n"
                for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
            )
        )
        container = "silico-spice-" + uuid.uuid4().hex[:12]
        try:
            proc = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--pull=never",
                    "--network",
                    "none",
                    *cli.run_as(),
                    "--name",
                    container,
                    f"--cpus={2 if len(decks) == 1 else min(4, os.cpu_count() or 2)}",
                    "--memory=2g",
                    "-v",
                    f"{path}:/out",
                    "-w",
                    "/out",
                    "--entrypoint",
                    "/bin/bash",
                    cli.circuit_image(),
                    "-lc",
                    engine + " -b device0.spice" if len(decks) == 1 else runs + " & wait",
                ],
                check=False,
                capture_output=True,
                timeout=60 if len(decks) == 1 else 180,
            )
        except FileNotFoundError:
            raise ValueError(
                "Install Docker and start the EDA image setup before running ngspice."
            ) from None
        except subprocess.TimeoutExpired:
            subprocess.run(
                ["docker", "rm", "-f", container],
                capture_output=True,
                check=False,
                timeout=10,
            )
            raise ValueError("Sweep timed out. Check Docker and retry.") from None
        outputs = [path / name for name in names]
        if proc.returncode or any(not p.is_file() or p.is_symlink() for p in outputs):
            raise ValueError(
                "ngspice did not finish. Check Docker and the IIC-OSIC-TOOLS image, then try the starting values."
            )
        return [p.read_text().splitlines() for p in outputs]


def measure_oscillation(lines):
    points = [tuple(map(float, line.split())) for line in lines]
    if (
        len(points) < 3
        or points[0][0] > 8.01e-9
        or points[-1][0] < 11.99e-9
        or any(not math.isfinite(t + v) for t, v in points)
        or any(b[0] <= a[0] for a, b in pairwise(points))
    ):
        raise ValueError("Incomplete VCO transient. Retry with the starting values.")
    crossings = [
        t - v * (u - t) / (w - v) for (t, v), (u, w) in pairwise(points) if v < 0 <= w
    ]

    def swing(samples):
        volts = [v for _, v in samples]
        return max(volts) - min(volts)

    start = swing(points[: len(points) // 2])
    end = swing(points[len(points) // 2 :])
    if len(crossings) < 10 or end < 0.05 or abs(start - end) > 0.05 * end:
        raise ValueError(
            "No stable oscillation detected. Try 1 mA tail current and reset the tank capacitance."
        )
    period = (crossings[-1] - crossings[0]) / (len(crossings) - 1)
    if any(abs(b - a - period) > 0.02 * period for a, b in pairwise(crossings)):
        raise ValueError("Unstable VCO period. Try the starting values.")
    return (
        1e-9 / period,
        end,
        [[(t - points[0][0]) * 1e9, v] for t, v in points if t - points[0][0] <= 1e-9],
    )


def oscillator(cap, tail, volts=0, ghz=5.8):
    # Smaller coils and a smaller pair keep the varactor useful at 10 GHz.
    coil, width, nx = ("0.65", 24, 5) if ghz > 7.5 else ("1.0", 32, 8)
    return f"""IHP SG13G2 cross-coupled LC VCO
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOShv.lib mos_tt
.temp 27
VDD vdd 0 0.9
Vctrl ctrl 0 {volts:g}
R1 vdd a 3.0
R2 vdd b 3.0
L1 a p {coil}n
L2 b n {coil}n
C1 p 0 {cap}f
C2 n 0 {cap}f
Xvar p ctrl n 0 sg13_hv_svaricap w=7u l=0.6u Nx={nx}
X1 p n s 0 sg13_lv_nmos w={width}u l=0.13u ng={width // 4}
X2 n p s 0 sg13_lv_nmos w={width}u l=0.13u ng={width // 4}
Itail s 0 {tail}m
Ikick p n PWL(0 0 5p 100u 20p 100u 25p 0)
"""


def vco(target, cap, tail):
    if not (4.5 <= target <= 7.5 or 9.925 <= target <= 10.075):
        raise ValueError("Choose a VCO target in 4.5 to 7.5 or 9.925 to 10.075 GHz.")
    controls = [f"{i * 0.15:g}" for i in range(9)]
    step = "1p" if target > 7.5 else "2p"
    deck = (
        oscillator(cap, tail, ghz=target)
        + f""".control
set wr_singlescale
set numdgt=10
set num_threads=1
foreach u {" ".join(controls)}
alter Vctrl $u
tran {step} 12n 8n {step}
let out = v(p)-v(n)
wrdata raw$u out
destroy $curplot
end
quit
.endc
.end
"""
    )
    traces = spice(deck, ["raw" + u for u in controls])
    rows = []
    waves = []
    for u, trace in zip(controls, traces, strict=True):
        frequency, swing, wave = measure_oscillation(trace)
        rows.append([float(u), frequency, swing])
        waves.append(wave)
    low, high = min(r[1] for r in rows), max(r[1] for r in rows)
    nearest = min(range(len(rows)), key=lambda i: abs(rows[i][1] - target))
    estimate = None
    for (x, a, _), (y, b, _) in pairwise(rows):
        if min(a, b) <= target <= max(a, b) and a != b:
            estimate = x + (target - a) * (y - x) / (b - a)
            break
    noise, readings = None, {
        "Minimum (GHz)": low,
        "Maximum (GHz)": high,
        "Tuning span (MHz)": (high - low) * 1000,
    }
    if estimate is not None:
        from harness.noise import phase_noise

        # The tuning curve is worth keeping when only the noise test fails.
        try:
            noise = phase_noise(cap, tail, estimate, target)
            readings[NOISE] = round(noise["dbc"], 2)
        except ValueError as error:
            noise = {"error": str(error)}
    return {
        "model": "ngspice · IHP SG13G2 · TT · 27 °C",
        "labels": [
            "Control voltage (V)",
            "Frequency (GHz)",
            "Differential swing (Vpp)",
        ],
        "readings": readings,
        "noise": noise,
        "rows": rows,
        "waves": waves,
        "nearest": nearest,
        "estimate": estimate,
        "netlist": deck,
        "image": cli.circuit_image(),
    }


def mixer(width, swing, bias, cap, lo=5.8):
    from harness import mixer as bench

    loss, white, corner, current, decks = bench.measure(width, swing, bias, cap, lo)
    floor = math.sqrt(white) * 1e9
    readings = {
        bench.LOSS: loss,
        bench.CORNER: corner / 1000,
        bench.OUTPUT: floor * math.sqrt(1 + corner),
        "White output noise (nV/√Hz)": floor,
        bench.DRIVE: current,
    }
    values = bench.metrics(readings)
    return {
        "model": "ngspice · IHP SG13G2 LV NMOS · TT · 27 °C",
        "readings": readings,
        "limits": [
            {"label": label, "unit": unit, "max": limit, "value": values[key]}
            for key, label, unit, _, limit in bench.LIMITS
        ],
        "labels": ["Baseband frequency (Hz)", "Output noise upper bound (nV/√Hz)"],
        "rows": [[i / 10, floor * math.sqrt(1 + corner * 10 / i)] for i in range(1, 101)],
        "nearest": 9,
        "netlist": decks[0],
        "noise_decks": dict(zip(("load", "switch", "quiet"), decks[1:], strict=True)),
        "image": cli.circuit_image(),
    }


def limited(bench, values):
    return [
        {"label": label, "unit": unit, kind: limit, "value": values[key]}
        for key, label, unit, kind, limit in bench.LIMITS
    ]


def baseband(width, length, tail, load):
    from harness import baseband as bench

    readings, rows, deck = bench.measure(width, length, tail, load)
    return {
        "model": "ngspice · IHP SG13G2 LV PMOS · TT · 27 °C",
        "readings": readings,
        "limits": limited(bench, bench.metrics(readings)),
        "labels": ["Baseband frequency (Hz)", "Input noise (nV/√Hz)"],
        "rows": rows,
        "nearest": 9,
        "netlist": deck,
        "image": cli.circuit_image(),
    }


def adc(pair, length, load, bits):
    from harness import adc as bench

    if bits != int(bits):
        raise ValueError("Use a whole number of counter bits.")
    readings, rows, decks = bench.measure(pair, length, load, int(bits))
    return {
        "model": "ngspice · IHP SG13G2 LV MOS · TT · 27 °C",
        "readings": readings,
        "limits": limited(bench, bench.metrics(readings)),
        "labels": ["Input above 0.6 V (mV)", "Distance from a straight line (µV)"],
        "rows": rows,
        "nearest": len(rows) // 2,
        "netlist": decks[0],
        "noise_decks": {"reset": decks[1]},
        "image": cli.circuit_image(),
    }


def mos(width, length, vds):
    deck = f"""IHP SG13G2 LV NMOS DC sweep
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
Vg g 0 0
Vd d 0 {vds}
X1 d g 0 0 sg13_lv_nmos w={width}u l={length}u ng=1 m=1
.control
set wr_singlescale
set numdgt=12
dc Vg 0 1.2 0.005
let ids = -i(Vd)
let gm = deriv(ids)
wrdata sweep.dat ids gm
quit
.endc
.end
"""
    (lines,) = spice(deck, ["sweep.dat"])
    rows = []
    for line in lines:
        gate, current, gm = map(float, line.split())
        rows.append(
            [
                gate,
                current * 1e6,
                gm * 1e6,
                gm / current if current > 1e-12 else None,
            ]
        )
    if len(rows) != 241 or abs(rows[-1][0] - 1.2) > 1e-6 or rows[-1][1] <= 0:
        raise ValueError("Incomplete DC sweep")
    return {
        "model": "ngspice · IHP SG13G2 LV NMOS · TT · 27 °C",
        "labels": ["Gate voltage (V)", "Drain current (µA)", "gm (µS)", "gm/Id (1/V)"],
        "readings": {
            "Peak gm (µS)": max(r[2] for r in rows),
            "Id at 1.2 V (µA)": rows[-1][1],
        },
        "rows": rows,
        "netlist": deck,
        "image": cli.circuit_image(),
    }


DEVICE_BIAS = [round(0.2 + 0.05 * i, 2) for i in range(17)]


def device(width, length, fingers, vds):
    """One NMOS on its own: current, gm, gate capacitance and fT against gate voltage.

    This is where a designer starts: what the transistor gives at a current,
    before any circuit is built around it. fT is gm over 2π times the gate
    capacitance, both taken at 1 GHz with the drain held at vds.
    """
    if (
        not 1 <= width <= 600
        or not 0.13 <= length <= 5
        or type(fingers) is not int
        or not 1 <= fingers <= 200
        or not 0.05 <= vds <= 1.5
    ):
        raise ValueError("Choose a transistor inside the supported sizes.")
    deck = f"""IHP SG13G2 LV NMOS on its own
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
Vg g 0 dc 0 ac 1
Vd d 0 {vds}
X1 d g 0 0 sg13_lv_nmos w={width}u l={length}u ng={fingers} m=1
.control
set wr_singlescale
set numdgt=12
dc Vg 0 1.2 0.01
let ids = -i(Vd)
wrdata dc.dat ids
set appendwrite
foreach v {" ".join(str(v) for v in DEVICE_BIAS)}
  alter Vg dc = $v
  ac lin 1 1e9 1e9
  let cgg = imag(-i(Vg))/(2*pi*1e9)
  let gm = real(-i(Vd))
  wrdata ac.dat cgg gm
end
quit
.endc
.end
"""
    dc, ac = spice(deck, ["dc.dat", "ac.dat"])
    current = {round(float(a), 2): float(b) for a, b in (line.split() for line in dc)}
    rows = []
    for gate, line in zip(DEVICE_BIAS, ac, strict=True):
        _, cgg, gm = map(float, line.split())
        drain = current[gate]
        if drain <= 0 or cgg <= 0 or gm <= 0:
            raise ValueError("Incomplete transistor sweep")
        rows.append(
            [
                gate,
                drain * 1e3,
                gm * 1e3,
                gm / drain,
                drain * 1e6 / width,
                cgg * 1e15,
                gm / (2 * math.pi * cgg) / 1e9,
            ]
        )
    return {
        "model": "ngspice · IHP SG13G2 LV NMOS · TT · 27 °C",
        "labels": [
            "Gate voltage (V)",
            "Drain current (mA)",
            "gm (mS)",
            "gm/Id (1/V)",
            "Current density (µA/µm)",
            "Gate capacitance (fF)",
            "fT (GHz)",
        ],
        "rows": rows,
        "netlist": deck,
        "image": cli.circuit_image(),
    }


TWO_PORT_LABELS = [
    "NFmin (dB)",
    "Noise resistance (Ω)",
    "Maximum gain (dB)",
    "Stability factor K",
    "Best source reflection, real part",
    "Best source reflection, imaginary part",
]


def max_gain(s11, s12, s21, s22):
    """The most gain a two-port can give, in dB, and its stability factor K.

    With K above 1 it is the maximum available gain. Below 1 the device can
    oscillate with some terminations, and the figure is the maximum stable gain.
    """
    both = abs(s12 * s21)
    if both < 1e-18:
        raise ValueError("Incomplete transistor sweep")
    delta = s11 * s22 - s12 * s21
    k = (1 - abs(s11) ** 2 - abs(s22) ** 2 + abs(delta) ** 2) / (2 * both)
    ratio = abs(s21) / abs(s12)
    gain = ratio * (k - math.sqrt(k * k - 1)) if k > 1 else ratio
    return 10 * math.log10(gain), k


def two_port(width, length, fingers, vds, ghz, gates):
    """The same NMOS as a two-port at one frequency, gate in and drain out, at each gate voltage.

    Each row adds to the DC sweep what a designer asks next: the lowest noise
    figure any source impedance can give (NFmin), the noise resistance, the
    most gain, the stability factor and the source reflection that gives NFmin.
    The transistor is bare: no wiring, pads or inductor loss.
    """
    if not 0.1 <= ghz <= 100 or not gates or len(gates) > 60:
        raise ValueError("Choose a transistor inside the supported sizes.")
    waves = " ".join(
        f"{part}(s_{a}_{b})"
        for a, b in ((1, 1), (1, 2), (2, 1), (2, 2))
        for part in ("real", "imag")
    )
    deck = f"""IHP SG13G2 LV NMOS as a two-port
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
Vp1 g 0 dc 0 ac 1 portnum 1 z0 50
Vp2 d 0 dc {vds} ac 1 portnum 2 z0 50
X1 d g 0 0 sg13_lv_nmos w={width}u l={length}u ng={fingers} m=1
.control
set wr_singlescale
set numdgt=12
set appendwrite
foreach v {" ".join(str(v) for v in gates)}
  alter Vp1 dc = $v
  sp lin 1 {ghz}e9 {ghz}e9 1
  wrdata sp.dat real(NFmin) real(Rn) real(SOpt) imag(SOpt) {waves}
end
quit
.endc
.end
"""
    (lines,) = spice(deck, ["sp.dat"])
    if len(lines) != len(gates):
        raise ValueError("Incomplete transistor sweep")
    rows = []
    for line in lines:
        cells = list(map(float, line.split()))
        if len(cells) != 13 or not all(math.isfinite(c) for c in cells):
            raise ValueError("Incomplete transistor sweep")
        _, nfmin, rn, real, imag, *s = cells
        gain, k = max_gain(*(complex(a, b) for a, b in zip(s[::2], s[1::2])))
        rows.append([nfmin, rn, gain, k, real, imag])
    return rows


def at_current(rows, current):
    """A row of a transistor sweep at a drain current in mA, between the two nearest points. None outside the sweep."""
    for low, high in zip(rows, rows[1:]):
        if low[1] <= current <= high[1]:
            share = (current - low[1]) / (high[1] - low[1])
            return [a + share * (b - a) for a, b in zip(low, high)]
    return None


def experiment(root, bench, req):
    folder = root / "experiments"
    if bench not in PARAMS or folder.is_symlink() or not folder.is_dir():
        raise ValueError("Choose a supported local study.")
    if req["op"] == "study-list":
        return [
            p.stem
            for p in sorted(folder.glob("*.json"), reverse=True)
            if not p.is_symlink()
        ]
    if req["op"] == "study-read":
        key = req["id"]
        if (
            not isinstance(key, str)
            or not key
            or any(c not in "0123456789abcdef-" for c in key)
        ):
            raise ValueError("Unknown experiment")
        path = folder / (key + ".json")
        if not path.is_file() or path.is_symlink():
            raise ValueError("Unknown experiment")
        return json.loads(path.read_text())
    values = req["values"]
    result = simulate(bench, values)
    key = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    result.update(id=key, values=values)
    context.save(folder / (key + ".json"), json.dumps(result, allow_nan=False))
    return result


def validate(values, params):
    if not isinstance(values, dict) or len(values) != len(params):
        raise ValueError("Check the simulation parameters.")
    for key, label, _, low, high in params:
        v = values.get(key)
        if type(v) not in (int, float) or not low <= v <= high:
            raise ValueError(f"{label} must be between {low} and {high}.")


def simulate(bench, values):
    if bench == "mixer" and isinstance(values, dict):
        values = {"lo": 5.8, **values}
    validate(values, PARAMS[bench])
    result = {"pll": pll, "mos": mos, "vco": vco, "mixer": mixer, "baseband": baseband, "adc": adc}[bench](**values)
    # The page words a judged study by its kind.
    return result | {"bench": bench} if bench in JUDGED else result
