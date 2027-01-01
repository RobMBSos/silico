"""Simulate a circuit of your own: a SPICE netlist or an xschem drawing, on the models of a kit.

The circuit is the user's text. Silicø adds the models, the analysis and the readings, and
says which lines of the file it left out. ngspice runs in a container with no network that
sees one temporary folder and nothing else.
"""

import json
import math
import re
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from harness import cli

PDKS = "/foss/pdks"
IHP = f"{PDKS}/ihp-sg13g2/libs.tech/ngspice"
GF = f"{PDKS}/gf180mcuD/libs.tech/ngspice"
CORNERS = ("tt", "ss", "ff", "sf", "fs")
GF_MOS = {"tt": "typical", "ss": "ss", "ff": "ff", "sf": "sf", "fs": "fs"}
OSDI = ("psp103", "psp103_nqs", "r3_cmc", "mosvar")


def ihp(corner):
    return [
        f".lib {IHP}/models/cornerMOSlv.lib mos_{corner}",
        f".lib {IHP}/models/cornerMOShv.lib mos_{corner}",
        f".lib {IHP}/models/cornerRES.lib res_typ",
        f".lib {IHP}/models/cornerCAP.lib cap_typ",
        f".lib {IHP}/models/cornerHBT.lib hbt_typ",
        f".lib {IHP}/models/cornerDIO.lib dio_tt",
    ]


def gf(corner):
    other = {"sf": "typical", "fs": "typical"}.get(corner, GF_MOS[corner])
    return [
        f".include {GF}/design.ngspice",
        f".lib {GF}/sm141064.ngspice {GF_MOS[corner]}",
        *(
            f".lib {GF}/sm141064.ngspice {part}_{other}"
            for part in ("res", "moscap", "mimcap", "diode", "bjt")
        ),
    ]


# name, what the models need, and how ngspice names the transistor inside a kit's subcircuit
KITS = {
    "sky130A": {
        "name": "SkyWater SKY130",
        "models": lambda corner: [
            f".lib {PDKS}/sky130A/libs.tech/ngspice/sky130.lib.spice {corner}"
        ],
        "inside": ("m", "m{model}"),
        "mos": r"sky130_fd_pr__(?:special_)?(?:n|p|rf_n|rf_p)fet_\w+",
    },
    "ihp-sg13g2": {
        "name": "IHP SG13G2",
        "models": ihp,
        "inside": ("n", "n{model}"),
        "mos": r"sg13_(?:lv|hv)_[np]mos\w*",
    },
    "gf180mcuD": {
        "name": "GlobalFoundries GF180MCU",
        "models": gf,
        "inside": ("m", "m0"),
        "mos": r"[np]fet_\w+",
    },
    "ideal": {"name": "Ideal parts only", "models": lambda corner: [], "mos": None},
}
KINDS = ("op", "dc", "ac", "tran", "noise")
KEEP = (".subckt", ".ends", ".param", ".model", ".global", ".func", ".ic", ".nodeset")
SKIP = (".end", ".title", "**.subckt", "**.ends", "**")
NODE = r"[\w.#+\-\[\]<>:$!]{1,80}"
# Nodes that follow the name on a line, by its first letter.
PINS = dict(r=2, c=2, l=2, v=2, i=2, d=2, b=2, e=4, g=4, f=2, h=2, q=3, m=4, j=3, s=4, w=2, t=4)  # fmt: skip
VALUE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?(meg|mil|[tgkmunpfa])?[a-z]*", re.IGNORECASE)  # fmt: skip
SCALE = dict(t=1e12, g=1e9, meg=1e6, k=1e3, m=1e-3, u=1e-6, n=1e-9, p=1e-12, f=1e-15, a=1e-18, mil=25.4e-6)  # fmt: skip
LIMIT = 200000
TIMEOUT = 120
LOCK = threading.Lock()
# Every sample of the last runs, for the CSV. The page itself gets a shorter drawing.
SAMPLES = {}


def number(text):
    """A SPICE number such as 10meg or 2.5u."""
    if type(text) not in (int, float, str) or len(str(text)) > 64:
        raise ValueError("Use a short number.")
    if type(text) in (int, float):
        value = float(text)
    else:
        found = VALUE.fullmatch(str(text).strip().replace(",", ".").replace("µ", "u"))
        if not found:
            raise ValueError(f"“{str(text)[:30]}” is not a number such as 10k or 2.5u.")
        digits = re.match(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?", found[0], re.I)[0]
        value = float(digits) * SCALE.get((found[1] or "").lower(), 1)
    if not math.isfinite(value):
        raise ValueError("Use finite numbers.")
    return value


def joined(text):
    """Lines of the file with their continuations put back together."""
    out = []
    for raw in text.replace("\r", "").split("\n"):
        line = re.split(r"\s\$\s|;", raw)[0].strip()
        if line.startswith("+") and out:
            out[-1] += " " + line[1:].strip()
        else:
            out.append(line)
    return out


def words_of(line):
    """Words of a line. A formula in quotes or braces is one word, and so is name=value."""
    line = re.sub(r"\s*=\s*", "=", line)
    return re.findall(r"""(?:'[^']*'|"[^"]*"|\{[^}]*\}|[^\s'"{])+""", line)


def is_part(line, blocks):
    """Whether the first line of a file is a part. SPICE takes it as the title."""
    words = words_of(line)
    if line.startswith(".") or not words or words[0][0].lower() not in {*PINS, "x"}:
        return line.startswith(".")
    if len(words) < 4:
        return False
    return any(w.lower() in blocks or "=" in w or VALUE.fullmatch(w) for w in words[3:])


def read(text):
    """The circuit inside a netlist: what is kept, what is left out, its nodes and sources."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Paste a SPICE netlist first.")
    if len(text.encode()) > LIMIT:
        raise ValueError("Use a netlist of up to 200 kB.")
    if "\x00" in text:
        raise ValueError("This is not a text netlist.")
    lines = joined(text)
    blocks = {
        line.split()[1].lower(): line.split()[2:]
        for line in lines
        if line.lower().startswith(".subckt ") and len(line.split()) > 1
    }
    kept, dropped, control, first = [], [], False, True
    for line in lines:
        low = line.lower()
        if not line:
            continue
        if control:
            control = not low.startswith(".endc")
            continue
        if low.startswith(".control"):
            control = True
            dropped.append(".control block")
            continue
        if line.startswith("*"):
            first = False
            continue
        if first:
            first = False
            if not is_part(line, blocks):
                continue
        if "`" in line:
            raise ValueError("Remove command substitutions from the circuit.")
        if low.startswith("."):
            word = low.split()[0]
            if word in KEEP:
                kept.append(line)
            elif word not in SKIP:
                dropped.append(line[:90])
        elif low[0] in PINS or low[0] == "x":
            kept.append(line)
        else:
            raise ValueError(f"This line is not SPICE: {line[:60]}")
    nodes, sources, devices, depth = [], [], [], 0
    drives, supplies = {}, {}
    for index, line in enumerate(kept):
        low = line.lower()
        if low.startswith(".subckt"):
            depth += 1
        elif low.startswith(".ends"):
            depth -= 1
        elif depth == 0 and not low.startswith("."):
            words = [w for w in words_of(low) if "=" not in w]
            letter = low[0]
            pins = words[1:-1] if letter == "x" else words[1 : 1 + PINS[letter]]
            nodes += [p for p in pins if re.fullmatch(NODE, p)]
            if not words or not re.fullmatch(r"[a-z][\w.+-]{0,79}", words[0]):
                raise ValueError("Use simple part names such as Vin or X1.")
            devices.append(words[0])
            if letter in "vi":
                name = words[0]
                sources.append(name)
                spec = low.split(maxsplit=3)
                ac = re.search(
                    r"\bac(?:\s*=\s*|\s+)([^,\s]+)", spec[3] if len(spec) > 3 else ""
                )
                if ac and (not VALUE.fullmatch(ac[1]) or number(ac[1])):
                    drives[name] = (
                        pins[0]
                        if letter == "v" and len(pins) == 2 and pins[1] in ("0", "gnd")
                        else ""
                    )
                dc = spec[3].split() if len(spec) > 3 else []
                if dc[:1] == ["dc"]:
                    dc = dc[1:]
                if (
                    letter == "v"
                    and len(dc) == 1
                    and VALUE.fullmatch(dc[0])
                    and 0 < abs(number(dc[0])) <= 1000
                ):
                    supplies[name] = (index, number(dc[0]))
    if depth:
        raise ValueError("A .subckt in this netlist has no .ends.")
    nodes = [n for n in dict.fromkeys(nodes) if n not in ("0", "gnd")]
    return {
        "lines": kept,
        "left_out": dropped,
        "nodes": nodes[:200],
        "sources": sources[:60],
        "drives": drives,
        "supplies": supplies,
        "blocks": {k: v for k, v in blocks.items()},
        "ready": bool(sources) and bool(devices),
    }


def transistors(lines, kit):
    """Every MOS transistor of the circuit as (path, internal name, is PMOS), through its blocks."""
    rule = KITS[kit]["mos"]
    if not rule:
        return []
    blocks, body = {}, []
    here = body
    for line in lines:
        low = line.lower()
        if low.startswith(".subckt"):
            here = blocks.setdefault(low.split()[1], [])
        elif low.startswith(".ends"):
            here = body
        elif low[0] == "x":
            here.append([w for w in words_of(low) if "=" not in w])
    found, (letter, inner) = [], KITS[kit]["inside"]

    visits = 0

    def walk(parts, path, depth):
        nonlocal visits
        for words in parts:
            visits += 1
            if (
                visits > 10000
                or not words
                or not re.fullmatch(r"x[\w.+-]{0,79}", words[0])
            ):
                raise ValueError("Check the block names and nesting.")
            name, model = ".".join([*path, words[0]]), words[-1]
            if re.fullmatch(rule, model):
                found.append((name, f"{letter}.{name}.{inner.format(model=model)}", bool(re.search(r"pfet|pmos", model)), model))  # fmt: skip
            elif model in blocks and depth < 8:
                walk(blocks[model], [*path, words[0]], depth + 1)
            if len(found) >= 120:
                return

    walk(body, [], 0)
    return found[:120]


def fastest(lines):
    """The highest frequency of the sources, and whether the time step surely follows every one."""
    top, sure = 0.0, True
    for line in lines:
        kind = line[0].lower()
        if re.search(r"\btime\b", line, re.IGNORECASE) and (kind in ".beg" or re.search(r"[={'\"]", line)):
            # A formula of time can repeat at any rate, also inside a function that a source calls.
            sure = False
        if kind not in "vi":
            continue
        # The name and the two nodes come first, and a node may be called sin.
        rest, formula = "".join(line.split(None, 3)[3:]), True
        # A formula in braces or quotes is one value, whatever it holds.
        while formula:
            rest, formula = re.subn(r"\{[^{}]*\}|'[^']*'|\"[^\"]*\"", " § ", rest)
        found = re.search(r"\b(sin|pulse|sffm|am|pwl|trnoise|trrandom)\b\s*\(?([^)]*)", rest, re.IGNORECASE)  # fmt: skip
        if not found:
            continue
        shape = found[1].lower()
        words = re.split(r"\b[ad]c\b", found[2].lower())[0].replace(",", " ").split()
        values = []
        for word in words:
            try:
                values.append(abs(number(word)))
            except ValueError:
                values.append(None)
        # Anything but a number, a formula or a name may hide where one value ends and the next begins.
        if any(v is None and not re.fullmatch(r"§|[a-z_]\w*", word) for v, word in zip(values, words)):
            sure = False
        if shape == "pwl":
            # A supply ramp or one pulse has few corners. A longer list can be a wave.
            sure = sure and None not in values and len(values) <= 12
        elif shape in ("sin", "pulse"):
            place = 2 if shape == "sin" else 6
            if len(values) <= place:
                continue
            if values[place] is None:
                sure = False
            if values[place]:
                top = max(top, values[place] if place == 2 else 1 / values[place])
        else:
            # The carrier sits at a different place in each ngspice version.
            sure = False
            top = max([top, *(v for v in values if v)])
    return top, sure


def analysis(raw, circuit):
    """The ngspice command of one analysis, checked against the circuit."""
    if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
        raise ValueError("Choose an analysis.")
    kind = raw["kind"]
    source = str(raw.get("source", "")).lower()
    if kind in ("dc", "noise") and source not in circuit["sources"]:
        raise ValueError("Choose a source of the circuit.")
    if kind == "op":
        return kind, "", {}
    if kind == "dc":
        start, stop = number(raw.get("start")), number(raw.get("stop"))
        if max(abs(start), abs(stop)) > 1e6:
            raise ValueError("Use sweep values between −1e6 and 1e6.")
        if start == stop:
            raise ValueError("Start and stop of the sweep must differ.")
        return kind, f"dc {source} {start:g} {stop:g} {(stop - start) / 400:.10g}", {"source": source}  # fmt: skip
    if kind == "tran":
        stop = number(raw.get("stop"))
        if not 1e-15 < stop <= 10:
            raise ValueError("Use a stop time from 1 fs to 10 s.")
        # Steps that skip over a cycle would show a slower wave that is not there.
        top, sure = fastest(circuit["lines"])
        step = min(stop / 2000, 1 / (20 * top)) if top else stop / 2000
        if stop / step > 100_000:
            raise ValueError(f"The fastest source repeats {stop * top:.0f} times. Use a stop time of up to {5000 / top:.3g} s.")  # fmt: skip
        return kind, f"tran {step:.6g} {stop:.6g} 0 {step:.6g}", {"sure": sure}
    start, stop = number(raw.get("start")), number(raw.get("stop"))
    if not 1e-12 <= start < stop <= 1e13:
        raise ValueError("Use frequencies from above 0 Hz, with start below stop.")
    span = math.log10(stop / start)
    points = max(5, min(50, int(1500 / max(span, 1))))
    if not circuit["drives"] or (kind == "noise" and source not in circuit["drives"]):
        raise ValueError(
            "There is no AC drive. Add a nonzero value such as ac 1 to the input source."
        )
    if kind == "ac":
        reference = raw.get("reference", "")
        if not isinstance(reference, str) or (
            reference and reference.lower() not in circuit["nodes"]
        ):
            raise ValueError("Choose an AC input node or use output voltage.")
        return (
            kind,
            f"ac dec {points} {start:g} {stop:g}",
            {"reference": reference.lower()},
        )
    node = str(raw.get("node", "")).lower()
    if node not in circuit["nodes"]:
        raise ValueError("Choose the output node of the noise analysis.")
    return kind, f"noise v({node}) {source} dec {points} {start:g} {stop:g}", {"node": node, "source": source}  # fmt: skip


SIZES = ("id", "gm", "gds", "vgs", "vds", "vth", "vdsat", "cgg")
PSP = dict(id="ids", vdsat="vdss")


def vector(kit, inner, field):
    key = PSP.get(field, field) if kit == "ihp-sg13g2" else field
    return f"@{inner}[{key}]"


def deck(circuit, kit, corner, temp, chosen, probes, parts, *, models=None):
    """The file that ngspice runs: the models, the circuit as written, then the analysis."""
    kind, command, settings = chosen
    tail = [
        ".control",
        "set num_threads=1",
        "set wr_singlescale",
        "set numdgt=9",
        "set noaskquit",
        "op",
    ]
    tail += [f"echo node {n}\nprint v({n})" for n in circuit["nodes"][:60]]
    tail += [
        f"echo part {k} {field}\nprint {vector(kit, inner, field)}"
        for k, (_, inner, _, _) in enumerate(parts)
        for field in SIZES
    ]
    if kind == "devices":
        names = " ".join(probes)
        # Some GF180 models report zero Cgg in a DC sweep. Read a full operating
        # point at each gate voltage, including charge derivatives.
        tail += [
            "set appendwrite",
            command,
            "alter v1 $v",
            "op",
            "setscale v(g)",
            f"wrdata curves_{corner}.dat {names}",
            "destroy $curplot",
            "end",
        ]
    elif kind in ("dc", "tran"):
        names = " ".join(f"v({n})" for n in probes)
        currents = " ".join(f"i({s})" for s in circuit["sources"][:6] if s[0] == "v")
        tail += [command, f"wrdata curves_{corner}.dat {names} {currents}".rstrip()]
    elif kind == "ac":
        tail += [command]
        for k, n in enumerate(probes):
            ref = settings["reference"]
            response = f"v({n})" + (f"/v({ref})" if ref else "")
            tail += [
                f"let db{k} = db({response})",
                f"let ph{k} = 180/pi*cph({response})",
            ]
        names = " ".join(f"db{k} ph{k}" for k in range(len(probes)))
        tail += [f"wrdata curves_{corner}.dat {names}"]
    elif kind == "noise":
        tail += [
            command,
            "setplot noise1",
            f"wrdata curves_{corner}.dat onoise_spectrum inoise_spectrum",
            "setplot noise2",
            "echo total out\nprint onoise_total",
            "echo total in\nprint inoise_total",
        ]
    tail += ["echo finished", "quit", ".endc", ".end"]
    return "\n".join(
        [
            f"* Circuit of the user on {KITS[kit]['name']}, corner {corner}, {temp:g} C",
            *(KITS[kit]["models"](corner) if models is None else models),
            f".temp {temp:g}",
            *circuit["lines"],
            *tail,
            "",
        ]
    )


def container(folder, command, timeout=TIMEOUT, *, name=None):
    """Run one command in the tools image. Only this temporary folder is visible to it."""
    name = name or "silico-bench-" + uuid.uuid4().hex[:12]
    try:
        return subprocess.run(
            [
                "docker", "run", "--rm", "--pull=never", "--network", "none", "--name", name, *cli.run_as(),
                "--cpus=4", "--memory=3g", "--pids-limit=256", "-v", f"{folder}:/out", "-w", "/out",
                "--entrypoint", "/bin/bash", cli.circuit_image(), "-lc", command,
            ],
            check=False, capture_output=True, timeout=timeout,
        )  # fmt: skip
    except FileNotFoundError:
        raise ValueError("Simulation needs Docker. Install it and try again.") from None
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "kill", name], capture_output=True, check=False)
        raise ValueError(
            f"The simulation exceeded {timeout} seconds. Use a shorter time or a smaller sweep."
        ) from None


REASONS = (
    (r"could not find a valid modelname|unable to find definition of model (\S+)", "A part uses a model that this kit does not have."),
    (r"singular matrix:? *check nodes? (\S+)", "Node {0} has no path to ground. Connect it or add a large resistor to 0."),
    (r"(?:no|failed|too many).*(?:convergence|iterations)|timestep too small", "ngspice found no stable solution. Check the supplies and the bias."),
    (r"no such vector (\S+)", "ngspice does not know {0} in this circuit."),
    (r"Undefined parameter \[?(\w+)", "The parameter {0} has no value."),
)  # fmt: skip


def explain(log):
    found = re.search(r"unknown subckt: *(\S+ .*)", log, re.IGNORECASE)
    if found:
        words = [w for w in words_of(found[1]) if "=" not in w]
        return f"The kit has no part called {words[-1][:80]} (line {words[0][:40]})."
    for pattern, text in REASONS:
        found = re.search(pattern, log, re.IGNORECASE)
        if found:
            return text.format(*(str(g or "")[:80] for g in found.groups()))
    return "ngspice could not run this circuit. Its own messages are below."


def operating(log, circuit, parts):
    """Node voltages and one row per transistor, from what ngspice printed."""
    volts, rows = {}, [{} for _ in parts]
    pattern = r"^(node|part) (\S+)(?: (\w+))?\n[^\n=]*= *([-+\d.eE]+)"
    for kind, name, field, value in re.findall(pattern, log, re.MULTILINE):
        try:
            value = float(value)
        except ValueError:
            continue
        if not math.isfinite(value):
            continue
        if kind == "node":
            volts[name] = value
        else:
            rows[int(name)][field] = value
    devices = []
    for (path, _, p, model), row in zip(parts, rows):
        if not {"id", "gm", "vds", "vdsat"} <= set(row):
            continue
        now = {k: abs(v) if k != "vds" else v for k, v in row.items()}
        current, gm, gds = now["id"], now["gm"], now.get("gds") or 0
        out = {
            "name": path,
            "model": model,
            "pmos": p,
            **row,
            "state": "off"
            if current < 1e-9
            else "saturated"
            if abs(row["vds"]) >= now["vdsat"]
            else "linear",
        }
        if current > 1e-12:
            out["gm_id"] = gm / current
        if gds > 1e-15:
            out["gain"] = gm / gds
        if now.get("cgg"):
            out["ft"] = gm / (2 * math.pi * now["cgg"])
        devices.append(out)
    return {n: volts[n] for n in circuit["nodes"] if n in volts}, devices


def cross(x, y, level):
    """Where a curve first falls through a level, on a logarithmic x axis."""
    for k in range(1, len(x)):
        if y[k - 1] >= level > y[k]:
            part = (y[k - 1] - level) / (y[k - 1] - y[k])
            return x[k - 1] * (x[k] / x[k - 1]) ** part, part, k
    return None


def readings(kind, curve, probes, totals, settings=None):
    """The few numbers a designer looks for first, per probed node."""
    x, found = curve["x"], []
    settings = settings or {}

    def put(name, value, unit):
        found.append({"name": name, "value": value, "unit": unit})

    if kind == "noise":
        for key, label in (("out", "Total noise at the output"), ("in", "Total noise referred to the input")):  # fmt: skip
            if key in totals:
                put(
                    label,
                    totals[key],
                    "A"
                    if key == "in" and settings.get("source", "").startswith("i")
                    else "V",
                )
        return found
    for n in probes:
        if kind == "ac":
            y, phase = curve["series"][n], curve["phase"][n]
            if not settings.get("reference"):
                put(f"{n}: voltage at {x[0]:g} Hz", y[0], "dBV")
                continue
            put(f"{n}: gain at {x[0]:g} Hz", y[0], "dB")
            half = cross(x, y, y[0] - 3.0103)
            if half:
                put(f"{n}: bandwidth at −3 dB", half[0], "Hz")
            one = cross(x, y, 0) if y[0] > 0 else None
            if one:
                freq, part, k = one
                put(f"{n}: unity gain frequency", freq, "Hz")
                put(f"{n}: phase turned at unity gain", phase[k - 1] + (phase[k] - phase[k - 1]) * part - phase[0], "°")  # fmt: skip
        else:
            y = curve["series"][n]
            put(f"{n}: lowest", min(y), "V")
            put(f"{n}: highest", max(y), "V")
            if kind == "tran":
                late = [(a, b) for a, b in zip(x, y) if a >= x[-1] / 2]
                high, low = max(b for _, b in late), min(b for _, b in late)
                mid = (high + low) / 2
                rise = [
                    a + (mid - b) * (c - a) / (d - b)
                    for (a, b), (c, d) in zip(late, late[1:])
                    if b < mid <= d
                ]
                # Ten samples a cycle at least, or the frequency may be one that is not there.
                if settings.get("sure", True) and high - low > 1e-3 and len(rise) > 2 and len(late) >= 10 * len(rise):  # fmt: skip
                    put(f"{n}: frequency in the second half", (len(rise) - 1) / (rise[-1] - rise[0]), "Hz")  # fmt: skip
    return found


def thinned(curve, most=2500):
    """The same curve with fewer points to draw: the lowest and highest sample of every stretch.

    Taking one sample in n would hit a fast wave at nearly the same phase each time and
    draw a slow one that is not there.
    """
    count, columns = len(curve["x"]), [*curve["series"].values(), *curve["phase"].values()]
    if count <= most:
        return curve
    stretches = max(250, most // (2 * len(columns)))
    keep = {0, count - 1}
    for k in range(stretches):
        part = range(k * count // stretches, (k + 1) * count // stretches)
        for column in columns:
            keep |= {min(part, key=column.__getitem__), max(part, key=column.__getitem__)}
    keep = sorted(keep)
    pick = lambda column: [column[k] for k in keep]  # noqa: E731
    return {
        "x": pick(curve["x"]),
        "series": {n: pick(c) for n, c in curve["series"].items()},
        "phase": {n: pick(c) for n, c in curve["phase"].items()},
        "samples": count,
    }


def curves(path, kind, circuit, probes):
    rows = [list(map(float, line.split())) for line in path.read_text().splitlines()]
    if not rows or any(len(r) != len(rows[0]) for r in rows) or not all(math.isfinite(v) for r in rows for v in r):  # fmt: skip
        raise ValueError("ngspice wrote incomplete curves. Try a shorter analysis.")
    columns = [list(c) for c in zip(*rows)]
    out = {"x": columns[0], "series": {}, "phase": {}}
    if kind == "ac":
        if len(columns) != 1 + 2 * len(probes):
            raise ValueError("Incomplete readings.")
        for k, n in enumerate(probes):
            out["series"][n], out["phase"][n] = columns[1 + 2 * k : 3 + 2 * k]
    elif kind == "noise":
        out["series"] = {"output": columns[1], "input": columns[2]}
    elif kind == "devices":
        out["series"] = dict(zip(probes, columns[1:], strict=True))
    else:
        names = [*probes, *(f"i({s})" for s in circuit["sources"][:6] if s[0] == "v")]
        out["series"] = dict(zip(names, columns[1:], strict=True))
    return out


def run(req, *, device_fields=(), gates=(), batch=None):
    """One analysis of the pasted circuit, at one corner or at all five."""
    kit, corner = req.get("kit"), req.get("corner")
    if not isinstance(kit, str) or kit not in KITS or corner not in (*CORNERS, "all"):
        raise ValueError("Choose a kit and a corner.")
    temp = number(req.get("temp", 27))
    if not -100 <= temp <= 200:
        raise ValueError("Use a temperature from −100 to 200 °C.")
    circuit = read(req.get("text"))
    if not circuit["ready"]:
        raise ValueError(
            "This netlist has no source outside its blocks. Add the supplies, an input and a call to the block."
        )
    chosen = analysis(req.get("analysis"), circuit)
    probes = req.get("probes", [])
    if (
        not isinstance(probes, list)
        or len(probes) > 6
        or any(
            not isinstance(n, str) or n.lower() not in circuit["nodes"] for n in probes
        )
    ):
        raise ValueError("Choose up to six nodes in this circuit.")
    probes = list(dict.fromkeys(n.lower() for n in probes))
    if chosen[0] in ("dc", "ac", "tran") and not probes:
        raise ValueError("Choose at least one node to look at.")
    parts = transistors(circuit["lines"], kit)
    if device_fields:
        # Internal device sweep only. The public analysis choices never accept vectors.
        chosen = ("devices", "foreach v " + " ".join(f"{v:.10g}" for v in gates), {})
        probes = [vector(kit, p[1], field) for p in parts for field in device_fields]
    wanted = CORNERS if corner == "all" and kit != "ideal" else ["tt" if corner == "all" else corner]  # fmt: skip
    if not LOCK.acquire(blocking=False):
        raise ValueError("A simulation is running. Try again when it ends.")
    begin = time.monotonic()
    try:
        with tempfile.TemporaryDirectory(prefix="silico-bench-") as work:
            folder = Path(work).resolve()
            decks = (
                batch.decks(circuit, chosen, probes, parts)
                if batch
                else {
                    c: deck(circuit, kit, c, temp, chosen, probes, parts)
                    for c in wanted
                }
            )
            wanted = list(decks)
            for c, text in decks.items():
                (folder / f"deck_{c}.spice").write_text(text)
            if kit == "ihp-sg13g2":
                (folder / ".spiceinit").write_text(
                    "".join(f"osdi '{IHP}/osdi/{m}.osdi'\n" for m in OSDI)
                )
            else:
                (folder / ".spiceinit").write_text("set ngbehavior=hsa\n" if kit == "sky130A" else "")  # fmt: skip
            # File names are corner codes or internal indices. No circuit text in commands.
            command = """ulimit -f 16384
for f in deck_*.spice; do
  test ! -f stop || break
  key=${f#deck_}; key=${key%.spice}
  (timeout 110 ngspice -b "$f" > "log_$key.txt" 2>&1; touch "done_$key") &
  if (( ++n % 4 == 0 )); then wait; fi
done
wait"""
            done = (
                batch.execute(folder, command) if batch else container(folder, command)
            )
            if batch and batch.stop.is_set():
                raise ValueError("Stopped.")
            logs = {}
            for c in wanted:
                path = folder / f"log_{c}.txt"
                if not path.is_file() or path.is_symlink():
                    detail = done.stderr.decode(errors="replace")
                    if "No such image" in detail or "Unable to find image" in detail:
                        raise ValueError("Simulation needs the chip tools or the circuit simulation package. Install one under Tools, Packages.")  # fmt: skip
                    raise ValueError("The simulation did not start. Check that Docker is running.")  # fmt: skip
                with path.open(errors="replace") as stream:
                    logs[c] = stream.read(400000)
            results, every = [], []
            for c in wanted:
                data = folder / f"curves_{c}.dat"
                good = "\nfinished" in logs[c]
                volts, devices = operating(logs[c], circuit, parts)
                if (
                    not good
                    or (circuit["nodes"] and not volts)
                    or (chosen[0] != "op" and (not data.is_file() or data.is_symlink()))
                ):
                    if batch or len(wanted) > 1 and c != "tt":
                        results.append({"corner": c, "error": explain(logs[c])})
                        continue
                    error = explain(logs[c])
                    if chosen[0] == "ac" and re.search(
                        r"divide by zero|db[0-9]+|argument out of range", logs[c], re.I
                    ):
                        error = "An AC voltage is zero. Check the drive, input node and output nodes."
                    return {
                        "error": error,
                        "log": tidy(logs[c]),
                        "deck": decks[c],
                    }
                row = {"corner": c, "nodes": volts, "devices": devices}
                if chosen[0] != "op":
                    totals = {
                        k: float(v)
                        for k, v in re.findall(
                            r"^total (out|in)\n[^\n=]*= *([-+\d.eE]+)", logs[c], re.M
                        )
                    }
                    try:
                        row["curve"] = curves(data, chosen[0], circuit, probes)
                    except (ValueError, IndexError):
                        if not batch:
                            raise ValueError(
                                "Incomplete readings. Check the input and output nodes."
                            ) from None
                        results.append({"error": "Incomplete readings."})
                        continue
                    # The readings use every sample. Only the drawing is thinned.
                    if chosen[0] != "devices":
                        row["readings"] = readings(
                            chosen[0], row["curve"], probes, totals, chosen[2]
                        )
                    whole = row["curve"]
                    row["curve"] = thinned(whole)
                    if "samples" in row["curve"] and not batch:
                        every.append({"corner": c, "curve": whole})
                if batch:
                    row.pop("curve", None)
                results.append(row)
            if batch:
                return results
    finally:
        LOCK.release()
    key = ""
    if every:
        key = uuid.uuid4().hex
        while len(SAMPLES) >= 2:
            SAMPLES.pop(next(iter(SAMPLES)), None)
        SAMPLES[key] = every
    return {
        "samples": key,
        "kind": chosen[0],
        "kit": KITS[kit]["name"],
        "temp": temp,
        "source": chosen[2].get("source", ""),
        "reference": chosen[2].get("reference", ""),
        "sure": chosen[2].get("sure", True),
        "probes": probes,
        "results": results,
        "left_out": circuit["left_out"][:20],
        "deck": decks[wanted[0]],
        "log": tidy(logs[wanted[0]]),
        "image": cli.circuit_image(),
        "seconds": round(time.monotonic() - begin, 1),
    }


def held(key):
    """The same key while its samples are still here, or an empty one."""
    return key if isinstance(key, str) and key in SAMPLES else ""


def samples(key):
    """Every sample of a run that the page shows with fewer, while this Studio still has it."""
    if not held(key):
        raise ValueError("Every sample of this run is no longer in memory. Simulate it again to download them.")
    return SAMPLES[key]


def tidy(log):
    """The messages of ngspice without the values that the page shows as tables."""
    lines = log.replace("\r", "").split("\n")
    out, skip = [], 0
    for line in lines:
        if re.match(r"(node|part|total) \S+", line):
            skip = 1
        elif skip:
            skip = 0
        elif line.strip() and not line.startswith(("[INFO]", "finished")):
            out.append(line[:300])
    return "\n".join(out[-80:])


def schematic(req):
    if not LOCK.acquire(blocking=False):
        raise ValueError("A simulation is running. Try again when it ends.")
    try:
        return _schematic(req)
    finally:
        LOCK.release()


def _schematic(req):
    """An xschem drawing as a netlist and as a picture. xschem does both, on the symbols of the kit."""
    text, kit = req.get("text"), req.get("kit")
    if not isinstance(kit, str) or kit not in KITS or kit == "ideal":
        raise ValueError("Choose the kit that this drawing uses.")
    if not isinstance(text, str) or not text.lstrip().startswith("v {xschem"):
        raise ValueError("This is not an xschem drawing.")
    if len(text.encode()) > 2_000_000:
        raise ValueError("Use a drawing of up to 2 MB.")
    # A drawing may run its own Tcl. It does so in a container with no network and one temporary folder.
    root = f"{PDKS}/{kit}"
    with tempfile.TemporaryDirectory(prefix="silico-sch-") as work:
        folder = Path(work).resolve()
        (folder / "circuit.sch").write_text(text)
        done = container(
            folder,
            f"export HOME=/tmp PDK={kit} PDK_ROOT={PDKS} PDKPATH={root} DISPLAY=:7; rc={root}/libs.tech/xschem/xschemrc;"
            " timeout 40 xschem --rcfile $rc -n -s -q -x -o /out -N circuit.spice circuit.sch > log.txt 2>&1;"
            " (Xvfb :7 -screen 0 1600x1200x24 >/dev/null 2>&1 &); sleep 1;"
            " timeout 40 xschem --rcfile $rc -b --preinit 'set dark_colorscheme 0'"
            " --command 'xschem zoom_full; xschem print svg /out/circuit.svg; exit' circuit.sch >> log.txt 2>&1; true",
        )
        netlist, picture = folder / "circuit.spice", folder / "circuit.svg"
        if netlist.is_symlink() or not netlist.is_file():
            detail = done.stderr.decode(errors="replace")
            if "No such image" in detail or "Unable to find image" in detail:
                raise ValueError("Opening a drawing needs the chip tools or the circuit simulation package. Install one under Tools, Packages.")  # fmt: skip
            raise ValueError("xschem could not read this drawing.")
        if netlist.stat().st_size > LIMIT:
            raise ValueError("Use a netlist of up to 200 kB.")
        spice = netlist.read_text(errors="replace")
        if "IS MISSING" in spice:
            raise ValueError("This drawing uses a symbol that is not part of the chosen kit. Choose another kit, or export its netlist in xschem.")  # fmt: skip
        drawing = ""
        if picture.is_file() and not picture.is_symlink() and picture.stat().st_size < 4_000_000:  # fmt: skip
            drawing = picture.read_text(errors="replace")
        return {"netlist": spice, "svg": drawing}


if __name__ == "__main__":
    import sys

    print(json.dumps(run(json.load(sys.stdin)), indent=1, ensure_ascii=False))
