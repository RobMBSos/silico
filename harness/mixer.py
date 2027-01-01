"""Small-signal conversion and noise of one passive I/Q channel.

For an impulse at LO phase p the area under the differential response per
coulomb is its transfer impedance h(p) at baseband. A 1 Hz envelope barely
changes over the few ns of settling. The first Fourier coefficient mixes the
RF input down. White current noise adds in power across phases. For 1/f use
the triangle inequality on amplitudes, since PSP gives no phase correlations.
"""

import cmath
import math

from harness import noise, rf, studies

CARRIERS = {rf.centre(k) for k in rf.TASKS if rf.family(k) == "pa"}

LO, RF, LOAD = 5.8e9, 50, 10000
PHASES, APART, CHARGE = 48, 24, 2.5e-16
LIMITS = (
    ("loss_db", "Conversion loss", "dB", "max", 8.0),
    ("corner_khz", "Flicker corner upper bound", "kHz", "max", 100.0),
)
NEEDS = {"loss_db", "corner_khz"}
WATCH = ["loss_db", "corner_khz"]
LOSS = "Conversion loss at 1 Hz (dB)"
CORNER = "Flicker corner upper bound (kHz)"
OUTPUT = "Output noise upper bound at 1 Hz (nV/√Hz)"
DRIVE = "LO current per side (mA RMS)"
ERROR = "Incomplete mixer test. Retry with the starting values."


def metrics(readings):
    labels = {"loss_db": LOSS, "corner_khz": CORNER, "output": OUTPUT, "drive": DRIVE}
    return {key: readings[label] for key, label in labels.items() if label in readings}


def rank(values):
    """Prefer a version within both limits, then the least noise at 1 Hz."""
    miss = sum(max(0, values[key] / limit - 1) for key, *_, limit in LIMITS)
    return miss, values.get("output", math.inf)


def response(source, load, switch, sid, sfl):
    """One-sided differential spectra. Equal devices swap sides or shift by half a cycle."""
    # For differential excitation the two half-voltage sources contribute
    # equally. The thermal currents are independent, so both PSDs count.
    mean = noise.average
    gain = abs(
        mean(h / RF * cmath.exp(1j * math.tau * i / len(source)) for i, h in enumerate(source))
    )
    white = 2 * 4 * noise.BOLTZMANN * noise.KELVIN * (
        mean(h * h for h in source) / RF + mean(h * h for h in load) / LOAD
    ) + 4 * mean(h * h * s for h, s in zip(switch, sid, strict=True))
    flicker = 4 * mean(abs(h) * math.sqrt(s) for h, s in zip(switch, sfl, strict=True)) ** 2
    if not 0 < gain < 1 or not 0 < white < math.inf or not math.isfinite(flicker):
        raise ValueError(ERROR)
    return -20 * math.log10(gain), white, flicker / white


def circuit(width, swing, bias, cap, lo=5.8):
    if lo not in CARRIERS:
        raise ValueError("Choose 5.8 or 10 GHz for the mixer.")
    device = f"0 sg13_lv_nmos w={width}u l=0.13u ng={round(width / 4)}"
    return f"""IHP SG13G2 double-balanced passive mixer
.lib /foss/pdks/ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib mos_tt
.temp 27
.options reltol=1e-5 abstol=1e-13 vntol=1e-8
Vcm cm 0 0.15
Vlo1 gp 0 SIN({bias} {swing / 2} {lo * 1e9})
Vlo2 gn 0 SIN({bias} {-swing / 2} {lo * 1e9})
R1 cm a {RF}
R2 cm b {RF}
X1 p gp a {device}
X2 n gp b {device}
X3 p gn b {device}
X4 n gn a {device}
R3 p cm {LOAD}
R4 n cm {LOAD}
C1 p 0 {cap}p
C2 n 0 {cap}p
"""


def impulses(lines, times, hz=LO, apart=APART, step=1):
    """Integrate each separated pulse response. The unperturbed output is zero by symmetry."""
    rows = iter(tuple(map(float, line.split())) for line in lines)
    left = next(rows, None)
    if not left or len(left) != 2 or left[0] > times[0]:
        raise ValueError(ERROR)
    areas = []
    for t in times:
        area = 0
        for right in rows:
            if len(right) != 2 or not 0 < right[0] - left[0] <= step * 1.1e-12:
                raise ValueError(ERROR)
            area += (right[0] - left[0]) * (left[1] + right[1]) / 2
            left = right
            if right[0] >= t + (apart - 1) / hz:
                break
        else:
            raise ValueError(ERROR)
        areas.append(area / CHARGE)
    return areas


def measure(width, swing, bias, cap, lo=5.8):
    base = circuit(width, swing, bias, cap, lo)
    # Keep about 4 ns for settling and at least 170 steps per carrier cycle.
    step, pulse, apart = (0.5, 1e-12, 42) if lo == 10 else (1, noise.WIDTH, APART)
    hz = lo * 1e9
    times = [(apart + k * (apart + 1 / PHASES)) / hz for k in range(PHASES)]
    if lo == 10:
        # Keep the pulse centres on the same phases when checking narrower pulses.
        times = [t - 0.625 * pulse for t in times]
    quiet_step = "0.025p" if lo == 10 else "0.25p"
    run = f"tran {step}p {times[-1] + apart / hz} 0 {step}p"
    probes = {"source": "cm a", "load": "cm p", "switch": "a p"}
    decks = [
        base + f"Iprobe {nodes} {noise.pulses(times, CHARGE / pulse, pulse)}\n"
        + noise.control(run, f"wrdata {name} v(p,n)")
        for name, nodes in probes.items()
    ]
    model = noise.MODEL
    decks.append(
        base + noise.control(
            f"save all {model}[sid] {model}[sfl]",
            f"tran {quiet_step} {(apart + 1) / hz} {(apart - 1) / hz} {quiet_step}",
            f"wrdata quiet {model}[sid] {model}[sfl] i(Vlo1)",
        )
    )
    *traces, quiet = studies.spice(decks, [*probes, "quiet"])
    rows = [tuple(map(float, line.split())) for line in quiet]
    if not rows or any(len(row) != 4 or not all(map(math.isfinite, row)) for row in rows):
        raise ValueError(ERROR)
    samples = []
    for i in range(PHASES):
        t = (apart + i / PHASES) / hz + (0 if lo == 10 else 0.625 * pulse)
        sample = min(rows, key=lambda row: abs(row[0] - t))
        if abs(sample[0] - t) > 0.25e-12 or min(sample[1:3]) < 0:
            raise ValueError(ERROR)
        samples.append(sample)
    _, sid, sfl, drive = zip(*samples)
    loss, white, corner = response(*(impulses(lines, times, hz, apart, step) for lines in traces), sid, sfl)
    current = math.sqrt(noise.average(i * i for i in drive)) * 1e3
    return loss, white, corner, current, decks
