"""Check the registered population count for every binary word on the actual mapped cells."""

import json
import re
import subprocess
from pathlib import Path


READ = """read_liberty -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch cells.lib
read_verilog netlist.v
hierarchy -check -top popcount32
flatten
proc
opt
dffunmap
opt_clean
check -assert
write_json mapped.json
"""
LOGIC = """read_json step.json
read_verilog -sv obligation.v
hierarchy -check -top obligation
proc
flatten
opt
techmap
opt -fast
aigmap
opt_clean
check -assert
"""
ABC = "read_aiger word.aig; collapse -B 1000000; strash; print_stats; sat; write_aiger reduced.aig"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def cut(data):
    """Turn Q into shared inputs and D into outputs. Reject clocks that this check cannot model."""
    require(list(data["modules"]) == ["popcount32"], "Expected one flattened module")
    module = data["modules"]["popcount32"]
    ports, cells, names = module["ports"], module["cells"], module["netnames"]
    expected = {"clk": ("input", 1), "a": ("input", 32), "count": ("output", 6)}
    require(set(ports) == set(expected), "Wrong ports")
    for name, (direction, width) in expected.items():
        p = ports[name]
        require(p["direction"] == direction and len(p["bits"]) == width and not p.get("upto")
                and not p.get("offset") and all(type(bit) is int for bit in p["bits"]), f"Unexpected {name} port")
    require(not module.get("memories") and not any("init" in n.get("attributes", {}) for n in names.values()),
            "Use a design without initial values or memories")
    clk = ports.pop("clk")["bits"]
    require(len(set(ports["a"]["bits"] + clk)) == 33 and clk[0] not in ports["count"]["bits"],
            "Unexpected clock connection")
    current, following = [], []
    for key, cell in list(cells.items()):
        kind = cell["type"]
        if kind == "$scopeinfo":
            del cells[key]
            continue
        sequential = kind == "$_DFF_P_"
        require(sequential or kind in ("$_AND_", "$_OR_", "$_XOR_", "$_MUX_", "$_NOT_"),
                f"Unsupported cell {kind}")
        pins = cell["connections"]
        for pin, bits in pins.items():
            require(all(type(b) is int or b in ("0", "1") for b in bits), "Unknown or floating value")
            require(clk[0] not in bits or sequential and pin == "C", "Clock also used as data")
        if sequential:
            require(pins["C"] == clk and len(pins["D"]) == len(pins["Q"]) == 1, "Use only rising edges of clk")
            current.extend(pins["Q"])
            following.extend(pins["D"])
            del cells[key]
    require(current and len(set(current)) == len(current) and all(type(q) is int for q in current),
            "Expected distinct register outputs")
    for key, bits, direction in (("prior", current, "input"), ("following", following, "output")):
        # All original connectivity is numeric. Drop any internal alias with this name.
        ports[key] = dict(bits=bits, direction=direction)
        names[key] = dict(bits=bits, attributes={}, hide_name=0)
    return len(current)


def obligation(width):
    source = Path(__file__).with_name("obligation.v").read_text()
    require(source.count("STATE_BITS = 6") == 1, "Missing register width")
    return source.replace("STATE_BITS = 6", f"STATE_BITS = {width}")


def verdict(log, reduced, width):
    """A positive proof requires both an explicit solver answer and a constant-zero mismatch."""
    answers = re.findall(r"^(UNSATISFIABLE|SATISFIABLE)\s+Time =", log, re.M)
    require(not re.search(r"\berror\b|timeout|aborted|failed", log, re.I), "Incomplete ABC calculation")
    if answers == ["SATISFIABLE"]:
        return False
    count = 64 + width
    require(answers == ["UNSATISFIABLE"] and reduced.startswith(f"aig {count} {count} 0 1 0\n0\n".encode()),
            "No conclusive all-input result")
    return True


def witness(data):
    """Decode a sample input and validate the counterexample independently of the Verilog reference."""
    signals = {signal["name"]: signal for signal in data["signal"]}

    def value(key):
        return int(signals[key]["data"][0], 2)

    a, count, expected = (value(k) for k in ("a", "count", "expected"))
    require(signals["diff"]["wave"].startswith("1") and a.bit_count() == expected != count,
            "Missing concrete counterexample")
    return (f"Input 0x{a:08x}, next input 0x{value('next_word'):08x}, previous state 0x{value('state'):x}. "
            f"The gates returned {count}, expected {expected}.")


def check(folder):
    def tool(log, *command):
        with (folder / log).open("w") as stream:
            subprocess.run(command, cwd=folder, stdout=stream, stderr=subprocess.STDOUT, check=True, timeout=60)
        return (folder / log).read_text()

    def yosys(script, commands):
        (folder / (script + ".ys")).write_text(commands)
        return tool(script + ".log", "yosys", "-Q", "-T", "-s", script + ".ys")

    yosys("mapped", READ)
    data = json.loads((folder / "mapped.json").read_text())
    width = cut(data)
    (folder / "step.json").write_text(json.dumps(data))
    (folder / "obligation.v").write_text(obligation(width))
    yosys("obligation", LOGIC + "write_aiger -symbols word.aig\n")
    header = (folder / "word.aig").read_bytes().split(b"\n", 1)[0].split()
    require(len(header) == 6 and header[0] == b"aig" and int(header[2]) == 64 + width
            and header[3:5] == [b"0", b"1"], "Incomplete comparison circuit")
    log = tool("proof.log", "yosys-abc", "-c", ABC)
    if verdict(log, (folder / "reduced.aig").read_bytes(), width):
        print(f"All 2^32 words checked at the mapped gates. {width} state bits and the next word were free.")
        return True
    log = yosys("example", LOGIC + "sat -set-def-inputs -enable_undef -prove diff 0 -show-ports "
                "-show expected -show count -dump_json witness.json obligation\n")
    require("SAT proof finished - model found: FAIL!" in log, "The solvers disagree")
    print("ERROR: Wrong population count.", witness(json.loads((folder / "witness.json").read_text())))
    return False
