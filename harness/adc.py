"""A dual-slope converter: transistors convert seventeen levels, and their noise is added from a noise analysis.

The input charges a capacitor through a resistor for 1 ms. A fixed reference then
discharges it, and a counter times how long that takes. The time is the answer, so
neither the resistor nor the capacitor has to be exact, and no capacitors have to match.

On transistors: the integrator amplifier with cascodes, its five switches and the
comparator. Seventeen steady inputs are converted in one transient, and the distance
of the answers from a straight line is the first error. A noise analysis of the same
circuit gives the noise at the comparator, split at 200 Hz. Faster noise differs from
one conversion to the next, and eight conversions are averaged for each of the 50
samples a second that the radar uses. Slower noise is an offset that moves, and it
counts in full: of the amplifier 2 + k times, of the comparator k times, where k is
the input range over the swing of the integrator.

Calculated: the noise of the two resistors, and the step of the counter, which is
not averaged. Not counted: the logic, the references, the supply and mismatch, which
here only moves the zero and the scale.
"""

import math
from itertools import pairwise

from harness import noise, studies

LIMITS = (("bits", "Useful bits", "", "min", 12.0),)
NEEDS = {"bits"}
WATCH = ["bits"]
BITS = "Useful bits at 50 samples per second"
LINE = "Distance from a straight line (µV RMS)"
SLOW = "Slow noise at the input (µV RMS)"
ONCE = "Noise of one conversion (µV RMS)"
STEP = "Counter step (µV)"
CLOCK = "Counter clock (MHz)"
POWER = "DC power (mW)"
ERROR = "Incomplete converter test. Retry with the starting values."

SUPPLY, REST, REFERENCE, FULL, SWING = 1.2, 0.6, 0.2, 0.4, 0.35  # volts
CYCLE, CHARGE, RESET, GAP = 2.5e-3, 1e-3, 0.4e-3, 1e-7  # seconds
START = 0.5e-3  # the input is connected
TURN = START + CHARGE + 2 * GAP  # the reference is connected
CAPACITOR = 100e-12
RESISTOR = CHARGE * FULL / (SWING * CAPACITOR)
LEVELS = 17
RATE = 50.0  # samples a second that the radar plan uses
AVERAGE = round(1 / (CYCLE * RATE))
RECORD = 41.0  # seconds of signal in the radar test: slower noise is a fixed offset there
SPLIT = 1 / (2 * CYCLE)  # hertz: above it, two conversions see different noise


def metrics(readings):
    labels = {"bits": BITS, "line": LINE, "slow": SLOW, "power": POWER}
    return {key: readings[label] for key, label in labels.items() if label in readings}


def rank(values):
    """Prefer a version with the bits asked for, then the most bits."""
    return max(0, 1 - values["bits"] / LIMITS[0][4]), -values["bits"]


def core(pair, length, load):
    fingers = lambda width: max(1, round(width / 5))  # noqa: E731
    wide = f"w={pair}u l={length}u ng={fingers(pair)}"
    half = f"w={pair / 2}u l={length}u ng={fingers(pair / 2)}"
    switch = "0 sg13_lv_nmos w=2u l=0.13u ng=1"
    return f"""IHP SG13G2 dual-slope converter
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
.options reltol=1e-5 abstol=1e-14 vntol=1e-8
Vdd vdd 0 {SUPPLY}
Vp plus 0 DC {REST} AC 1
Vcr cref 0 {REST}
Vref ref 0 {REFERENCE}
Vcn vcn 0 0.85
Vcp vcp 0 0.65
Ib vdd nb 10u
Xb nb nb 0 0 sg13_lv_nmos w=10u l=1u ng=2
* Integrator amplifier. sum is its inverting input.
X5 tail nb 0 0 sg13_lv_nmos w=20u l=1u ng=4
X1 c1 sum tail 0 sg13_lv_nmos {wide}
X2 c2 plus tail 0 sg13_lv_nmos {wide}
Xc1 d1 vcn c1 0 sg13_lv_nmos w={pair}u l=0.5u ng={fingers(pair)}
Xc2 n1 vcn c2 0 sg13_lv_nmos w={pair}u l=0.5u ng={fingers(pair)}
X3 p1 d1 vdd vdd sg13_lv_pmos {half}
X4 p2 d1 vdd vdd sg13_lv_pmos {half}
Xc3 d1 vcp p1 vdd sg13_lv_pmos w={pair / 2}u l=0.5u ng={fingers(pair / 2)}
Xc4 n1 vcp p2 vdd sg13_lv_pmos w={pair / 2}u l=0.5u ng={fingers(pair / 2)}
X6 out n1 vdd vdd sg13_lv_pmos w={2 * pair}u l={length}u ng={fingers(2 * pair)}
X7 out nb 0 0 sg13_lv_nmos w=40u l=1u ng=8
Rz n1 nz 2k
Cc nz out 4p
Cint sum out {CAPACITOR}
* Each resistor is switched at the end that stays at {REST} V.
Rin in x {RESISTOR}
Rref ref y {RESISTOR}
Xs1 x g1 sum {switch}
Xs1b x g1b plus {switch}
Xs2 y g2 sum {switch}
Xs2b y g2b plus {switch}
Xs3 sum g3 out {switch}
* Comparator
X15 tc nb 0 0 sg13_lv_nmos w=10u l=1u ng=2
X11 e1 out tc 0 sg13_lv_nmos {wide}
X12 cout cref tc 0 sg13_lv_nmos {wide}
X13 e1 e1 vdd vdd sg13_lv_pmos {half}
X14 cout e1 vdd vdd sg13_lv_pmos {half}
Cl cout 0 {load}p
"""


def inputs():
    return [REST + FULL * (0.1 + 0.85 * k / (LEVELS - 1)) for k in range(LEVELS)]


def converting(pair, length, load):
    """One transient that converts every level, each in its own cycle."""
    on = lambda start, end: f"PULSE(0 {SUPPLY} {start:.9e} 1e-8 1e-8 {end - start:.9e} {CYCLE})"  # noqa: E731
    # The other switch of a pair opens first and closes last, so the two never conduct together.
    off = lambda start, end: f"PULSE({SUPPLY} 0 {start - GAP:.9e} 1e-8 1e-8 {end - start + 2 * GAP:.9e} {CYCLE})"  # noqa: E731
    steps = " ".join(
        f"{k * CYCLE:.6e} {v:.6f} {(k + 1) * CYCLE - 1e-6:.6e} {v:.6f}" for k, v in enumerate(inputs())
    )
    return core(pair, length, load) + f"""Vin in 0 PWL({steps})
V3 g3 0 {on(0, RESET)}
V1 g1 0 {on(START, START + CHARGE)}
V1b g1b 0 {off(START, START + CHARGE)}
V2 g2 0 {on(TURN, CYCLE - 2e-5)}
V2b g2b 0 {off(TURN, CYCLE - 2e-5)}
""" + noise.control(f"tran 1u {LEVELS * CYCLE} 0 2u", "wrdata waves v(out) v(cout) i(Vdd)")


def resting(pair, length, load):
    """The same circuit held in reset, with the comparator moved to its switching point."""
    return core(pair, length, load) + f"""Vin in 0 {REST}
V3 g3 0 {SUPPLY}
V1 g1 0 0
V1b g1b 0 {SUPPLY}
V2 g2 0 0
V2b g2b 0 {SUPPLY}
""" + noise.control(
        f"dc Vcr {REST - 0.05} {REST + 0.05} 0.0001",
        "wrdata sweep v(cout)",
        f"meas dc level when v(cout)={SUPPLY / 2}",
        "alter Vcr dc = $&level",
        "noise v(cout) Vp dec 20 0.01 1e9",
        "setplot noise1",
        "wrdata after onoise_spectrum",
        "noise v(out) Vp dec 20 0.01 1e9",
        "setplot noise3",
        "wrdata before onoise_spectrum",
    )


def table(lines, columns):
    rows = [tuple(map(float, line.split())) for line in lines]
    if len(rows) < 3 or any(len(row) != columns or not all(map(math.isfinite, row)) for row in rows):
        raise ValueError(ERROR)
    return rows


def answers(waves):
    """What each conversion reads, in volts: the time the reference needs, over the time the input had."""
    found, rows, half = [], iter(waves), SUPPLY / 2
    last = next(rows)
    for k in range(LEVELS):
        start, end, cross = k * CYCLE + TURN, (k + 1) * CYCLE - 3e-5, None
        for row in rows:
            if start <= last[0] and row[0] <= end and last[2] < half <= row[2] and cross is None:
                cross = last[0] + (half - last[2]) * (row[0] - last[0]) / (row[2] - last[2])
            last = row
            if row[0] >= end:
                break
        if cross is None:
            raise ValueError(ERROR)
        found.append((cross - start) / CHARGE * FULL)
    return found


def line(levels, read):
    """How far each answer lies from the best straight line, in volts at the input."""
    count = len(levels)
    x, y = sum(levels) / count, sum(read) / count
    slope = sum((a - x) * (b - y) for a, b in zip(levels, read, strict=True)) / sum((a - x) ** 2 for a in levels)
    if not 0.9 < slope < 1.1:
        raise ValueError(ERROR)
    return [(b - y - slope * (a - x)) / slope for a, b in zip(levels, read, strict=True)]


def power(spectrum, low, high):
    """Volts squared between two frequencies, from a density in volts per root hertz."""
    return sum(
        (g - f) * (v * v + w * w) / 2 for (f, v), (g, w) in pairwise(spectrum) if low <= f and g <= high
    )


def measure(pair, length, load, bits):
    decks = [converting(pair, length, load), resting(pair, length, load)]
    names, columns = ["waves", "sweep", "after", "before"], (4, 2, 2, 2)
    waves, sweep, after, before = (
        table(lines, count) for lines, count in zip(studies.spice(decks, names, limit=90), columns, strict=True)
    )
    levels = inputs()
    errors = line(levels, answers(waves))
    # How much the comparator amplifies around its switching point, to refer its output noise to its input.
    half = SUPPLY / 2
    gain = max(
        (abs((b[1] - a[1]) / (b[0] - a[0])) for a, b in pairwise(sweep) if min(a[1], b[1]) <= half <= max(a[1], b[1])),
        default=0,
    )
    if gain < 2:
        raise ValueError(ERROR)
    k = FULL / SWING
    amplifier = power(before, 1 / RECORD, SPLIT)
    comparator = max(0, power(after, 1 / RECORD, SPLIT) / gain**2 - amplifier)
    slow = (2 + k) ** 2 * amplifier + k**2 * comparator
    # Both resistors add their own noise, each averaged over the time it is connected.
    resistors = 2 * 4 * noise.BOLTZMANN * noise.KELVIN * RESISTOR / (2 * CHARGE)
    once = k**2 * power(after, SPLIT, 1e9) / gain**2 + resistors
    bent = sum(e * e for e in errors) / len(errors)
    step = FULL / 2**bits
    total = slow + once / AVERAGE + bent + step**2 / 12
    current = -sum((b[0] - a[0]) * (a[3] + b[3]) / 2 for a, b in pairwise(waves)) / (waves[-1][0] - waves[0][0])
    readings = {
        BITS: math.log2(FULL / math.sqrt(12 * total)),
        LINE: math.sqrt(bent) * 1e6,
        SLOW: math.sqrt(slow) * 1e6,
        ONCE: math.sqrt(once) * 1e6,
        STEP: step * 1e6,
        CLOCK: 2**bits / CHARGE / 1e6,
        POWER: current * SUPPLY * 1e3,
    }
    # The curve starts at the resting level, so the plot is not half empty.
    rows = [[round((v - REST) * 1e3, 3), e * 1e6] for v, e in zip(levels, errors, strict=True)]
    return readings, rows, decks
