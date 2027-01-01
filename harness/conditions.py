"""What a test holds fixed, next to what a request asks for.

A test measures a circuit in conditions of its own: a supply, a load, a set of temperatures.
"Op-amp for a 2 pF load" tested with 5 pF gives true numbers about another case. This module reads
the conditions in a request, says which ones the test does not use, and changes the few that a test
lets a request choose. No model reads the request.
"""

import math
import re
import tomllib

from harness import asks, projects, rf

NUMBER = r"(?<![\w.])(-?\d+(?:\.\d+)?)"
FARADS = {"ff": 1e-3, "pf": 1, "nf": 1e3, "uf": 1e6}
CORNERS = "5 process corners at 27 °C, typical parts at −40 and 125 °C"
LATER, AT_ONCE = "one clock after the input", "at once, without a clock"
CELLS = {"supply": (1.8, 1.8), "temperature": (25, 25), "process": "typical"}
SKY = {"supply": (1.8, 1.8), "temperature": (-40, 125), "process": CORNERS}
# What each test holds fixed. A pair is a range that it covers, and text is only shown.
FIXED = {
    "ota": {**SKY, "load_pf": 2},
    "ota5t": {**SKY, "load_pf": 1, "bias": "5 µA"},
    "miller": {**SKY, "load_pf": 5, "bias": "10 µA"},
    "ringosc": {**SKY, "load_pf": 0.02, "bias": "10 µA"},
    "comparator": {**SKY, "load_pf": 0.01, "clock": 200},
    "iref": {**SKY, "supply": (1.6, 2.0), "iout_ua": 5},
    "ldo": {"input": "1.8 V", "output": "1.2 V", "current": "10 mA", "load_pf": 470e3, "temperature": (-40, 125), "process": CORNERS},
    "mul16": {**CELLS, "words": "about 15,000 pairs of numbers"},
    "crc32": {**CELLS, "answer": LATER, "words": "6,015 clock cycles and one known answer"},
    "popcount32": {**CELLS, "answer": LATER, "words": "4,104 simulated words and all 2³² words at the mapped gates"},
    "wdm4": {"channels": "1542.5, 1547.5, 1552.5, 1557.5 nm", "spacing": 5},
    "mzi": {"pass_nm": 1550, "stop_nm": 1560},
}
for _name in rf.TASKS:
    FIXED[_name] = {
        "carrier": rf.edges(_name), "supply": (1.9, 2.1) if _name in rf.BIPOLAR else (1.2, 1.2), "ohms": 50,
        "temperature": (-40, 125 if _name == "spdt" else 85), "process": "3 process corners",
    }  # fmt: skip
# What a request can choose, with the smallest and the largest number the test can take.
CHOICE = {"ldo": {"load_pf": (10e3, 4.7e6)}, "miller": {"load_pf": (0.2, 50)}, "ota5t": {"load_pf": (0.1, 20)}, "iref": {"iout_ua": (2.5, 100)}}
LABELS = {
    "supply": "Supply", "input": "Input voltage", "output": "Output voltage", "current": "Load current, up to", "load_pf": "Load",
    "bias": "Bias current", "clock": "Clock", "iout_ua": "Output current", "carrier": "Frequency", "ohms": "Impedance",
    "channels": "Channels", "spacing": "Channel spacing", "pass_nm": "Wavelength that passes", "stop_nm": "Wavelength that is blocked",
    "temperature": "Temperature", "process": "Process", "answer": "Result", "words": "Tested with",
}  # fmt: skip


def number(value):
    return f"{value:.4g}".replace("-", "−")


def shown(key, value):
    """A condition as a person writes it."""
    if isinstance(value, str):
        return value
    low, high = value if isinstance(value, tuple) else (value, value)
    if key == "load_pf":
        size, unit = next(((v, u) for v, u in ((value / 1e6, "µF"), (value / 1e3, "nF"), (value, "pF")) if v >= (1 if u == "µF" else 0.1)), (value * 1e3, "fF"))
        return f"{number(size)} {unit}"
    unit = {"temperature": "°C", "clock": "MHz", "iout_ua": "µA", "carrier": "GHz", "ohms": "Ω",
            "spacing": "nm", "pass_nm": "nm", "stop_nm": "nm"}.get(key, "V")  # fmt: skip
    return (number(low) if low == high else f"{number(low)} to {number(high)}") + " " + unit


def _loads(words):
    """Load capacitors in pF. A capacitor inside the circuit is not its load."""
    found = []
    for hit in re.finditer(rf"{NUMBER} ?(ff|pf|nf|uf)\b", words):
        before, after = words[max(0, hit.start() - 28) : hit.start()], words[hit.end() : hit.end() + 28]
        inside = r"compensation|miller|coupling|input|parasitic|compensaci[oó]n|acoplo|entrada|par[aá]sit"
        if not re.search(rf"(?:{inside})[^,.;]*$", before) and not re.match(rf"(?: of| de)? ?(?:{inside})", after):
            found.append(float(hit[1]) * FARADS[hit[2]])
    return found


def _supplies(words):
    """Supply voltages. An output, a swing or a common mode is another voltage."""
    name = r"supply|supplies|vdd|rail|battery|alimentaci[oó]n|bater[ií]a"
    found = []
    for a, b in re.findall(rf"{NUMBER} ?v? (?:to|a|-) (\d+(?:\.\d+)?) ?v (?:{name})\b", words):
        found += [float(a), float(b)]
    for a, b in re.findall(rf"\b(?:{name})(?: voltage)?(?: range)?(?: of| from| at| de| a|:|=)? ?(\d+(?:\.\d+)?) ?v?(?: (?:to|a) (\d+(?:\.\d+)?))? ?v\b", words):
        found += [float(v) for v in (a, b) if v]
    found += [float(v) for v in re.findall(rf"{NUMBER} ?v (?:{name})\b", words)]
    other = r"(?! ?/| ?(?:in|out|output|input|common|swing|reference|step|de salida|de entrada|modo))"
    found += [float(v) for v in re.findall(rf"\b(?:powered (?:by|from|at)|runs? (?:from|at|on)|running (?:from|at|on)|works? at|alimentad[oa] (?:a|con)|funciona a) (\d+(?:\.\d+)?) ?v\b{other}", words)]
    return list(dict.fromkeys(found))


def _degrees(words):
    """Temperatures in °C. A phase margin is in degrees too, so the C has to be there."""
    unit = r" ?(?:[°º]|deg(?:rees)? ?|grados ?)?(?:c|celsius|cent[ií]grados)\b"
    half = r" ?(?:[°º]|deg(?:rees)?|grados)? ?(?:c\b)?"
    found = []
    for a, b in re.findall(rf"{NUMBER}{half} ?(?:to|a|y|and|-|\.\.) ?\+?(-?\d+(?:\.\d+)?){unit}", words):
        found += [float(a), float(b)]
    found += [float(v) for v in re.findall(rf"{NUMBER}{unit}", words)]
    return list(dict.fromkeys(found))


def _spacings(words):
    """Channel spacing in nm. A grid in GHz is the same thing near 1550 nm, where 100 GHz are 0.8 nm."""
    apart = r"spacing|spaced|grid|apart|separation|separaci[oó]n|separad[oa]s|espaciado|rejilla"
    found = [float(v) for v in re.findall(rf"{NUMBER} ?nm\b", words) if 0 < float(v) < 100]
    for a, b in re.findall(rf"{NUMBER} ?ghz (?:channel )?(?:{apart})|\b(?:{apart})(?: of| de)? (\d+(?:\.\d+)?) ?ghz\b", words):
        found.append(round(float(a or b) * 0.8 / 100, 3))
    return found


def _waves(words, key):
    """Wavelengths of an interferometer: the first one in a request passes unless the words say otherwise."""
    found = {}
    for hit in re.finditer(rf"{NUMBER} ?(?:nm)?\b", words):
        if 1400 <= float(hit[1]) <= 1700:
            before = words[max(0, hit.start() - 34) : hit.start()]
            stops = [m.start() for m in re.finditer(r"block|reject|stop|suppress|bloque|rechaz|suprim", before)]
            lets = [m.start() for m in re.finditer(r"pass|transmit|deja|transmite|pasa", before)]
            kind = "stop_nm" if max(stops, default=-1) > max(lets, default=-1) else "pass_nm" if lets or not found else "stop_nm"
            found.setdefault(kind, float(hit[1]))
    return [found[key]] if key in found else []


def wanted(bench, text):
    """The conditions that a request names, by the key of the condition in its test."""
    words, held = asks.plain(asks.own(text)), FIXED.get(bench, {})

    def last(read):
        """Each request is a line of its own. The newest one that names a range replaces the ranges before it."""
        return next((found for line in reversed(asks.own(text).splitlines()) if (found := read(line))), [])

    read = {
        "load_pf": lambda: _loads(words),
        "supply": lambda: last(lambda line: _supplies(asks.plain(line))),
        "temperature": lambda: last(lambda line: _degrees(asks.plain(line))),
        "spacing": lambda: _spacings(words),
        "pass_nm": lambda: _waves(words, "pass_nm"),
        "stop_nm": lambda: _waves(words, "stop_nm"),
        "carrier": lambda: last(lambda line: projects.carriers(bench, projects.normalized(line))),
        "ohms": lambda: [float(v) * (1e3 if k else 1) for v, k in re.findall(rf"{NUMBER} ?(k?)(?:ohms?|ω|Ω|ohmios?)(?!\w)", words)],
        "answer": lambda: [AT_ONCE] if re.search(r"\b(?:purely |fully )?(?:combinational|combinatorial|combinacional|asynchronous|as[ií]ncron[oa])\b|(?:without|no|sin) (?:an? |un )?(?:clock|reloj)\b", words) else [],
        "clock": lambda: [r["value"] for r in asks.read(text) if r["kind"] == "frequency" and r["topic"] in ("", "clock")],
        "iout_ua": lambda: [r["value"] for r in asks.read(text) if r["kind"] == "current" and r["topic"] != "quiescent"],
    }
    return {key: values for key in held if key in read and (values := read[key]())}


def settings(config):
    """What one test was told to use: the choices in its task file and the wavelengths of an interferometer."""
    if isinstance(config, str):
        config = tomllib.loads(config)
    return {**(config.get("test") or {}), **{k: v for k, v in (config.get("optical") or {}).items() if k != "tolerance_nm"}}


def chosen(bench, text):
    """What a request chooses among the conditions that its test can change. The last word counts."""
    found, can = wanted(bench, text), CHOICE.get(bench, {})
    return {key: found[key][-1] for key, (low, high) in can.items() if key in found and low <= found[key][-1] <= high}


def rows(bench, text="", used=None):
    """Every condition of a test, with what the request asks instead. used says what a run chose."""
    found, held = wanted(bench, text), {**FIXED.get(bench, {}), **(used or {})}
    listed = []
    for key, value in held.items():
        if key not in LABELS:
            continue
        # The last number of a sentence about a load or a current is the one that stands. Ranges need every number.
        asked = found.get(key, [])
        asked = asked[-1:] if not isinstance(value, tuple) else sorted({min(asked), max(asked)}) if asked else []
        low, high = value if isinstance(value, tuple) else (value, value)
        near = 0.1 if key.endswith("_nm") else 0.02 * abs(high) if isinstance(value, (int, float)) or key == "supply" else 0
        if key == "clock":
            low = 0  # A comparator that decides at 200 MHz also decides at a slower clock.
        row = {"key": key, "label": LABELS[key], "tested": shown(key, value), "asked": "", "same": True}
        if asked:
            pair = (asked[0], asked[-1]) if isinstance(value, tuple) else asked[0]
            row |= {"asked": shown(key, pair), "same": asked == [value] if isinstance(value, str) else all(low - near <= v <= high + near for v in asked)}
        if key in CHOICE.get(bench, {}):
            row["range"] = [shown(key, v) for v in CHOICE[bench][key]]
        listed.append(row)
    return listed


def differences(bench, text, used=None):
    """Only the conditions that the test does not hold as the request asks."""
    return [r for r in rows(bench, text, used) if not r["same"]]


def apply(bench, text, config):
    """The task file with the conditions that a request chooses, and the limits that go with them."""
    for key, value in chosen(bench, text).items():
        start = settings(config).get(key)
        if start is None or value == start:
            continue
        config = re.sub(rf"(?m)^{key} = [^\n#]+?(?=\s*(?:#|$))", f"{key} = {value:g}", config, count=1)
        if key == "iout_ua":
            # The output may be 20 percent off, as in the test as it comes, and each branch costs its share of power.
            config = _limit(config, key, min=0.8 * value, max=1.2 * value)
            power = next(c["max"] for c in tomllib.loads(config)["constraints"] if c["metric"] == "power_uw")
            config = _limit(config, "power_uw", max=max(power, power * (2 + value / start) / 3))
    return config


def _limit(config, metric, **bounds):
    body = "".join(f"{k} = {v:.6g}\n" for k, v in bounds.items())
    return re.sub(rf'(?m)^(\[\[constraints\]\]\nmetric = "{metric}"\n)(?:(?:min|max) = [^\n]+\n)+', lambda m: m[1] + body, config, count=1)


def starting(bench, values, used):
    """The starting sizes for a chosen condition.

    A current reference copies its current as often as it needs. The resistor sets the rest: 3.4 µm gave
    4.82 µA in the simulator, and the current falls with the length to the power 1.38 between 2.5 and 6 µm.
    """
    if bench == "iref" and {"m5", "l4"} <= set(values) and used.get("iout_ua"):
        usual = FIXED["iref"]["iout_ua"]
        # Less current in each copy changes less with the supply, so it rounds up.
        copies = max(1, min(20, math.ceil(used["iout_ua"] / (1.04 * usual))))
        each = used["iout_ua"] / copies
        length = values["l4"] if abs(each / usual - 1) < 0.03 else round(20 * 3.4 * (4.82 / each) ** (1 / 1.38)) / 20
        return {**values, "m5": copies, "l4": length}
    return values
