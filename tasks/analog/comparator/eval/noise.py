"""Input noise of the comparator, from ordinary transient runs. Runs inside the tool container.

A larger input ends a decision sooner, so the time at which the outputs split says how large
an input was at work. Five decisions with known inputs give that scale. Then a small charge
is put across one transistor at one moment of a decision that has no input, and the time of
that decision says what input the charge was worth. Every transistor gets its turn at several
moments. Each result is weighted with the thermal noise of that transistor at that moment,
and the sum is the noise at the input.

The thermal noise of a transistor is the long-channel formula 4kT * 2/3 * gd0 * (1 + n + n^2) / (1 + n),
where gd0 = gm + gds + gmbs and n = 1 - Vds/Vdsat, zero in saturation. Flicker noise, resistors
and the signal source are left out. Typical corner, 27 C.
"""

import bisect
import math

import spice

BOLTZMANN, KELVIN = 1.380649e-23, 300.15
VDD = 1.8
PERIOD = 5e-9
EDGE = 1e-9  # the clock source starts to rise here, then every 5 ns
# Input differences of the scale, in volts, largest first.
LEVELS = (4e-3, 1e-3, 0.25e-3, 62.5e-6, 15.625e-6)
# One charge: 40 uA for 1 ps with 0.5 ps edges.
AMPS, CHARGE = 40e-6, 40e-6 * 1.5e-12
MOMENTS = 14
BEFORE = 60e-12  # the first moment, before the clock edge: the reset switches are still closing
DECKS = 4
READ = ("gm", "gds", "gmbs", "vds", "vdsat")


def transistors(text, top):
    """Every transistor of the design as the simulator names it: its path, model, and drain and source nets."""
    blocks, inside = {}, None
    for line in spice.logical_lines(text):
        tokens = line.split()
        if tokens[0] == ".subckt":
            inside = tokens[1]
            blocks[inside] = (tokens[2:], [])
        elif tokens[0] == ".ends":
            inside = None
        elif tokens[0].startswith("x") and inside:
            blocks[inside][1].append(tokens)
    found = []

    def walk(name, prefix, wires):
        for tokens in blocks[name][1]:
            *nodes, model = [t for t in tokens[1:] if "=" not in t]
            nets = [wires.get(n, n if n == "0" else f"{prefix}.{n}") for n in nodes]
            path = f"{prefix}.{tokens[0]}"
            if model in blocks:
                walk(model, path, dict(zip(blocks[model][0], nets)))
            elif "fet" in model and len(nets) == 4:
                found.append({"path": path, "model": model, "drain": nets[0], "source": nets[2]})

    # The testbench connects the comparator to nets with the names of its own pins.
    walk(top, "xdut", {pin: pin for pin in blocks[top][0]})
    return found


def vector(part, key):
    return f"@m.{part['path']}.m{part['model']}[{key}]"


def crossing(rows, value, start, stop, level):
    """First time value(row) rises through level between start and stop, or None."""
    for before, after in zip(rows, rows[1:]):
        if start <= after[0] <= stop:
            a, b = value(before), value(after)
            if a < level <= b:
                return before[0] + (level - a) / (b - a) * (after[0] - before[0])
    return None


def decisions(rows, count):
    """For each clock edge: when the clock passed half the supply, and how long the outputs took to split."""
    found = []
    for k in range(count):
        edge = EDGE + k * PERIOD
        clock = crossing(rows, lambda r: r[1], edge - 0.2e-9, edge + 1e-9, VDD / 2)
        split = clock and crossing(rows, lambda r: abs(r[2] - r[3]), clock, clock + 2.3e-9, VDD / 2)
        found.append((clock, split - clock if split else None))
    return found


def worth(scale, delay):
    """The input difference in volts that ends a decision after this delay. scale is the delay of each level.

    Between two levels the logarithm of the input is a straight line in time, and past the ends
    it keeps the slope of the last piece. A decision that never ended was worth nothing.
    """
    if delay is None:
        return 0.0
    logs = [math.log(v) for v in LEVELS]
    i = min(max(bisect.bisect(scale, delay) - 1, 0), len(scale) - 2)
    return math.exp(logs[i] + (delay - scale[i]) / (scale[i + 1] - scale[i]) * (logs[i + 1] - logs[i]))


def density(gm, gds, gmbs, vds, vdsat):
    """Thermal noise of one transistor in A^2/Hz, from its small-signal values at one moment."""
    spare = max(0.0, 1 - abs(vds) / vdsat) if vdsat > 0 else 0.0
    return 4 * BOLTZMANN * KELVIN * (2 / 3) * (abs(gm) + abs(gds) + abs(gmbs)) * (1 + spare + spare**2) / (1 + spare)


def at(rows, time, column):
    """Linear interpolation of one column at one time."""
    i = min(max(bisect.bisect([r[0] for r in rows], time), 1), len(rows) - 1)
    a, b = rows[i - 1], rows[i]
    part = (time - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0
    return a[column] + part * (b[column] - a[column])


def total(moments, worths, densities):
    """Noise at the input in volts RMS. worths and densities hold one list per transistor, one value per moment.

    A charge q at one moment is worth w volts, so a noise current of density S adds
    (w/q)^2 * S/2 for every second it lasts. The sum over time is a trapezoid.
    """
    power = 0.0
    for worth_of, noise_of in zip(worths, densities):
        each = [(w / CHARGE) ** 2 * s / 2 for w, s in zip(worth_of, noise_of)]
        power += sum((t1 - t0) * (a + b) / 2 for t0, t1, a, b in zip(moments, moments[1:], each, each[1:]))
    return math.sqrt(power)


def read(path):
    rows = [[float(x) for x in line.split()] for line in path.read_text().splitlines()]
    return [r for r in rows if len(r) == len(rows[0])] if rows else []


def run(label, **fill):
    waves = spice.OUT / f"{label}.txt"
    raw = spice.simulate("noise.spice", label, corner="tt", temp=27, waves=waves, timeout=200, **fill)
    return read(waves) if "done" in raw and waves.exists() else []


def measure(text, top):
    """The noise at the input in microvolts RMS, or None when it could not be read."""
    parts = transistors(text, top)
    if not parts:
        return None
    # The scale: five decisions with known inputs, then one with no input where every transistor is read.
    halves = [v / 2 for v in LEVELS] + [0.0]
    steps = [f"0 {halves[0]:g}"]
    for k in range(1, len(halves)):
        steps.append(f"{k * PERIOD - 0.5e-9:.4e} {halves[k - 1]:g} {k * PERIOD - 0.4e-9:.4e} {halves[k]:g}")
    names = " ".join(vector(p, key) for p in parts for key in READ)
    rows = run("noise_scale", input=" ".join(steps), inject="", save=names, stop=f"{len(halves) * PERIOD:.4e}")
    if not rows or len(rows[0]) != 4 + len(parts) * len(READ):
        print("noise: the scale run gave no waveforms")
        return None
    found = decisions(rows, len(halves))
    scale = [delay for _, delay in found[: len(LEVELS)]]
    if None in scale or any(b <= a for a, b in zip(scale, scale[1:])):
        print("noise: a smaller input did not take longer to decide", scale)
        return None
    clock, alone = found[-1]
    if clock is None or worth(scale, alone) > LEVELS[-1]:
        # With no input the decision must wait for a disturbance. A design that leans to one side decides by itself.
        print("noise: the comparator decides by itself with no input, so a small charge cannot be weighed")
        return None
    moments = [-BEFORE + j * (scale[-2] + BEFORE) / (MOMENTS - 1) for j in range(MOMENTS)]
    densities = [
        [density(*(at(rows, clock + m, 4 + i * len(READ) + k) for k in range(len(READ)))) for m in moments]
        for i in range(len(parts))
    ]
    # One decision for each transistor and moment, shared between a few runs side by side.
    turns = [(i, j) for i in range(len(parts)) for j in range(MOMENTS)]
    shift = clock - (EDGE + (len(halves) - 1) * PERIOD)

    def deck(number):
        mine = turns[number::DECKS]
        sources = []
        for k, (i, j) in enumerate(mine):
            start = EDGE + k * PERIOD + shift + moments[j] - 1e-12
            part = parts[i]
            sources.append(f"I{k} {part['drain']} {part['source']} pulse(0 {AMPS:g} {start:.6e} 0.5p 0.5p 1p 1)")
        waves = run(f"noise_{number}", input="0 0", inject="\n".join(sources), save="", stop=f"{len(mine) * PERIOD:.4e}")
        return [worth(scale, delay) for _, delay in decisions(waves, len(mine))] if waves else None

    results = spice.each(deck, [(n,) for n in range(DECKS)], workers=DECKS)
    if any(result is None for result in results.values()):
        print("noise: a run with charges gave no waveforms")
        return None
    worths = [[0.0] * MOMENTS for _ in parts]
    for (number,), values in results.items():
        for (i, j), value in zip(turns[number::DECKS], values):
            worths[i][j] = value
    volts = total(moments, worths, densities)
    for part, mine, noise in zip(parts, worths, densities):
        share = total(moments, [mine], [noise]) ** 2 / volts**2 if volts else 0
        print(f"noise: {part['path']} {100 * share:.1f} %")
    return volts * 1e6
