#!/usr/bin/env python3
"""Fixed evaluator for the comparator task. Runs inside the tool container, never on the host.

Each corner clocks eight decisions and reads the waveforms. A decision counts when the
right output is high and the other low before the clock falls, and both outputs were low
at the end of the reset before it. A second run searches for the input offset: the input
difference at which the decision changes side. Every metric is the worst case over seven corners.
The input noise is read once, at the typical corner. See noise.py.
"""

import noise
import spice

TOP = "comparator"
VDD = 1.8
PERIOD = 5e-9
FIRST_EDGE = 1.025e-9  # the clock source crosses 0.9 V here, then every 5 ns
DECISIONS = 8
SMALL_V = 0.02  # decisions with a smaller input difference set the delay
CORNERS = [("tt", 27), ("ss", 27), ("ff", 27), ("sf", 27), ("fs", 27), ("tt", -40), ("tt", 125)]
# The differences between the transistors of one chip do not change its thermal noise.
# The run that simulates many chips sets CHIP and gives each of them the reading of the fixed test.
SHARED = ("noise_uv",)
CHIP = False


def at(times, values, t):
    """Linear interpolation of a waveform at time t."""
    for i in range(1, len(times)):
        if times[i] >= t:
            span = times[i] - times[i - 1]
            part = (t - times[i - 1]) / span if span else 0
            return values[i - 1] + part * (values[i] - values[i - 1])
    return values[-1]


def rise(times, values, start, stop, level):
    """First time the waveform rises through level between start and stop, or None."""
    for i in range(1, len(times)):
        if start <= times[i] <= stop and values[i - 1] < level <= values[i]:
            part = (level - values[i - 1]) / (values[i] - values[i - 1])
            return times[i - 1] + part * (times[i] - times[i - 1])
    return None


def corner(name, temp):
    waves = spice.OUT / f"waves_{name}_{temp}.txt"
    raw = spice.simulate(
        "tb.spice", f"tb_{name}_{temp}", corner=name, temp=temp, waves=waves, timeout=200
    )
    if "done" not in raw or not waves.exists():
        return {}
    # The offset search moves half the input difference, so the offset is twice what it found.
    found = spice.simulate("offset.spice", f"offset_{name}_{temp}", corner=name, temp=temp, timeout=200)
    rows = [[float(x) for x in line.split()] for line in waves.read_text().splitlines()]
    rows = [r for r in rows if len(r) == 8]
    t, clk, inp, inn, outp, outn, pvdd, pclk = zip(*rows)
    # Energy is taken over the eight clock periods that start 0.5 ns before the first edge.
    start, stop = FIRST_EDGE - 0.5e-9, FIRST_EDGE - 0.5e-9 + DECISIONS * PERIOD
    if t[-1] < stop:
        return {}

    correct, delays = 0, []
    for k in range(DECISIONS):
        edge = FIRST_EDGE + k * PERIOD
        clock = rise(t, clk, edge - 0.2e-9, edge + 1e-9, VDD / 2)
        diff = at(t, inp, edge) - at(t, inn, edge)
        win, lose = (outp, outn) if diff > 0 else (outn, outp)
        check = edge + 2.3e-9  # 0.15 ns before the clock starts to fall
        reset = edge - 0.1e-9  # end of the reset phase before this decision
        if (
            clock is not None
            and at(t, win, check) > 0.9 * VDD
            and at(t, lose, check) < 0.1 * VDD
            and max(at(t, outp, reset), at(t, outn, reset)) < 0.1 * VDD
        ):
            correct += 1
            crossing = rise(t, win, clock, check, VDD / 2)
            if abs(diff) < SMALL_V and crossing is not None:
                delays.append(crossing - clock)
    row = {"decisions_ok": correct}
    if "half_offset" in found:
        row["offset_mv"] = abs(2e3 * found["half_offset"])
    # Energy from the supply and from the clock driver.
    energy = 0.0
    for i in range(1, len(t)):
        if start <= t[i - 1] and t[i] <= stop:
            energy += (pvdd[i] + pvdd[i - 1] + pclk[i] + pclk[i - 1]) / 2 * (t[i] - t[i - 1])
    if energy > 0:
        row["energy_fj"] = energy / DECISIONS * 1e15
    if correct == DECISIONS and len(delays) == 6:
        row["delay_ps"] = max(delays) * 1e12
        if "energy_fj" in row:
            row["edp"] = row["energy_fj"] * row["delay_ps"] / 1000
    return row


def main():
    text = (spice.TASK / "design" / f"{TOP}.spice").read_text()
    illegal, area = spice.check_netlist(text, TOP)
    metrics, rows = {"illegal_lines": len(illegal)}, {}
    if illegal:
        print("Not allowed in the design file:\n" + "\n".join(illegal))
    else:
        metrics["area_um2"] = area
        rows = spice.each(corner, CORNERS)
        for case, row in rows.items():
            print(case, {k: round(v, 4) for k, v in row.items()})
        worst = dict(decisions_ok=min, delay_ps=max, energy_fj=max, edp=max, offset_mv=max)
        for key, pick in worst.items():
            metrics[key] = spice.worst(rows.values(), key, pick)
        if not CHIP:
            metrics["noise_uv"] = noise.measure(text, TOP)
    spice.write(metrics, rows)


main()
