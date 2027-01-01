"""Capture settled data on both ranks of the connected multiplier at 50 MHz."""

import hashlib
import re
from dataclasses import dataclass

from examples.connected import timing
from harness import places
from scripts.verify_routes import PORTS, require

PERIODS = 512
CASES = ("full0", "full1", "full2", "narrow0", "narrow1", "narrow2", "zero", "toggle")
PORT_NAMES = ["clk", "rst", "in_valid", "out_valid"] + [
    f"{bus}[{i}]" for bus in "abp" for i in reversed(range(32 if bus == "p" else 16))
]


def words(case):
    """Same 512 pairs on both circuits. Masking the inputs makes the second product zero."""
    require(case in CASES, "Unknown operand sequence")
    for j in range(PERIODS):
        if case == "zero":
            yield 0, 0
        elif case == "toggle":
            value = 0 if j % 2 else 65535
            yield value, value
        else:
            data = hashlib.sha256(f"silico-activity-1/{case[-1]}/{j}".encode()).digest()
            mask = 255 if case.startswith("narrow") else 65535
            yield int.from_bytes(data[:2], "big") & mask, int.from_bytes(data[2:4], "big") & mask


@dataclass
class Circuit:
    signals: list[str]
    clocks: set[str]
    unused: set[str]
    pins: int


def inspect(netlist):
    """The frozen flat netlists have scalar wires and a few escaped hierarchical names."""
    wires = re.findall(r"^ wire (\S+) *;$", netlist, re.M)
    require(len(wires) == netlist.count(" wire ") and all(
        re.fullmatch(r"[a-zA-Z_]\w*|\\(?:first|second)\.\w+(?:\[\d+\])?", w) for w in wires
    ), "Unexpected wire declaration")
    signals = PORT_NAMES + wires
    driven = {"clk", *PORTS["input"]}
    connected = set(PORT_NAMES)
    clocks, unused, registers = set(), set(), set()
    pins = len(PORT_NAMES)
    cells = timing.INSTANCE.findall(netlist)
    require(len(cells) == netlist.count(" sky130_fd_sc_hd__"), "Incomplete cell list")
    for kind, name, connections in cells:
        if places.EMPTY.search(kind):
            require(not connections, "Signal on physical-only cell")
            continue
        ports = dict(timing.PIN.findall(connections))
        require(ports and len(ports) == connections.count("("), "Invalid pin list")
        pins += len(ports)
        connected.update(ports.values())
        outputs = ports.keys() & {"Q", "X", "Y"}
        if not outputs:
            require(re.fullmatch(r"clkload\d+", name) and "__clkbuf_" in kind and set(ports) == {"A"},
                    "Unexpected open output")
            unused.add(name + "/X")
            continue
        require(len(outputs) == 1, "Expected a single driver")
        output = ports[outputs.pop()]
        require(output not in driven, "Multiple drivers")
        driven.add(output)
        if "Q" in ports:
            require("__dfxtp_" in kind and set(ports) == {"D", "Q", "CLK"}, "Unsupported register")
            registers.add(output)
            clocks.add(ports["CLK"])
    require(len(signals) == len(driven) and driven == connected == set(signals), "Incomplete signal coverage")
    middle = {r"\first.out_valid", *(f"\\first.p[{i}]" for i in range(32))}
    require(len(registers) == 66 and middle <= registers, "Missing first product or valid register")
    return Circuit(signals, clocks, unused, pins)


def bench(circuit):
    """Preload the last two pairs so one complete period starts and ends in the same state."""
    vector = ",\n".join("dut." + name + " " for name in circuit.signals)
    return """`timescale 1ns/1ps
module stress;
  reg clk=0, rst=1, in_valid=0;
  reg [15:0] a=0, b=0;
  wire [31:0] p;
  wire out_valid;
  mul_pair dut(.clk(clk), .rst(rst), .in_valid(in_valid), .a(a), .b(b), .out_valid(out_valid), .p(p));
  reg [31:0] words [0:511];
  integer j, trace;
  task observe;
    begin
      $fdisplay(trace,"%0t %h",$time,{""" + vector + """});
    end
  endtask
  initial begin
    $readmemh("words.hex",words);
    trace=$fopen("states.hex","w");
    if (!trace) $fatal(1,"no output");
    #1 clk=1; #9;
    if(out_valid!==0) $fatal(1,"reset");
    #1 clk=0; #10 clk=1;
    #4 rst=0; in_valid=1; {a,b}=words[510];
    #6 clk=0;
    #10 clk=1; #3;
    if(out_valid!==0) $fatal(1,"latency");
    #1 {a,b}=words[511]; #6 clk=0;
    #10 clk=1; #4 {a,b}=words[0]; #6 clk=0;
    #9 observe;
    for(j=0;j<512;j=j+1) begin
      #1 clk=1; #3 observe;
      #1 {a,b}=words[(j+1)%512]; #5 observe;
      #1 clk=0; #9 observe;
    end
    $fclose(trace);
    $display("COMPLETE 512 periods");
    $finish;
  end
endmodule
"""


def samples(circuit, case, rows):
    """Recompute the operands and both products at every recorded phase."""
    require(len(rows) == 3 * PERIODS + 1, "Missing samples")
    size = len(circuit.signals)
    masks = {s: 1 << (size - i - 1) for i, s in enumerate(circuit.signals)}
    clock = masks["clk"] | sum(masks[c] for c in circuit.clocks)
    valid = masks["in_valid"] | masks["out_valid"] | masks[r"\first.out_valid"]
    pairs = list(words(case))
    products = [a * b for a, b in pairs]
    data = []

    def bus(prefix, width):
        return [masks[f"{prefix}[{i}]"] for i in range(width)]

    left, right, middle, result = bus("a", 16), bus("b", 16), bus(r"\first.p", 32), bus("p", 32)

    def decode(bits, value):
        return sum(1 << i for i, mask in enumerate(bits) if value & mask)

    for i, line in enumerate(rows):
        t, digits = line.split()
        j, phase = divmod(i - 1, 3)
        require(t == str((80 + 20 * j + (4, 10, 20)[phase]) * 1000), "Wrong sample time")
        require(len(digits) == (size + 3) // 4 and re.fullmatch(r"[0-9a-fA-F]+", digits), "Unknown or missing bit")
        v = int(digits, 16)
        require(v.bit_length() <= size, "Extra sample bits")
        require(v & clock == (0 if phase == 2 else clock), "Wrong clock or register clock")
        require(not v & masks["rst"] and v & valid == valid, "Invalid reset or valid")
        require((decode(left, v), decode(right, v)) == pairs[(j + (phase != 0)) % PERIODS], "Wrong operands")
        require(decode(middle, v) == products[j], "Wrong first product")
        prev = products[j - 1]
        require(decode(result, v) == (prev & 65535) * (prev >> 16), "Wrong second product")
        data.append(v)
    require(data[0] == data[-1], "Different initial and final states")
    return data


def waveform(circuit, data):
    """Record stable states at the events that caused them. This intentionally omits glitches."""
    width = len(circuit.signals)
    ids = [f"v{i}" for i in range(width)]
    lines = ["$timescale 1ns $end", "$scope module stress $end", "$scope module dut $end"]
    lines.extend(f"$var wire 1 {var} {sig} $end" for var, sig in zip(ids, circuit.signals))
    lines.extend(["$upscope $end", "$upscope $end", "$enddefinitions $end", "#0", "$dumpvars"])
    lines.extend(bit + var for bit, var in zip(f"{data[0]:0{width}b}", ids))
    lines.append("$end")
    for i, (start, end) in enumerate(zip(data, data[1:])):
        k, phase = divmod(i, 3)
        lines.append("#" + str(k * 20 + (1, 5, 11)[phase]))
        change = start ^ end
        while change:
            j = width - change.bit_length()
            mask = 1 << (width - j - 1)
            lines.append(("1" if end & mask else "0") + ids[j])
            change ^= mask
    lines.append("#" + str(PERIODS * 20))
    return ("\n".join(lines) + "\n").encode()
