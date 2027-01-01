"""Phase noise of the oscillator study, from how far small pulses shift its phase.

ngspice has no phase noise analysis, so this measures what one needs. A tiny pulse
of current goes into the running oscillator at 24 moments of its cycle. Each one
moves the phase for good by an amount that depends on the moment. The transistor
model reports its own noise at the same moments. The two together give the phase
noise close to the carrier (Hajimiri and Lee, A general theory of phase noise in
electrical oscillators, IEEE JSSC 33, 1998).

Counted: channel and flicker noise of both transistors, their gate resistance, the
loss of both coils and the loss of the varactor. The tail current is ideal and adds
none, so a real current source makes the result worse.
"""

import math
from itertools import pairwise

from harness import studies

BOLTZMANN, KELVIN = 1.380649e-23, 300.15
OFFSET = 1e5  # Hz from the carrier, where the radar plan sets its limit
MOMENTS, APART = 24, 24  # pulses, and cycles between them for the swing to settle
START, WIDTH = 20e-9, 2e-12
CHARGE, KICK = 4e-15, 0.1  # coulomb into a node, volt in series with a gate
COIL = 3.0  # ohm in series with each coil
STEP = "0.5p"
MODEL = "@n.x1.nsg13_lv_nmos"


def pulses(times, height, width=WIDTH):
    precision = 6 if width == WIDTH else 12
    rows = ["0 0"]
    for t in times:
        for after, level in ((0, 0), (0.25, height), (1, height), (1.25, 0)):
            rows.append(f"{t + after * width:.{precision}e} {level:.4e}")
    return "PWL(" + "\n+ ".join(" ".join(rows[i : i + 4]) for i in range(0, len(rows), 4)) + ")"


def control(*lines):
    return ".control\nset wr_singlescale\nset numdgt=12\nset num_threads=1\n" + "\n".join(lines) + "\nquit\n.endc\n.end\n"


def crossings(rows):
    return [
        t - v * (u - t) / (w - v)
        for (t, v, *_), (u, w, *_) in pairwise(rows)
        if v < 0 <= w
    ]


def numbers(lines):
    rows = [tuple(map(float, line.split())) for line in lines]
    if len(rows) < 3 or any(not math.isfinite(v) for row in rows for v in row):
        raise ValueError("Incomplete phase noise test. Retry with the starting values.")
    return rows


def shifts(base, pushed, times, period):
    """Phase that each pulse added for good, in radians."""
    late = [math.tau * (a - b) / period for a, b in zip(base, pushed, strict=False)]
    found = []
    for t in times:
        i = next(k for k, x in enumerate(base) if x > t)
        before, after = late[i - 3 : i - 1], late[i + APART - 6 : i + APART - 3]
        if len(after) < 3:
            raise ValueError("Incomplete phase noise test. Retry with the starting values.")
        found.append(sum(after) / 3 - sum(before) / 2)
    return found


def average(values):
    values = list(values)
    return sum(values) / len(values)


def decibels(share):
    return 10 * math.log10(share)


def varactor_loss(sides, volts, ghz):
    """The conductance that the varactor puts across the tank at each pair of voltages."""
    (line,) = (text for text in studies.oscillator(0, 0, ghz=ghz).splitlines() if text.startswith("Xvar"))
    models = "\n".join(text for text in studies.oscillator(0, 0, ghz=ghz).splitlines() if text.startswith(("IHP", ".lib", ".temp")))
    steps = "\n".join(
        f"alter Vp dc={p:.6f}\nalter Vn dc={n:.6f}\nac lin 1 {ghz * 1e9:.6e} {ghz * 1e9:.6e}\nprint real(i(Vn)-i(Vp))/2 >> loss"
        for p, n in sides
    )
    deck = f"{models}\nVctrl ctrl 0 {volts:g}\nVp p 0 dc 0.9 ac 0.5\nVn n 0 dc 0.9 ac -0.5\n{line}\n" + control(steps)
    (lines,) = studies.spice(deck, ["loss"])
    found = [abs(float(text.split("=")[1])) for text in lines if "=" in text]
    if len(found) != len(sides):
        raise ValueError("Incomplete phase noise test. Retry with the starting values.")
    return found


def phase_noise(cap, tail, volts, ghz):
    """Noise in a 1 Hz band 100 kHz from the carrier, against the carrier, and its sources."""
    tank = studies.oscillator(cap, tail, volts, ghz) + ".options reltol=1e-4 abstol=1e-13 vntol=1e-7\n"
    # The pulses need the cycle to better than the sweep gives it.
    (lines,) = studies.spice(
        tank + control(f"tran 1p {START + 4e-9:.4e} {START:.4e} {STEP}", "let out = v(p)-v(n)", "wrdata cycle out"),
        ["cycle"],
    )
    seen = crossings(numbers(lines))
    if len(seen) < 10 or abs((len(seen) - 1) / (seen[-1] - seen[0]) / (ghz * 1e9) - 1) > 0.02:
        raise ValueError("The oscillation did not settle for the phase noise test.")
    period = (seen[-1] - seen[0]) / (len(seen) - 1)
    times = [START + (k * APART + k / MOMENTS) * period for k in range(MOMENTS)]
    run = f"tran 1p {START + (MOMENTS * APART + 2) * period:.6e} {START - 4 * period:.6e} {STEP}"
    current = CHARGE / WIDTH
    quiet = f"Iquiet p n {pulses(times, 0)}\n"
    tests = {
        "still": (quiet, "0"),
        "up": (f"Ipush p s {pulses(times, current)}\n", "0"),
        "down": (f"Ipush p s {pulses(times, -current)}\n", "0"),
        "coil": (f"Ipush vdd a {pulses(times, current)}\n", "0"),
        "varactor": (f"Ipush p n {pulses(times, current)}\n", "0"),
        "gate": (quiet, pulses(times, KICK)),
    }
    decks, names = [], []
    for name, (extra, gate) in tests.items():
        keep = [f"save all {MODEL}[sid] {MODEL}[sfl]"] if name == "still" else []
        more = f" v(p) v(n) {MODEL}[sid] {MODEL}[sfl]" if name == "still" else ""
        resistance = [f"print {MODEL}[lp_rg] > resistance"] if name == "still" else []
        source = tank.replace("X1 p n s 0", f"Vgate n g {gate}\nX1 p g s 0") if name == "gate" else tank
        decks.append(
            source + extra + control(*keep, run, "let out = v(p)-v(n)", f"wrdata {name} out{more}", *resistance)
        )
        names.append(name)
    outputs = studies.spice(decks, [*names, "resistance"])
    rows = {name: numbers(lines) for name, lines in zip(names, outputs, strict=False)}
    base = crossings(rows["still"])
    period = (base[-1] - base[0]) / (len(base) - 1)
    moved = {name: shifts(base, crossings(rows[name]), times, period) for name in names[1:]}

    def at(t, column):
        for a, b in pairwise(rows["still"]):
            if a[0] <= t < b[0]:
                return a[column] + (b[column] - a[column]) * (t - a[0]) / (b[0] - a[0])
        raise ValueError("Incomplete phase noise test. Retry with the starting values.")

    middle = [t + 0.625 * WIDTH for t in times]
    thermal, flicker = ([at(t, c) for t in middle] for c in (4, 5))
    # Half the difference of a push and a pull keeps only the part that follows the noise.
    channel = [(a - b) / 2 / CHARGE for a, b in zip(moved["up"], moved["down"], strict=True)]
    heat = 4 * BOLTZMANN * KELVIN
    gate_ohm = float(outputs[-1][0].split("=")[1])
    scale = 1 / (2 * (math.tau * OFFSET) ** 2)
    # Half a cycle later both sides have swapped, with the same loss.
    loss = 2 * varactor_loss([(at(t, 2), at(t, 3)) for t in middle[: MOMENTS // 2]], volts, ghz)
    # The circuit is symmetric: the second transistor and coil add as much as the first.
    parts = {
        "Transistor channel": 2 * scale * average(h * h * s for h, s in zip(channel, thermal, strict=True)),
        "Transistor flicker": 2 * scale * average(h * math.sqrt(s) for h, s in zip(channel, flicker, strict=True)) ** 2 / OFFSET,
        "Transistor gate resistance": 2 * scale * heat * gate_ohm * average((h / KICK / WIDTH) ** 2 for h in moved["gate"]),
        "Coil loss": 2 * scale * heat / COIL * average((h / CHARGE) ** 2 for h in moved["coil"]),
        "Varactor loss": scale * heat * average((h / CHARGE) ** 2 * g for h, g in zip(moved["varactor"], loss, strict=True)),
    }  # fmt: skip
    total = sum(parts.values())
    return {
        "offset_hz": OFFSET,
        "dbc": decibels(total),
        "control": volts,
        "parts": {name: value / total for name, value in parts.items()},
    }
