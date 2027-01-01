"""Numbers in a request, read as limits.

"16-bit multiplier at 250 MHz" asks for a clock period of at most 4 ns. Without this the
test only checks its own limits, and a design that runs at 163 MHz would pass. Each number
becomes a limit of the test when the test measures it. One that it does not measure is kept
apart, so the page can say that nobody checked it. No model reads the request.
"""

import math
import re

NUMBER = r"(?<![\w.])(-?\d+(?:\.\d+)?)"
# Unit, as written in lower case: kind of quantity and factor to its base unit.
UNITS = {
    "a": ("current", 1e6), "ma": ("current", 1e3), "ua": ("current", 1), "na": ("current", 1e-3),
    "w": ("power", 1e6), "mw": ("power", 1e3), "uw": ("power", 1), "nw": ("power", 1e-3),
    "ghz": ("frequency", 1e3), "mhz": ("frequency", 1), "khz": ("frequency", 1e-3), "hz": ("frequency", 1e-6),
    "ns": ("time", 1), "ps": ("time", 1e-3), "us": ("time", 1e3),
    "fj": ("energy", 1), "pj": ("energy", 1e3),
    "mv": ("voltage", 1), "v": ("voltage", 1e3), "uv": ("voltage", 1e-3),
    "v/us": ("slope", 1), "v/μs": ("slope", 1),
    "um2": ("area", 1), "um^2": ("area", 1), "um²": ("area", 1), "mm2": ("area", 1e6), "mm²": ("area", 1e6),
    "db": ("ratio", 1), "dbm": ("level", 1), "dbc": ("carrier", 1), "dbc/hz": ("phase noise", 1),
    "nv/√hz": ("noise", 1), "nv/rthz": ("noise", 1), "nv/sqrt(hz)": ("noise", 1),
    "deg": ("angle", 1), "degree": ("angle", 1), "degrees": ("angle", 1), "°": ("angle", 1), "grados": ("angle", 1),
    "cycle": ("cycles", 1), "cycles": ("cycles", 1), "ciclo": ("cycles", 1), "ciclos": ("cycles", 1),
    "%": ("share", 1),
}
UNIT = "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True))
# In Spanish "de 1.6 a 2.0 V" and "-40 a 85 °C" are ranges, not amperes.
UNIT = re.sub(r"\|a\|", r"|a(?! ?[-+−]?\\d)|", f"|{UNIT}|").strip("|")
VALUE = re.compile(rf"{NUMBER} ?({UNIT})(?![\w/²^√])")
# What a number can be about: key, label, kind of quantity, its own side and the words that name it.
TOPICS = (
    ("psrr", "PSRR", "ratio", "min", r"psrr|psr|(?:power )?supply rejection|rechazo de (?:la )?(?:fuente|alimentaci[oó]n)"),
    ("cmrr", "CMRR", "ratio", "min", r"cmrr|common mode rejection|rechazo (?:al|de) modo com[uú]n"),
    ("snr", "Signal to noise ratio", "ratio", "min", r"snr|sndr|sinad|signal to noise"),
    ("return_loss", "Return loss", "ratio", "min", r"return loss|p[eé]rdidas? de retorno"),
    ("s11", "Input match S11", "ratio", "max", r"s ?11|input match|adaptaci[oó]n (?:de|a la) entrada"),
    ("s22", "Output match S22", "ratio", "max", r"s ?22|output match|adaptaci[oó]n (?:de|a la) salida"),
    ("loss", "Insertion loss", "ratio", "max", r"insertion loss|loss|p[eé]rdidas?(?: de inserci[oó]n)?"),
    ("isolation", "Isolation", "ratio", "min", r"isolation|aislamiento"),
    ("contrast", "Contrast", "ratio", "min", r"contrast|extinction(?: ratio)?|contraste"),
    # Noise in dB is a noise figure. The name of a low-noise amplifier says nothing about the number beside it.
    ("nf", "Noise figure", "ratio", "max", r"noise figure|nf|figura de ruido|(?<!low )noise|(?<!bajo )ruido"),
    ("gain", "Gain", "ratio", "min", r"gain|s ?21|ganancia"),
    ("pout", "Output power", "level", "min", r"output power|pout|potencia de salida|deliver\w*"),
    ("iip3", "IIP3", "level", "min", r"iip3|ip3|linearity"),
    ("harmonic", "Second harmonic", "carrier", "max", r"harmonic\w*|arm[oó]nic\w*|h2"),
    ("phase_noise", "Phase noise", "phase noise", "max", r"phase noise|ruido de fase|noise|ruido"),
    ("noise", "Input noise", "noise", "max", r"noise|ruido"),
    ("pae", "Power-added efficiency", "share", "min", r"pae|efficiency|eficiencia|rendimiento"),
    ("pm", "Phase margin", "angle", "min", r"phase margin|margen de fase|pm"),
    ("slew", "Slew rate", "slope", "min", r"slew(?: rate)?|velocidad de subida"),
    ("bandwidth", "Bandwidth", "frequency", "min",
     r"unity gain(?: bandwidth| frequency)?|gain bandwidth|gbw|ugb|bandwidth|ancho de banda"),
    ("clock", "Clock", "frequency", "min",
     r"clock(?:ed)?|runs?|running|frequency|speed|fmax|oscillat\w*|reloj|frecuencia|funcion\w*|velocidad"),
    ("period", "Clock period", "time", "max", r"(?:clock )?period|cycle time|per[ií]odo"),
    ("delay", "Decision delay", "time", "max", r"delay|decides?|decision(?: time)?|retardo|decisi[oó]n"),
    ("latency", "Latency", "cycles", "max", r"latency|latencia|pipeline|stages?"),
    ("energy", "Energy", "energy", "max", r"energy|energ[ií]a|per decision|por decisi[oó]n"),
    ("line_regulation", "Line regulation", "voltage", "max", r"line regulation|regulaci[oó]n de l[ií]nea"),
    ("load_regulation", "Load regulation", "voltage", "max", r"load regulation|regulaci[oó]n de carga"),
    ("accuracy", "Output voltage error", "voltage", "max", r"accuracy|output error|output voltage error|error de salida|precisi[oó]n"),
    ("step", "Load step", "voltage", "max", r"load step|transient|undershoot|overshoot|excursion|escal[oó]n de carga"),
    ("offset", "Offset", "voltage", "max", r"offset"),
    # "Low dropout" is the name of the regulator, not a number asked of it.
    ("dropout", "Dropout", "voltage", "max", r"(?<!low )(?<!baja )(?:dropout|drop out|ca[ií]da)(?! regulator)(?: voltage)?|tensi[oó]n de ca[ií]da"),
    ("ripple", "Ripple", "voltage", "max", r"ripple|rizado"),
    # Noise as a voltage is the whole of it over a band, RMS. Per root hertz it is the topic "noise" above.
    ("rms_noise", "Noise", "voltage", "max", r"noise|ruido"),
    ("area", "Area", "area", "max", r"area|[aá]rea|size|tama[nñ]o"),
    ("quiescent", "Quiescent current", "current", "max",
     r"quiescent(?: current)?|iq|ground current|standby|supply current|current consumption|consum\w+|corriente (?:de reposo|quiescente)|draws?|drawing"),
    ("power", "Power", "power", "max", r"power(?: consumption)?|consum\w+|dissipat\w+|potencia|burn\w*"),
)
TOPIC = {key: (label, kind, side) for key, label, kind, side, _ in TOPICS}
NAMED = [(key, kind, re.compile(rf"\b(?:{words})\b")) for key, _, kind, _, words in TOPICS]
# Clock frequency in MHz to a period in ns.
PERIOD = ("max", lambda mhz: 1000 / mhz)
SAME = (None, lambda v: v)
# What each test measures: topic -> metric, the side it becomes and the conversion from the base unit.
MEASURES = {
    "mul16": {"clock": ("tmin_ns", *PERIOD), "period": ("tmin_ns", *SAME), "latency": ("latency_cycles", *SAME),
              "area": ("area_um2", *SAME)},
    "crc32": {"clock": ("delay_ns", *PERIOD), "period": ("delay_ns", *SAME), "area": ("area_um2", *SAME)},
    "ldo": {"quiescent": ("iq_ua", *SAME), "pm": ("pm_deg", *SAME), "load_regulation": ("load_reg_mv", *SAME),
            "accuracy": ("vout_err_mv", *SAME), "step": ("step_mv", *SAME), "area": ("area_um2", *SAME),
            "line_regulation": ("line_reg_mv", *SAME), "dropout": ("dropout_mv", *SAME), "psrr": ("psrr_db", *SAME),
            "rms_noise": ("noise_uv", None, lambda mv: mv * 1000)},
    "comparator": {"energy": ("energy_fj", *SAME), "delay": ("delay_ps", None, lambda ns: ns * 1000),
                   "area": ("area_um2", *SAME), "offset": ("offset_mv", *SAME),
                   "rms_noise": ("noise_uv", None, lambda mv: mv * 1000)},
    "iref": {"power": ("power_uw", *SAME), "area": ("area_um2", *SAME)},
    "miller": {"gain": ("gain_db", *SAME), "bandwidth": ("ugb_mhz", *SAME), "pm": ("pm_deg", *SAME),
               "slew": ("slew_vus", *SAME), "power": ("power_uw", *SAME), "area": ("area_um2", *SAME)},
    "ringosc": {"clock": ("freq_mhz", *SAME), "power": ("power_uw", *SAME), "area": ("area_um2", *SAME)},
    "lna": {"gain": ("s21_db", *SAME), "nf": ("nf_db", *SAME), "s11": ("s11_db", *SAME), "s22": ("s22_db", *SAME),
            "return_loss": ("s11_db", "max", lambda v: -v), "power": ("pdc_mw", None, lambda uw: uw / 1000)},
    "pa": {"pout": ("pout_dbm", *SAME), "pae": ("pae_pct", *SAME), "s11": ("s11_db", *SAME),
           "harmonic": ("h2_dbc", *SAME), "power": ("pdc_mw", None, lambda uw: uw / 1000),
           # The test drives the amplifier with -10 dBm, so the gain is the output power plus 10 dB.
           "gain": ("pout_dbm", None, lambda v: v - 10)},
    "spdt": {"loss": ("il_db", *SAME), "isolation": ("iso_db", *SAME), "return_loss": ("rl_db", *SAME)},
    "mzi": {"loss": ("insertion_loss_db", *SAME), "contrast": ("contrast_db", *SAME)},
    "wdm4": {"loss": ("insertion_loss_db", *SAME), "isolation": ("isolation_db", *SAME)},
}
MEASURES["popcount32"] = MEASURES["crc32"]
MEASURES["ota5t"] = {k: v for k, v in MEASURES["miller"].items() if k != "slew"}
MEASURES["ota"] = {**MEASURES["ota5t"], "area": ("gate_area_um2", *SAME)}
MEASURES["lna10"], MEASURES["pa10"] = MEASURES["lna"], MEASURES["pa"]
MEASURES["lna24"] = MEASURES["lna"]
# A lone number with no word beside it that can only mean one thing for these circuits.
ALONE = {("mul16", "frequency"): "clock", ("crc32", "frequency"): "clock", ("popcount32", "frequency"): "clock",
         ("ringosc", "frequency"): "clock", ("mul16", "time"): "period", ("comparator", "time"): "delay"}
for _name in ("miller", "ota5t", "ota"):
    ALONE |= {(_name, "ratio"): "gain", (_name, "frequency"): "bandwidth", (_name, "power"): "power"}
for _name in ("lna", "lna10", "lna24"):
    ALONE |= {(_name, "ratio"): "gain", (_name, "power"): "power"}
for _name in ("pa", "pa10"):
    ALONE |= {(_name, "ratio"): "gain", (_name, "level"): "pout"}
# The power of a power amplifier is what it gives, unless the words say that it is what it takes.
GIVES = re.compile(r"\b(?:output power|power output|output|pout|p1db|deliver\w*|transmit\w*|entreg\w*|potencia de salida|salida)\b")
TAKES = re.compile(r"\b(?:dc|supply|consum\w*|dissipat\w*|burn\w*|draw\w*|input|entrada)\b")
# "For a 1 W radar" is the power of something else.
ELSE = re.compile(r"\b(?:for|para|in|en)(?: an?| the| una?| el| la)?\s*$")
AMPLIFIER = re.compile(r"\bpower (?=amp(?:lifier)?s?\b)|(?<=\bamplificador) de potencia\b|(?<=\betapa) de potencia\b")
SHOWN = {"current": "µA", "power": "µW", "frequency": "MHz", "time": "ns", "energy": "fJ", "voltage": "mV",
         "slope": "V/µs", "area": "µm²", "ratio": "dB", "level": "dBm", "carrier": "dBc", "phase noise": "dBc/Hz",
         "noise": "nV/√Hz", "angle": "°", "cycles": "cycles", "share": "%"}
MOST = re.compile(r"\b(?:under|below|less than|at most|no more than|up to|within|max(?:imum)?|smaller than|lower than|not? exceed\w*|without exceeding|"
                  r"menos de|menor (?:de|que)|por debajo de|como m[aá]ximo|m[aá]ximo|inferior a|sin (?:superar|pasar de|exceder)|(?:pase|supere|exceda) de|no (?:supere|exceda))\b|[<≤]")
LEAST = re.compile(r"\b(?:over|above|more than|at least|no less than|min(?:imum)?|greater than|higher than|"
                   r"m[aá]s de|mayor (?:de|que)|por encima de|al menos|como m[ií]nimo|m[ií]nimo|superior a)\b|[>≥]")
# Frequencies, loads and supplies that say where something is measured, not how good it must be.
WHERE = re.compile(r"\b(?:at|a|@|offset|from|for|with|into)\s*$")


def plain(text):
    """The request in lower case, with one way to write each unit and a point in every decimal."""
    text = str(text).lower().replace("µ", "u").replace("μ", "u").replace("−", "-")
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    # 0 dBW is 30 dBm.
    text = re.sub(rf"{NUMBER} ?dbw\b", lambda m: f"{float(m[1]) + 30:g} dbm", text)
    return re.sub(r"(?<=[a-z])[-‐‑–](?=[a-z])|[\s_]+", " ", text).strip()


def clauses(text):
    """Pieces of a request that each talk about one thing."""
    return re.split(r"[;,()\n]|\.(?=\s|$)|\b(?:and|with|but|y|con|pero)\b", text)


PART_OF = "Part of: "
# Lines that say where a circuit goes and what matters most. A person or a model reads them, not the test.
AROUND = {"use": {"en": "Used in: ", "es": "Se usa en: "}, "most": {"en": "What matters most: ", "es": "Lo más importante: "}}
TARGETS = {"en": "Targets: ", "es": "Objetivos: "}
BESIDE = "|".join(re.escape(p) for p in (PART_OF, *(p for way in AROUND.values() for p in way.values())))


def own(text):
    """A part quotes the request of the whole circuit, and a request can say what the circuit is for.
    Those words say nothing about the circuit itself."""
    return re.sub(rf"(?m)^(?:{BESIDE}).*$", "", text)


def read(text, amplifier=False):
    """Every number with a known unit: what it is about, its side and its value in the base unit.

    amplifier says that the circuit is a power amplifier, where a power in watts can be the output."""
    found = []
    for clause in clauses(AMPLIFIER.sub("", plain(own(text)))):
        values = list(VALUE.finditer(clause))
        for i, match in enumerate(values):
            kind, factor = UNITS[match[2]]
            begin = values[i - 1].end() if i else 0
            before, after = clause[begin : match.start()], clause[match.end() :]
            after = after[: values[i + 1].start() - match.end()] if i + 1 < len(values) else after
            about = [k for k, what, words in NAMED if what == kind and words.search(before)]
            about = about or [k for k, what, words in NAMED if what == kind and words.search(after)]
            # "PSRR over 40 dB at 10 kHz": the second number is the condition of the first.
            if i and WHERE.search(before) and not about and kind != "power":
                continue
            side = "max" if MOST.search(before) else "min" if LEAST.search(before) else ""
            if not about and not side and kind in ("power", "level") and ELSE.search(before):
                continue
            near = before + " " + after
            if amplifier and kind == "power" and float(match[1]) > 0 and not TAKES.search(near) and (GIVES.search(near) or not about and not side):
                level = 10 * math.log10(float(match[1]) * factor / 1000)
                found.append({"topic": "pout", "kind": "level", "side": side, "value": float(f"{level:.4g}"), "text": match[0].strip()})
                continue
            found.append({"topic": about[0] if about else "", "kind": kind, "side": side,
                          "value": float(match[1]) * factor, "text": match[0].strip()})
    return found


def rows(bench, text):
    """The limits that a request asks of one test, and what it asks that the test does not measure."""
    limits, apart, known = {}, {}, MEASURES.get(bench)
    if known is None:
        return [], []
    for one in read(text, amplifier="pout" in known):
        topic = one["topic"] or ALONE.get((bench, one["kind"]), "")
        if not one["topic"] and topic == "gain" and "nf" in known and one["value"] < 8:
            topic = "nf"  # "24 GHz LNA, 20 dB, 2.5 dB": nobody asks an amplifier for that little gain.
        if not topic and one["side"]:
            # "Under 2 mW" says what it limits without a word beside it.
            topic = next((k for k in {"power": ("power",), "current": ("quiescent",), "energy": ("energy",),
                                      "area": ("area",)}.get(one["kind"], ()) if k in known), "")
        # The frequency a circuit works at is not a limit unless its test measures a clock.
        if not topic or topic == "clock" and topic not in known:
            continue
        label, kind, own = TOPIC[topic]
        side = one["side"] or own
        if topic not in known:
            # Asked and not measured here: it stays visible, with the unit it was read in.
            apart.setdefault(topic, {"metric": "asked_" + topic, "label": label, "unit": SHOWN[kind], side: one["value"]})
            continue
        metric, turned, convert = known[topic]
        if topic == "clock" and one["value"] <= 0:
            continue
        bound = turned or side
        if topic == "return_loss" and turned is None:
            bound = "min"
        value = float(f"{convert(one['value']):.6g}")
        # A limit on the far side of what the metric means, like a gain of at most 20 dB, is kept as asked.
        limits[metric, bound] = {"metric": metric, "bound": bound, "value": value, "asked": one["text"], "topic": topic}
    return list(limits.values()), list(apart.values())


# What a whole circuit can be asked that no unit above covers.
BITS = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)[- ]?bits?\b", re.I)
RATE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?) ?([kMG]?)(?:S/s|SPS|muestras/s|samples/s)", re.I)

# How a circuit talks to the outside. No test here covers one, so a request that names it keeps it as an open item.
LINK = re.compile(
    r"(?<![\w-])(USB(?:[- ]?C)?(?: ?\d(?:\.\d)?)?|PCIe(?: ?\d(?:\.\d)?)?|Ethernet|JESD204[A-C]?|LVDS|MIPI|SPI|QSPI|I2C|I²C|I3C|I2S|UART|CAN[- ]?FD|CAN bus|HDMI|JTAG)(?![\w-])", re.I
)


def interfaces(text):
    """The interfaces that a request names, each once, as it writes them."""
    found = {" ".join(hit[1].upper().replace("PCIE", "PCIe").replace("ETHERNET", "Ethernet").split()): None for hit in LINK.finditer(own(str(text)))}
    return list(found)


def wishes(text):
    """The numbers asked of a whole circuit, to show which ones nobody has tested yet."""
    words, found = own(str(text)), []
    if hit := BITS.search(words):
        found.append({"label": "Resolution", "asked": f"{hit[1]} bits"})
    if hit := RATE.search(words):
        size = {"k": "k", "m": "M", "g": "G"}.get(hit[2].lower(), "")
        found.append({"label": "Sample rate", "asked": f"{hit[1].replace(',', '.')} {size}S/s"})
    found += [{"label": "Interface", "asked": name} for name in interfaces(words)]
    for one in read(words):
        label, _, side = TOPIC.get(one["topic"], (one["kind"].capitalize(), "", ""))
        sign = {"min": "≥ ", "max": "≤ "}.get(one["side"] or side, "")
        found.append({"label": label, "asked": f"{sign}{one['value']:.6g} {SHOWN[one['kind']]}"})
    return found


def tighter(bench, text, constraints):
    """Only the limits of the request that the test does not hold already."""
    found = []
    for rule in rows(bench, text)[0]:
        held = [c[rule["bound"]] for c in constraints if c["metric"] == rule["metric"] and rule["bound"] in c]
        if rule["bound"] == "max" and any(v <= rule["value"] for v in held):
            continue
        if rule["bound"] == "min" and any(v >= rule["value"] for v in held):
            continue
        found.append(rule)
    return found


def fixed(bench, text):
    """Why the fixed conditions of a test are not the ones asked for, or an empty string."""
    text = plain(text)
    if bench == "ldo":
        volts = lambda words: [  # noqa: E731
            float(a or b)
            for a, b in re.findall(
                rf"{NUMBER} ?v (?:{words})\b|\b(?:{words})(?: voltage)?(?: of| at| de| =| :)? ?(\d+(?:\.\d+)?) ?v\b", text
            )
        ]
        load = re.findall(rf"{NUMBER} ?(ua|ma|a) (?:load|output|of load|de carga)|\bload(?: current)?(?: of)? (\d+(?:\.\d+)?) ?(ua|ma|a)\b", text)
        amps = [float(a or c) * UNITS[b or d][1] / 1000 for a, b, c, d in load]
        pair = re.search(rf"{NUMBER} ?v?(?: input| in)? to (\d+(?:\.\d+)?) ?v\b", text)
        into = volts("in|input|supply|de entrada|entrada") + ([float(pair[1])] if pair else [])
        out = volts("out|output|de salida|salida") + ([float(pair[2])] if pair else [])
        if any(abs(v - 1.8) > 0.01 for v in into) or any(abs(v - 1.2) > 0.01 for v in out) or any(a > 10 for a in amps):
            return "The local test is fixed at 1.8 V in, 1.2 V out and up to 10 mA."
    if bench == "iref":
        amps = [float(v) * UNITS[u][1] for v, u in re.findall(rf"{NUMBER} ?(na|ua|ma)\b", text)]
        if amps and not any(2.5 <= a <= 100 for a in amps):
            return "The local test takes an output of 2.5 to 100 µA."
    return ""


# One way to ask for each circuit that has a test. Each phrase must lead to that test.
KINDS = {
    "miller": ("an op-amp", "un amplificador operacional"),
    "ota5t": ("a five transistor OTA with a PMOS input", "un OTA 5T con entrada PMOS"),
    "ldo": ("an LDO regulator", "un regulador LDO"),
    "comparator": ("a comparator", "un comparador"),
    "iref": ("a current reference", "una referencia de corriente"),
    "ringosc": ("a ring oscillator", "un oscilador en anillo"),
    "mul16": ("a 16-bit multiplier", "un multiplicador de 16 bits"),
    "crc32": ("a CRC-32 unit", "una unidad CRC-32"),
    "popcount32": ("a 32-bit population count", "un contador de unos de 32 bits"),
    "lna": ("a low noise amplifier (LNA)", "un amplificador de bajo ruido (LNA)"),
    "pa": ("a power amplifier (PA)", "un amplificador de potencia (PA)"),
    "spdt": ("an antenna switch (SPDT)", "un conmutador de antena (SPDT)"),
    "mzi": ("a Mach-Zehnder interferometer (MZI)", "un interferómetro Mach-Zehnder (MZI)"),
    "wdm4": ("an optical demultiplexer (WDM)", "un demultiplexor óptico (WDM)"),
}
BEGIN = {"en": "Design ", "es": "Diseña "}
SIDES = {"min": {"en": "at least", "es": "al menos"}, "max": {"en": "at most", "es": "como máximo"}}
# The words that a request uses for each topic, which `read` must understand, and what the number means.
WORDS = {
    "s11": ("input match S11", "adaptación de entrada S11", "How little of the signal bounces back at the input."),
    "s22": ("output match S22", "adaptación de salida S22", "How little of the signal bounces back at the output."),
    "return_loss": ("return loss", "pérdidas de retorno", "How little of the signal bounces back."),
    "loss": ("insertion loss", "pérdidas de inserción", "What the signal loses on its way through."),
    "isolation": ("isolation", "aislamiento", "How well the path that is off stays off."),
    "contrast": ("contrast", "contraste", "How far apart on and off are."),
    "nf": ("noise figure", "figura de ruido", "How much noise the circuit adds to a weak signal."),
    "gain": ("gain", "ganancia", "How much the signal grows."),
    "pout": ("output power", "potencia de salida", "What reaches the load, for example the antenna."),
    "harmonic": ("second harmonic", "segundo armónico", "How clean the output is at twice the frequency."),
    "pae": ("efficiency", "eficiencia", "How much of the supply power leaves as signal."),
    "pm": ("phase margin", "margen de fase", "How far the loop is from ringing. 60° is a safe choice."),
    "slew": ("slew rate", "velocidad de subida", "How fast the output can move in a big step."),
    "bandwidth": ("bandwidth", "ancho de banda", "Up to which frequency it still amplifies."),
    "clock": ("clock", "reloj", "How fast it has to run."),
    "period": ("clock period", "período", "The time for one clock cycle."),
    "delay": ("decision delay", "retardo", "The time until the answer is ready."),
    "latency": ("latency", "latencia", "How many clock cycles until the answer is ready."),
    "energy": ("energy per decision", "energía por decisión", "What each decision costs."),
    "load_regulation": ("load regulation", "regulación de carga", "How much the output moves between the smallest and the largest load of the test. With no load at all it is not tested."),
    "line_regulation": ("line regulation", "regulación de línea", "How much the output moves at full load while the input goes 10 % under and over 1.8 V."),
    "dropout": ("dropout", "caída", "How far the input must stay above the output at full load. Below that the regulator lets go."),
    "psrr": ("supply rejection", "rechazo de alimentación", "How much of a ripple on the supply is kept away from the output."),
    "rms_noise": ("noise", "ruido", "How much it moves by itself. A signal smaller than that gets lost."),
    "offset": ("offset", "offset", "The input difference at which it changes its mind. On a real chip no two transistors are equal, so it is not zero."),
    "accuracy": ("output voltage error", "error de salida", "How far the output may be from its voltage."),
    "step": ("load step", "escalón de carga", "How far the output moves when the load changes at once."),
    "area": ("area", "área", "The room its devices take on the chip. The wires come on top."),
    "quiescent": ("quiescent current", "corriente de reposo", "What it draws when it has nothing to do. It decides how long a battery lasts."),
    "power": ("power", "potencia", "What it draws from the supply."),
}
# Words that ask for something without a number, and the topics they can mean.
VAGUE = (
    (r"(?:ultra )?low(?:er)? (?:power|consumption)|bajo consumo|baja potencia|battery|bater[ií]as?|pilas?", ("quiescent", "power", "energy")),
    (r"fast(?:er|est)?|high speed|quick|r[aá]pid[oa]s?|alta velocidad", ("clock", "delay", "bandwidth", "slew")),
    (r"small(?:er|est)?|compact|tiny|cheap|pequeñ[oa]s?|compact[oa]s?|barat[oa]s?", ("area",)),
    (r"low noise(?! amp)|quiet|sensitive|bajo ruido(?! amp)|poco ruido|sensible", ("nf", "rms_noise")),
    (r"high(?:er)? gain|alta ganancia|mucha ganancia", ("gain",)),
    (r"stable|estable", ("pm",)),
    (r"accurate|precise|precis[oa]s?", ("accuracy", "gain")),
    (r"efficient|eficientes?", ("pae", "quiescent", "power")),
    (r"low loss|pocas p[eé]rdidas|bajas p[eé]rdidas", ("loss",)),
)
EXACT = {"mw": "mW", "ps": "ps", "uv": "µV"}


def written(text):
    """A number as it was read, with its unit in the usual letters: "200 mhz" is shown as "200 MHz"."""
    hit = VALUE.fullmatch(text)
    usual = {u.lower().replace("µ", "u").replace("²", "2"): u for u in ("A mA µA nA W mW µW nW GHz MHz kHz Hz fJ pJ mV µV V V/µs µm² mm² dB dBm dBc dBc/Hz").split()}
    return text[: hit.start(2)] + usual.get(hit[2], hit[2]) if hit else text


def help_with(bench, text, constraints, lang="en"):
    """What a request for this circuit can say, what it says already and what is still open."""
    lang = lang if lang in TARGETS else "en"
    spanish = lang == "es"
    known, asked = MEASURES.get(bench, {}), {r["topic"]: r["asked"] for r in rows(bench, text)[0]}
    words, vague = plain(own(text)), {}
    for pattern, topics in VAGUE:
        hit = re.search(rf"\b(?:{pattern})\b", words)
        topic = next((t for t in topics if t in known), "") if hit else ""
        if topic and topic not in asked:
            vague.setdefault(topic, hit[0])
    items, seen = [], set()
    for topic, (metric, turned, convert) in known.items():
        if metric in seen and topic not in asked:
            continue        # a period says the same as a clock
        seen.add(metric)
        _, kind, side = TOPIC[topic]
        bound = turned or side
        floor = (min if bound == "max" else max)((c[bound] for c in constraints if c["metric"] == metric and bound in c), default=None)
        if floor is not None and topic == "clock" and turned:
            floor = 1000 / floor
        unit = EXACT.get(metric.rsplit("_", 1)[-1], SHOWN[kind])
        items.append({
            "topic": topic, "metric": metric, "label": TOPIC[topic][0], "word": WORDS[topic][spanish], "why": WORDS[topic][2], "side": side,
            "bound": SIDES[side][lang], "unit": "ciclos" if spanish and unit == "cycles" else unit,
            "floor": None if floor is None else float(f"{floor:.4g}"),
            "asked": written(asked.get(topic, "")), "vague": vague.get(topic, ""),
        })
    items.sort(key=lambda i: (not i["vague"], not i["asked"]))
    lines = {"targets": TARGETS[lang], **{k: way[lang] for k, way in AROUND.items()}}
    return {"items": items, "lines": lines, "known": [p for way in (TARGETS, *AROUND.values()) for p in way.values()]}


def metrics(bench):
    """Every measurement of one test that a request can put a limit on."""
    return {metric for metric, _, _ in MEASURES.get(bench, {}).values()}


def called(metric):
    """What a measurement is called in a request, or an empty string."""
    return next((WORDS[t][0] for known in MEASURES.values() for t, (m, _, _) in known.items() if m == metric), "")


def most(bench, text):
    """The measurement that the last "what matters most" line of a request names, or an empty string."""
    starts, known = AROUND["most"].values(), MEASURES.get(bench, {})
    said = [line.strip()[len(p) :].strip(" .").lower() for line in str(text).splitlines() for p in starts if line.strip().startswith(p)]
    return next((known[t][0] for t in known if said and said[-1] in WORDS[t][:2]), "")


def kinds(available, lang="en"):
    """A first sentence for each circuit that has a test here."""
    return [{"bench": k, "text": BEGIN.get(lang, BEGIN["en"]) + w[lang == "es"]} for k, w in KINDS.items() if k in available]
