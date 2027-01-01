"""Trace the metrics of a guided OTA run back to the raw files its tools left behind, offline.

    from scripts.verify_ota import check_evidence, required_files
    check_evidence(raw, metrics, files, physical)

It only reads. It starts no tool and runs no code from the folder. The drawing, the extracted netlist
and the ADC deck are checked with separate code here, not with the evaluator that wrote them.
A consistent set of invented files would pass: this finds drift, gaps and mix-ups, not authorship.
"""

import csv
import itertools
import json
import math
import re
import struct
import tomllib
from collections import Counter
from pathlib import Path

DESIGN, BENCH = "design/ota.spice", "eval/tb.spice"
CORNERS = ("tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125")  # In the order run.py starts them.
SEEDS = tuple(range(101, 109))
WORKERS = 3  # Simulations that run.py keeps going side by side.
WORST = ("gain_db", "ugb_mhz", "pm_deg", "fom", "power_uw")
PRINTED = {"idd", "iin", "vbias", "vout_dc", "gain_db", "ugb", "phase_dc_rad", "phase_rad"}
PINS = "vinp vinn vout vdd vss ibias"
DEVICES = {  # Drain, gate, source and bulk of the only circuit the layout generator can draw.
    "xmb": "ibias ibias vss vss", "xmt": "tail ibias vss vss", "xm1": "n1 vinp tail vss",
    "xm2": "vout vinn tail vss", "xm3": "n1 n1 vdd vdd", "xm4": "vout n1 vdd vdd",
}  # fmt: skip
PHYSICAL = (
    "adc.csv", "adc.spice", "analog.txt", "bounds.json", "devices.json", "encode", "extracted.spice",
    "layout.spice", "lvs.json", "lvs.log", "magic.log", "netgen.log", "ota.ext", "ota.gds", "ota.spice",
    "therm.mem", "violations.tsv",
)  # fmt: skip


def require(ok, message):
    if not ok:
        raise ValueError(message)


def close(found, expected, rel=1e-9):
    """The same number. A flag, a text or NaN is not one."""
    return type(found) in (int, float) and math.isclose(found, expected, rel_tol=rel, abs_tol=1e-12)


def zero(value):
    return type(value) is int and value == 0


def read(path):
    """The bytes of a regular file that no link leads to."""
    require(path.is_file() and path.resolve() == path, f"Missing or linked evidence: {path.name}")
    return path.read_bytes()


def text(path):
    return read(path).decode()


def decks(files, physical):
    """Every ngspice input that run.py writes, by file name."""

    def bench(process, temp, extracted):
        deck = files[BENCH].replace("@CORNER@", process).replace("@TEMP@", temp)
        return deck.replace("/task/design/ota.spice", "/out/extracted.spice") if extracted else deck

    found = {f"tb_{int(extracted)}_{corner}_0_1.8.spice": bench(*corner.split("_"), extracted)
             for extracted in ((False, True) if physical else (False,)) for corner in CORNERS}  # fmt: skip
    for seed in SEEDS if physical else ():
        name = f"tb_1_tt_mm_27_{seed}_1.8.spice"
        found[name] = bench("tt_mm", "27", True)
        found[f"seed_{seed}.spice"] = (
            f"Mismatch run\n.control\nsetseed {seed}\nsource /out/{name}\nquit\n.endc\n.end\n"
        )
    return found


def required_files(physical):
    """The raw files that back a run, besides log.txt and metrics.json."""
    return (*decks({BENCH: ""}, physical), *(PHYSICAL if physical else ()))


# The log


def blocks(log):
    """Condition, printed numbers and text of each testbench simulation, in the order they finished."""
    found = []
    for block in re.split(r"^--- ", log, flags=re.M)[1:]:
        head, _, body = block.partition("\n")
        key = head.strip().removesuffix("C").replace(" ", "_")
        rows = [line.split()[1:] for line in body.splitlines() if line.startswith("METRIC ")]
        require(all(len(r) == 2 for r in rows) and len(rows) == len(dict(rows)), f"{key}: a number is in the log twice")
        found.append((key, {k: float(v) for k, v in rows}, body))
    return found


def figures(raw):
    """What the evaluator derives from the numbers that ngspice printed."""
    require(raw.keys() == PRINTED and all(map(math.isfinite, raw.values())), "The log lacks a printed number")
    require(raw["idd"] > 0 and 0 <= raw["vbias"] <= 1.8 and abs(raw["phase_dc_rad"]) < math.pi / 2,
            "The log shows an operating point that the evaluator refuses")  # fmt: skip
    vdd, fed, ugb = raw["idd"] * 1e6, max(0.0, raw["iin"]) * 1e6, raw["ugb"] / 1e6
    return dict(
        output_v=raw["vout_dc"], bias_v=raw["vbias"], vdd_ua=vdd, input_ua=fed, power_uw=1.8 * vdd + 0.9 * fed,
        gain_db=raw["gain_db"], ugb_mhz=ugb, pm_deg=180 + math.degrees(raw["phase_rad"]), fom=2000 * ugb / (vdd + fed),
    )  # fmt: skip


def wrong(raw, row):
    """The metrics of a row that the log does not support."""
    expected = figures(raw)
    return [k for k in expected.keys() | row.keys() if k not in expected or not close(row.get(k), expected[k])]


def match(raw, row, where):
    require(not (bad := wrong(raw, row)), f"{where}: {', '.join(sorted(bad))} is not the value in the log")


def check_run(key, body, files):
    """ngspice repeats the title and temperature it read. Both must be those of the heading."""
    process, temp = key.rsplit("_", 1)
    title = files[BENCH].splitlines()[0].replace("@CORNER@", process).replace("@TEMP@", temp)
    run, *rest = re.split(r"^ngspice-\S+ done$", body, maxsplit=1, flags=re.M)
    require(rest and f"Circuit: {title.lower()}" in run.splitlines()
            and re.findall(r"^Doing analysis at TEMP = (\S+) ", run, re.M) == [f"{int(temp)}.000000"] * 2
            and re.findall(r"^No\. of Data Rows : (\d+)$", run, re.M) == ["1", "501"],
            f"The log does not show a complete simulation at {key}")  # fmt: skip
    return rest[0]


def in_turn(finished, planned):
    """With three at once, the n-th job cannot finish before n - 2 others."""
    return all(planned.index(job) < place + WORKERS for place, job in enumerate(finished))


def check_log(log, metrics, files, physical):
    runs = blocks(log)
    groups = [("schematic", metrics["corners"])]
    if physical:
        groups = [("pre-layout", metrics["pre_layout"]["corners"]), ("extracted", metrics["corners"])]
    count = len(CORNERS)
    require(len(runs) == count * len(groups) + (len(SEEDS) if physical else 0), "The log lacks or repeats a simulation")
    rest = [check_run(key, body, files) for key, _, body in runs]
    # The headings do not name the netlist. run.py finishes all schematic corners before the extracted ones.
    for index, (label, rows) in enumerate(groups):
        part = runs[index * count : (index + 1) * count]
        keys = [key for key, *_ in part]
        require(sorted(keys) == sorted(CORNERS) == sorted(rows) and in_turn(keys, CORNERS),
                f"The log does not hold the seven {label} corners")  # fmt: skip
        for key, raw, _ in part:
            match(raw, rows[key], f"{label} {key}")
    if not physical:
        return
    before, after = ({key: raw for key, raw, _ in runs[i * count : (i + 1) * count]} for i in (0, 1))
    require(all(before[key] != after[key] for key in CORNERS), "An extracted corner repeats the pre-layout numbers")
    adc = re.findall(r"^Circuit: 3-bit flash reference at tt / 27 c$(.*?)^ngspice-\S+ done$", rest[2 * count - 1], re.M | re.S)
    require(len(adc) == 1 and re.findall(r"^Doing analysis at TEMP = (\S+) ", adc[0], re.M) == ["27.000000"]
            and re.findall(r"^No\. of Data Rows : (\d+)$", adc[0], re.M) == ["161"], "The log does not show the ADC sweep")  # fmt: skip
    # The headings of the samples do not name the seed. Each printed sample must stand for one of them.
    samples, found = metrics["mismatch"]["samples"], []
    require(set(samples) == set(map(str, SEEDS)), "The metrics do not hold the eight samples")
    for key, raw, _ in runs[2 * count :]:
        fits = [seed for seed in SEEDS if not wrong(raw, samples[str(seed)])]
        require(key == "tt_mm_27" and len(fits) == 1, "A sample in the log is not exactly one of the samples in the metrics")
        found += fits
    require(sorted(found) == list(SEEDS) and in_turn(found, SEEDS), "The samples are repeated or out of turn")


# The circuit and its layout


def design(source):
    """Width and length in um of the six transistors. Refuses any other circuit."""
    lines = [" ".join(s.lower().split()) for s in source.splitlines() if s.strip() and not s.lstrip().startswith("*")]
    require(len(lines) == 8 and lines[0] == f".subckt ota {PINS}" and lines[-1] == ".ends ota", "Not the guided OTA")
    sizes = {}
    for line in lines[1:-1]:
        name = line.split()[0]
        kind = "p" if name in ("xm3", "xm4") else "n"
        found = re.fullmatch(rf"{name} {DEVICES.get(name)} sky130_fd_pr__{kind}fet_01v8 w=([\d.]+) l=([\d.]+)", line)
        require(found and name not in sizes, f"Not a transistor of the guided OTA: {line}")
        sizes[name] = tuple(map(float, found.groups()))
    return sizes


def rectangles(data):
    """The boxes of a GDSII file by layer, in nm. The generator draws nothing but boxes and labels."""
    found, place, layer, names, units = {}, 0, None, [], None
    while place < len(data):
        size, kind = struct.unpack_from(">HH", data, place)
        require(4 <= size <= len(data) - place, "Damaged GDSII")
        body = data[place + 4 : place + size]
        place += size
        if kind == 0x0400:  # ENDLIB. Only padding may follow.
            require(not any(data[place:]) and names == [b"ota"], "The GDSII does not hold the one cell ota")
            require(units == bytes.fromhex("3e4189374bc6a7f03944b82fa09b5a54"), "The GDSII is not in steps of 1 nm")
            return found
        require(kind not in (0x0900, 0x0A00, 0x0B00, 0x2D00), "The GDSII holds more than boxes and labels")
        if kind == 0x0305:
            units = body
        elif kind == 0x0606:
            names.append(body.rstrip(b"\0"))
        elif kind == 0x0800:
            layer = []
        elif kind in (0x0D02, 0x0E02) and layer is not None:
            layer += struct.unpack(">h", body)
        elif kind == 0x1003 and layer is not None:
            points = list(struct.iter_unpack(">ii", body))
            xs, ys = (sorted(set(axis)) for axis in zip(*points))
            require(len(points) == 5 and points[0] == points[-1] and len(xs) == len(ys) == 2
                    and all((a[0] == b[0]) != (a[1] == b[1]) for a, b in itertools.pairwise(points)),
                    "The GDSII holds a shape that is not a box")  # fmt: skip
            found.setdefault(tuple(layer), []).append((xs[0], ys[0], xs[1], ys[1]))
        elif kind == 0x1100:
            layer = None
    raise ValueError("Damaged GDSII")


def check_drawing(raw, metrics, sizes):
    """The drawn gates must have the sizes of the netlist, and the outline the size in the report."""
    shapes = rectangles(read(raw / "ota.gds"))
    gates = []
    for x1, y1, x2, y2 in shapes[65, 20]:
        for a1, b1, a2, b2 in shapes[66, 20]:
            left, low, right, high = max(x1, a1), max(y1, b1), min(x2, a2), min(y2, b2)
            if left < right and low < high:
                well = any(w[0] <= x1 and w[1] <= y1 and x2 <= w[2] and y2 <= w[3] for w in shapes[64, 20])
                gates.append((well, high - low, right - left, (x1, y1, x2, y2)))
    expected = [(name in ("xm3", "xm4"), *(round(1000 * v) for v in size)) for name, size in sizes.items()]
    require(Counter(g[:3] for g in gates) == Counter(expected), "The gates in the GDSII do not have the sizes of the design")
    # Studio labels the die picture with this list.
    listed = [(label, *(round(1000 * v) for v in box)) for label, *box in json.loads(text(raw / "devices.json"))]
    for (name, (w, l)), drawn, (label, *box) in zip(sizes.items(), expected, listed, strict=True):
        require(label == f"{name.upper()} · W {w:g} × L {l:g} µm" and (*drawn, tuple(box)) in gates,
                f"devices.json does not describe {name} in the GDSII")  # fmt: skip
    require(len({tuple(box) for _, *box in listed}) == len(sizes), "devices.json lists one transistor twice")
    x1, y1, x2, y2 = (pick(b[i] for boxes in shapes.values() for b in boxes) for i, pick in enumerate((min, min, max, max)))
    width, height = (x2 - x1) / 1e6, (y2 - y1) / 1e6
    outline = dict(width_mm=width, height_mm=height, footprint_mm2=width * height)
    bounds = json.loads(text(raw / "bounds.json"))
    require(bounds.keys() == outline.keys() and all(close(bounds[k], v) and close(metrics[k], v) for k, v in outline.items()),
            "The reported size is not the outline of the GDSII")  # fmt: skip


def check_extraction(raw, metrics, sizes):
    """The extracted circuit must be the design plus the capacitors that Magic measured."""
    extracted, layout = text(raw / "extracted.spice"), text(raw / "layout.spice")
    lines = extracted.splitlines(keepends=True)
    require(layout == "".join(s for s in lines if not s.startswith("C")), "The two extracted netlists differ")
    lines = [s.split() for s in lines if s.strip() and not s.startswith("*")]
    require(lines[0] == [".subckt", "ota", *PINS.split()] and lines[-1] == [".ends"], "Not an extracted OTA")
    transistors = [s for s in lines[1:-1] if s[0][0] == "X"]
    capacitors = [s for s in lines[1:-1] if s[0][0] == "C"]
    require(len(transistors) == len(sizes) and len(transistors) + len(capacitors) == len(lines) - 2,
            "The extracted netlist holds an unexpected element")  # fmt: skip

    def device(d, g, s, b, model, w, l):
        return frozenset((d, s)), g, b, model, round(1000 * float(w)), round(1000 * float(l))  # Either end can be the drain.

    expected = Counter(device(*DEVICES[name].split(), f"sky130_fd_pr__{'p' if name in ('xm3', 'xm4') else 'n'}fet_01v8", *size)
                       for name, size in sizes.items())  # fmt: skip
    inner = {net for s in transistors for net in s[1:5]} - set(PINS.split())

    def same(names):
        found = Counter()
        for words in transistors:
            size = dict(p.split("=") for p in words[6:])
            found[device(*(names.get(n, n) for n in words[1:5]), words[5], size["w"], size["l"])] += 1
        return found == expected

    # Magic invents names for the two nets without a pin.
    require(len(inner) == 2 and any(same(dict(zip(order, ("n1", "tail")))) for order in itertools.permutations(inner)),
            "The extracted transistors are not the ones in the design")  # fmt: skip

    measured = {}
    for line in text(raw / "ota.ext").splitlines():
        if found := re.match(r'cap "(\S+)" "(\S+)" (\S+)$', line):
            measured[frozenset(found.groups()[:2])] = float(found[3]) / 1000
        elif found := re.match(r'node "(\S+)" \S+ (\S+) ', line):
            measured[frozenset((found[1], "vss"))] = float(found[2]) / 1000
    values = {frozenset(s[1:3]): float(s[3].removesuffix("f")) for s in capacitors if len(s) == 4 and s[3].endswith("f")}
    require(len(values) == len(capacitors) and values.keys() == measured.keys()
            and all(math.isclose(v, measured[k], rel_tol=1e-5, abs_tol=1e-5) for k, v in values.items()),
            "The extracted capacitors are not the ones Magic measured")  # fmt: skip
    require(type(metrics["parasitic_caps"]) is int and metrics["parasitic_caps"] == len(capacitors) > 0,
            "Wrong number of extracted capacitors")  # fmt: skip


def check_reports(raw, metrics):
    """No rule violations in Magic, and one unique match of six transistors and eight nets in Netgen."""
    magic = text(raw / "magic.log").splitlines()
    steps = ['Loading "/task/eval/extract.tcl" from command line.', 'Reading "ota".', 'DRC style is now "drc(full)"',
             "No errors found.", "Extracting ota into ota.ext:", "exttospice finished.", "exttospice finished."]  # fmt: skip
    require([s for s in magic if s in steps] == steps and read(raw / "violations.tsv") == b"" and zero(metrics["drc_errors"]),
            "Magic did not finish without rule violations")  # fmt: skip
    top = json.loads(text(raw / "lvs.json"))[-1]
    parts = [["sky130_fd_pr__nfet_01v8", 4], ["sky130_fd_pr__pfet_01v8", 2]]
    require(top["name"] == ["ota", "ota"] and top["badnets"] == [] == top["badelements"] and not top.get("properties")
            and top["nets"] == [8, 8] and [sorted(side) for side in top["devices"]] == [parts, parts]
            and [sorted(side) for side in top["pins"]] == [sorted(PINS.split())] * 2 and zero(metrics["lvs_errors"]),
            "Netgen found a difference")  # fmt: skip
    lvs, netgen = text(raw / "lvs.log").splitlines(), text(raw / "netgen.log").splitlines()
    require(lvs.count("Final result: Circuits match uniquely.") == 1 and "Device classes ota and ota are equivalent." in lvs
            and "Reading netlist file layout.spice for layout.spice ota" in netgen
            and "Reading netlist file ota.spice for ota.spice ota" in netgen
            and netgen.count("Circuits match uniquely.") == 1, "Netgen did not finish with a match")  # fmt: skip


def check_adc(raw, adc):
    """From the comparator voltages to the codes. The Verilog encoder must agree with counting the ones."""
    deck = ["3-bit flash reference at TT / 27 C", ".lib /foss/pdks/sky130A/libs.tech/ngspice/sky130.lib.spice tt",
            ".include extracted.spice", ".temp 27", "Vdd vdd 0 1.8", "Vin ain 0 0.9"]  # fmt: skip
    for i in range(1, 8):
        deck += [f"Vref{i} ref{i} 0 0.{820 + 20 * i}", f"Ib{i} vdd bias{i} 10u", f"Xcmp{i} ain ref{i} out{i} vdd 0 bias{i} ota"]
    deck += [".control", "dc Vin 0.82 0.98 0.001", "set wr_singlescale",
             "wrdata analog.txt " + " ".join(f"v(out{i})" for i in range(1, 8)), "quit", ".endc", ".end"]  # fmt: skip
    require(text(raw / "adc.spice").splitlines() == deck, "adc.spice is not the ADC testbench")
    rows = [[float(v) for v in line.split()] for line in text(raw / "analog.txt").splitlines()]
    require(len(rows) == 161 and all(len(r) == 8 and all(map(math.isfinite, r)) and abs(r[0] - (820 + i) / 1000) < 1e-6
                                     for i, r in enumerate(rows)), "analog.txt is not the complete ADC sweep")  # fmt: skip
    # The highest reference comes first in a word.
    words = ["".join("01"[v >= 0.9] for v in reversed(r[1:])) for r in rows]
    codes = [w.count("1") for w in words]
    require(all(w == "0" * (7 - c) + "1" * c for w, c in zip(words, codes)), "A comparator is out of step")
    require(text(raw / "therm.mem").splitlines() == words, "therm.mem does not follow from analog.txt")
    table = [["input_V", "thermometer", "code"], *([str(r[0]), w, str(c)] for r, w, c in zip(rows, words, codes))]
    require(list(csv.reader(text(raw / "adc.csv").splitlines())) == table, "adc.csv does not follow from analog.txt")
    require(codes == sorted(codes) and set(codes) == set(range(8)), "The ADC misses a code")
    expected = dict(transitions_mv=[820 + codes.index(i) for i in range(1, 8)], codes=codes)
    require(json.dumps(adc, sort_keys=True) == json.dumps(expected, sort_keys=True), "The ADC codes do not follow from analog.txt")


def check(raw, metrics, files, physical):
    options = tomllib.loads(files["task.toml"]).get("implementation")
    expected = dict(layout=True, comparison=True, adc=True, samples=len(SEEDS)) if physical else None
    require(options == expected, "The task settings are not those of this kind of run")
    inputs = decks(files, physical)
    names = {"log.txt", "metrics.json", *required_files(physical)}
    require(raw.is_dir() and raw.resolve() == raw, "Missing or linked folder")
    changed = {p.name for p in raw.iterdir()} - {".DS_Store"} ^ names
    require(not changed, f"Unexpected or missing raw files: {', '.join(sorted(changed))}")
    for name in names:
        read(raw / name)
    for name, deck in inputs.items():
        require(text(raw / name) == deck, f"{name} is not the testbench of this run")
    keys = {"illegal_lines", "gate_area_um2", "corners", *WORST}
    if physical:
        keys |= {"width_mm", "height_mm", "footprint_mm2", "drc_errors", "lvs_errors", "parasitic_caps",
                 "pre_layout", "adc", "mismatch", "sample_pass_pct"}  # fmt: skip
        mismatch = metrics["mismatch"]
        require(metrics["pre_layout"].keys() == {"corners", *WORST}
                and mismatch.keys() == {"samples", "passed", "count", "corner", "temperature"}
                and (mismatch["count"], mismatch["corner"], mismatch["temperature"]) == (len(SEEDS), "tt_mm", 27),
                "Unexpected or missing metrics")  # fmt: skip
    require(metrics.keys() == keys, f"Unexpected or missing metrics: {', '.join(sorted(metrics.keys() ^ keys))}")
    sizes = design(files[DESIGN])
    require(zero(metrics["illegal_lines"]) and close(metrics["gate_area_um2"], math.fsum(w * l for w, l in sizes.values())),
            "The gate area is not that of the design")  # fmt: skip
    check_log(text(raw / "log.txt"), metrics, files, physical)
    if physical:
        require(text(raw / "ota.spice") == files[DESIGN], "The layout was drawn from another design")
        check_drawing(raw, metrics, sizes)
        check_extraction(raw, metrics, sizes)
        check_reports(raw, metrics)
        check_adc(raw, metrics["adc"])


def check_evidence(raw, metrics, files, physical):
    """Raise ValueError unless the raw files in `raw` support `metrics` for the inputs in `files`.

    The caller checks the rest: hashes, `files` against the snapshot, limits and worst cases.
    """
    try:
        check(Path(raw), metrics, files, physical)
    except (OSError, LookupError, TypeError, AttributeError, ArithmeticError, RecursionError, struct.error) as exc:
        raise ValueError(f"Missing or malformed OTA evidence. {type(exc).__name__}: {exc}") from exc
