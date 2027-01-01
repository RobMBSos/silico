"""Check that the final Verilog layout files belong to the recorded job.

File hashes only show that files are unchanged since they were listed. This
reads the names, connections, process cells and constraints written inside each
file. It accepts the subset that OpenROAD, Magic and KLayout write in this flow
and refuses the rest. It never runs Tcl, compares shapes or repeats timing, DRC
or LVS, so an error made equally in both netlists needs those checks.
"""

import re
import struct
from collections import Counter
from decimal import Decimal

from harness.export_checks import number, require

NAME = re.compile(r"[A-Za-z_][\w$]*", re.A)
# The standard cells of each kit, as named in netlists and in the GDS.
CELLS = {
    "sky130A": re.compile(r"sky130_(?:fd|ef)_sc_hd__\w+", re.A),
    "ihp-sg13g2": re.compile(r"sg13g2_\w+", re.A),
}
FAMILIES = {"sky130A": "sky130_", "ihp-sg13g2": "sg13g2_", "gf180mcu": "gf180mcu_"}
RAILS = {"VPWR": ("inout", None), "VGND": ("inout", None)}
# The rail behind each supply pin. Every cell has all of them, except the tap
# below, which joins the wells to the rails inside and has no well pins.
SUPPLY = {
    "sky130A": {"VPWR": "VPWR", "VPB": "VPWR", "VGND": "VGND", "VNB": "VGND"},
    "ihp-sg13g2": {"VDD": "VPWR", "VSS": "VGND"},
}
TAPS = {"sky130_fd_sc_hd__tapvpwrvgnd_1": {"VPWR": "VPWR", "VGND": "VGND"}}

# An escaped name comes first because it can contain // or a semicolon. The
# last alternative collects any character this structural subset does not use.
TOKEN = re.compile(
    r"//[^\n]*|/\*.*?\*/|(\\\S+|[A-Za-z_][\w$]*|\d*'[bdho][0-9a-fxz_]+|\d+|[()\[\]{},;.:=-]|\S)", re.A | re.I | re.S
)
UNKNOWN = re.compile(r"[^\w()\[\]{},;.:=-]", re.A)
WORDS = {"module", "endmodule", "input", "output", "inout", "wire", "assign"}
PORT = re.compile(r"(?:wire )?(?:signed )?(?:\[ ((?:- )?\d{1,9}) : ((?:- )?\d{1,9}) \] )?(\S+)", re.A)
# One bit: a net, a vector bit or a constant. Tokens are joined by single spaces.
NET = r"(\\\S+|[A-Za-z_][\w$]*)(?: \[ (?:- )?\d{1,9} \])?"
BIT = rf"{NET}|\d*'[bdho][0-9a-fxz_]+"
ALIAS = re.compile(rf"({NET}) = ({BIT})", re.A | re.I)
PIN = re.compile(rf"\. ([A-Za-z_][\w$]*) \( (?:({BIT}) )?\)(?: , (?=\.)|$)", re.A | re.I)

# What write_sdc prints for LibreLane's default constraints with each kit: the
# load on every output, the cell driving every input and the design rules.
# A changed recipe or kit needs new values here, taken from a layout it made.
RECIPE = {
    "sky130A": dict(
        load="0.0334", drive="sky130_fd_sc_hd__inv_2 -pin {Y}", clock_drive="sky130_fd_sc_hd__clkinv_2 -pin {Y}",
        rules=("set_max_transition 0.7500", "set_max_capacitance 0.2000", "set_max_fanout 10.0000"),
    ),
    "ihp-sg13g2": dict(
        load="0.0060", drive="sg13g2_buf_4 -pin {X}", clock_drive="sg13g2_buf_4 -pin {X}",
        rules=("set_max_fanout 10.0000",),
    ),
}
IO_DELAY = Decimal("0.2")  # Share of the period outside the block, at inputs and at outputs.
VIRTUAL = "__VIRTUAL_CLK__"


def _text(data, label):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{label} is not plain text") from None


def _pins(text, broken):
    """Read .PIN(net) pairs. Return {pin: net} and the names of the nets. An open pin counts as an absent one."""
    pins, named, at = {}, set(), 0
    while at < len(text):
        found = PIN.match(text, at)
        require(found and found[1] not in pins, broken)
        pins[found[1]] = found[2]
        named.add(found[3])
        at = found.end()
    return {pin: net for pin, net in pins.items() if net}, named - {None}


def _netlist(data, job, label):
    """Read the only module. Return its ports {name: (direction, range)}, cells {instance: type},
    pins {instance: {pin: net}} and nets, a pair with the wires {name: range} and the aliases {net: source}."""
    broken = f"{label} is not a complete flat netlist from the layout"
    tokens = [t for t in TOKEN.findall(_text(data, label)) if t]
    require(not any(UNKNOWN.fullmatch(t) for t in set(tokens)), broken)
    # OpenROAD escapes a name with a dollar sign. \a$b followed by a space is a$b.
    tokens = [t[1:] if t[0] == "\\" and NAME.fullmatch(t[1:]) and t[1:] not in WORDS else t for t in tokens]
    require(tokens[:1] == ["module"] and tokens[-1] == "endmodule", broken)
    require(tokens[1] == job["top"], f"{label} has a different top module. Expected {job['top']}")

    statements, start = [], 0
    for at, token in enumerate(tokens):
        if token == ";":
            statements.append(tokens[start:at])
            start = at + 1
    require(statements and start == len(tokens) - 1, broken)
    header = statements[0][2:]
    require(len(header) % 2 and header[0] == "(" and header[-1] == ")" and set(header[2:-1:2]) <= {","}, broken)

    ports, cells, pins, wires, aliases, used = {}, {}, {}, {}, {}, set()
    for words in statements[1:]:
        require(len(words) > 1 and (WORDS - {"wire"}).isdisjoint(words[1:]), broken)
        rest = " ".join(words[1:])
        if words[0] == "assign":
            alias = ALIAS.fullmatch(rest)
            require(alias and alias[1] not in aliases, broken)
            aliases[alias[1]] = alias[3]
            used |= {alias[2], alias[4]} - {None}
        elif words[0] in ("input", "output", "inout", "wire"):
            port = PORT.fullmatch(rest)
            require(port and port[3] not in ports and port[3] not in wires, broken)
            span = (int(port[1].replace(" ", "")), int(port[2].replace(" ", ""))) if port[1] else None
            if words[0] == "wire":
                wires[port[3]] = span
            else:
                ports[port[3]] = (words[0], span)
        else:
            require(len(words) > 3 and words[2] == "(" and words[-1] == ")" and words[1] not in cells, broken)
            require(CELLS[job["kit"]].fullmatch(words[0]), f"{label} has cells from outside the {job['kit']} kit")
            cells[words[1]] = words[0]
            pins[words[1]], named = _pins(" ".join(words[3:-1]), broken)
            used |= named
    require(sorted(header[1:-1:2]) == sorted(ports) and cells, broken)
    require(used <= ports.keys() | wires.keys(), f"{label} uses a net that it does not declare")
    return ports, cells, pins, (wires, aliases)


def _connections(kit, cells, pins, powered):
    """The powered netlist must add the supplies of each cell and change nothing else."""
    for name, kind in cells.items():
        supply = TAPS.get(kind, SUPPLY[kit])
        require(all(powered[name].get(pin) == rail for pin, rail in supply.items()),
                f"Powered netlist has a missing or wrong supply connection. First cell: {name}")
        signals = {pin: net for pin, net in powered[name].items() if pin not in supply}
        require(signals == pins[name],
                f"Powered netlist has different signal connections than the routed netlist. First cell: {name}")


def _near(written, exact):
    """Whether a printed time is the exact one after OpenSTA's rounding.

    OpenSTA keeps times in single precision, then prints four decimals. The
    allowance covers one rounding on reading and one on printing.
    """
    return abs(Decimal(written) - exact) <= Decimal("0.00005") + exact / 2**23


def _bits(ports, *directions):
    """Every bit of the ports with these directions, as OpenSTA names them."""
    for name, (direction, span) in ports.items():
        if direction in directions:
            if span is None:
                yield name
            else:
                yield from (f"{name}[{bit}]" for bit in range(min(span), max(span) + 1))


def _recipe(job, ports, clock, pin, create, delay):
    """Every command that write_sdc prints for this job. pin is the clock input, or empty for a virtual clock."""
    kit = RECIPE[job["kit"]]
    # OpenSTA counts a bidirectional port as an input and as an output.
    inputs = [bit for bit in _bits(ports, "input", "inout") if bit != pin]
    outputs = list(_bits(ports, "output", "inout"))
    still = "-input_transition_rise 0.0000 -input_transition_fall 0.0000"
    timed = f"{delay} -clock [get_clocks {{{clock}}}] -add_delay"
    return [
        f"current_design {job['top']}",
        create,
        *([f"set_clock_transition 0.1500 [get_clocks {{{clock}}}]"] if pin else []),
        f"set_clock_uncertainty 0.2500 {clock}",
        *([f"set_propagated_clock [get_clocks {{{clock}}}]"] if pin else []),
        *(f"set_input_delay {timed} [get_ports {{{bit}}}]" for bit in inputs),
        *(f"set_output_delay {timed} [get_ports {{{bit}}}]" for bit in outputs),
        *(f"set_load -pin_load {kit['load']} [get_ports {{{bit}}}]" for bit in outputs),
        *([f"set_driving_cell -lib_cell {kit['clock_drive']} {still} [get_ports {{{pin}}}]"] if pin else []),
        *(f"set_driving_cell -lib_cell {kit['drive']} {still} [get_ports {{{bit}}}]" for bit in inputs),
        "set_timing_derate -early 0.9500",
        "set_timing_derate -late 1.0500",
        *(f"{rule} [current_design]" for rule in kit["rules"]),
    ]


def _constraints(data, job, ports):
    """Compare every command with the recipe. Only the order inside a group of equal commands is free."""
    label = "Final SDC"
    text = _text(data, label)
    require(not re.search(r"[^\n\t -~]", text), f"{label} is not plain text")
    lines = [line.strip() for line in text.split("\n")]
    # A comment that ends in a backslash would also hide the next line.
    require(not any(line.endswith("\\") for line in lines), f"{label} has a continued line that this flow does not write")
    lines = [line for line in lines if line and line[0] != "#"]
    named = {word: [line for line in lines if line.split()[0] == word] for word in ("current_design", "create_clock")}
    require(named["current_design"] == [f"current_design {job['top']}"],
            f"{label} has a different top design. Expected {job['top']}")

    require(len(named["create_clock"]) == 1, f"{label} must define exactly one clock")
    clock, pin = job["clock"] or VIRTUAL, ""
    if job["clock"]:
        direction, span = ports.get(clock, (None, None))
        require(direction == "input" and (span is None or span[0] == span[1]),
                f"The routed netlist has no single-bit clock input {clock}")
        pin = clock if span is None else f"{clock}[{span[0]}]"
    target = f" [get_ports {{{pin}}}]" if pin else ""
    kind = f"clock {clock} on its input port" if pin else "virtual clock for a design without a clock input"
    create = named["create_clock"][0]
    found = re.fullmatch(rf"create_clock -name {re.escape(clock)} -period (\d{{1,9}}\.\d{{4}}){re.escape(target)}", create, re.A)
    require(found, f"{label} does not define the expected {kind}")
    period = Decimal(str(job["period_ns"]))
    require(_near(found[1], period), f"{label} has a different clock period. Expected {period:f} ns")

    # The recipe computes one delay, so the first one found must fit every port.
    delays = (re.match(r"set_(?:in|out)put_delay (\d{1,9}\.\d{4}) ", line, re.A) for line in lines)
    share = period * IO_DELAY
    delay = next((found[1] for found in delays if found), f"{share:.4f}")
    require(_near(delay, share), f"{label} has a different input or output delay. Expected {share:f} ns")

    # A short file can declare a huge port, so count its bits before naming them.
    require(all(NAME.fullmatch(name) for name in ports), "The routed netlist has a port name that this check cannot compare")
    require(sum(abs(span[0] - span[1]) + 1 if span else 1 for _, span in ports.values()) <= len(lines),
            f"{label} is missing constraints that this flow writes")
    expected = _recipe(job, ports, clock, pin, create, delay)
    written, wanted = Counter(lines), Counter(expected)
    require(not written - wanted, f"{label} has a changed, extra or repeated command that this flow does not write")
    missing = next(iter(wanted - written), None)
    require(missing is None, f"{label} is missing constraints that this flow writes. First: {missing}")
    require([line.split()[0] for line in lines] == [line.split()[0] for line in expected],
            f"{label} has its commands in an order that this flow does not write")


def _layout(data, job, instances, dimensions):
    """Read cell names and references. The recorded top must contain everything else.

    used counts the standard cells of each type in the netlist. The top must place
    each one with its own reference. Vias are not in the netlist and may be arrays.
    """
    broken = "GDS is not a complete layout file"
    require(data[:4] == b"\x00\x06\x00\x02", broken)
    standard = CELLS[job["kit"]]
    used = Counter(instances.values())
    cells, name, inside, instance, at, ended = {}, None, False, None, 0, False
    placed, arrays = Counter(), False
    labels, drawn = {}, set()
    units, attribute, geometry = None, None, False
    while not ended:
        require(at + 4 <= len(data), broken)
        size, kind = struct.unpack_from(">HH", data, at)
        require(size >= 4 and size % 2 == 0 and at + size <= len(data), broken)
        if kind == 0x0305:  # UNITS
            require(units is None and not inside, broken)
            units = data[at + 4:at + size]
        elif kind == 0x0502:  # BGNSTR
            require(not inside, broken)
            inside = True
        elif kind == 0x0606:  # STRNAME
            name, previous = data[at + 4:at + size].rstrip(b"\0").decode("latin-1"), name
            require(inside and previous is None and name and name not in cells, broken)
            cells[name] = set()
        elif kind in (0x0800, 0x0900):  # BOUNDARY or PATH
            require(name and instance is None, broken)
            geometry = True
        elif kind == 0x1003 and geometry:
            require(size >= 20 and (size - 4) % 8 == 0, broken)
            drawn.add(name)
        elif kind in (0x0A00, 0x0B00):  # SREF, AREF
            require(name and not geometry and instance is None, broken)
            instance = {}
            array = kind == 0x0B00
            attribute = None
        elif kind == 0x1206:  # SNAME
            require(instance is not None and kind not in instance, broken)
            instance[kind] = data[at + 4:at + size].rstrip(b"\0").decode("latin-1")
        elif kind in (0x1003, 0x1A01, 0x1B05, 0x1C05) and instance is not None:  # XY, STRANS, MAG, ANGLE
            require(kind not in instance, broken)
            instance[kind] = data[at + 4:at + size]
        elif kind == 0x2B02 and instance is not None:  # PROPATTR
            attribute = data[at + 4:at + size]
        elif kind == 0x2C06 and instance is not None and attribute == b"\x00=":  # SKY130 instance name
            require(kind not in instance, broken)
            instance[kind] = data[at + 4:at + size].rstrip(b"\0").decode("latin-1")
        elif kind == 0x1100 and instance is not None:  # ENDEL
            target = instance.get(0x1206)
            require(target and len(instance.get(0x1003, b"")) == (24 if array else 8), broken)
            cells[name].add(target)
            if standard.fullmatch(target):
                arrays |= array
                placed[name, target, *(instance.get(k) for k in (0x1003, 0x1A01, 0x1B05, 0x1C05))] += 1
                if 0x2C06 in instance:
                    label = instance[0x2C06]
                    require(label not in labels, broken)
                    labels[label] = target
            instance = None
        elif kind == 0x1100:
            geometry = False
        elif kind == 0x0700:  # ENDSTR
            require(name and not geometry and instance is None, broken)
            name, inside = None, False
        elif kind == 0x0400:  # ENDLIB, sometimes followed by zero padding
            require(size == 4 and not inside and not data[at + 4:].strip(b"\0"), broken)
            ended = True
        at += size

    top = job["top"]
    require(top in cells, f"GDS has a different top cell. Expected {top}")
    seen, todo = set(), [top]
    while todo:
        cell = todo.pop()
        if cell not in seen:
            require(cell in cells, "GDS refers to a missing cell")
            seen.add(cell)
            todo.extend(cells[cell])
    require(seen == cells.keys() and not any(top in held for held in cells.values()),
            f"GDS must have {top} as its only top cell")
    foreign = tuple(prefix for kit, prefix in FAMILIES.items() if kit != job["kit"])
    require(not any(cell.startswith(foreign) for cell in seen - {top}),
            f"GDS has cells from outside the {job['kit']} kit")
    require({cell for cell in cells[top] if standard.fullmatch(cell)} == used.keys(),
            "GDS has different standard cell types than the routed netlist")
    require(not arrays, "GDS places standard cells as an array, which this check cannot count")
    require(all(holder == top for holder, *_ in placed), "GDS has standard cells inside another cell")
    require(max(placed.values()) == 1, "GDS places the same standard cell twice at one position")
    counts = Counter(target for _, target, *_ in placed)
    wrong = next((cell for cell in sorted(used) if counts[cell] != used[cell]), None)
    require(wrong is None, f"GDS has a different number of standard cells than the routed netlist. First type: {wrong}")
    if dimensions is not None:
        # Both pinned kits write one nanometre per database unit. Check
        # origins only. Full cell extents and actual wiring require DRC/LVS.
        require(units == bytes.fromhex("3e4189374bc6a7f03944b82fa09b5a54")
                and {top, *used} <= drawn, "GDS has missing geometry or unexpected units")
        for _, _, xy, *_ in placed:
            require(all(0 <= v <= round(um * 1000) for v, um in zip(struct.unpack(">ii", xy), dimensions)),
                    "GDS places a standard cell outside the die")
        if job["kit"] == "sky130A":
            require(labels == {k.removeprefix("\\"): v for k, v in instances.items()},
                    "GDS instance names differ from the routed netlist")


def check(job, gds: bytes, bare: bytes, powered: bytes, sdc: bytes, *, wiring=False, dimensions=None):
    """Raise ValueError unless the final files match the job's top, process kit, clock and constraints.

    job is job.json with top, clock, kit and period_ns. An empty clock means a
    virtual one. The files are gds/TOP.gds, nl/TOP.nl.v, pnl/TOP.pnl.v and sdc/TOP.sdc.
    Return the ports {name: (direction, range)} and cells {instance: type} of the routed netlist.
    With wiring=True also return the signal pins and aliases for checking extraction.
    """
    require(isinstance(job, dict) and all(isinstance(job.get(k), str) for k in ("top", "clock", "kit"))
            and NAME.fullmatch(job["top"]) and (not job["clock"] or NAME.fullmatch(job["clock"]))
            and job["kit"] in CELLS and number(job.get("period_ns")) and job["period_ns"] > 0,
            "Invalid Verilog job. Check its top, clock, kit and period")
    ports, cells, pins, nets = _netlist(bare, job, "Routed netlist")
    powered_ports, powered_cells, powered_pins, powered_nets = _netlist(powered, job, "Powered netlist")
    require(not ports.keys() & RAILS.keys() and powered_ports == {**ports, **RAILS},
            "Powered netlist must have the routed ports plus VPWR and VGND")
    require(powered_cells == cells, "Powered netlist has different cells than the routed netlist")
    require(powered_nets == nets, "Powered netlist has different nets or aliases than the routed netlist")
    _connections(job["kit"], cells, pins, powered_pins)
    _constraints(sdc, job, ports)
    _layout(gds, job, cells, dimensions)
    return (ports, cells, pins, nets[1]) if wiring else (ports, cells)
