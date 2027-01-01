"""From one sentence to a system plan: a continuous-wave radar that reads breathing and heartbeat.

The plan turns a request into numbers, the numbers into blocks with limits, and the
blocks into a test of the whole system: simulated people in front of the radar, with the
noise and power that each block has. Everything here is arithmetic on this computer.
No model is called, and every assumption is returned with the result.

Range correlation and the two-channel receiver follow Droitcour and others, IEEE
Transactions on Microwave Theory and Techniques 52(3), 2004. Chest motion figures follow
the review by Li, Lubecke, Boric-Lubecke and Lin in the same journal, 61(5), 2013.
"""

import cmath
import itertools
import json
import math
import random
import re
import shutil
from datetime import datetime

from harness import adc, baseband, cli, context, i18n, mixer, rf, studies

LIGHT = 299_792_458.0
# The oscillator test covers the bands of the two CMOS amplifiers.
VCO_BANDS = [rf.edges(k) for k in rf.TASKS if rf.family(k) == "lna" and k not in rf.BIPOLAR]
POWER_GHZ = {rf.centre(k) for k in rf.TASKS if rf.family(k) == "pa"}
# Use only the amplifier tasks in this installation.
INSTALLED = {k for k in rf.TASKS if (cli.ROOT / "tasks" / "rf" / k / "task.toml").is_file()}
BANDS = (5.8, 10.0, 24.1)
PEOPLE = 100
POINTS, RATE = 2048, 50.0  # 41 seconds of signal for each person
# Who sits in front of the radar. Breaths and beats per second at rest, the bands where the two rates are
# looked for, and the lines of the spectrum that the page draws to scale.
PERSONS = {
    "adult": {"breath": (0.18, 0.35), "pulse": (0.9, 1.7), "seek_breath": (0.12, 0.6), "seek_pulse": (0.75, 2.2), "slow": (4, 40), "fast": (30, 100)},
    "infant": {"breath": (0.5, 1.0), "pulse": (1.67, 2.67), "seek_breath": (0.35, 1.3), "seek_pulse": (1.5, 3.0), "slow": (4, 60), "fast": (60, 124)},
}  # fmt: skip
INFANT = r"bab(?:y|ies)|infants?|newborns?|neonat\w*|beb[eé]s?|reci[eé]n nacid\w*|lactantes?"
# The starting values of these were measured on adults.
GROWN = ("heart_mm", "lung_mm", "rcs_m2")

# key, label, unit, starting value, lowest, highest, why this value
SPECS = (
    ("ghz", "Frequency", "GHz", 5.8, 1.0, 60.0, "Check the available tests for this frequency."),
    ("range_m", "Distance to the person", "m", 1.0, 0.2, 5.0, "a bedside or desk sensor"),
    ("heart_mm", "Chest motion from the heart, peak to peak", "mm", 0.3, 0.05, 1.0, "0.1 to 0.5 mm in published measurements"),
    ("lung_mm", "Chest motion from breathing, peak to peak", "mm", 6.0, 1.0, 20.0, "4 to 12 mm in published measurements"),
    ("bpm_error", "Heart rate error allowed", "beats/min", 5.0, 1.0, 15.0, "a common limit for heart rate meters"),
    ("antenna_dbi", "Gain of each antenna", "dBi", 6.0, 0.0, 20.0, "one patch antenna"),
    ("rcs_m2", "Radar cross section of the chest", "m²", 0.3, 0.01, 2.0, "assumed, it depends on the person"),
    ("isolation_db", "Isolation between the antennas", "dB", 30.0, 10.0, 60.0, "assumed, two patches side by side"),
)  # fmt: skip

# What each block must reach. The whole-system test runs with exactly these numbers,
# so a block that meets its own limit is enough. bench names the local test, if any.
BLOCKS = (
    ("vco", "Oscillator", "vco", "Generates the transmit carrier and the receiver reference signal.",
     (("noise_dbc", "Phase noise at 100 kHz offset", "dBc/Hz", "max", -80.0),)),
    ("pa", "Power amplifier", "pa", "Raises the carrier to the power sent to the person.",
     (("pout_dbm", "Output power", "dBm", "min", 0.0), ("pdc_mw", "DC power", "mW", "max", 3.0))),
    ("lna", "Low-noise amplifier", "lna", "Amplifies the echo before later blocks add their noise.",
     (("s21_db", "Gain", "dB", "min", 15.0), ("nf_db", "Noise figure", "dB", "max", 3.0), ("pdc_mw", "DC power", "mW", "max", 2.0))),
    ("mixer", "I and Q mixers", "mixer", "Compare the echo with the carrier in two channels, so no distance is blind.",
     mixer.LIMITS),
    ("baseband", "Baseband amplifiers", "baseband", "Amplify motion from 0.1 to 10 Hz and keep the large fixed level out of the converter.",
     baseband.LIMITS),
    ("adc", "Converters", "adc", "Turn the two channels into numbers for the rate estimate.",
     adc.LIMITS),
)  # fmt: skip
# Blocks whose test is a local study: only a version read by its own page supplies their numbers.
STUDIED = ("vco", "mixer", "baseband", "adc")
# Their tests work at baseband, whatever the carrier.
SLOW = ("baseband", "adc")
# A bipolar amplifier at 24 GHz needs more current than a CMOS one at 5.8 or 10 GHz.
OTHER_LIMITS = {"lna24": {"pdc_mw": 20.0}}
PERFECT = {"lna.nf_db": 0.0, "lna.s21_db": 200.0, "mixer.corner_khz": 0.0, "vco.noise_dbc": -300.0, "adc.bits": 40.0, "pa.pout_dbm": 100.0}  # fmt: skip
LINKS = (("vco", "pa"), ("vco", "mixer"), ("lna", "mixer"), ("mixer", "baseband"), ("baseband", "adc"))

RADAR = r"radar|doppler"
BODY = (
    r"hear(?:t|th)\w*|pulse rate|cardi\w*|lungs?|pulmon\w*|breath\w*|respir\w*|vital\w*|chest|biomedic\w*|"
    r"coraz[oó]n\w*|card[ií]ac\w*|latidos?|pulso|pulsaciones|pulm[oó]n\w*|signos vitales|biom[eé]dic\w*|t[oó]rax|pecho"
)

RATE_UNIT = r"[blrp]pm|beats(?: per |/)min(?:ute)?|(?:latidos|pulsaciones) (?:por minuto|/ ?min)"
# A number with a unit. "many" marks a range such as 60-100 bpm, which is not one number.
QUANTITY = re.compile(
    r"(?P<many>\d+(?:\.\d+)? ?(?:-|–|to|a) ?)?(?P<sign>±|\+/-)? ?"
    r"(?<![\w.])(?P<number>(?:(?<![\w)])[-−+])?\d+(?:\.\d+)?)[ -]?"
    rf"(?P<unit>ghz|mhz|khz|hz|dbm|dbi|db|mw|µw|μw|uw|w|nm|um|µm|μm|mm|cm|km|m²|m2|met(?:er|re)s?|metros?|m|ma|v|{RATE_UNIT})(?![\w²])"
)
# A frequency with one of these words is not the carrier.
OTHER = r"bandwidth|\bbw\b|ancho de banda|clock|reloj|reference|referencia|sampl|muestreo|crystal|cristal|step|offset"
LUNG = r"breath|respir|lung|pulm[oó]n|inhal"
HEART = r"heart|hearth|cardi|coraz|latido|puls"
CHEST = r"chest|t[oó]rax|pecho|motion|movement|displacement|movimiento|desplazamiento"
# "40 MHz reference clock" and "2 GHz sweep bandwidth" say what the number is for after it.
NAMED = re.compile(rf"\s*(?:of |de )?(?:(?:sweep|signal|chirp|total|rf|if) )?(?:(?:{OTHER})\w*\b\s*)+(?:(?:rate|freq|speed|signal|oscillator|size|width|source)\w*\b\s*)*(?:of |de |is |es |at )?(?P<next>[=:])?\s*")
# After one of those words the number is surely the clock or the bandwidth when its phrase ends there.
ENDS = rf"$|[^\w]|(?:and|y|with|con|for|para|at|a|in|en|on|of|de|to|{RADAR}|sensor|system|sistema)\b"
# The radar's own name says what it is for, not what the number beside it is for.
NAME = re.compile(rf"\b(?:{HEART}|{LUNG}|vital)\w*(?: \w+)? (?:{RADAR})\w*|\b(?:{RADAR})\w* (?:de|del|para|for)(?: el| la| the)? (?:{HEART}|{LUNG}|vital)\w*")
ALLOWED = r"accura|error|within|toleran|precisi|exactitud|margen|m[aá]ximo|at most|resol"


def purpose(before, after):
    """What a number is for: the nearest word that says it, and how much of the text after it was used."""

    def said(text, last=False):
        found = [
            (hit.start(), hit.end(), kind)
            for kind, words in (("heart", HEART), ("lung", LUNG), ("other", OTHER))
            for hit in re.finditer(rf"(?:{words})\w*", text)
        ]
        return (max if last else min)(found, default=None)

    # A word just after a number belongs to the next number when one follows it: "heart 0.2 mm breathing 8 mm".
    ahead, left = said(after), said(NAME.sub(" ", before), last=True)
    if left and not (ahead and ahead[0] <= 1 and len(before) - left[1] > 1 and not after.endswith("\0")):
        return left[2], 0
    return (ahead[2], ahead[1]) if ahead else ("", 0)


def understand(text):
    """The starting numbers of a request, or None when it is not a radar that reads a body."""
    text = re.sub(r"(?<=\d),(?=\d)", ".", text.lower())
    # "at one metre" is as much a distance as "at 1 m".
    text = re.sub(
        r"\b(half a|medio|one|un|two|dos|three|tres)\s+(?=(?:met(?:er|re)s?|metros?)\b)",
        lambda hit: {"half a": "0.5", "medio": "0.5", "one": "1", "un": "1", "two": "2", "dos": "2", "three": "3", "tres": "3"}[hit[1]] + " ",
        text,
    )
    if not all(re.search(rf"\b(?:{p})\b", text) for p in (RADAR, BODY)):
        return None
    specs, said, refused = {key: start for key, _, _, start, *_ in starting_specs()}, [], {}
    limits = {key: (low, high) for key, _, _, _, low, high, _ in SPECS}

    def asked(key, value):
        # A number outside the range of this arithmetic is reported, never dropped in silence.
        if limits[key][0] <= value <= limits[key][1]:
            specs[key] = value
            said.append(key)
        else:
            refused[key] = value

    unsure, ignored, doubtful, end = [], [], [], 0
    for hit in QUANTITY.finditer(text):
        value, unit = float(hit["number"].replace("−", "-")), hit["unit"]
        if not math.isfinite(value):
            ignored.append(hit[0].strip()[:20] + "…")
            end = hit.end()
            continue
        # The words that say what a number is for stand just before it or just after.
        split = r"[,;.](?=\s|$)|\b(?:and|y|with|con)\b"
        before = re.split(split, text[end : hit.start()])[-1]
        after = re.split(split + r"|(?=\d)", text[hit.end() : hit.end() + 40])[0]
        # The mark says that the next number follows at once.
        follows = text[hit.end() + len(after) : hit.end() + len(after) + 1].isdigit()
        kind, used = purpose(before, after + ("\0" if follows else ""))
        near, key, end = before + " " + after, None, hit.end()
        if unit in ("mm", "um", "µm", "μm") or re.fullmatch(RATE_UNIT, unit):
            # Only a motion or a rate can belong to the heart or the lungs. After a distance the word is the next one's.
            end += used
        # Nothing nearer says it: then it is about what the radar itself is for.
        subject = "heart" if re.search(HEART, near) else "lung" if re.search(LUNG, near) else ""
        if hit["many"]:
            pass
        elif unit in ("ghz", "mhz"):
            # "2 GHz bandwidth" names the bandwidth, and "24 GHz, bandwidth 2 GHz" does not.
            scale = {"ghz": 1, "mhz": 1e-3, "khz": 1e-6, "hz": 1e-9}
            hertz = lambda found: float(found["number"].replace("−", "-")) * scale[found["unit"]]
            named = NAMED.match(text, hit.end())
            other = named and QUANTITY.match(text, named.end())
            # "24 GHz bandwidth 2 GHz" reads both ways. Nothing but the carrier is the larger of the two.
            # "24 GHz, BW=2 GHz" does not: the sign gives the word to the next number.
            if named and named["next"] or other and other["unit"] in scale and hertz(other) <= hertz(hit):
                named = None
            end = named.end() if named else hit.end()
            if named or re.search(OTHER, before):
                ignored.append(hit[0].strip())
                if named and not re.match(ENDS, text[named.end() :]):
                    doubtful.append((hertz(hit), hit[0].strip()))
                continue
            key, value = "ghz", value / (1 if unit == "ghz" else 1000)
        elif unit == "dbi":
            key = "antenna_dbi"
        elif unit == "db" and re.search(r"isolat|aislam", near):
            key = "isolation_db"
        elif unit in ("m²", "m2") and re.search(r"cross|section|secci", near):
            key = "rcs_m2"
        elif unit in ("mm", "um", "µm", "μm"):
            size = value / (1 if unit == "mm" else 1000)
            if kind == "other":
                pass
            elif not kind and re.search(CHEST, near):
                # The chest moves with both: the heart moves it less than a millimetre.
                key, value = "heart_mm" if size <= 1 else "lung_mm", size
                unsure.append(key)
            elif kind or subject:
                key, value = f"{kind or subject}_mm", size
        elif re.fullmatch(RATE_UNIT, unit):
            # Only the pulse has a limit here: a rate of breaths or the parts per million of a crystal have not.
            kind = kind or subject
            pulse = kind == "heart" or not kind and unit not in ("ppm", "rpm")
            if unit == "ppm" and not re.search(r"coraz|puls|latid|card[ií]ac", text):
                pulse = False
            if pulse and (re.search(ALLOWED, near) or hit["sign"]):
                key = "bpm_error"
        elif re.fullmatch(r"cm|m|met(?:er|re)s?|metros?", unit):
            key, value = "range_m", value / (100 if unit == "cm" else 1)
        if key and key not in said and key not in refused:
            asked(key, value)
        else:
            ignored.append(hit[0].strip())
    if doubtful and "ghz" not in said and "ghz" not in refused:
        # "24 GHz clock accuracy 2 ppm": no other number is the carrier, and the word went on to say something else.
        value, words = max(doubtful)
        ignored.remove(words)
        asked("ghz", value)
    return {
        "specs": specs,
        "said": said,
        "refused": refused,
        "unsure": [key for key in unsure if key in said],
        "ignored": ignored,
        "who": "infant" if re.search(rf"\b(?:{INFANT})\b", text) else "adult",
    }


def checked(raw):
    """Numbers edited in the page, inside the range where this arithmetic holds."""
    specs = {}
    for key, label, unit, _, low, high, _ in SPECS:
        value = raw.get(key) if isinstance(raw, dict) else None
        if type(value) not in (int, float) or not low <= value <= high:
            raise ValueError(f"{label}: use a number from {low:g} to {high:g} {unit}.")
        specs[key] = float(value)
    return specs


def limits():
    """Every block's limits as one flat table, the numbers the system must work with."""
    return {
        f"{block}.{key}": value
        for block, _, _, _, rows in BLOCKS
        for key, _, _, _, value in rows
    }


def asked_of(block, ghz):
    """The limits of one block at one frequency."""
    rows, own = next(b[4] for b in BLOCKS if b[0] == block), OTHER_LIMITS.get(rf.select(block, ghz), {})
    return tuple((metric, label, unit, kind, own.get(metric, limit)) for metric, label, unit, kind, limit in rows)


def db(ratio):
    return 10 * math.log10(ratio)


def budget(specs, values):
    """Levels along the path, in dBm and in radians at the receiver."""
    wave = LIGHT / (specs["ghz"] * 1e9)
    sent = values["pa.pout_dbm"]
    echo = (
        sent
        + 2 * specs["antenna_dbi"]
        + db(wave**2 * specs["rcs_m2"] / ((4 * math.pi) ** 3 * specs["range_m"] ** 4))
    )
    lin = lambda x: 10 ** (x / 10)
    gain = lin(values["lna.s21_db"])
    # Noise added after the low-noise amplifier, referred to its input.
    loss = lin(values["mixer.loss_db"])
    later = (loss * lin(values["baseband.bb_nf_db"]) - 1) / gain
    # The same at 1 Hz, in hertz of white noise: the slow noise of the mixers, then that of the amplifiers.
    slow = loss * (values["mixer.corner_khz"] * 1e3 + lin(values["baseband.bb_nf1_db"]) - 1) / gain
    factor = lin(values["lna.nf_db"]) + later
    leak = sent - specs["isolation_db"]
    heart = 4 * math.pi * (specs["heart_mm"] / 2000) / wave
    return {
        "wave_mm": wave * 1000,
        "echo_dbm": echo,
        "leak_dbm": leak,
        "nf_db": db(factor),
        "noise_dbm_hz": -173.98 + db(factor),
        "heart_rad": heart,
        "lung_rad": 4 * math.pi * (specs["lung_mm"] / 2000) / wave,
        "white": lin(-173.98 + db(factor) - echo),
        "flicker": lin(-173.98 - echo) * slow,
    }


def phase_noise(f, specs, values, level):
    """One-sided phase noise density at the output, in rad² per hertz at f hertz."""
    delay = 2 * specs["range_m"] / LIGHT
    # Below 100 kHz the oscillator follows the steepest slope, 30 dB per decade.
    side = 10 ** (values["vco.noise_dbc"] / 10) * (1e5 / f) ** 3
    # The echo carries the oscillator's own recent phase, so almost all of it cancels.
    left = 2 * side * 4 * math.sin(math.pi * f * delay) ** 2
    return {
        "receiver": level["white"],
        "flicker": level["flicker"] / f,
        "oscillator": left,
    }


def heart_margin(specs, values):
    """Signal to noise ratio of the heartbeat near 1 Hz over ten seconds, and who makes the noise."""
    level = budget(specs, values)
    parts = {
        k: v * 0.1 for k, v in phase_noise(1.0, specs, values, level).items()
    }  # ten seconds resolve a tenth of a hertz
    noise = sum(parts.values())
    return {
        "snr_db": db(level["heart_rad"] ** 2 / 2 / noise),
        "share": {k: v / noise for k, v in parts.items()},
    }


def working(specs, values):
    """The same arithmetic with its numbers written in, so that anyone can repeat it by hand."""
    level = budget(specs, values)
    sides = phase_noise(1.0, specs, values, level)
    sent, wave = values["pa.pout_dbm"], level["wave_mm"]
    margin = heart_margin(specs, values)["snr_db"]
    return [
        ("Wavelength", f"λ = c / f = {wave:.4g} mm"),
        (
            "Echo at the antenna",
            f"P + 2G + 10·log₁₀(λ²·σ / ((4π)³·R⁴)) = {sent:.4g} + 2 × {specs['antenna_dbi']:.4g} + "
            f"10·log₁₀(({wave / 1000:.4g})² × {specs['rcs_m2']:.4g} / ((4π)³ × {specs['range_m']:.4g}⁴)) = {level['echo_dbm']:.4g} dBm",
        ),
        (
            "Heartbeat turns the phase by",
            f"± 720° × (d / 2) / λ = ± 720° × {specs['heart_mm'] / 2:.4g} mm / {wave:.4g} mm = ± {math.degrees(level['heart_rad']):.4g}°",
        ),
        (
            "Receiver noise figure",
            f"10·log₁₀(F₁ + (L·F₂ − 1) / G₁) = {level['nf_db']:.4g} dB",
        ),
        (
            "Phase noise at 1 Hz",
            "S = kTF/echo + flicker + 2·L(1 Hz)·4·sin²(π·1 Hz·2R/c) = "
            + " + ".join(f"{sides[k]:.3g}" for k in ("receiver", "flicker", "oscillator"))
            + f" = {sum(sides.values()):.3g} rad²/Hz",
        ),
        (
            "Heartbeat above the noise",
            f"10·log₁₀((φ² / 2) / (S × 0.1 Hz)) = {margin:.4g} dB, φ = {level['heart_rad']:.4g} rad",
        ),
    ]


SOURCES = (
    ("Range correlation and the receiver with two channels", "Droitcour and others, IEEE Trans. Microwave Theory and Techniques 52(3), 2004"),
    ("Chest motion", "Li, Lubecke, Boric-Lubecke and Lin, IEEE Trans. Microwave Theory and Techniques 61(5), 2013"),
)  # fmt: skip


def fft(x):
    n = len(x)
    if n == 1:
        return x
    even, odd = fft(x[::2]), fft(x[1::2])
    turn = [cmath.exp(-2j * math.pi * k / n) * odd[k] for k in range(n // 2)]
    return [a + b for a, b in zip(even, turn)] + [a - b for a, b in zip(even, turn)]


def coloured(rng, density):
    """Random samples whose one-sided power density follows density(f)."""
    spectrum = [0j] * POINTS
    for k in range(1, POINTS // 2):
        size = math.sqrt(density(k * RATE / POINTS) * RATE / POINTS / 2) / math.sqrt(2)
        spectrum[k] = complex(rng.gauss(0, 1), rng.gauss(0, 1)) * size
        spectrum[POINTS - k] = spectrum[k].conjugate()
    return [v.real for v in fft(spectrum)]


def beats(rng, per_second, wander):
    """Phase of an irregular rhythm at every sample, in cycles."""
    out, cycle, step = [], rng.random(), 0.0
    for _ in range(POINTS):
        out.append(cycle)
        before = int(cycle)
        cycle += per_second * (1 + step) / RATE
        if int(cycle) != before:
            step = rng.gauss(0, wander)
    return out


def chest(rng, specs, who="adult"):
    """One person: rates, and the chest position in millimetres."""
    breath, pulse = rng.uniform(*PERSONS[who]["breath"]), rng.uniform(*PERSONS[who]["pulse"])
    lung = specs["lung_mm"] * rng.uniform(0.7, 1.4)
    heart = specs["heart_mm"] * rng.uniform(0.7, 1.4)
    breathing, beating = beats(rng, breath, 0.05), beats(rng, pulse, 0.03)
    rise, fall = 0.4, 0.15

    def lungs(cycle):
        # A parabola while air goes in and an exponential while it goes out.
        at = cycle % 1
        if at < rise:
            return at * (2 * rise - at) / rise**2
        end = math.exp(-(1 - rise) / fall)
        return (math.exp(-(at - rise) / fall) - end) / (1 - end)

    def beat(cycle):
        turn = math.tau * cycle
        return (math.sin(turn) + 0.4 * math.sin(2 * turn + 0.6)) / 2

    place = [lung * lungs(b) + heart * beat(h) for b, h in zip(breathing, beating)]
    seconds = (POINTS - 1) / RATE
    return {
        "breath": (breathing[-1] - breathing[0]) / seconds * 60,
        "pulse": (beating[-1] - beating[0]) / seconds * 60,
        "place": place,
    }


def solve(rows, right):
    """Gaussian elimination for the small systems below."""
    n = len(right)
    m = [[*row, r] for row, r in zip(rows, right)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[p] = m[p], m[i]
        if not m[i][i]:
            raise ValueError("The simulated signal could not be read.")
        for r in range(i + 1, n):
            k = m[r][i] / m[i][i]
            for c in range(i, n + 1):
                m[r][c] -= k * m[i][c]
    out = [0.0] * n
    for i in reversed(range(n)):
        out[i] = (m[i][n] - sum(m[i][c] * out[c] for c in range(i + 1, n))) / m[i][i]
    return out


def centre(i, q):
    """Centre of the circle that the two channels draw, by least squares."""
    # A channel that never moves draws no circle. Rounding could still give one, and with it a false pulse.
    if min(i) == max(i) or min(q) == max(q):
        raise ValueError("The simulated signal could not be read.")
    # The sums nearly cancel. Python 3.11 rounds a plain sum at every step, later versions do not.
    total = math.fsum
    n, si, sq = len(i), total(i), total(q)
    r = [a * a + b * b for a, b in zip(i, q)]
    rows = [
        [total(a * a for a in i), total(a * b for a, b in zip(i, q)), si],
        [total(a * b for a, b in zip(i, q)), total(b * b for b in q), sq],
        [si, sq, n],
    ]
    right = [total(a * c for a, c in zip(i, r)), total(b * c for b, c in zip(q, r)), total(r)]
    x, y, _ = solve(rows, right)
    return x / 2, y / 2


def receive(rng, specs, values, level, place):
    """The two channels as the converters give them, with every noise and error of the chain."""
    wave = level["wave_mm"]
    start = rng.uniform(0, math.tau)
    echo, leak = 1.0, 10 ** ((level["leak_dbm"] - level["echo_dbm"]) / 20)
    angle = rng.uniform(0, math.tau)
    density = lambda f: sum(phase_noise(f, specs, values, level).values())
    jitter = coloured(rng, density)
    # Additive noise moves the echo along its circle and across it alike.
    across = coloured(rng, lambda f: level["white"] + level["flicker"] / f)
    i, q = [], []
    tilt, uneven = math.radians(2), 1.05  # mismatch between the two channels
    step = 2 * (leak + echo) / 2 ** values["adc.bits"]
    for x, p, a in zip(place, jitter, across):
        turn = 4 * math.pi * x / wave + start + p
        one = leak * math.cos(angle) + (echo + a) * math.cos(turn)
        two = leak * math.sin(angle) + (echo + a) * math.sin(turn + tilt) * uneven
        i.append(round(one / step) * step)
        q.append(round(two / step) * step)
    return i, q


def unwrapped(i, q):
    x, y = centre(i, q)
    out, last, turns = [], None, 0
    for a, b in zip(i, q):
        now = math.atan2(b - y, a - x)
        if last is not None:
            turns -= round((now - last) / math.tau)
        last = now
        out.append(now + math.tau * turns)
    return out


def spectrum(x):
    middle = sum(x) / len(x)
    shaped = [
        (v - middle) * (0.5 - 0.5 * math.cos(math.tau * k / len(x)))
        for k, v in enumerate(x)
    ]
    return [abs(v) for v in fft([complex(v) for v in shaped])[: POINTS // 2]]


def peak(size, low, high, score=None):
    """Frequency of the strongest line between two frequencies, read between the bins."""
    bin_ = RATE / POINTS
    first, last = math.ceil(low / bin_), math.floor(high / bin_)
    k = max(range(first, last + 1), key=score or (lambda n: size[n]))
    a, b, c = (math.log(size[n] + 1e-30) for n in (k - 1, k, k + 1))
    curve = a - 2 * b + c
    return (k + (0.5 * (a - c) / curve if curve else 0)) * bin_


def rates(phase, who="adult"):
    """Breathing and heart rate per minute from the phase alone, looked for where this person's rates can be."""
    size = spectrum(phase)
    breath = peak(size, *PERSONS[who]["seek_breath"])
    # Speed instead of position: it weakens the slow breathing lines and keeps the beat.
    fast = spectrum([b - a for a, b in zip(phase, phase[1:])] + [0.0])
    bin_ = RATE / POINTS

    def score(k):
        # A beat also shows at twice its rate. Lines that sit on a multiple of the
        # breathing rate count less, because breathing alone puts energy there.
        def line(n):
            turns = n * bin_ / breath
            return fast[n] * (0.4 + 0.6 * min(1, abs(turns - round(turns)) / 0.25))

        return line(k) + 0.5 * max(line(2 * k + d) for d in (-1, 0, 1))

    return breath * 60, peak(fast, *PERSONS[who]["seek_pulse"], score) * 60, size, fast


def simulate(specs, values, people=None, seed=1, who="adult"):
    """People in front of the radar. Says for how many the rates come out right."""
    slow, quick = (slice(*PERSONS[who][k]) for k in ("slow", "fast"))
    level = budget(specs, values)
    people = people or PEOPLE
    rows, shown = [], None
    for n in range(people):
        rng = random.Random(f"{seed}-{n}")
        person = chest(rng, specs, who)
        channels = receive(rng, specs, values, level, person["place"])
        try:
            phase = unwrapped(*channels)
        except ValueError:
            # The converter returned a flat line. The radar lost this person, which is a result.
            rows.append(
                {
                    "pulse": person["pulse"],
                    "pulse_read": None,
                    "breath": person["breath"],
                    "breath_read": None,
                }
            )
            continue
        breath, pulse, size, fast = rates(phase, who)
        rows.append(
            {
                "pulse": person["pulse"],
                "pulse_read": pulse,
                "breath": person["breath"],
                "breath_read": breath,
            }
        )
        if shown is None:
            scale = level["wave_mm"] / (4 * math.pi)
            low = min(phase)
            shown = {
                "person": n,
                "seconds": [k / RATE for k in range(0, 1000, 4)],
                "chest_mm": [round((v - low) * scale, 4) for v in phase[:1000:4]],
                "per_minute": [round(k * RATE / POINTS * 60, 2) for k in range(4, 124)],
                "slow": [round(v / max(size[slow]), 4) for v in size[4:124]],
                "fast": [round(v / max(fast[quick]), 4) for v in fast[4:124]],
            }
    read = [r for r in rows if r["pulse_read"] is not None]
    good = sum(abs(r["pulse"] - r["pulse_read"]) <= specs["bpm_error"] for r in read)
    calm = sum(abs(r["breath"] - r["breath_read"]) <= 2 for r in read)
    return {
        "people": people,
        "pulse_right": good,
        "breath_right": calm,
        "lost": people - len(read),
        "rows": rows,
        "example": shown,
    }


def in_band(ghz):
    """Whether some block has a transistor test at this frequency."""
    return any(available(key, ghz) for key in ("lna", "pa", "vco", "mixer"))


def bench_for(block, ghz):
    if block in SLOW:
        return block
    if block == "vco":
        return block if any(lo <= ghz <= hi for lo, hi in VCO_BANDS) else ""
    if block == "mixer":
        return block if ghz in mixer.CARRIERS else ""
    if block == "pa" and ghz not in POWER_GHZ:
        return ""
    name = rf.select(block, ghz)
    return name if name in INSTALLED else ""


def available(block, ghz):
    return bool(bench_for(block, ghz))


def starting_specs():
    """Prefer a carrier with a test for every RF block. Keep explicit and saved choices."""
    full = [f for f in BANDS if all(available(k, f) for k in ("vco", "mixer", "lna", "pa"))]
    if not full:
        return SPECS
    names = ", ".join(f"{f:g} GHz" for f in full)
    key, label, unit, _, low, high, _ = SPECS[0]
    frequency = (key, label, unit, full[0], low, high, f"Transistor tests for all four RF blocks are available at {names}.")
    return (frequency, *SPECS[1:])


def recommended(project, design, block, linked, ghz):
    """The version that the page of one design calls the best at this frequency, or None when none was tested."""
    from harness import story, studio

    try:
        told = story.of(
            studio.workspace((project, design)),
            studio.tasks().get,
            {"designs": linked, "specs": {"ghz": ghz}},
            design,
            kind=bench_for(block, ghz),
            target=ghz,
            live=False,
        )
    except (OSError, ValueError, KeyError):
        return None
    if not told or told["bench"] != bench_for(block, ghz):
        return None
    remade = told.get("remade")
    if remade and remade["leads"]:
        # A model changed the circuit and its version leads: the plan uses it once it meets every limit.
        if told["state"] != "reached":
            return {"usable": False}
        return {"readings": dict(remade["readings"]), "version": None, "circuit": told["circuit"], "run": remade["job"], "option": "model", "usable": True}
    if not told["best"]:
        # Tested, and nothing holds for the circuit and limits in use. Older versions do not stand in for it.
        return {"usable": False}
    best = told["best"]
    readings = dict(best["readings"])
    if block == "vco":
        readings |= {"Minimum (GHz)": readings["low_ghz"], "Maximum (GHz)": readings["high_ghz"]}
    return {
        "readings": readings,
        "version": best["values"],
        "circuit": told["circuit"],
        "run": best["report"],
        "option": "study" if best["manual"] else best["option"],
        # The mixer is used with the numbers it has. The others must pass their own test first.
        "usable": block == "mixer" or best["passed"],
    }


def measured(project, ghz, linked=None):
    """The tested design of each block: the one linked to the plan, then the project's newest, then an example.

    Of one design, the version that its own page calls the best is used, with the numbers of that page.
    """
    from harness import systems

    found = {}
    linked = linked or {}
    benches = {bench_for(key, ghz): key for key, _, bench, _, _ in BLOCKS if bench}
    for source in (project, ""):
        # The sort keeps the order of the library and puts the plan's own designs first.
        own, told = set(linked.values()) if source else set(), {}
        entries = sorted(systems.library(source).values(), key=lambda e: e["block"] not in own)
        for entry in entries:
            block, design = benches.get(entry["bench"]), entry["block"]
            if not entry["bench"] or not block or block in found or not available(block, ghz):
                continue
            if source and (design, block) not in told:
                told[design, block] = recommended(source, design, block, linked, ghz)
            have = told.get((design, block))
            if not have or not have["usable"]:
                # A design that misses its limits now has no version to use, unless one was built and checked.
                allowed = ("Verified build",) if have else ("Passed", "Verified build")
                if entry["status"] not in allowed or not entry.get("readings"):
                    continue
                have = {
                    "readings": entry["readings"],
                    "version": entry.get("values"),
                    "run": entry.get("id"),
                    "option": entry.get("kind"),
                }
            readings = have["readings"]
            if block in STUDIED and not have.get("usable"):
                # Only a study read by its own page, at this carrier, can supply these numbers.
                continue
            found[block] = {
                "name": entry["name"],
                "example": not source,
                "block": design,
                "version": have["version"] if source else None,
                "run": have["run"],
                "option": have["option"],
                "circuit": have.get("circuit", ""),
                "readings": readings,
                "changed": have["option"] == "model",
            }
    return found


def stricter(bench, rows):
    """The limits of a fixed test that ask for more than the plan does, by metric."""
    if bench not in cli.RF_TASKS:
        return {}
    found = {}
    for rule in cli.load_task(bench)["constraints"]:
        for metric, _, _, kind, limit in rows:
            if rule["metric"] == metric and kind in rule and (rule[kind] > limit if kind == "min" else rule[kind] < limit):
                found[metric] = rule[kind]
    return found


def view(project, plan):
    """Everything the page shows, worked out again from the saved numbers."""
    specs, known = plan["specs"], measured(project, plan["specs"]["ghz"], plan["designs"])
    who = plan.get("who", "adult")
    values = limits()
    used = dict(values)
    blocks = []
    for key, title, bench, role, _ in BLOCKS:
        have, rows = known.get(key), asked_of(key, specs["ghz"])
        strict = stricter(bench_for(key, specs["ghz"]), rows)
        table = []
        for metric, label, unit, kind, limit in rows:
            value = have["readings"].get(metric) if have else None
            if value is not None:
                used[f"{key}.{metric}"] = value
            table.append(
                {
                    "label": label,
                    "unit": unit,
                    "kind": kind,
                    "limit": limit,
                    # The fixed test can ask for more than the plan needs.
                    "test_limit": strict.get(metric),
                    "measured": value,
                    "met": None if value is None else value >= limit if kind == "min" else value <= limit,
                }
            )  # fmt: skip
        blocks.append(
            {
                "key": key,
                "name": title,
                "bench": bench_for(key, specs["ghz"]),
                "role": role,
                "rows": table,
                "source": have and {k: have[k] for k in ("name", "example", "block", "version", "changed")},
                "tunes": [have["readings"][f"{k} (GHz)"] for k in ("Minimum", "Maximum")]
                if have and key == "vco"
                else None,
                "design": plan["designs"].get(key, ""),
            }
        )  # fmt: skip
    bands = []
    for ghz in sorted({*(b for b in BANDS if abs(b - specs["ghz"]) > 0.02 * b), specs["ghz"]}):
        other = {**specs, "ghz": ghz}
        level = budget(other, values)
        bands.append(
            {
                "ghz": ghz,
                "echo_dbm": level["echo_dbm"],
                "heart_deg": math.degrees(level["heart_rad"]),
                "margin_db": heart_margin(other, values)["snr_db"],
                "tested": in_band(ghz),
                "tone": ghz in POWER_GHZ,
                "tests": [key for key in ("lna", "pa", "vco", "mixer") if available(key, ghz)],
            }
        )
    # Plans saved before a person could be chosen keep the digest of their test.
    digest = context.digest([specs, used] + ([who] if who != "adult" else []))
    if project:
        from harness import projects, studio

        saved = projects.read(studio.workspace(project))["blocks"]
        for block in blocks:
            if old_sketch(plan, block["key"], saved):
                block["design"] = ""
            ghz = made_for(plan, block["key"], saved) if block["design"] else None
            # A design started for another frequency is kept, and a new one can be opened beside it.
            block["other_ghz"] = ghz if ghz and ghz != specs["ghz"] else None
    test = plan.get("test")
    sources = {
        key: {row[0]: source_of(known.get(key), row[0]) for row in rows}
        for key, _, _, _, rows in BLOCKS
    }
    return {
        "goal": plan["goal"],
        "ignored": plan.get("ignored", []),
        "specs": [
            dict(zip(("key", "label", "unit", "start", "low", "high", "why"), row))
            | {
                "value": specs[row[0]],
                "said": row[0] in plan["said"],
                "unsure": row[0] in plan.get("unsure", []),
                "refused": plan.get("refused", {}).get(row[0]),
                # A number measured on adults that nobody changed, in a plan for a baby.
                "grown": who == "infant" and row[0] in GROWN and specs[row[0]] == row[3] and row[0] not in plan["said"],
            }
            for row in starting_specs()
        ],
        "who": who,
        "who_said": bool(plan.get("who_said")),
        "persons": [
            {"key": key, **{name: [round(60 * v) for v in person[name]] for name in ("breath", "pulse")}}
            for key, person in PERSONS.items()
        ],
        "levels": budget(specs, used),
        "margin": heart_margin(specs, used),
        "bands": bands,
        "working": [{"name": name, "line": line} for name, line in working(specs, values)],
        "sources_read": [{"name": name, "line": line} for name, line in SOURCES],
        "blocks": blocks,
        "links": LINKS,
        "test": test,
        "stale": bool(test) and (test["digest"] != digest or replaced(test, sources)),
        "digest": digest,
        "used": used,
        "sources": sources,
    }


def source_of(have, metric):
    """Where one number of the test came from, to be kept with its result."""
    if not have or metric not in have["readings"]:
        return {"from": "limit"}
    kept = {k: have[k] for k in ("name", "block", "version", "run", "option", "circuit")}
    return {"from": "example" if have["example"] else "project", **kept}


def replaced(test, sources):
    """Whether a block now uses another version than this test did, also when its numbers are the same."""
    which = lambda s: (s.get("block"), s.get("version") or s.get("run"), s.get("circuit"))
    return any(
        # A test saved by an earlier release may only say whether a number was measured.
        "from" in old
        and old["from"] != sources[block][metric]["from"]
        or "run" in old
        and which(old) != which(sources[block][metric])
        for block, rows in test.get("sources", {}).items()
        for metric, old in rows.items()
    )


def demands(base, block, task):
    """Limits of the plan that the fixed test of this block can check and does not hold already."""
    path = base / "plan.json"
    if path.is_symlink() or not path.is_file():
        return []
    plan = json.loads(path.read_text())
    key = next((k for k, v in plan.get("designs", {}).items() if v == block), None)
    row = next((b for b in BLOCKS if b[0] == key and bench_for(key, plan["specs"]["ghz"]) == task["name"]), None)
    if not row:
        return []
    held = {}
    for rule in task["constraints"]:
        for bound in ("min", "max"):
            if bound in rule:
                pick = max if bound == "min" else min
                old = held.get((rule["metric"], bound), rule[bound])
                held[rule["metric"], bound] = pick(old, rule[bound])
    tighter = {"min": lambda a, b: a > b, "max": lambda a, b: a < b}
    return [
        {"metric": metric, "bound": bound, "value": limit}
        for metric, _, _, bound, limit in asked_of(key, plan["specs"]["ghz"])
        if (metric, bound) not in held or tighter[bound](limit, held[metric, bound])
    ]


def brief(block, specs, lang="en"):
    """The request of one block, with the limits that the plan gave it, in the language of the page."""
    _, title, _, role, _ = next(b for b in BLOCKS if b[0] == block)
    rows = asked_of(block, specs["ghz"])
    say = lambda text: i18n.say(text, lang)  # noqa: E731
    small = lambda text: text if text[1:2].isupper() or text[1:2] == " " else text[0].lower() + text[1:]  # noqa: E731
    spanish = lang == "es"
    names = {
        "vco": ("LC VCO", "un LC VCO"),
        "pa": ("power amplifier", "un amplificador de potencia (PA)"),
        "lna": ("LNA", "un amplificador de bajo ruido (LNA)"),
    }
    sign = {"min": ("at least", "al menos"), "max": ("at most", "como máximo")}
    wants = ", ".join(
        f"{small(say(label))} {sign[kind][spanish]} {limit:g} {unit}".strip()
        for _, label, unit, kind, limit in rows
    )
    slow = block in SLOW
    # The request names the circuit that the local test simulates.
    test = {"adc": (" The local test is a dual-slope converter.", " La prueba local es un convertidor de doble rampa.")}.get(block, ("", ""))
    if spanish:
        what = (
            f"Diseña {names[block][1]} de {specs['ghz']:g} GHz."
            if block in names
            else f"Diseña los {small(say(title))} de un radar de {specs['ghz']:g} GHz."
        )
        motion = " Aquí la señal es el movimiento del pecho, de 0.1 a 10 Hz." if slow else ""
        return f"{what} {say(role)}{motion}{test[1]} Límites del plan del sistema: {wants}."
    what = (
        f"Design a {specs['ghz']:g} GHz {names[block][0]}."
        if block in names
        else f"Design the {small(title)} of a {specs['ghz']:g} GHz radar."
    )
    motion = " The signal here is the motion of the chest, from 0.1 to 10 Hz." if slow else ""
    return f"{what} {role}{motion}{test[0]} Limits from the system plan: {wants}."


def elsewhere(project, plan):
    """Designs of other projects that pass the test of a block at this frequency, the newest versions first."""
    from harness import projects, studio

    ghz, found = plan["specs"]["ghz"], []
    benches = {bench_for(key, ghz): key for key, _, bench, _, _ in BLOCKS if bench and bench_for(key, ghz)}
    for other in projects.catalog(studio.HOME)["items"]:
        if other["name"] == project:
            continue
        for item in projects.read(studio.workspace(other["name"]))["blocks"]:
            key = benches.get(item["bench"] or item.get("choice") or item["suggested"])
            have = key and recommended(other["name"], item["id"], key, {}, ghz)
            if not have or not have["usable"] or not have.get("version"):
                continue
            rows = [
                {"label": label, "unit": unit, "value": have["readings"][metric]}
                for metric, label, unit, _, _ in asked_of(key, ghz)
                if have["readings"].get(metric) is not None
            ]
            # An oscillator is known by the range it tunes over, also before its noise was read at this carrier.
            tunes = [have["readings"][f"{k} (GHz)"] for k in ("Minimum", "Maximum")] if key == "vco" else None
            open_rows = [label for metric, label, _, _, _ in asked_of(key, ghz) if have["readings"].get(metric) is None]
            found.append(
                {"block": key, "project": other["name"], "title": other["title"], "id": item["id"], "name": item["name"], "rows": rows, "tunes": tunes, "open": open_rows}
            )  # fmt: skip
    return found


def take(project, base, plan, req):
    """Copy a tested design of another project into this one, with all its results, and use it for a block."""
    from harness import projects, studio

    item = next((i for i in elsewhere(project, plan) if all(i[k] == req.get(v) for k, v in (("block", "block"), ("project", "from"), ("id", "id")))), None)
    if not item:
        raise ValueError("That design no longer passes at this frequency. Open the plan again.")
    source = studio.workspace((item["project"], item["id"]))
    there = projects.block(projects.read(studio.workspace(item["project"])), item["id"])
    meta = projects.read(base)
    if not any(b["id"] == item["id"] for b in meta["blocks"]):
        if (base / "blocks").is_symlink() or (base / "blocks" / item["id"]).exists():
            raise ValueError("This project had this design and deleted it. Bring it back from the overview of the project.")
        shutil.copytree(source, base / "blocks" / item["id"], symlinks=True)
        used = {b["name"].casefold() for b in meta["blocks"]}
        title = next(t for t in itertools.chain([there["name"]], (f"{there['name'][:90]} {i}" for i in itertools.count(2))) if t.casefold() not in used)
        meta["blocks"].append({**there, "name": title, "parent": "", "expanded": False})
        context.save(base / "workspace.json", json.dumps(meta))
    plan["designs"][item["block"]] = item["id"]
    plan.setdefault("made", {})[item["block"]] = plan["specs"]["ghz"]


def old_sketch(plan, block, blocks):
    """Offer the new test beside a sketch saved before that carrier was supported."""
    ghz = plan["specs"]["ghz"]
    return bench_for(block, ghz) and any(
        item["id"] == plan["designs"].get(block)
        and item.get("choice") == "concept"
        and not item["bench"]
        and made_for(plan, block, blocks) == ghz
        for item in blocks
    )


def made_for(plan, block, blocks):
    """The frequency that the design of a block was started for. Older plans only say it in the brief."""
    if block in plan.get("made", {}):
        return plan["made"][block]
    item = next((b for b in blocks if b["id"] == plan["designs"].get(block)), None)
    found = item and re.search(r"(\d+(?:\.\d+)?) GHz", item.get("brief", ""))
    return float(found[1]) if found else None


def api(project, base, req):
    op = req["op"]
    if op == "plan-hint":
        text = req.get("text")
        return isinstance(text, str) and bool(understand(text[:8000]))
    if not project:
        raise ValueError("Open a private project to plan a system.")
    path = base / "plan.json"
    if path.is_symlink():
        raise ValueError("Invalid plan storage.")
    if op == "plan-make":
        goal = req.get("goal")
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 8000:
            raise ValueError("Enter a design goal of up to 8,000 characters.")
        context.check_text(goal)
        found = understand(goal)
        if not found:
            raise ValueError(
                "This request does not describe a radar that reads a body."
            )
        plan = {"kind": "radar", "goal": goal.strip(), "designs": {}, **found, "who_said": found["who"] != "adult"}
    elif path.is_file():
        plan = json.loads(path.read_text())
        # A plan saved before this check may hold a number too large for a page to read.
        plan["refused"] = {k: v for k, v in plan.get("refused", {}).items() if math.isfinite(v)}
        # An older reader missed "at one metre". What this one reads in the same request is from the request too.
        found = understand(plan["goal"]) or {"said": []}
        plan["said"] += [k for k in found["said"] if k not in plan["said"] and found["specs"][k] == plan["specs"][k]]
    else:
        return None
    if op == "plan-save":
        new = checked(req.get("specs"))
        plan["said"] = [k for k in plan["said"] if new[k] == plan["specs"][k]]
        plan["unsure"] = [k for k in plan.get("unsure", []) if k in plan["said"]]
        plan["refused"] = {
            k: v for k, v in plan.get("refused", {}).items() if new[k] == plan["specs"][k]
        }
        plan["specs"] = new
    elif op == "plan-who":
        if req.get("who") not in PERSONS:
            raise ValueError("Choose who the radar measures.")
        if req["who"] != plan.get("who", "adult"):
            plan["who"], plan["who_said"] = req["who"], False
    elif op == "plan-run":
        who = plan.get("who", "adult")
        now = view(project, plan)
        if req.get("digest") not in (None, now["digest"]):
            raise ValueError("The numbers of the plan changed. Check them and run the test again.")
        test = {
            "digest": now["digest"],
            "when": datetime.now().strftime("%Y%m%d-%H%M%S"),
            "ghz": plan["specs"]["ghz"],
            "sources": now["sources"],
            "bpm_error": plan["specs"]["bpm_error"],
            "who": who,
            "limits": simulate(plan["specs"], limits(), who=who),
            "used": simulate(plan["specs"], now["used"], who=who),
            # The same people with a receiver that adds nothing: what no block can fix.
            "ideal": simulate(plan["specs"], {**now["used"], **PERFECT}, who=who),
        }
        # A number or a design saved while the test ran stays. The test says which numbers it used.
        plan = {**json.loads(path.read_text()), "test": test}
    elif op == "plan-elsewhere":
        return elsewhere(project, plan)
    elif op == "plan-take":
        take(project, base, plan, req)
    elif op == "plan-block":
        from harness import projects, studio

        block = req.get("block")
        row = next((b for b in BLOCKS if b[0] == block), None)
        if row is None:
            raise ValueError("Choose a block of this plan.")
        text = brief(block, plan["specs"], "es" if req.get("lang") == "es" else "en")
        saved = projects.read(base)["blocks"]
        known = {b["id"] for b in saved}
        ghz = plan["specs"]["ghz"]
        old = plan["designs"].get(block) in known
        if not old or made_for(plan, block, saved) not in (None, ghz) or old_sketch(plan, block, saved):
            choice = bench_for(block, ghz) or "concept"
            plan["designs"][block] = projects.change(
                base,
                {
                    "op": "new-block",
                    "name": f"{row[1]} · {ghz:g} GHz" if old else row[1],
                    "brief": text,
                    "choice": choice,
                },
                studio.tasks(),
            )
            plan.setdefault("made", {})[block] = ghz
        context.save(path, json.dumps(plan, allow_nan=False))
        return {"block": plan["designs"][block], "prompt": text}
    elif op not in ("plan-make", "plan-read"):
        raise ValueError("Unknown plan operation.")
    if op != "plan-read":
        context.save(path, json.dumps(plan, allow_nan=False))
    return view(project, plan)
