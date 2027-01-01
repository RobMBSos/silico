"""Check the abstract, extracted wires and delays of a finished Verilog job.

These are readers for the pinned OpenROAD flow. They check consistency across
files, not timing or the correspondence of extracted geometry to silicon.
"""

import math
import re
from collections import defaultdict

from harness.export_checks import number, outline, require
from harness.flows.verilog import run as flow

# Supply voltage and temperature written by OpenSTA for each library.
PVT = {
    "tt_025C_1v80": ("1.800", "25.000"),
    "ss_100C_1v60": ("1.600", "100.000"),
    "ff_n40C_1v95": ("1.950", "-40.000"),
    "typ_1p20V_25C": ("1.200", "25.000"),
    "slow_1p08V_125C": ("1.080", "125.000"),
    "fast_1p32V_m40C": ("1.320", "-40.000"),
}
NO_ARCS = re.compile(r"(?:__|sg13g2_)(?:decap|fill|tapvpwrvgnd|tiehi|tielo|conb|diode|antennanp|clkload)")
REGISTER = re.compile(r"(?:__|sg13g2_)s?e?df")
LATCH = re.compile(r"(?:__|sg13g2_)dl[hlrx]")


def _ports(ports, count, error):
    """Compare the count before expanding ranges, including ascending buses."""
    require(count == sum(1 if span is None else abs(span[0] - span[1]) + 1 for _, span in ports.values()), error)
    bits = {}
    for name, (direction, span) in ports.items():
        if span is None:
            bits[name] = direction.upper()
        else:
            bits.update((f"{name}[{n}]", direction.upper()) for n in range(min(span), max(span) + 1))
    require(len(bits) == count, error)
    return bits


def _abstract(data, top, ports, size, error):
    text = data.decode("ascii").rstrip()
    require(text.startswith("VERSION ") and text.endswith(f"\nEND {top}\nEND LIBRARY")
            and re.findall(r"^MACRO (\S+)$", text, re.M) == [top], error)
    sizes = re.findall(r"^  SIZE ([0-9.]+) BY ([0-9.]+) ;$", text, re.M)
    require(len(sizes) == 1 and all(abs(float(v) - want) <= .00051 for v, want in zip(sizes[0], size)), error)
    _, *blocks = text.split("\n  PIN ")
    bits = _ports(ports, len(blocks) - 2, error)
    expected = {name: (sense, "SIGNAL") for name, sense in bits.items()}
    expected.update(VGND=("INOUT", "GROUND"), VPWR=("INOUT", "POWER"))
    for block in blocks:
        pin = re.match(r"(\S+)\n    DIRECTION (\S+) ;\n    USE (\S+) ;\n", block)
        require(pin and expected.pop(pin[1], None) == pin.group(2, 3) and "\n    PORT\n" in block, error)
        shape, end, _ = (block + "\n").partition(f"\n  END {pin[1]}\n")
        require(end and "\n        RECT " in shape, error)
        for rectangle in re.findall(r"^        RECT (.*)$", shape, re.M):
            x0, y0, x1, y1 = map(float, rectangle.removesuffix(" ;").split())
            require(-.00051 <= x0 < x1 <= size[0] + .00051 and -.00051 <= y0 < y1 <= size[1] + .00051, error)
    require(not expected, error)
    return {name: "O" if sense == "OUTPUT" else "I" for name, sense in bits.items()}


def _network(rows, resistors, pins, total, error):
    """Trace resistance paths to every terminal and add the individual capacitances."""
    graph = defaultdict(set)
    for index, row in enumerate(resistors.splitlines(), 1):
        serial, a, b, value = row.split()
        require(serial == str(index) and a != b and 0 <= float(value) < math.inf, error)
        graph[a].add(b)
        graph[b].add(a)
    reached, pending = set(), [next(iter(pins))]
    while pending:
        point = pending.pop()
        if point not in reached:
            reached.add(point)
            pending.extend(graph.get(point, ()))
    require(graph and pins <= reached == graph.keys(), error)
    covered, couplings, values = set(), set(), []
    for index, row in enumerate(rows.splitlines(), 1):
        serial, *nodes, value = row.split()
        cap = float(value)
        require(serial == str(index) and len(nodes) in (1, 2) and 0 <= cap < math.inf
                and sum(n in reached for n in nodes) == 1, error)
        if len(nodes) == 2:
            local, remote = nodes if nodes[0] in reached else reversed(nodes)
            require((local, remote, cap) not in couplings, error)
            couplings.add((local, remote, cap))
        covered.update(nodes)
        values.append(cap)
    # OpenRCX rounds each number independently to six significant digits.
    require(reached <= covered and math.isclose(math.fsum(values), total, rel_tol=2e-5), error)
    return reached, couplings


def _wire(data, top, cells, nets, ports, aliases, error):
    """Match the terminals on each net, then derive the expected delay arcs."""
    header, *blocks = data.decode("ascii").split("\n*D_NET ")
    require(header.startswith('*SPEF "') and re.findall(r'^\*DESIGN "([^"]+)"$', header, re.M) == [top]
            and "\n*R_UNIT 1 OHM\n" in header and len(blocks) == len(nets), error)
    entries = re.findall(r"^(\*\d+) (\S+)$", header, re.M)
    names = dict(entries)
    require(len(names) == len(entries), error)

    def expand(word):
        return (names[word] if word.startswith("*") else word).replace("\\", "")

    declared = header.partition("\n*PORTS\n")[2].strip().splitlines()
    require(sorted(declared) == sorted(f"{k} {v}" for k, v in ports.items()), error)
    terminals = {p: aliases.get(p, p) for p in ports if aliases.get(p, p) in nets}
    seen, extracted, cross, arcs = set(), set(), set(), set()
    for block in blocks:
        title, _, body = block.partition("\n*CONN\n")
        key, total = title.split()
        net = expand(key)
        require(net in nets and net not in seen and body.rstrip().endswith("\n*END"), error)
        seen.add(net)
        connections, _, rows = body.rstrip()[:-5].partition("\n*CAP\n")
        caps, _, resistors = rows.partition("\n*RES\n")
        points, pins, drivers, sinks = set(), set(), [], []
        for line in connections.splitlines():
            kind, node, sense, *extra = line.split()
            require(node not in points and sense in ("I", "O"), error)
            points.add(node)
            if kind == "*P":
                point = expand(node)
                require(not extra and ports.get(point) == sense and terminals.pop(point, None) == net, error)
                source = sense == "I"
            else:
                instance, pin = node.rsplit(":", 1)
                cell = expand(instance)
                require(kind == "*I" and extra == ["*D", cells[cell]] and (cell, pin) not in pins, error)
                pins.add((cell, pin))
                point, source = cell + "." + pin, sense == "O"
            (drivers if source else sinks).append(point)
        require(pins == nets[net] and len(drivers) == 1 and sinks, error)
        arcs.update((drivers[0], sink) for sink in sinks)
        nodes, couplings = _network(caps, resistors, points, float(total), error)
        require(extracted.isdisjoint(nodes), error)
        extracted.update(nodes)
        cross.update(couplings)
    require(not terminals and all((b, a, value) in cross for a, b, value in cross), error)
    return arcs


def _delays(data, top, corner, cells, required, arcs, unloaded, error):
    voltage, temperature = PVT[corner.split("_", 1)[1]]
    require(data.startswith(b"(DELAYFILE\n") and data.rstrip().endswith(b"\n)")
            and data.count(b"(") == data.count(b")"), error)
    header = data.partition(b"\n (CELL\n")[0].decode("ascii")
    for key, value in (("DESIGN", f'"{top}"'), ("TIMESCALE", "1ns"), ("VOLTAGE", f"{voltage}::{voltage}"),
                       ("TEMPERATURE", f"{temperature}::{temperature}")):
        require(re.findall(rf"^ \({key} ([^)]*)\)$", header, re.M) == [value], error)
    _, *blocks = data.split(b"\n (CELL\n")
    require(len(blocks) == data.count(b"(CELLTYPE ") == data.count(b"(INSTANCE")
            and blocks and blocks[0].startswith(f'  (CELLTYPE "{top}")\n  (INSTANCE)\n'.encode()), error)
    drivers, sinks = {a for a, _ in arcs}, {b for _, b in arcs}
    timed, outputs = set(), set()
    for block in blocks[1:]:
        cell = re.match(rb'  \(CELLTYPE "([^"]+)"\)\n  \(INSTANCE ([^)]+)\)\n', block)
        require(cell and b"(IOPATH " in block and b"(INTERCONNECT " not in block, error)
        name = cell[2].decode("ascii").replace("\\", "")
        kind = cell[1].decode("ascii")
        require(name not in timed and cells.get(name) == kind, error)
        if REGISTER.search(kind) or LATCH.search(kind):
            require(block.count(b"(TIMINGCHECK\n") == 1 and b"(SETUP " in block and b"(HOLD " in block, error)
        for start, end in re.findall(rb"\(IOPATH (\S+) (\S+) ", block):
            source, target = name + "." + start.decode("ascii"), name + "." + end.decode("ascii")
            # Clock-tree dummy loads have an input but no output net.
            dummy = (re.fullmatch(r"clkload\d+", name)
                     and ((kind.startswith("sky130_fd_sc_hd__clkbuf_") and end == b"X")
                          or (kind.startswith("sg13g2_inv_") and end == b"Y")))
            require(source in sinks and (target in drivers or target in unloaded or dummy), error)
            outputs.add(target)
        timed.add(name)
    require(required <= timed and unloaded <= outputs and b"(IOPATH " not in blocks[0], error)
    links = {tuple(s.decode("ascii").replace("\\", "") for s in row.group(1, 2)) for row in flow.ARC.finditer(data)}
    require(len(links) == data.count(b"(INTERCONNECT ") and links == arcs, error)


def check(files, job, raw, made, synthesis, ports, cells, pins, aliases):
    top, kit = job["top"], job["kit"]
    seq = raw.get("design__instance__count__class:sequential_cell", 0)
    inferred = raw.get("design__inferred_latch__count")
    latches = sum(bool(LATCH.search(t)) for t in cells.values())
    flops = sum(bool(REGISTER.search(t)) for t in cells.values())
    # Explicit always_latch blocks may generate no inferred-latch warning.
    # Lint counts warnings. A single block can map to several latch cells.
    require(raw["design__instance__count"] == len(cells) and flops + latches == seq
            and bool(seq) == bool(synthesis["flops"] or synthesis["latches"])
            and type(inferred) is int and inferred >= 0 and (not inferred or latches)
            and bool(latches) == bool(synthesis["latches"])
            and all(isinstance(s, str) and s for s in synthesis["latches"])
            and number(made.get("output_load_ff")) and made["output_load_ff"] == (33.442 if kit == "sky130A" else 6)
            and all(kind + "_typical" in made for kind in ("slew", "cap", "fanout")),
            "The routed circuit and its measurement report disagree")

    def signal(name):
        return name.removeprefix("\\").replace(" ", "")

    pins = {signal(name): values for name, values in pins.items()}
    nets = defaultdict(set)
    for instance, connected in pins.items():
        for pin, net in connected.items():
            nets[signal(net)].add((instance, pin))
    aliases = {signal(a): signal(b) for a, b in aliases.items()}
    cells = {signal(k): v for k, v in cells.items()}
    required = {name for name, kind in cells.items() if not NO_ARCS.search(kind)}
    wires, delays = flow.wire_views(top, kit), flow.delay_views(top, kit)
    arcs = None
    name = f"lef/{top}.lef"
    try:
        ports = _abstract(files[name], top, ports, outline(raw), name)
        unused = {p for p, direction in ports.items() if direction == "I" and aliases.get(p, p) not in nets}
        # A flip-flop with both set and reset can drive Q and Q_N while
        # only one is wired. The other net is counted but has no SPEF wire.
        # Require the matching delay arc in every corner for that output.
        external = {aliases.get(p, p) for p in ports}
        unloaded = set()
        for net in list(nets):
            if net in external or len(nets[net]) != 1:
                continue
            instance, pin = next(iter(nets[net]))
            if pin in ("Q", "Q_N") and REGISTER.search(cells[instance]) and {"Q", "Q_N"} <= pins[instance].keys():
                unloaded.add(instance + "." + pin)
                del nets[net]
        for name, rc in wires.items():
            count, total = flow.spef_total(files[name])
            sums = made["spef_sum_pf"]
            require(type(raw.get("route__net")) is int and raw["route__net"] == count + len(unused) + len(unloaded)
                    and count == len(nets)
                    and sums.keys() == set(wires.values()) and number(sums[rc]) and sums[rc] == total, name)
            links = _wire(files[name], top, cells, nets, ports, aliases, name)
            require(arcs is None or arcs == links, name)
            arcs = links
        for name, corner in delays.items():
            sums = made["sdf_sum_ns"]
            require(sums.keys() == set(delays.values()) and all(number(v) for v in sums[corner].values())
                    and sums[corner] == flow.delay_total(files[name]), name)
            _delays(files[name], top, corner, cells, required, arcs, unloaded, name)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Missing or mismatched layout file: {name}") from exc
