"""Expose the named state of known designs for a one-step logic comparison."""

import copy
import re

# The mapping is deliberately explicit. An unrecognised register or clock stops the check.
STATE = {
    "mul16": {"p": 32, "out_valid": 1},
    "popcount32": {"count": 6},
    "crc32": {"state": 32},
    "frame_guard": {"rd": 5, "wr": 5, "commit": 5, "held": 8, "crc": 8, "holding": 1, "skip": 1,
                    "dropped": 8, **{f"mem[{i}]": 9 for i in range(16)}},
}
PROBES = {"mul16": ("p", "p"), "popcount32": ("count", "count"), "crc32": ("crc", "state"),
          "frame_guard": ("out_data", "mem[15]")}
COMBINATIONAL = {"$add", "$and", "$eq", "$logic_and", "$logic_not", "$logic_or", "$mul", "$mux", "$ne", "$not",
                 "$reduce_and", "$reduce_bool", "$xor", "$or", "$_AND_", "$_OR_", "$_NOT_", "$_MUX_"}
FLOPS = {"$dff", "$adff", "$_DFF_P_", "$_DFF_PP0_"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def register(cells, cell, clock, reset):
    """Only direct positive edges and the known asynchronous clear are comparable."""
    kind, pins, params = cell["type"], cell["connections"], cell["parameters"]
    if kind in ("$dff", "$adff"):
        require(pins["CLK"] == clock and int(params["CLK_POLARITY"], 2) == 1, "Unexpected RTL clock")
    else:
        require(pins["C"] == clock, "Unexpected mapped clock")
    if kind == "$adff":
        require(pins["ARST"] == reset and int(params["ARST_POLARITY"], 2) == 0
                and params["ARST_VALUE"] == "0" * len(pins["Q"]), "Unexpected RTL reset")
    elif kind == "$_DFF_PP0_":
        # read_liberty expands active-low clear into an inverter and active-high clear.
        drivers = [c for c in cells.values() if c["connections"].get("Y") == pins["R"]]
        require(len(drivers) == 1 and drivers[0]["type"] == "$_NOT_"
                and drivers[0]["connections"]["A"] == reset, "Unexpected mapped reset")
    return kind in ("$adff", "$_DFF_PP0_")


def expose(netlist, name, extra=None):
    """Replace each Q by one shared input and expose its D as another output."""
    require(set(netlist["modules"]) == {name}, "Expected one flattened module")
    data = copy.deepcopy(netlist["modules"][name])
    cells, names, ports = data["cells"], data["netnames"], data["ports"]
    require(not data.get("memories") and not any("init" in w.get("attributes", {}) for w in names.values()),
            "Unexpected memory or initial state")
    clock = ports["clk"]["bits"]
    require(len(clock) == 1 and type(clock[0]) is int and ports["clk"]["direction"] == "input",
            "Missing clock input")
    reset = ports["rst_n"]["bits"] if name == "frame_guard" else None
    if reset is not None:
        require(len(reset) == 1 and type(reset[0]) is int and reset != clock and
                ports["rst_n"]["direction"] == "input", "Missing asynchronous reset input")
    outputs = {}
    for key, cell in list(cells.items()):
        kind = cell["type"]
        if kind in COMBINATIONAL:
            continue
        if kind != "$scopeinfo":
            require(kind in FLOPS, f"Unsupported logic {kind}")
            clear = register(cells, cell, clock, reset)
            pins = cell["connections"]
            for q, d in zip(pins["Q"], pins["D"], strict=True):
                require(type(q) is int and q not in outputs, "Unknown or duplicate register")
                require(type(d) is int or d in ("0", "1"), "Undefined next state")
                outputs[q] = d, clear
        del cells[key]

    current, following, labels = [], [], []
    require(not STATE[name].keys() & (extra or {}).keys(), "Duplicate state names")
    for bus, width in sorted((STATE[name] | (extra or {})).items()):
        entry = names[bus]
        require(len(entry["bits"]) == width and not entry.get("offset") and not entry.get("upto"),
                f"Unexpected register indexing for {bus}")
        for i, bit in enumerate(entry["bits"]):
            require(bit in outputs, f"Missing register {bus}[{i}]")
            d, clear = outputs.pop(bit)
            require(clear == (name == "frame_guard" and not bus.startswith("mem[")),
                    f"Unexpected reset on {bus}[{i}]")
            current.append(bit)
            following.append(d)
            labels.append(f"{bus}[{i}]")
    require(not outputs, "Unmatched registers")
    for port, direction, bits in (("step_current", "input", current), ("step_following", "output", following)):
        require(port not in ports and port not in names, "State port already exists")
        ports[port] = dict(direction=direction, bits=bits)
        names[port] = dict(hide_name=0, bits=bits, attributes={})
    return {"modules": {name: data}}, labels


def interface(net, name):
    ports = net["modules"][name]["ports"]
    require(all(p["direction"] in ("input", "output") and not p.get("upto") and not p.get("offset")
                for p in ports.values()), "Unsupported external port")
    return {k: (p["direction"], len(p["bits"])) for k, p in ports.items()}


def invert(net, name, port, index):
    """A negative control on a copy of the comparison logic. Never change the measured netlist."""
    negative = copy.deepcopy(net)
    data = negative["modules"][name]
    pins = data["ports"][port]
    require(pins["direction"] == "output" and "probe" not in data["cells"], "Invalid control")
    old = pins["bits"][index]
    all_bits = [s["bits"] for s in data["netnames"].values()]
    all_bits.extend(v for c in data["cells"].values() for v in c["connections"].values())
    fresh = max(value for line in all_bits for value in line if type(value) is int) + 1
    data["cells"]["probe"] = dict(type="$_NOT_", attributes={}, parameters={}, hide_name=1,
                                  port_directions={"A": "input", "Y": "output"},
                                  connections={"A": [old], "Y": [fresh]})
    for mapping in ("netnames", "ports"):
        data[mapping][port]["bits"] = list(data[mapping][port]["bits"])
        data[mapping][port]["bits"][index] = fresh
    return negative


def aiger_ports(path, ports):
    """Require every bit at the AIG boundary. No latches or extra solver inputs."""
    raw = path.read_bytes()
    kind, _, inputs, latches, outputs, _ = raw.split(b"\n", 1)[0].split()
    require(kind == b"aig" and int(latches) == 0, "Expected combinational AIGs")
    table = raw[raw.rfind(b"i0 "):].split(b"\nc\n")[0].decode().splitlines()
    symbols = dict(line.split(" ", 1) for line in table)
    require(len(table) == len(symbols) == int(inputs) + int(outputs), "Invalid AIG symbol count")
    for direction, prefix, count in (("input", "i", int(inputs)), ("output", "o", int(outputs))):
        expected = [n if width == 1 else f"{n}[{i}]" for n, (d, width) in ports.items()
                    if d == direction for i in range(width)]
        require(len(expected) == count and set(expected) == {symbols[f"{prefix}{i}"] for i in range(count)},
                f"Unexpected AIG {direction} bits")
    return symbols


def witness(trace, port, index):
    """Require two concrete, opposite values on the exact bit we inverted."""
    signals = {s["name"]: s for s in trace["signal"]}
    require(signals["trigger"]["wave"].startswith("1"), "Missing failure witness")
    values = [signals[prefix + port]["data"][0][-(index + 1)] for prefix in ("gold_", "gate_")]
    require(set(values) == {"0", "1"}, "The witness did not exercise the changed bit")


def abc_verdict(log, probe):
    if probe:
        port, index = probe
        signals = re.findall(r"^Output (.+?): Value in Network1 = ([01])\. Value in Network2 = ([01])\.$", log, re.M)
        require(log.count("Networks are NOT EQUIVALENT") == 1 and "Networks are equivalent." not in log
                and any(k == f"{port}[{index}]" and a != b for k, a, b in signals), "Missing ABC counterexample")
    else:
        require(log.count("Networks are equivalent.") == 1 and "NOT EQUIVALENT" not in log,
                "ABC did not establish equality")
