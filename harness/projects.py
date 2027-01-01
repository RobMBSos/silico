"""Private project catalog. Grouping and testbench selection are independent."""

import difflib
import itertools
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from harness import asks, context, mixer, rf, studies

GROUPS = (
    "Device physics",
    "Analog",
    "RF & Microwave",
    "Mixed-signal",
    "Digital",
    "Photonics",
    "Electromagnetics",
    "Research",
    "Uncategorized",
)
# Match concrete circuits independently from domains. A technology word like
# "digital" is never sufficient evidence that the user wants a multiplier.
BENCHES = {
    "vco": (
        2,
        r"(?:lc ?)?vcos?|voltage controlled oscillator|lc oscillator|oscilador controlado por (?:tensión|voltaje)",
        "IHP differential LC VCO sweep at 4.5–7.5 or 9.925–10.075 GHz",
    ),
    "mixer": (2, r"mixers?|mezclador(?:es)?|down ?converters?", "IHP passive mixer at 5.8 or 10 GHz"),
    "baseband": (
        1,
        r"baseband amp(?:lifier)?s?|amplificador(?:es)? de banda base",
        "IHP baseband amplifier, first stage, with its noise at 1 Hz",
    ),
    "adc": (
        3,
        r"dual slope(?: (?:adcs?|converters?))?|integrating (?:adcs?|converters?)|convertidor(?:es)? de doble rampa",
        "IHP dual-slope converter at 50 samples a second",
    ),
    "pll": (
        3,
        r"plls?|phase locked loop|phase lock loop|(?:frequency )?synthesizer",
        "linear PLL step response in lock",
    ),
    "lna": (
        2,
        r"lnas?|low noise amp(?:lifier)?|amplificador de bajo ruido",
        "IHP cascode LNA at 5.8 GHz",
    ),
    "pa": (
        2,
        r"pa|power amp(?:lifier)?|amplificador de potencia",
        "IHP class AB power amplifier at 5.8 GHz",
    ),
    "spdt": (
        2,
        r"spdt|single pole double throw|t/?r switch|transmit receive switch|antenna switch|(?:wi ?fi|rf) switch|"
        r"conmutador de (?:antena|rf)|interruptor de antena",
        "IHP SPDT switch at 5.8 GHz",
    ),
    "wdm4": (
        5,
        r"wdm(?: ?4)?|(?:wavelength|optical|photonic) demultiplexer",
        "passive four-channel EBeam wavelength demultiplexer",
    ),
    "mzi": (
        5,
        r"mzi|mach zehnder(?: interferometer)?",
        "passive 1×1 EBeam Mach–Zehnder interferometer",
    ),
    "ota": (1, r"ota|transconductance amp(?:lifier)?", "Sky130 five-transistor OTA"),
    "mul16": (
        4,
        r"mul ?16|multiplier|multiplicador",
        "unsigned 16×16 Sky130 multiplier",
    ),
    "ldo": (
        1,
        r"ldos?|low drop ?out(?: voltage)?(?: regulator)?|(?:linear|voltage) regulator|regulador(?: de (?:voltaje|tensión)| lineal)?",
        "Sky130 LDO regulator, 1.8 V in, 1.2 V out, up to 10 mA",
    ),
    "comparator": (
        1,
        r"comparators?|strong ?arm(?: latch)?|comparador(?:es)?",
        "Sky130 clocked comparator at 200 MHz",
    ),
    "iref": (
        1,
        r"current reference|reference current|beta multiplier|bias current generator|"
        r"(?:self biased|supply independent) current (?:source|reference)|referencia de corriente",
        "Sky130 current reference",
    ),
    "miller": (
        1,
        r"op ?amps?|operational amp(?:lifier)?|miller(?: compensated)?(?: op ?amp)?|"
        r"(?:two|2) stage (?:ota|amp(?:lifier)?)|amplificador operacional",
        "Sky130 two-stage op-amp",
    ),
    "ota5t": (
        1,
        r"ota ?5t|5t ota|five transistor ota|pmos input ota",
        "Sky130 five-transistor OTA with a PMOS input",
    ),
    "ringosc": (
        1,
        r"ring osc(?:illator)?s?|ring vco|current starved(?: ring)? (?:oscillator|vco)|oscilador (?:en|de) anillo",
        "Sky130 current-starved ring oscillator",
    ),
    "crc32": (
        4,
        r"crc ?32|crc|cyclic redundancy check|checksum",
        "Sky130 CRC-32 register, one byte per clock",
    ),
    "popcount32": (
        4,
        r"pop ?count ?(?:32)?|population count(?:er)?|hamming weight|ones counter|"
        r"(?:how many|number of|count(?:s|ing)?(?: up)?(?: all)?(?: the)?|counter of) (?:of (?:its|the) )?(?:bits? (?:that )?(?:are |is )?(?:set|ones?|high)|set bits|ones|1 ?s|1 bits)|"
        r"(?:cu[eé]nt[ae]\w*|cu[aá]ntos|contar|contador de|n[uú]mero de) (?:los |de )?(?:bits? (?:que )?(?:est[aá]n? )?(?:en |a )?(?:1|unos?)|unos)",
        "Sky130 32-bit population count",
    ),
    "mos": (
        0,
        r"n ?mos(?:fet)?|p ?mos(?:fet)?|mosfet|mos|transistors?(?! level)|gm\s*/\s*id|n channel",
        "IHP low-voltage NMOS DC sweep",
    ),
}
SKY130 = ("ota", "mul16", "ldo", "comparator", "iref", "miller", "ota5t", "ringosc", "crc32", "popcount32")
# Circuits with no numbers to choose: a model improves them by rewriting the source.
SOURCE = ("crc32", "popcount32")
# Specific unsupported requests must not silently inherit a prior experiment.
OTHER = {
    3: r"adc|dac|sar|data converter|serdes|delta sigma|sigma delta|charge pump|analog to digital converter|digital to analog converter|adpll",
    4: r"risc ?v|processor|cpu|gpu|graphics processing unit|shader|sram|dram|memory controller|"
    r"alu|adder|counter|(?:fir|iir|digital|cic) filters?|filtro (?:fir|iir|digital)|pwm|lfsr|aes|sha ?\d+|microcontroller|fifo|uart|cache|accelerator|digital demultiplexer",
    1: r"bandgap|temperature sensors?|sensor(?:es)? de temperatura|charge amplifier|relaxation oscillator|current mirror|tia|transimpedance amplifier|"
    r"(?:switching|buck|boost) (?:converter|regulator)",
    2: r"vcxo|qvco|dco|crystal oscillator|balun|frequency doubler|"
    r"(?:analog|clock|frequency) multiplier|antenna array|spst|sp[34]t|dpdt|rf filter",
    0: r"bjt|bipolar transistor|diode|jfet|hemt",
    5: r"ring resonator|microring|laser|photodiode|grating coupler|optical modulator|awg",
    6: r"metasurface\w*|metamaterial\w*|antenna\w*|openems",
}
# Names of digital circuits without a test of their own. Alone they say that Verilog is the way in. Beside
# another circuit they are only its interface, so they never count against it.
LOGIC = (
    r"spi|i2c|i3c|jtag|usb|can bus|ethernet|manchester|(?:shift |control )?registers?(?: bank| file)?|state machine|fsm|m[aá]quina de estados|"
    r"encoders?|decoders?|codificador(?:es)?|decodificador(?:es)?|timers?|temporizador(?:es)?|stopwatch|cron[oó]metro|debounc\w*|keypad|teclado|"
    r"(?:7|seven|siete) (?:segments?|segmentos)|arbiter|[aá]rbitro|barrel shifter|fft|cordic|nco|dds|vga|flip flops?|biestables?|"
    r"controllers?|controladora?s?|contador(?:es)?|sumador(?:es)?|procesador(?:es)?|hash|parity|paridad|scrambler|sequencer|secuenciador"
)
DOMAINS = {
    3: r"mixed(?: signals?)?|señal mixta|mixt[ao]",
    5: r"photonic\w*|optical|waveguide|silicon photonics",
    1: r"analog(?:ue)?|analógic\w*|amplifier|oscillator",
    6: r"electromagnetic\w*",
    2: r"rf|mmic|microwave|radar|receiver|transmitter|bluetooth|radio|front ?end|transceiver",
    4: r"rtl|asic|fpga|digital|verilog|systemverilog|vhdl|logic",
    0: r"device physics|semiconductor device",
    7: r"research|survey|literature|papers|study|compare|review",
}
QUESTIONS = {
    0: "Which device, bias voltages and characteristic do you want to measure?",
    1: "Which analog block, supply and performance targets matter?",
    2: "What operating band and gain, noise or power target should we use?",
    3: "What reference, output rate and accuracy should we target?",
    4: "What function, bit widths, clock rate and latency should the logic support?",
    5: "Which wavelengths, ports and optical loss targets matter?",
    6: "What geometry, material and frequency range should we study?",
}
INCOMPATIBLE = {
    "mos": r"p ?mos(?:fet)?|p channel|pfet|bjt|bipolar|high voltage|rf transistor",
    "vco": r"ring|relaxation|rc oscillator|rc vco|colpitts|hartley|crystal|single ended|"
    r"current starved|quadrature|qvco|complementary|pmos",
    "mixer": r"active|gilbert(?: cell)?|up ?conversion|up ?converter|single balanced|pmos|activos?",
    "baseband": r"chopper|chopped|instrumentation|variable gain|programmable gain|vga|pga|troceador",
    "adc": r"sar|successive approximation|sigma delta|delta sigma|flash|pipelined?",
    "pll": r"fractional n|all digital|transistor level|charge pump pll|adpll",
    "lna": r"common gate|resistive feedback|noise cancelling|differential|(?:two|2) stage",
    "pa": r"class (?!ab\b)[a-z]+|doherty|push pull|differential|(?:two|2) stage",
    "spdt": r"spst|sp[34]t|dpdt|mems",
    "ota": r"folded|cascode|(?:two|2) stage|miller|fully differential|rail to rail",
    "ota5t": r"folded|telescopic|cascode|(?:two|2) stage|miller|fully differential|rail to rail|nmos input",
    "miller": r"folded|telescopic|cascode|fully differential|rail to rail|(?:three|3) stage|chopper|class ab",
    "ldo": r"nmos pass|switching|buck|boost|charge pump",
    "comparator": r"continuous time|hysteresis|schmitt|window|open loop",
    "iref": r"bandgap|proportional|ptat|ctat",
    "ringosc": r"differential|quadrature|lc",
    "crc32": r"crc ?(?:8|16|24|64)|fletcher|adler|internet checksum|(?:16|32|64) bits? per (?:clock|cycle)",
    "popcount32": r"(?:8|16|64|128|256) ?bits?",
    "mul16": r"signed|floating point|booth|frequency multiplier|analog multiplier|clock multiplier",
    "mzi": r"modulator|active|push pull|2\s*[x×]\s*2",
    "wdm4": r"modulator|active|multiplexer|microring|ring resonator",
}


# Names of circuits that people often mistype. A word that is one slip away from a single one of them is read as it.
NAMES = (
    "multiplier", "multiplexer", "demultiplexer", "amplifier", "comparator", "oscillator", "regulator", "interferometer",
    "reference", "transistor", "converter", "multiplicador", "multiplexor", "amplificador", "comparador", "oscilador",
    "regulador", "interferómetro", "referencia", "convertidor",
)  # fmt: skip
NEAR = {"multiplied", "multiplies", "multiply", "amplified", "amplifies", "compared", "regulated", "referenced", "converted",
        "converters", "multiplicado", "multiplicada", "amplificado", "comparado", "regulado", "comparar", "regular", "referencias", "convertido"}  # fmt: skip


def spelled(text):
    """The request with small typing mistakes in the name of a circuit put right."""

    def right(match):
        word = match[0]
        if word in NEAR or any(n in (word, word[:-1], word[:-2]) or n.startswith(word) for n in NAMES):
            return word
        # A slip seldom touches the first letter, and "preference" is not a reference.
        near = [n for n in NAMES if n[0] == word[0]]
        found = difflib.get_close_matches(word, near, 1, 0.88) or difflib.get_close_matches(word.rstrip("s"), near, 1, 0.88)
        return found[0] if found else word

    return re.sub(r"[a-záéíóúñ]{8,}", right, text)


def _has(text, pattern):
    return bool(re.search(r"\b(?:" + pattern + r")\b", text))


for name, (family, ghz) in rf.TASKS.items():
    if name != family:
        group, pattern, title = BENCHES[family]
        title = title.replace("5.8", f"{ghz:g}")
        BENCHES[name] = (group, pattern, title.replace("IHP ", "IHP bipolar ") if name in rf.BIPOLAR else title)


def carriers(bench, text):
    if bench == "mixer":
        # A zero-IF specification also names the motion band and flicker corner.
        text = re.sub(
            r"\b(?:flicker corner(?: upper bound)?(?: at most| ?[≤<]=?)? ?[0-9.]+ ?k?hz|"
            r"frecuencia de esquina(?: del ruido 1/f)?(?: como m[aá]ximo| ?[≤<]=?)? ?[0-9.]+ ?k?hz|"
            r"[0-9.]+ ?k?hz flicker corner|0\.1 (?:to |a )?10 ?hz)\b", "", text
        )
    # A reference clock, offset or tuning span is not the RF carrier.
    relative = r"(?:reference(?: clock)?|ref|offset|bandwidth|span|step|bw|tuning (?:range|span|bandwidth))"
    value = r"\d+(?:\.\d+)? ?[tgmk]?hz"
    carrier = re.sub(
        rf"\b{relative}(?: frequency)?(?: of)?[ :=]*{value}\b|\b{value} {relative}\b",
        "",
        text,
    )
    found = []
    for start, end, unit in re.findall(
        r"(?<![\d.])(?:(\d+(?:\.\d+)?) (?:to )?)?(\d+(?:\.\d+)?) ?([tgmk]?)hz\b",
        carrier,
    ):
        scale = {"t": 1e6, "g": 1000, "m": 1, "k": 0.001, "": 0.000001}[unit]
        found.extend(float(f) * scale / 1000 for f in (start, end) if f)
    return found


def _conflict(bench, text, available=None):
    """Return a short limitation of the fixed template, or an empty string."""
    scope = BENCHES[bench][2]
    if _has(text, INCOMPATIBLE[rf.family(bench)]):
        return f"The local test is limited to the {scope}."
    other = r"cmos|n?mos(?:fet)?s?" if bench in rf.BIPOLAR else r"bipolar(?:es)?|hbts?|bjts?"
    if bench in rf.TASKS and _has(text, other):
        return f"The local test is limited to the {scope}."
    if bench in rf.TASKS or bench in ("vco", "mixer"):
        values = carriers(bench, text)
        if bench == "mixer":
            ranges = [(f, f) for f in mixer.CARRIERS]
        elif bench == "vco":
            ranges = [(4.5, 7.5), rf.edges("lna10")]
        else:
            # A carrier near the band is tested in the band, and the page says so beside the request.
            ranges = [(0.8 * rf.centre(bench), 1.2 * rf.centre(bench))]
        if (not any(all(lo <= f <= hi for f in values) for lo, hi in ranges)
                or values and available is not None and bench in rf.TASKS and bench not in available):
            kept = {"vco": "4.5 to 7.5 GHz, 10 GHz", "mixer": "5.8 GHz, 10 GHz"}.get(bench) or ", ".join(
                f"{ghz:g} GHz" for name, (family, ghz) in rf.TASKS.items()
                if family == rf.family(bench) and (available is None or name in available)
            )
            if not kept:
                return f"The {scope} is unavailable here."
            return f"There is no local test at this frequency. The tests of this circuit work at {kept}."
    if bench in ("mzi", "wdm4"):
        if _has(text, r"sky ?130a?|gf ?180\w*|ihp|sg13g2|sin|silicon nitride") or any(
            not 1500 <= float(value) <= 1600
            for value in re.findall(r"(?<![\d.])(\d{3,}(?:\.\d+)?) ?nm\b", text)
        ):
            return "The photonics test uses the EBeam silicon model near 1550 nm."
        if bench == "wdm4" and any(
            n != "4" for n in re.findall(r"(?<!\d)(\d+) ?channels?\b", text)
        ):
            return "The wavelength demultiplexer has four fixed channels."
    elif bench != "pll":
        wrong_pdk = (
            r"ihp|sg ?13g2"
            if bench in SKY130
            else r"sky(?:water)? ?130a?|skywater"
        )
        if _has(
            text, wrong_pdk + r"|gf ?180\w*|gan|gaas|finfet|gaa|tsmc|fdsoi|sic|inp"
        ) or any(
            float(v) != 130
            for v in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?) ?nm\b", text)
        ):
            return f"The requested process does not match the {scope}."
    if bench == "mul16":
        sizes = re.findall(r"(?<!\d)(\d+) ?(?:[×x*]|by) ?(\d+)", text)
        widths = re.findall(r"(?<!\d)(\d+) ?bits?\b(?! (?:product|output))", text)
        if any(pair != ("16", "16") for pair in sizes) or any(
            n != "16" for n in widths
        ):
            return "Only unsigned 16×16 multiplication is supported."
    return asks.fixed(bench, text)


PLL_BLOCKS = (
    ("Phase-frequency detector", "Compare reference and divided feedback phase."),
    ("Charge pump", "Convert phase detector pulses to current."),
    ("Loop filter", "Set loop bandwidth and damping."),
    ("VCO", "Tune oscillator frequency with control voltage."),
    ("Feedback divider", "Divide the oscillator output by N."),
)

# Circuits with no test of their own, and the parts they are made of. A part with a test can be
# simulated at once. The others start as briefs.
PARTS = (
    (
        r"(?:sar|successive approximation)(?: (?:adc|converter|analog to digital converter))?",
        (
            ("Comparator", "comparator", "Clocked comparator that decides each bit."),
            ("Current reference", "iref", "Current reference for the analog parts."),
            ("Supply regulator", "ldo", "LDO regulator that makes a clean supply for the analog parts."),
            ("Input driver", "miller", "Two-stage op-amp that drives the sampling capacitor."),
            ("Capacitor array", "", "Array of capacitors that makes each trial voltage. Size the unit capacitor for noise and matching."),
            ("Sampling switch", "", "Switch that takes the input sample. Keep its resistance low and equal at every input level."),
            ("Bit logic", "", "Logic that tries one bit at a time, from the largest to the smallest, and keeps the result."),
        ),
    ),
    (
        r"(?:delta sigma|sigma delta)(?: (?:adc|modulator|converter))?",
        (
            ("Integrator amplifier", "miller", "Two-stage op-amp for the loop integrator."),
            ("Comparator", "comparator", "Clocked comparator that makes the output bit."),
            ("Current reference", "iref", "Current reference for the analog parts."),
            ("Supply regulator", "ldo", "LDO regulator that makes a clean supply for the analog parts."),
            ("Feedback switches", "", "Switched capacitors that bring the output bit back to the input."),
            ("Output filter", "", "Filter that turns the bit stream into words at the output rate."),
        ),
    ),
    (
        r"pipelined?(?: \w+){0,3} (?:adcs?|converters?)|(?:adcs?|converters?)(?: \w+){0,3} pipelined?|(?:adcs?|convers(?:or|ores)) (?:\w+ ){0,3}(?:en |de )?(?:pipeline|tuber[ií]a)",
        (
            ("Stage comparator", "comparator", "Clocked comparator that decides the few bits of each stage."),
            ("Residue amplifier", "miller", "Two-stage op-amp that amplifies what is left after the bits of a stage. Its gain and settling set the resolution."),
            ("Current reference", "iref", "Current reference for the analog parts."),
            ("Supply regulator", "ldo", "LDO regulator that makes a clean supply for the analog parts."),
            ("Residue stage", "", "Switched capacitors that subtract the bits of a stage from its input. Size them for noise and matching."),
            ("Input sampling", "", "Switch and capacitor that take the sample at the full rate."),
            ("Bit alignment", "", "Logic that delays the early bits, corrects the overlap between stages and joins the word."),
        ),
    ),
    (
        r"(?:flash |pipelined? )?(?:adcs?|dacs?|data converters?|analog to digital converters?|digital to analog converters?|"
        r"convers(?:or|ores) (?:anal[oó]gico[ /]digital|digital[ /]anal[oó]gico))",
        (
            ("Comparator", "comparator", "Clocked comparator that decides a level."),
            ("Buffer amplifier", "miller", "Two-stage op-amp that drives the load."),
            ("Current reference", "iref", "Current reference for the analog parts."),
            ("Supply regulator", "ldo", "LDO regulator that makes a clean supply for the analog parts."),
            ("Level network", "", "Resistors or capacitors that make the levels. Size them for matching."),
            ("Code logic", "", "Logic that turns the levels into a code, or the code into levels."),
        ),
    ),
    (
        r"temperature sensors?|sensor(?:es)? de temperatura",
        (
            ("Current reference", "iref", "Current reference. Its change with temperature is what the sensor must know."),
            ("Ring oscillator", "ringosc", "Current-starved ring oscillator whose frequency follows the current."),
            ("Supply regulator", "ldo", "LDO regulator, so that the supply does not move the reading."),
            ("Reading counter", "", "Logic that counts the cycles in a fixed time and gives the reading."),
        ),
    ),
    (
        r"bandgap(?: (?:voltage )?reference)?",
        (
            ("Loop amplifier", "ota5t", "Five-transistor OTA with a PMOS input that makes both branches equal."),
            ("Bias current", "iref", "Current reference that biases the amplifier."),
            ("Bipolar core", "", "Bipolar devices and resistors that make the voltage. Choose the area ratio and the resistors."),
            ("Start-up circuit", "", "Circuit that brings the loop out of the state with no current."),
        ),
    ),
    (
        r"(?:switching|buck|boost)(?: (?:converter|regulator))?",
        (
            ("Error amplifier", "miller", "Two-stage op-amp that compares the output with the reference."),
            ("Comparator", "comparator", "Clocked comparator that sets the pulse width."),
            ("Current reference", "iref", "Current reference for the control part."),
            ("Oscillator", "ringosc", "Current-starved ring oscillator that sets the switching frequency."),
            ("Power switches", "", "Large transistors that carry the load current, with their drivers."),
        ),
    ),
    (
        r"charge amplifier|tia|transimpedance amplifier|instrumentation amplifier|(?:ecg|eeg|emg|ppg) (?:amplifier|front ?end)",
        (
            ("Amplifier", "miller", "Two-stage op-amp with the feedback network around it."),
            ("Current reference", "iref", "Current reference for the amplifier."),
            ("Supply regulator", "ldo", "LDO regulator that makes a clean supply for the amplifier."),
            ("Feedback network", "", "Resistors and capacitors that set the gain and the bandwidth."),
        ),
    ),
    (
        r"risc ?v|processor|cpu|microcontroller|accelerator",
        (
            ("Multiplier", "mul16", "16-bit multiplier."),
            ("Population count", "popcount32", "Population count of a 32-bit word."),
            ("CRC unit", "crc32", "CRC-32, one byte per clock."),
            ("Arithmetic unit", "", "Adds, subtracts, shifts and compares two words."),
            ("Control unit", "", "Reads each instruction and drives the other parts."),
        ),
    ),
)


def parts(text, available):
    """The parts of a circuit that has no test here, when at least one of them has."""
    links = asks.interfaces(text)
    text = normalized(text)
    for pattern, items in PARTS:
        if _has(text, pattern):
            found = [{"name": n, "bench": b if b in available else "", "brief": w} for n, b, w in items]
            # An interface that the request names is a part too, and nothing here tests it.
            found += [{"name": f"{name} interface", "bench": "", "brief": f"Carries the data in and out over {name}. No test here covers it."} for name in links]
            return {"items": found} if any(i["bench"] for i in found) else None
    return None


def normalized(text):
    text = asks.own(text)
    text = re.sub(r"(?<=\d),(?=\d)", ".", text.lower())
    text = re.sub(r"[-‐‑–—_\s]+", " ", text).strip()
    text = re.sub(r"(?<=\d) ?([gm])\b", r" \1hz", text)
    # Ignore the old subject of an explicit change of goal.
    text = re.sub(r"^.*?\b(?:switch|change|move) from .{1,100}? to ", "", text)
    text = re.sub(r"^(?:instead of|rather than) [^,]+, *", "", text)
    text = re.split(r"\b(?:instead of|rather than)\b", text)[0].strip() or text
    return spelled(text)


def stays(bench, text):
    """Whether a request that names another circuit can still be kept on this one. An order for a new circuit cannot."""
    text = normalized(text)
    new = r"(?:(?:please|now|then|por favor|ahora) )*(?:design|build|create|make|need|want|dise[nñ]a|crea|haz|hazme|necesito|quiero)(?: me)? (?:an?|un|una|another|otr[oa])\b"
    return not re.match(new, text) and not _conflict(bench, text)


FOLLOW = re.compile(
    r"(?:(?:please|now|then|also|and|ok|por favor|ahora|luego|tambi[eé]n|y) )*(?:improve|refine|adjust|increase|reduce|decrease|lower|"
    r"raise|tune|explain|keep|optimi[sz]e|check|compare|cut|save|fix|widen|shorten|resize|mejora|ajusta|aumenta|reduce|baja|sube|"
    r"explica|mant[eé]n|optimiza|revisa|compara|arregla|corrige)(?:r|me)? "
)
# Parts that sit inside many circuits. Their names alone never start another design.
INNER = r"current mirror|diode|bipolar transistor|adder|counter"


def follow_up(text, names):
    """Whether a request works on the design it is written in and only mentions other circuits on the way.
    "Improve the phase margin, explain with gm/Id" does. "Improve the LNA" names another design."""
    verb = FOLLOW.match(text)
    if verb:
        names = [n for n in names if n != BENCHES["mos"][1]]
        what = re.split(r"[,.;:]| (?:of|in|with|for|using|de|en|con|para|usando) ", re.sub(rf"\b(?:{INNER})s?\b", "", text[verb.end():]))[0]
        return not any(
            _has(" ".join(what.split()[:5]), n)
            or _has(text, r"(?:for|of|to|into|para|de) (?:an?|un|una|another|otr[oa]) (?:[\w.]+ ){0,3}(?:" + n + ")")
            for n in names
        )
    # A transistor or its gm/Id in the middle of a sentence is a detail of the circuit, not a sweep of one transistor.
    if names != [BENCHES["mos"][1]] or _has(text, r"sweep|curves?|characteri[sz]\w*|barrido|curvas?|caracteri\w+"):
        return False
    return len(text[: re.search(r"\b(?:" + names[0] + r")\b", text).start()].split()) > 2


def route(text, available, fallback=""):
    """Suggest one compatible experiment or ask for an explicit next step."""
    text = normalized(text)
    hits = [k for k, (_, pattern, _) in BENCHES.items() if rf.family(k) == k and _has(text, pattern)]
    # A longer name wins over the general one inside it.
    for special, general in (("ringosc", "vco"), ("ota5t", "ota"), ("miller", "ota"), ("iref", "mos")):
        if special in hits and general in hits:
            hits.remove(general)
    other = [i for i, pattern in OTHER.items() if _has(text, pattern)]
    if fallback in BENCHES and (hits or other):
        family = rf.family(fallback)
        if follow_up(text, [BENCHES[k][1] for k in hits if k != family] + [OTHER[i] for i in other]):
            hits, other = [family], []
    domains = [i for i, pattern in DOMAINS.items() if _has(text, pattern)]
    system = _has(text, r"front ?end|transceiver|radar system|full receiver")
    if "mos" in hits and (len(hits) > 1 or other or system):
        hits.remove("mos")  # "an NMOS LC VCO" names only one experiment
    if "mul16" in hits and _has(text, r"(?:analog|clock|frequency) multiplier"):
        hits.remove("mul16")
    if (
        "wdm4" in hits
        and "mzi" in hits
        and _has(text, r"(?:using|with|based on) (?:a |an )?mzi")
    ):
        hits.remove("mzi")
    # A surrounding system can be context rather than a second requested design.
    if hits and _has(text, r"(?:for|inside|in|of|para|de) (?:a |an |the |un |una |el )?(?:[\w.]+ ){0,4}(?:gpu|cpu|adc)"):
        other = [i for i in other if i not in (3, 4)]
    if "popcount32" in hits:
        other = [i for i in other if i != 4]  # "ones counter" names this circuit, not a binary counter
    if "spdt" in hits and _has(text, "antenna switch"):
        other = [i for i in other if i != 6]
    domain = next(iter(other or domains), len(GROUPS) - 1)
    if "pll" in hits and "vco" in hits:
        domain = 3
    elif hits:
        domain = BENCHES[hits[0]][0]
    elif system:
        domain = 2
    question = QUESTIONS.get(
        domain, "What function, inputs and outputs should the design have?"
    )

    def select(key):
        if key not in rf.TASKS:
            return key
        values = carriers(key, text)
        if values:
            return rf.select(rf.family(key), values[0]) or rf.near(rf.family(key), values[0]) or key
        if fallback in available and rf.family(fallback) == rf.family(key):
            return fallback
        return next((name for name in rf.TASKS if rf.family(name) == rf.family(key) and name in available), key)

    def options(keys):
        return [k for name in keys if rf.family(name) == name and (k := select(name)) in available and not _conflict(k, text)]

    def answer(state, reason, candidates, *questions):
        return {
            "group": GROUPS[domain],
            "bench": candidates[0] if state == "ready" else "",
            "state": state,
            "reason": reason,
            "candidates": candidates,
            "questions": list(questions),
        }

    if (
        len(hits) > 1
        or (
            system
            and (
                not hits
                or _has(
                    text,
                    r"full|complete|entire|integrated|(?:front ?end|transceiver) (?:with|including)",
                )
            )
        )
        or (
            len(hits) + len(other) > 1
            and (_has(text, r"and|plus|with|then|including|or") or "+" in text)
        )
    ):
        choices = hits or (["lna", "pa", "spdt", "pll", "vco", "mixer"] if system else [])
        return answer(
            "multiple",
            "This design spans blocks that need separate tests.",
            options(choices),
            "Which block should we test first, or should we sketch the complete system?",
            "What signals and levels connect the blocks?",
            question,
        )
    if other:
        return answer(
            "unsupported",
            "No installed experiment models this circuit.",
            [],
            "Should we start with a concept and a verification plan?",
            question,
        )
    if (
        not hits
        and fallback in BENCHES
        and text
        # "Is this good for a radar receiver?" is about this design, not about a receiver.
        and (not set(domains) - {7} or _has(text, r"this|options? [ab]|opci[oó]n(?:es)? [ab]|este|esta"))
        and not _has(
            text,
            r"new (?:design|project|circuit)|(?:change|switch|move) to (?:a|an)|instead|"
            r"(?:dise[nñ]o|proyecto|circuito) nuevo|nuevo (?:dise[nñ]o|proyecto|circuito)|en vez de|en lugar de",
        )
    ):
        orders = _has(
            text,
            r"(?:design|build|create|make|need|want|dise[nñ]a|crea|haz|hazme|necesito|quiero|use|usa|add|a[nñ]ade)"
            r"(?: me| now| ahora)? (?:an?|un|una|the|el|la)",
        )
        if (
            _has(
                text,
                r"improve|refine|adjust|increase|reduce|decrease|lower|raise|tune|"
                r"rerun|optimi[sz]e|options?|bias|tail current|capacitance|"
                r"gain|noise|damping|power|settling|current",
            )
            # "it", "this" or "again" point at the design in a short sentence. In a long one they
            # are in any text, a shopping list too, so there some other word must be about a circuit.
            or len(text.split()) <= 6
            and _has(text, r"change|try|again|repeat|continue|same|it|this|that")
            or re.search(r"\d\s*(?:[tgmk]?hz|nm|ma|ff)\b", text)
            # A number that the test of this design measures is about this design, in any language.
            or asks.rows(fallback, text)[0]
            # A request that asks for no new thing is about the design it is written in, when it is a few
            # words, like "go on" or "why?", or when some word of it has to do with a circuit.
            or not orders
            and (len(text.split()) <= 4 or _has(text, ABOUT))
        ):
            hits = [fallback]
            domain = BENCHES[fallback][0]
            question = QUESTIONS[domain]
        elif not orders:
            # A shopping list written inside a design asks nothing of it, so nothing is sent for it.
            return {
                **answer(
                    "unclear",
                    "These words do not read like a request about this design.",
                    [],
                    "What should this design do or reach? Name a number, a part or what to change.",
                ),
                "aside": True,
            }
    if hits and hits[0] in rf.TASKS:
        # One test works at one carrier. Two that are far apart are two designs, or one of them is not needed.
        asked = sorted(set(carriers(hits[0], text)))
        tests = [rf.select(hits[0], f) or rf.near(hits[0], f) for f in asked]
        if len(asked) > 1 and len(set(tests)) > 1:
            named = " and ".join(f"{f:g} GHz" for f in (asked[0], asked[-1]))
            found = [k for k in dict.fromkeys(tests) if k in available]
            return answer(
                "multiple",
                f"The request names two frequencies, {named}. One test covers one of them."
                + ("" if all(tests) else f" There is no local test at {' or '.join(f'{f:g} GHz' for f, k in zip(asked, tests) if not k)}."),
                found,
                "Do you need both frequencies? If so, make one design for each. If not, say which one this design is for.",
            )
    if hits:
        bench = select(hits[0])
        scope = BENCHES[bench][2]
        reason = _conflict(bench, text, available)
        if reason or bench not in available:
            return answer(
                "unsupported",
                reason or f"The {scope} is unavailable here.",
                [],
                "Should we keep your requirements and develop a concept?",
                question,
            )
        return answer("ready", f"The request fits the {scope}.", [bench])
    keys = [k for k, (i, _, _) in BENCHES.items() if i in domains or domain >= 7]
    if _has(text, "amplifier"):
        keys = (
            ["lna", "pa"] if 2 in domains or _has(text, "ghz") else ["ota", "ota5t", "miller", "lna", "pa"]
        )
    elif _has(text, "oscillator"):
        keys = ["vco", "ringosc"]
    groups = set(domains) - {7}
    if len(groups) > 1:
        return answer(
            "multiple",
            "Several design domains are in scope.",
            options(keys),
            "Which block should we work on first?",
            question,
        )
    return answer(
        "unclear",
        "A specific circuit or function is still missing.",
        options(keys),
        question,
        "What measurement would tell you it works?",
    )


# Words of a request that is about a design, whatever it asks. General ones such as "it" or "more" are left out.
ABOUT = (
    r"circuits?|designs?|blocks?|chips?|transistors?|devices?|simulat\w*|tests?|layouts?|corners?|suppl(?:y|ies)|voltages?|"
    r"loads?|stab\w+|fast\w*|slow\w*|small\w*|larg\w*|bigger|better|worse|best|versions?|options?|values?|sizes?|sizing|"
    r"widths?|lengths?|wider|narrower|specs?|specifications?|limits?|margins?|temperatures?|frequenc\w+|bandwidth|outputs?|"
    r"inputs?|signals?|areas?|schematics?|netlists?|verilog|spice|parameters?|results?|measur\w*|explain|compare|verify|"
    r"clock|pins?|ports?|stages?|amplif\w*|oscillat\w*|filters?|cells?|gates?|wires?|"
    r"resist\w+|capacit\w+|induct\w+|coils?|mirrors?|diodes?|[np]mos|mosfets?|regulat\w+|phase|consum\w+|biased|"
    r"condensador\w*|bobinas?|espejos?|diodos?|fase|ruido|ganancia|potencia|corrientes?|consumo|"
    r"circuitos?|dise[nñ]os?|bloques?|transistor(?:es)?|dispositivos?|simul\w+|pruebas?|esquinas?|alimentaci[oó]n|tensi[oó]n|"
    r"cargas?|estable|r[aá]pid\w+|lent\w+|peque[nñ]\w+|mejor\w*|peor|versi[oó]n(?:es)?|opci[oó]n(?:es)?|valor(?:es)?|tama[nñ]os?|"
    r"anch\w+|l[ií]mites?|margen|temperaturas?|frecuencias?|salidas?|entradas?|se[nñ]al(?:es)?|[aá]rea|esquem\w+|resultados?|"
    r"mide|medir|medidas?|explica|compara|comprueba|reloj|etapas?|amplific\w+|oscil\w+|filtros?|celdas?|puertas?"
)


def digital(text, result):
    """A digital request with no test of its own: the user, or a model, writes the Verilog and the testbench."""
    if result["bench"] or result["state"] not in ("unsupported", "unclear", "multiple"):
        return False
    words = normalized(text)
    rest = any(_has(words, pattern) for i, pattern in OTHER.items() if i != 4) or any(
        _has(words, pattern) for k, (i, pattern, _) in BENCHES.items() if i != 4
    )
    return not rest and (result["group"] == GROUPS[4] or result["group"] in (GROUPS[-1], GROUPS[7]) and _has(words, LOGIC))


def classify(text):
    result = route(text, BENCHES)
    return result["group"], result["bench"]


ASKS = re.compile(
    r"^(?:(?:please|can you|could you|i want|i need|we need|we want|por favor|quiero|necesito|necesitamos)\s+(?:to\s+)?)*"
    r"(?:(?:design|build|make|create|simulate|compare|do|write|implement|develop|generate|dise[nñ]ar?|haz|hacer|crear?|simular?|escrib(?:e|ir)|implementar?|generar?)\s+)?(?:(?:me|us)\s+)?(?:(?:a|an|the|un|una|el|la)\s+)?",
    re.I,
)
TAIL = re.compile(
    r"(?:[\s,;:.(]+(?:a|an|the|for|with|and|or|of|in|to|at|as|from|that|which|under|below|over|than|less|more|least|most|up|un|una|el|la|de|del|con|y|para|en|que|a|menos|m[aá]s|m[aá]ximo|m[ií]nimo|hasta))+$", re.I
)


# "A RISC-V chip to test" is a RISC-V chip: why it is wanted does not name it.
PURPOSE = re.compile(r"\s+(?:to (?:test|try)(?: (?:it|out))?|for (?:testing|a test)|para probar(?:lo)?|de prueba)$", re.I)
VAGUE = re.compile(r"(?:\w+ ){0,2}(?:circuits?|chip|design|block|device|thing|circuito|dise[nñ]o|bloque|dispositivo|cosa)(?: \w+)?", re.I)
JOIN = re.compile(r"[\s(]+(?:that|which|who|with|and|for|to|using|under|below|over|que|con|y|para|usando|hasta)\s", re.I)


def short(text, most=56):
    """A name for a design, from the first thing its request says: no "Design a", cut between words."""
    request = str(text)
    text = " ".join(request.strip().splitlines()[0].split())
    own = ASKS.sub("", text)
    text = own[0].upper() + own[1:] if len(own) > 2 else text
    first = re.split(r"[,;:]\s|\.\s", text)[0]
    text = first if len(first) > 2 else text
    bare = PURPOSE.sub("", text.rstrip(" ."))
    text = bare if len(bare) > 2 else text
    if len(text) > most:
        # Cut where a thought ends: "that detects" without what it detects says nothing.
        ends = [hit for hit in JOIN.finditer(text) if 8 <= hit.start() <= most]
        whole = text[: most + 1].rsplit(" ", 1)[0] if " " in text[: most + 1] else text[:most]
        text, last, second = whole, ends[-1] if ends else None, TAIL.sub("", whole)
        if last:
            # "The breathing and the heartbeat of a patient" names two things. The second one stays
            # when it is a thing ("and the ...") and fits whole, up to a word such as "of".
            thing = re.match(r"(?:the|an?|its|their|el|la|los|las|un|una|su|sus)\s", text[last.end() :], re.I)
            both = last[0].strip(" (").lower() in ("and", "y") and thing and len(second) < len(whole) and len(second) > last.end()
            text = second if both else text[: last.start()]
        text = TAIL.sub("", text)
    text = text.rstrip(" ,;:.(-")
    if VAGUE.fullmatch(text):
        # "A small circuit that counts ones" is a population count, and "Small circuit" says nothing.
        found = [k for k in asks.KINDS if _has(normalized(request), BENCHES[k][1])]
        if len(found) == 1:
            spanish = bool(re.search(r"(?i)\b(?:un|una|que|circuito|dise[nñ]o|bloque)\b", request))
            text = re.sub(r"^\w+ ", "", asks.KINDS[found[0]][spanish])
            text = text[0].upper() + text[1:]
    return text or "Design"


def name(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[^\x00-\x1f]{1,96}", value.strip()
    ):
        raise ValueError("Enter a name of up to 96 characters.")
    context.check_text(value)
    return value.strip()


def read(root):
    path = root / "workspace.json"
    if path.is_symlink():
        raise ValueError("Invalid project metadata")
    if path.exists():
        meta = json.loads(path.read_text())
        # Re-evaluate old briefs when additional experiments become available.
        for item in meta["blocks"]:
            if not item["bench"] and not item.get("choice"):
                item["group"], item["suggested"] = classify(
                    item["name"] + " " + item["brief"]
                )
        return meta
    return {"blocks": [], "category": None, "favorite": False}


def group(root, meta):
    if meta["category"]:
        return meta["category"]
    if meta["blocks"] and meta["blocks"][0].get("choice") in BENCHES:
        return meta["blocks"][0]["group"]
    initial = classify(root.name)[0]
    if initial != GROUPS[-1]:
        return initial
    return next(
        (b["group"] for b in meta["blocks"] if b["group"] != GROUPS[-1]), initial
    )


def catalog(home):
    groups = list(GROUPS)
    custom = home / "categories.json"
    if custom.is_symlink():
        raise ValueError("Invalid category storage")
    if custom.exists():
        groups.extend(json.loads(custom.read_text()))
    items = []
    for root in sorted((home / "projects").iterdir()):
        if root.is_symlink() or not root.is_dir():
            continue
        meta = read(root)
        category = group(root, meta)
        if category not in groups:
            groups.append(category)
        items.append(
            {
                "name": root.name,
                "project_id": meta.get("project_id"),
                "design_provider": meta.get("design_provider", ""),
                "title": meta.get("title") or root.name,
                "category": category,
                "auto": not meta["category"],
                "favorite": meta["favorite"],
                "count": len(meta["blocks"]),
                "plan": (root / "plan.json").is_file(),
            }
        )
    return {"groups": groups, "items": items, "builtins": len(GROUPS)}


def free(home, value, but=""):
    """A title that no other project uses. The folder of a project keeps its first name for good."""
    title = name(value)
    for item in catalog(home)["items"]:
        if item["name"] != but and title.casefold() in (item["name"].casefold(), item["title"].casefold()):
            raise ValueError("A project with that name already exists.")
    return title


def deleted(home):
    """Projects that were deleted here. Each one is a folder that waits to be restored."""
    base = home / "deleted"
    if base.is_symlink() or not base.is_dir():
        return []
    found = []
    for root in sorted(base.iterdir(), reverse=True):
        hit = re.fullmatch(r"(\d{8}-\d{6})-(.+)", root.name)
        if hit and root.is_dir() and not root.is_symlink():
            meta = read(root)
            found.append({"id": root.name, "name": hit[2], "title": meta.get("title") or hit[2], "when": hit[1], "count": len(meta["blocks"])})
    return found


def another(home, value, *, restoring=""):
    """Keep archived project paths reserved, even when a different tab makes a copy."""
    plain = " ".join(re.sub(r"[^\w .()+-]", " ", value).split()).lstrip(" .()+-")[:80] or "Project"
    used = {p.name.casefold() for p in (home / "projects").iterdir()}
    # Copies keep their source design IDs. A stale page may still address
    # one of those IDs in a deleted copy. Only a restore may reuse its path.
    archive = home / "deleted"
    if not archive.is_symlink() and archive.is_dir():
        for path in archive.iterdir():
            hit = re.fullmatch(r"\d{8}-\d{6}-(.+)", path.name)
            if hit and path.name != restoring:
                used.add(hit[1].casefold())
    return next(n for n in itertools.chain([plain], (f"{plain} {i}" for i in itertools.count(2))) if n.casefold() not in used)


def derived(root):
    """What a copy of a project leaves out, for shutil.copytree. Every other file is kept, whatever its name."""

    def skip(path, names):
        at = Path(path).relative_to(root).parts
        if not at:
            # Saved systems name the versions of the project they were made in, so they stay with it.
            return {"systems"} & set(names)
        inside = at[2:] if len(at) > 2 and at[0] == "blocks" else at
        # Pictures belong to the old path, can be drawn again, and may be half written at this moment.
        drawn = len(inside) == 2 and inside[0] == "builds" or len(inside) == 4 and inside[:2] == ("verilog", "runs") and inside[3] == "layout"
        return {"litho"} & set(names) if drawn else set()

    return skip


def move(home, req):
    """Rename, copy, delete or restore a whole project. Nothing is erased."""
    op, folder_ = req["op"], home / "projects"
    if op == "project-restore":
        item = next((d for d in deleted(home) if d["id"] == req.get("id")), None)
        if not item:
            raise ValueError("That project is not among the deleted ones.")
        source, used = home / "deleted" / item["id"], {i["title"].casefold() for i in catalog(home)["items"]}
        title = next(t for t in itertools.chain([item["title"]], (f"{item['title']} {i}" for i in itertools.count(2))) if t.casefold() not in used)
        made = another(home, item["name"], restoring=item["id"])
        os.rename(source, folder_ / made)
        meta = read(folder_ / made)
        meta["title"] = title
        context.save(folder_ / made / "workspace.json", json.dumps(meta))
        return made
    root = folder_ / req["project"]
    if op == "project-rename":
        meta = read(root)
        meta["title"] = free(home, req["name"], root.name)
        context.save(root / "workspace.json", json.dumps(meta))
        return root.name
    if op == "project-copy":
        title = free(home, req["name"])
        made = another(home, title)
        # The copy is finished outside the catalog and enters it in one step, so a failed one never shows.
        try:
            with tempfile.TemporaryDirectory(prefix=".copy-", dir=home, ignore_cleanup_errors=True) as temp:
                staged = Path(temp) / "project"
                shutil.copytree(root, staged, symlinks=True, ignore=derived(root))
                meta = read(staged)
                meta.update(title=title, favorite=False, project_id=uuid.uuid4().hex)
                context.save(staged / "workspace.json", json.dumps(meta))
                os.rename(staged, folder_ / made)
        except OSError as exc:
            raise ValueError("The project could not be copied. Nothing was added. Check the free disk space and try again.") from exc
        return made
    if op == "project-delete":
        base = home / "deleted"
        if base.is_symlink():
            raise ValueError("Invalid project folder")
        base.mkdir(mode=0o700, exist_ok=True)
        os.rename(root, base / f"{datetime.now():%Y%m%d-%H%M%S}-{root.name}")
        return True
    raise ValueError("Unknown project operation")


def block(meta, key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{16}", key):
        raise ValueError("Invalid design ID")
    for item in meta["blocks"]:
        if item["id"] == key:
            return item
    raise ValueError("Design not found in this project")


def folder(root, key):
    block(read(root), key)
    base = root / "blocks"
    dest = base / key
    if base.is_symlink() or dest.is_symlink() or not dest.is_dir():
        raise ValueError("Invalid design folder")
    return dest


def create(root, meta, title, brief, parent, bench=""):
    if not isinstance(parent, str):
        raise TypeError("Invalid parent ID")
    if parent:
        block(meta, parent)
    # Two designs with one name cannot be told apart in a list.
    used = {b["name"].casefold() for b in meta["blocks"]}
    title = next(t for t in itertools.chain([title], (f"{title[:90]} {i}" for i in itertools.count(2))) if t.casefold() not in used)
    key = uuid.uuid4().hex[:16]
    base = root / "blocks"
    if base.is_symlink():
        raise ValueError("Invalid design storage")
    for d in ("jobs", "profiles", "designs", "experiments"):
        (base / key / d).mkdir(mode=0o700, parents=True)
    category, suggested = classify(title + " " + brief)
    item = {
        "id": key,
        "name": title,
        "brief": brief,
        "group": category,
        "parent": parent,
        "bench": bench,
        "suggested": suggested,
    }
    meta["blocks"].append(item)
    return item


def change(root, req, available):
    op = req["op"]
    meta = read(root)
    result = True
    if op == "organize":
        if "category" in req:
            value = req["category"]
            meta["category"] = name(value) if value is not None else None
        if "favorite" in req:
            meta["favorite"] = req["favorite"] is True
    elif op == "new-block":
        brief = req["brief"]
        if not isinstance(brief, str) or not 1 <= len(brief.strip()) <= 8000:
            raise ValueError("Describe a design in up to 8,000 characters.")
        context.check_text(brief)
        title = name(req.get("name") or short(brief))
        choice = req.get("choice", "auto")
        if choice not in ("auto", "concept", "verilog"):
            allowed = route(brief, set(available) | set(studies.PARAMS))["candidates"]
            if choice not in allowed:
                raise ValueError("Choose a compatible experiment before saving.")
        item = create(root, meta, title, brief.strip(), req.get("parent", ""))
        result = item["id"]
        if choice == "concept":
            item.update(choice=choice, suggested="")
        elif choice == "verilog":
            item.update(choice=choice, suggested="", group=GROUPS[4])
        elif choice != "auto":
            item.update(
                choice=choice, suggested=choice, group=GROUPS[BENCHES[choice][0]]
            )
    elif op == "restore-block":
        back = next((g for g in meta.get("removed", []) if g[0]["id"] == req["key"]), None)
        if not back:
            raise ValueError("That design is not among the deleted ones.")
        meta["removed"].remove(back)
        if back[0]["parent"] not in {b["id"] for b in meta["blocks"]}:
            back[0]["parent"] = ""
        meta["blocks"].extend(back)
    else:
        item = block(meta, req["key"])
        if op == "remove-block":
            # The parts of a design go with it, and all of them come back together.
            gone = [item]
            for other in gone:
                gone.extend(b for b in meta["blocks"] if b["parent"] == other["id"])
            for path in [root / "plan.json", *(root / "systems").glob("*.json")]:
                if path.is_file() and not path.is_symlink() and any(b["id"] in path.read_text() for b in gone):
                    raise ValueError("The system of this project uses this design, so it stays.")
            meta["blocks"] = [b for b in meta["blocks"] if b not in gone]
            meta["removed"] = [gone, *meta.get("removed", [])]
        elif op == "rename-block":
            item["name"] = name(req["name"])
            if not item["bench"] and not item.get("choice"):
                item["group"], item["suggested"] = classify(
                    item["name"] + " " + item["brief"]
                )
        elif op == "bind":
            bench = req["bench"]
            if item["bench"] or bench not in (*available, *studies.PARAMS):
                raise ValueError(
                    "Choose an available testbench for an unassigned design."
                )
            item["bench"] = bench
            if bench in meta.get("defaults", {}):
                item["defaults"] = meta["defaults"][bench]
        elif op == "use-verilog":
            if item["bench"]:
                raise ValueError("This design already has a test of its own.")
            item.update(choice="verilog", suggested="", group=GROUPS[4])
        elif op == "expand-pll":
            if item["bench"] != "pll" or item.get("expanded"):
                raise ValueError("Choose a PLL without generated blocks.")
            for title, brief in PLL_BLOCKS:
                create(root, meta, title, brief, item["id"])
            item["expanded"] = True
        elif op == "add-parts":
            found = parts(item["brief"], available)
            if not found or item.get("expanded"):
                raise ValueError("No list of parts for this design.")
            whole = " ".join(item["brief"].replace(asks.PART_OF, "").split())[:400]
            result = []
            for part in found["items"]:
                child = create(root, meta, part["name"], part["brief"] + f"\n{asks.PART_OF}{whole}", item["id"], part["bench"])
                if part["bench"]:
                    child.update(choice=part["bench"], suggested=part["bench"], group=GROUPS[BENCHES[part["bench"]][0]])
                else:
                    child.update(choice="concept", suggested="", group=item["group"])
                result.append(child["id"])
            item["expanded"] = True
        else:
            raise ValueError("Unknown project operation")
    context.save(root / "workspace.json", json.dumps(meta))
    return result


def category(home, req):
    old = req.get("previous")
    new = name(req["name"])
    index = catalog(home)
    if new.casefold() in {s.casefold() for s in index["groups"]}:
        raise ValueError("That category already exists.")
    if old and (old in GROUPS or old not in index["groups"]):
        raise ValueError("Choose a custom category to rename.")
    custom = [s for s in index["groups"] if s not in GROUPS and s != old]
    if old:
        for item in index["items"]:
            if item["category"] == old:
                root = home / "projects" / item["name"]
                meta = read(root)
                meta["category"] = new
                context.save(root / "workspace.json", json.dumps(meta))
    context.save(home / "categories.json", json.dumps(custom + [new]))
    return new


def save_circuit(root, title, data):
    """Saving creates a design, leaving any earlier run intact."""
    meta = read(root)
    item = create(root, meta, name(title), "Circuit simulator", "")
    item.update(choice="circuit", suggested="", group=GROUPS[1])
    path = root / "blocks" / item["id"] / "circuit.json"
    context.save(path, json.dumps(data, allow_nan=False, ensure_ascii=False))
    context.save(root / "workspace.json", json.dumps(meta))
    return item


def save_verilog(root, title):
    """A design for the Verilog files of the Tools page. Its folder is filled by the caller."""
    meta = read(root)
    item = create(root, meta, name(title), "Digital circuit in Verilog", "")
    item.update(choice="verilog", suggested="", group=GROUPS[4])
    return item, root / "blocks" / item["id"], lambda: context.save(root / "workspace.json", json.dumps(meta))


def open_circuit(root, key):
    path = folder(root, key) / "circuit.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size>32_000_000:
        raise ValueError("Choose a saved circuit.")
    return json.loads(path.read_text())
