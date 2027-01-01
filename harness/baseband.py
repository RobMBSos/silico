"""First stage of a baseband amplifier, read with the simulator's own gain and noise analyses.

A PMOS pair takes the two outputs of the mixer at their 0.15 V level and drives two
resistors. The source is what the mixer study presents, 120 ohms a side. The noise
figure compares the noise of the whole stage, referred to its input, with the noise
of that source alone. At 1 Hz, where the chest moves, nearly all of it is 1/f noise
of the pair, so the area of the pair decides it.

Counted: both input transistors, the tail mirror, the two loads and the source.
Not counted: the stage after this one, the removal of the fixed level and mismatch.
"""

import math
from itertools import pairwise

from harness import noise, studies

SOURCE, LEVEL, SUPPLY = 120, 0.15, 1.2  # ohm a side, volt at the mixer output, volt
LIMITS = (
    ("bb_nf_db", "Noise figure at 100 kHz", "dB", "max", 20.0),
    ("bb_nf1_db", "Noise figure at 1 Hz", "dB", "max", 70.0),
    ("bb_gain_db", "Voltage gain", "dB", "min", 12.0),
)
NEEDS = {"bb_nf_db", "bb_nf1_db", "bb_gain_db"}
WATCH = ["bb_nf1_db", "bb_nf_db", "bb_gain_db"]
NF = "Noise figure at 100 kHz (dB)"
SLOW = "Noise figure at 1 Hz (dB)"
GAIN = "Gain at 1 Hz (dB)"
NOISE = "Input noise at 1 Hz (nV/√Hz)"
RANGE = "Input range within 1 dB of the gain (mV)"
BAND = "Bandwidth (MHz)"
POWER = "DC power (mW)"
ERROR = "Incomplete amplifier test. Retry with the starting values."


def metrics(readings):
    labels = {"bb_nf_db": NF, "bb_nf1_db": SLOW, "bb_gain_db": GAIN, "noise": NOISE, "power": POWER}
    return {key: readings[label] for key, label in labels.items() if label in readings}


def rank(values):
    """Prefer a version within every limit, then the least noise at 1 Hz."""
    miss = sum(
        max(0, 1 - values[key] / limit if kind == "min" else values[key] / limit - 1)
        for key, _, _, kind, limit in LIMITS
    )
    return miss, values["bb_nf1_db"]


def circuit(width, length, tail, load):
    pair = f"sg13_lv_pmos w={width}u l={length}u ng={max(1, round(width / 10))}"
    return f"""IHP SG13G2 baseband amplifier, first stage
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
Vdd vdd 0 {SUPPLY}
Vcm cm 0 {LEVEL}
Vs s cm DC 0 AC 1
R1 s a {SOURCE}
R2 cm b {SOURCE}
Ib vb 0 {tail / 8}u
X5 vb vb vdd vdd sg13_lv_pmos w=25u l=1u ng=5
X6 t vb vdd vdd sg13_lv_pmos w=200u l=1u ng=40
X1 p a t t {pair}
X2 n b t t {pair}
R3 p 0 {load}k
R4 n 0 {load}k
C1 p 0 1p
C2 n 0 1p
"""


def table(lines, columns):
    rows = [tuple(map(float, line.split())) for line in lines]
    if len(rows) < 3 or any(len(row) != columns or not all(map(math.isfinite, row)) for row in rows):
        raise ValueError(ERROR)
    return rows


def at(rows, hertz):
    """One column of a sweep over frequency, read between its points on logarithmic axes."""
    for (f, v), (g, w) in pairwise(rows):
        if f <= hertz <= g and v > 0 and w > 0:
            return v * (w / v) ** (math.log(hertz / f) / math.log(g / f))
    raise ValueError(ERROR)


def measure(width, length, tail, load):
    deck = circuit(width, length, tail, load) + noise.control(
        "ac dec 20 0.1 10g",
        "wrdata gain vm(p,n)",
        "noise v(p,n) Vs dec 20 0.1 1e6",
        "setplot noise1",
        "wrdata spectrum inoise_spectrum",
        "dc Vs -0.2 0.2 0.002",
        "wrdata sweep v(p,n) i(Vdd)",
    )
    gain, spectrum, sweep = (
        table(lines, columns)
        for lines, columns in zip(studies.spice(deck, ["gain", "spectrum", "sweep"]), (2, 2, 3), strict=True)
    )
    level = at(gain, 1)
    if level <= 0:
        raise ValueError(ERROR)
    band = next((f for f, v in gain if v < level / math.sqrt(2)), gain[-1][0])
    source = 4 * noise.BOLTZMANN * noise.KELVIN * 2 * SOURCE
    slow, fast = at(spectrum, 1), at(spectrum, 1e5)
    # Where the gain for a small change has fallen by 1 dB, to either side of the resting level.
    slopes = [((a[0] + b[0]) / 2, abs(b[1] - a[1]) / (b[0] - a[0])) for a, b in pairwise(sweep)]
    middle = min(slopes, key=lambda row: abs(row[0]))[1]
    reach = min((abs(v) for v, slope in slopes if slope < middle * 10 ** (-1 / 20)), default=0.2)
    current = -min(sweep, key=lambda row: abs(row[0]))[2]
    readings = {
        NF: 10 * math.log10(fast**2 / source),
        SLOW: 10 * math.log10(slow**2 / source),
        GAIN: 20 * math.log10(level),
        NOISE: slow * 1e9,
        RANGE: reach * 1e3,
        BAND: band / 1e6,
        POWER: current * SUPPLY * 1e3,
    }
    rows = [[i / 10, at(spectrum, i / 10) * 1e9] for i in range(1, 101)]
    return readings, rows, deck
