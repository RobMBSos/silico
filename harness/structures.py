"""Known structures of the population count and the CRC register, written as Verilog. No model is called."""

HEADERS = {
    "popcount32": """module popcount32 (
    input  wire        clk,
    input  wire [31:0] a,
    output reg  [5:0]  count
);
""",
    "crc32": """module crc32 (
    input  wire        clk,
    input  wire        rst,
    input  wire        en,
    input  wire [7:0]  data,
    output wire [31:0] crc
);
""",
}


def module(name, note, *lines):
    body = "\n".join("    " + line if line else "" for line in lines)
    return f"// {note}\n{HEADERS[name]}{body}\nendmodule\n"


def table():
    """Look up the count of every four bits, then add the eight counts."""
    rows = [f"        4'd{i}: ones = 3'd{i.bit_count()};" for i in range(16)]
    terms = " + ".join(f"ones(a[{lo + 3}:{lo}])" for lo in range(0, 32, 4))
    return module(
        "popcount32",
        "A table gives the count of every four bits. The eight counts are added.",
        "function [2:0] ones(input [3:0] x);",
        "    case (x)",
        *rows,
        "    endcase",
        "endfunction",
        f"always @(posedge clk) count <= {terms};",
    )


def pairs():
    """Add single bits in fours, then add the counts in pairs."""
    lines = []
    names = []
    for i, lo in enumerate(range(0, 32, 4)):
        lines.append(f"wire [2:0] n0_{i} = " + " + ".join(f"a[{lo + k}]" for k in range(4)) + ";")
        names.append(f"n0_{i}")
    level, width = 0, 3
    while len(names) > 1:
        level, width = level + 1, width + 1
        new = [f"n{level}_{i}" for i in range(len(names) // 2)]
        for i, name in enumerate(new):
            lines.append(f"wire [{width - 1}:0] {name} = {names[2 * i]} + {names[2 * i + 1]};")
        names = new
    return module(
        "popcount32",
        "Each adder joins two counts, so 32 bits need a few levels of adders.",
        *lines,
        f"always @(posedge clk) count <= {names[0]};",
    )


def adders(earliest):
    """Full adders turn three bits of one weight into a sum and a carry, until one bit is left per weight.

    A full adder delays its first two inputs by two gates and its last input by one. Taking the bits
    that settle earliest keeps the longest path short. Otherwise the bits are taken in order.
    """
    columns = [[] for _ in range(8)]
    columns[0] = [(0, f"a[{i}]") for i in range(32)]
    lines, n = [], 0
    for weight in range(6):
        bits = columns[weight]
        while len(bits) > 1:
            if earliest:
                bits.sort(key=lambda bit: bit[0])
            taken = [bits.pop(0) for _ in range(min(3, len(bits)))]
            names = [name for _, name in taken]
            lines.append(f"wire s{n} = {' ^ '.join(names)};")
            if len(names) == 3:
                x, y, z = names
                lines.append(f"wire c{n} = ({x} & {y}) | ({z} & ({x} ^ {y}));")
                ready = max(taken[0][0], taken[1][0]) + 1
            else:
                lines.append(f"wire c{n} = {names[0]} & {names[1]};")
                ready = taken[0][0]
            ready = max(ready, taken[-1][0]) + 1
            bits.append((ready, f"s{n}"))
            columns[weight + 1].append((ready, f"c{n}"))
            n += 1
    total = ", ".join(columns[w][0][1] for w in range(5, -1, -1))
    return module(
        "popcount32",
        "A tree of full adders. "
        + ("Each one takes the three bits that settle first." if earliest else "Each one takes the next three bits."),
        *lines,
        f"always @(posedge clk) count <= {{{total}}};",
    )


POLYNOMIAL = 0xEDB88320


def steps():
    """Eight copies of the one-bit step."""
    return module(
        "crc32",
        "Eight copies of the step for one bit, all in one clock cycle.",
        "reg [31:0] q, n;",
        "integer i;",
        "always @* begin",
        "    n = q ^ {24'd0, data};",
        f"    for (i = 0; i < 8; i = i + 1) n = {{1'b0, n[31:1]}} ^ (32'h{POLYNOMIAL:08X} & {{32{{n[0]}}}});",
        "end",
        "always @(posedge clk)",
        "    if (rst) q <= 32'hFFFFFFFF;",
        "    else if (en) q <= n;",
        "assign crc = ~q;",
    )


def equations(shared=False, downwards=False):
    """One XOR equation per bit of the register, worked out from the polynomial."""
    state = [{("q", i)} for i in range(32)]
    for i in range(8):
        state[i] = state[i] | {("data", i)}
    for _ in range(8):
        low, state = state[0], state[1:] + [set()]
        state = [bit ^ low if POLYNOMIAL >> i & 1 else bit for i, bit in enumerate(state)]
    lines = ["reg  [31:0] q;", "wire [31:0] n;"]
    if shared:
        # Bit i of the register and bit i of the byte always appear together.
        lines.append("wire [7:0]  x = q[7:0] ^ data;")
    for i, bit in enumerate(state):
        # The register of the shared version holds the inverted value. That flips an equation with an even number of its bits.
        flip = shared and sum(name == "q" for name, _ in bit) % 2 == 0
        if shared:
            bit = {("x" if name == "data" else name, k) for name, k in bit if name == "data" or k > 7}
        terms = sorted(bit, key=lambda term: (term[1], term[0] != "data"), reverse=downwards)
        lines.append(f"assign n[{i}] = " + " ^ ".join(f"{name}[{k}]" for name, k in terms) + (" ^ 1'b1;" if flip else ";"))
    return module(
        "crc32",
        "One equation per bit, worked out from the polynomial."
        + (" The XORs of register and byte are shared, and the register holds the inverted value." if shared else ""),
        *lines,
        "always @(posedge clk)",
        f"    if (rst) q <= 32'h{'00000000' if shared else 'FFFFFFFF'};",
        "    else if (en) q <= n;",
        f"assign crc = {'q' if shared else '~q'};",
    )


# The idea that each trial tests, and the source that it writes.
TRIALS = {
    "popcount32": (
        ("Count every four bits with a table, then add the eight counts.", table),
        ("Add the bits in groups of four, then add the counts in pairs.", pairs),
        ("Compress the 32 bits with a tree of full adders.", lambda: adders(False)),
        ("Give each full adder the bits that settle first, to shorten the longest path.", lambda: adders(True)),
    ),
    "crc32": (
        ("Write out eight copies of the step for one bit.", steps),
        ("Replace the steps with one XOR equation per bit.", equations),
        ("Share the XORs of register and byte, and hold the inverted value to save the output inverters.", lambda: equations(True)),
        ("Write the same equations from the highest bit down. The order changes how the tool groups the gates.", lambda: equations(True, True)),
    ),
}


def write(folder, index):
    """Write one known structure into the design, and say what it tests."""
    for name, trials in TRIALS.items():
        path = folder / "design" / f"{name}.v"
        if path.is_file():
            note, source = trials[index]
            path.write_text(source())
            return note
    raise ValueError("There are no known structures for this circuit.")
