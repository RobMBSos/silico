"""Where the parts of a finished digital layout sit: each cell with its place, sorted by what it does.

The places come from the DEF file of the layout and the names of the registers from its netlist, so nothing is estimated.
"""

import json
import re
from collections import Counter

# Register names that get a colour of their own. The others share one.
NAMED = 3
LARGEST = 200_000_000
EMPTY = re.compile(r"fill|decap|tap|antenna|diode", re.I)
REGISTER = re.compile(r"_(?:s?e?df|dl[xhr]|dlat)", re.I)
BUFFER = re.compile(r"_(?:clk)?(?:dly)?(?:buf|inv|gate)|_dlygate", re.I)


def widths(lib, height):
    """Cell widths in microns, from the areas in the timing file of the kit."""
    cells = re.finditer(r"^\s*cell\s*\(\s*\"?(\w+)\"?\s*\)(.*?)(?=^\s*cell\s*\(|\Z)", lib, re.S | re.M)
    out = {}
    for m in cells:
        area = re.search(r"^\s*area\s*:\s*\"?([\d.]+)", m[2], re.M)
        if area:
            out[m[1]] = float(area[1]) / height
    return out


def registers(netlist):
    """The name in the Verilog of each register, by the name of its cell. An array counts as one name."""
    out = {}
    for m in re.finditer(r"^\s*(\w+)\s+(\\\S+|\w+)\s*\((.*?)\);", netlist, re.S | re.M):
        if not REGISTER.search(m[1]):
            continue
        said = re.search(r"\.Q\(\s*(\\\S+|\w+)", m[3])
        name = said[1].lstrip("\\") if said else ""
        # A register that drives a pin or was renamed by the tools no longer shows its own name.
        out[m[2].lstrip("\\")] = "" if re.fullmatch(r"_\w+_|net\d+|", name) else name.split("[")[0]
    return out


def sort(def_text, netlist, lib):
    """Every cell that does something, in groups: registers by name, logic and buffers."""
    scale = 1000 * int(re.search(r"^UNITS DISTANCE MICRONS (\d+)", def_text, re.M)[1]) // 1000
    area = [int(n) / scale for n in re.search(r"^DIEAREA (.*?);", def_text, re.M)[1].replace("(", " ").replace(")", " ").split()]
    rows = sorted({int(y) for y in re.findall(r"^ROW \S+ \S+ -?\d+ (-?\d+)", def_text, re.M)})
    if len(area) != 4 or len(rows) < 2:
        raise ValueError("This layout has no rows of cells to show.")
    height = min(b - a for a, b in zip(rows, rows[1:], strict=False)) / scale
    wide, named = widths(lib, height), registers(netlist)
    placed = def_text[def_text.index("\nCOMPONENTS") : def_text.index("\nEND COMPONENTS")]
    cells = []
    for m in re.finditer(r"^\s*- (\S+) (\S+)[^;]*?\+ (?:PLACED|FIXED) \( (-?\d+) (-?\d+) \)", placed, re.M):
        name, cell = m[1].replace("\\", ""), m[2]
        if EMPTY.search(cell) or cell not in wide:
            continue
        # Cells that the synthesis made are called _123_. The layout flow gives the ones it adds a word.
        made = re.fullmatch(r"_\w+_", name)
        kind = "register" if REGISTER.search(cell) else "buffer" if not made and BUFFER.search(cell) else "logic"
        cells.append((kind, named.get(name, ""), int(m[3]) / scale - area[0], int(m[4]) / scale - area[1], wide[cell]))
    count = Counter(c[1] for c in cells if c[0] == "register" and c[1])
    best = [name for name, _ in count.most_common(NAMED)]
    groups = {("register", n): [] for n in [*best, ""]} | {("logic", ""): [], ("buffer", ""): []}
    for kind, name, *box in cells:
        groups[kind, name if name in best else ""].append(box)
    total = sum(c[4] for c in cells) or 1
    return dict(
        width=round(area[2] - area[0], 3), height=round(area[3] - area[1], 3), row=round(height, 3),
        groups=[dict(kind=k, name=n, cells=len(g), share=round(sum(b[2] for b in g) / total, 4), boxes=[round(v, 2) for b in g for v in b])
                for (k, n), g in groups.items() if g],
    )  # fmt: skip


def read(run):
    """The map of one laid-out run. It is worked out once and kept with the layout."""
    final, kept = run / "layout/runs/full/final", run / "layout/places.json"
    if kept.is_symlink():
        raise ValueError("Linked storage blocked")
    if kept.is_file():
        return json.loads(kept.read_text())
    files = [next(iter(sorted((final / kind).glob("*" + end))), None) for kind, end in (("def", ".def"), ("nl", ".v"))]
    if any(f is None or f.is_symlink() or not f.is_file() for f in files):
        raise ValueError("This run has no finished layout.")
    lib = run / "typical.lib"
    if lib.is_symlink() or not lib.is_file():
        raise ValueError("Cell sizes are missing for the map. Test the circuit again or choose another view.")
    files.append(lib)
    if any(f.stat().st_size > LARGEST for f in files):
        raise ValueError("This layout is too large for a picture here.")
    found = sort(*(f.read_text(errors="replace") for f in files))
    kept.write_text(json.dumps(found))
    return found
