"""Functional pin checks for the bundled examples in replay_handoff.py --example.

Drive the external pins of a routed netlist. Compare its outputs on the host
against arithmetic, bit counting or binascii.crc32 and a model of the byte bus.
These schedules assume the listed source versions, including mul16's one clock
latency. They do not cover every input, propagation delays or electrical limits.
"""

import hashlib
import random
import re
from binascii import crc32
from collections import Counter

# Keys identify tested templates. A project with the same name can be a different design.
SUPPORTED = {
    ("shuttle", "mul16", "sky130A"), ("shuttle", "crc32", "sky130A"),
    ("shuttle", "popcount32", "ihp-sg13g2"), ("shuttle", "popcount32", "gf180mcuD"),
    ("die", "mul16", "gf180mcuD"), ("die", "popcount32", "gf180mcuD"),
}
SOURCE = {
    "crc32": "95204eea1f641a4733673f73adcfd1fc5689fdc1a97e13b7c764414716b81a38",
    "mul16": "88c9e57c8db87975c4822c8e9c9b271635b848f4b9d829289d3af5c4c3562cab",
    "popcount32": "004773aadc0f64a240163bd4d8c4caaf30bd88f2e72212ef7520c19fdc1197ad",
}


def require(q, msg):
    if not q:
        raise ValueError(msg)


def digest(x):
    return hashlib.sha256(x).hexdigest()


def command(payload=0, address=0, write=False, send=False, reset=False):
    """Bit 13 is reset release, then address, send, write and eight data bits."""
    return ((not reset) << 13) | (address << 10) | (send << 9) | (write << 8) | payload


def ones(x):
    return bin(x).count("1")


def words(rng, count):
    directed = [0, 1, 0x80000000, 0xffffffff, 2, 0xaaaaaaaa, 0x55555555, 0x80000001]
    directed += [(1 << n) - 1 for n in range(33)]
    directed += [1 << n for n in range(32)]
    directed += [0xffffffff ^ (1 << n) for n in range(32)]
    return directed + [rng.getrandbits(32) for _ in range(count)]


def product_inputs(rng):
    # Exercise product bits as well as valid during the first 256 control clocks.
    seq = [0xffff, 0, 1, 2, 3, 0x7fff, 0x8000, 0x8001, 0xfffe, 0xaaaa, 0x5555, 0x1234, 0x9321]
    seq += [1 << k for k in range(2, 15)]
    for a in seq:
        for b in seq:
            yield a, b
    for _ in range(4096):
        yield rng.randrange(65536), rng.randrange(65536)


def patterns(kind, task):
    rng = random.Random(73911)
    direct = kind == "die" and task == "popcount32"
    if direct:
        # Keep changing reset and data. This example has no reset and must ignore rst_n.
        return [(int(i % 37 != 0) << 32) | w for i, w in enumerate(words(rng, 65536))]
    t = []

    def tick(*a, **k):
        t.append(command(*a, **k))

    def write(value, n):
        for addr in range(n):
            tick((value >> (8 * addr)) & 255, addr, True)

    def read(n):
        for j in range(n):
            tick(0, j)

    for _ in range(3):
        tick(255, 0, True, True, True)
    if task == "mul16":
        for i, (a, b) in enumerate(product_inputs(rng)):
            write((b << 17) | (a << 1) | 1, 5)
            tick(send=True)
            tick()
            read(5)
            if i % 23 == 0:
                tick(0, 0, True)
                tick(send=True)
                tick()
                read(8)
            if i % 71 == 1:
                tick(reset=True)
    elif task == "popcount32":
        for i, w in enumerate(words(rng, 8192)):
            write(w, 4)
            tick(send=True)
            tick()
            read(1)
            if i % 11 == 0:
                read(4)
            if i % 29 == 0:
                tick(reset=True)
    else:
        require(task == "crc32", "Unknown design")
        # Enable is live until a new commit. Stream ASCII without an extra byte by
        # staging the next low byte on the same rising edge that commits the previous one.
        tick(2 * ord("1") + 1, 0, True)
        for b in b"23456789":
            tick(2 * b + 1, 0, True, True)
        tick(0, 0, True, True)
        tick(send=True)
        read(4)
        # Exactly the two reset edges and eight data edges of the user guide.
        for b in range(256):
            tick(reset=True)
            tick(reset=True)
            write(2 * b + 1, 2)
            tick(0, 0, True, True)
            tick(send=True)
            read(4)
        for mode in range(2):
            tick(reset=True)
            tick(mode, 1, True)
            for _ in range(4096):
                tick(2 * rng.randrange(128) + 1, 0, True, True)
            tick(0, 0, True, True)
            tick(send=True)
            read(4)
    # Keep the random section. It exercises unused address pins and reads
    # high product bytes early enough to notice an extra cycle of latency.
    for _ in range(16000):
        # crc32 and popcount32 leave the third address pin, uio[4], unused. Drive it too.
        tick(rng.randrange(256), rng.randrange(8),
             rng.getrandbits(1), rng.getrandbits(1), rng.randrange(83) == 0)
    tick(reset=True)
    tick(reset=True)
    read(8 if task == "mul16" else 4)
    return t


def oracle(kind, task, pins):
    """Expected sample after each rising edge. Ignore product bits only when invalid."""
    counts = Counter()
    direct = (kind, task) == ("die", "popcount32")
    state = staging = active = 0
    values = []
    if task == "mul16":
        pairs = list(product_inputs(random.Random(73911)))
        counts["scripted_products_read"] = len(pairs)
        counts["distinct_scripted_pairs"] = len(set(pairs))
    if direct:
        for row in pins:
            values.append((ones(row & 0xffffffff), 63))
            counts["cycles_with_rst_n_low"] += not (row >> 32)
        counts["counts_seen"] = len(set(v for v, _ in values))
        return values, dict(counts)
    # The output byte register takes the old core result. Input commits likewise
    # take the old staging word, including simultaneous writes.
    limit = {"mul16": 5, "crc32": 2, "popcount32": 4}[task]
    for i, row in enumerate(pins):
        reset = not (row >> 13)
        addr, send, we, din = row >> 10 & 7, (row >> 9) & 1, (row >> 8) & 1, row & 255
        if task != "mul16":
            counts["clocks_with_unused_uio4_high"] += addr >> 2
            addr &= 3
        byte = (state >> (addr * 8)) & 255
        mask = 255
        if task == "mul16" and not state & 1:
            # Bits 1-32 are not specified absent a valid product. Padding stays zero.
            mask = (~(0x1fffffffe >> (8 * addr))) & 255
        if i == 0 or (i == 1 and task == "popcount32"):
            mask = 0
        values.append((byte & mask, mask))
        counts["cycles_with_rst_n_low"] += reset
        counts["simultaneous_write_and_commit"] += bool(we and send and not reset)
        counts["commits"] += bool(send and not reset)
        counts["out_of_range_writes"] += bool(we and addr >= limit and not reset)
        if task == "popcount32":
            state = ones(active & 0xffffffff)
        elif task == "mul16":
            valid = int(bool(active & 1) and not reset)
            state = valid | ((((active >> 1) & 65535) * ((active >> 17) & 65535)) << 1)
            counts["valid_core_clocks"] += valid
        elif reset:
            state = 0
        elif active & 1:
            state = crc32(bytes([(active >> 1) & 255]), state)
            counts["enabled_bytes"] += 1
        if reset:
            staging = active = 0
        else:
            if send:
                active = staging
            if we and addr < limit:
                staging = (staging & ~(255 << (8 * addr))) | (din << (8 * addr))
    # Check the selection of bytes against independent, complete messages.
    if task == "crc32":
        require(bytes(v for v, _ in values[14:18]) == bytes.fromhex("2639f4cb"), "Check byte order for ASCII")
        for b in range(256):
            i = 18 + 10 * b + 6
            v = bytes(w for w, _ in values[i:i+4])
            require(v == crc32(bytes([b])).to_bytes(4, "little"), "Wrong single-byte setup")
        counts["single_byte_messages"] = 256
    if task == "popcount32":
        counts["counts_seen"] = len(set(v for v, _ in values))
    return values, dict(counts)


OBSERVE = """`timescale 1ns/1ps
`default_nettype none
module observe;
  integer data, fault, max_cycles, n=0;
  reg [32:0] v, next_v;
  reg clk=0;
  wire [7:0] current;
  wire [15:0] aux;
  reg [7:0] before_edge, after_edge;
  reg before_pad, after_pad, before_input, after_input;
  wire [32:0] pins;
  wire seen_clk;
  wire pin_clk = (fault == 4) ? ~clk : clk;
  wire changed = __CHANGED__;
  wire high_fault = (fault == 5) && seen_clk && changed;
  wire low_fault = (fault == 6) && !seen_clk;
  wire edge_fault = (fault == 7) && seen_clk && (pins === next_v);
  wire [7:0] measured = (fault == 2) ? {current[7:2],current[0],current[1]}
                       : (high_fault || low_fault) ? {current[7:1],~current[0]}
                       : edge_fault ? __EDGE_FAULT__ : current;
  wire [7:0] d = (fault == 1) ? {v[7:1],1'b0} : v[7:0];
  wire commit = (fault == 3) ? 1'b0 : v[9];
  wire [4:0] ctrl = {v[12:10],commit,v[8]};
  __PADS__
  initial begin
    if (!$value$plusargs("fault=%d",fault) || !$value$plusargs("n=%d",max_cycles)) $fatal(1);
    data=$fopen("/tmp/in.hex","r");
    if (!data) $fatal(1);
    while (n < max_cycles) begin
      if ($fscanf(data,"%h",next_v)!==1) $fatal(1);
      // Change data and reset away from either edge. A transparent latch or an
      // asynchronous reset must not pass. Other pads are checked in all three samples.
      #2 v=next_v;
      #6 before_edge=measured; before_pad=|aux;
      before_input=(seen_clk !== 1'b0 || pins !== next_v);
      #2 clk=1;
      #4 after_edge=measured; after_pad=|aux;
      after_input=(seen_clk !== 1'b1 || pins !== next_v);
      #1 v=next_v ^ __DATA_BITS__;
      #3 $display("%b%b%b%b%b%b%b%b%b",before_edge,after_edge,measured,before_pad,after_pad,|aux,
                  before_input,after_input,(seen_clk !== 1'b1 || !changed));
      #2 clk=0;
      n=n+1;
    end
    $fclose(data);
    $display("COMPLETE %0d %0d",fault,n);
  end
endmodule
"""
# Unused digital pads have weak pull-downs. Check floating and externally driven
# levels in the functional model. Analog pins are checked only as digital nets.
SPARES = """wire floating = n%3 == 0;
  wire level = n%3 == 2;
  assign io[37:__LOW__]=floating ? 'z : (level ? '1 : '0);
  assign ana=floating ? 'z : (level ? '1 : '0);
  wire spare_error = (io[37:__LOW__] !== {__WIDTH__{level}})
                   || (ana !== (floating ? 4'bzzzz : {4{level}}));"""
PAD_SETS = {
    "shuttle": """wire [7:0] uio_out, uio_oe;
  // Use all eight combinations independently of the payload.
  wire [2:0] unused = n[2:0] ^ n[5:3] ^ n[8:6];
  __TOP__ dut(.ui_in(d), .uo_out(current), .uio_in({unused,ctrl}),
              .uio_out(uio_out), .uio_oe(uio_oe), .ena(1'b1),
              .clk(pin_clk), .rst_n(v[13]));
  assign pins={19'b0,dut.rst_n,dut.uio_in[4:0],dut.ui_in};
  assign seen_clk=dut.clk;
  assign aux={uio_out,uio_oe};""",
    "mul16": """wire [3:0] ana;
  wire [37:0] io;
  __SPARES__
  wire [3:0] data_in = ctrl[3:0];
  wire nreset = v[13];
  assign io[7:0]=d;
  assign io[16]=ctrl[4];
  chip_top dut(.clk_PAD(pin_clk),.rst_n_PAD(nreset),.analog_PAD(ana),
               .input_PAD(data_in),.bidir_PAD(io));
  assign pins={19'b0,dut.rst_n_PAD,dut.bidir_PAD[16],dut.input_PAD,dut.bidir_PAD[7:0]};
  assign seen_clk=dut.clk_PAD;
  assign current=io[15:8];
  assign aux={14'b0,spare_error,({io[16],data_in,io[7:0]} !== {ctrl,d})};""",
    "popcount32": """wire [3:0] ana;
  wire [37:0] io;
  __SPARES__
  wire [3:0] data_in = d[3:0];
  wire nreset = v[32];
  wire [27:0] hi = {(fault == 3) ? 1'b0 : v[31],v[30:4]};
  assign io[27:0]=hi;
  chip_top dut(.clk_PAD(pin_clk),.rst_n_PAD(nreset),.analog_PAD(ana),
               .input_PAD(data_in),.bidir_PAD(io));
  assign pins={dut.rst_n_PAD,dut.bidir_PAD[27:0],dut.input_PAD};
  assign seen_clk=dut.clk_PAD;
  assign current={2'b0,io[33:28]};
  assign aux={14'b0,spare_error,({io[27:0],data_in} !== {hi,d[3:0]})};""",
}


def bench(kind, task, net):
    top = ("tt_um_silico_" + task) if kind == "shuttle" else "chip_top"
    setup = PAD_SETS["shuttle" if kind == "shuttle" else task].replace("__TOP__", top)
    low = 17 if task == "mul16" else 34
    spare = SPARES.replace("__LOW__", str(low)).replace("__WIDTH__", str(38 - low))
    # The bits that change while the clock is high. Reset is one of them, because these designs
    # sample it only at the rising edge, or ignore it. Changing all 32 popcount inputs would keep the
    # parity, and so count[0]. Changing 31 of them always inverts it.
    direct = (kind, task) == ("die", "popcount32")
    mask = "{1'b1, 32'hffffffff ^ (32'h1 << n[4:0])}" if direct else "33'h3fff"
    # Read the actual input ports. Comparing the intended vectors alone would
    # miss a wire held constant or a reset left unchanged during the high phase.
    changed = ("(pins ^ next_v) === ~(33'd1 << n[4:0])" if direct
               else "pins[13:0] === ~next_v[13:0]")
    # On a multiplier, forcing the low product bit to zero must be noticed
    # even with the valid bit intact. It is bit 1 of byte zero.
    edge = ("((pins[12:10]==0 && current[0]) ? (current & 8'hfd) : current)"
            if task == "mul16" else "{current[7:1],~current[0]}")
    data = OBSERVE.replace("__PADS__", setup.replace("__SPARES__", spare)).replace("__DATA_BITS__", mask)
    data = data.replace("__CHANGED__", changed).replace("__EDGE_FAULT__", edge)
    if kind == "die":
        # These four physical labels have no pins. Do not silently ignore any other missing cell.
        require(net.count(b"gf180mcu_ws_ip__") == 4, "Unexpected die labels")
        for marker in ("marker", "project_id", "qrcode_id", "shuttle_id"):
            label = "gf180mcu_ws_ip__" + marker
            require(net.count((label + " " + marker + " ();").encode()) == 1, "Label has unexpected ports")
            data += f"\nmodule {label} (); endmodule\n"
    return data.encode("ascii")


def expected_pads(kind, task):
    """Fixed pin plans for the schedules below, including unused pads."""
    controls = ["we", "go", "addr[0]", "addr[1]"]
    din = [f"din[{i}]" for i in range(8)]
    dout = [f"dout[{i}]" for i in range(8)]
    if kind == "shuttle":
        if task == "mul16":
            controls.append("addr[2]")
        groups = [("ui", din), ("uo", dout), ("uio", controls + [""] * (8 - len(controls)))]
    elif task == "mul16":
        groups = [("input", controls), ("bidir", din + dout + ["addr[2]"] + [""] * 21)]
    else:
        bits = [f"a[{i}]" for i in range(32)]
        count = [f"count[{i}]" for i in range(6)]
        groups = [("input", bits[:4]), ("bidir", bits[4:] + count + [""] * 4)]
    pads = {}
    for port, signals in groups:
        for i, signal in enumerate(signals):
            use = "out" if signal.startswith(("count[", "dout[")) else ("in" if signal else "unused")
            pads[f"{port}[{i}]"] = (signal, use)
    return pads


def check_example(found, record):
    kind, task = found["kind"], found["task"]
    require((kind, task, found["process"]) in SUPPORTED, "No pin example for this design and process.")
    top = ("tt_um_silico_" + task) if kind == "shuttle" else "chip_top"
    # check_handoff has already matched every design file to this dictionary.
    require(found["top"] == top and record.get("sources") == {task + ".v": SOURCE[task]},
            "The example needs the exact bundled design and no extra source files.")
    mode = "direct" if (kind, task) == ("die", "popcount32") else "bus"
    pads = record.get("pads")
    expected = expected_pads(kind, task)
    require(record.get("mode") == mode and isinstance(pads, list) and len(pads) == len(expected)
            and all(isinstance(p, dict) and isinstance(p.get("pad"), str) for p in pads)
            and {p["pad"]: (p.get("signal"), p.get("use")) for p in pads} == expected,
            "The pin plan differs from the example.")


SCRIPT = """\
export HOME=/tmp
source /etc/profile > /tmp/profile.log 2>&1 || exit 19
tar -xf - -C / --no-same-owner || exit 20
cd /tmp || exit 20
cycles=$1
shift
iverilog -g2012 -gno-specify -s observe -o net.vvp observe.v net.v switches.v "$@" \\
  > compile.txt 2>&1 || exit 21
[ ! -s compile.txt ] || exit 22
for fault in 0 1 2 3 4 5 6 7; do
    n="$cycles"
    if [ "$fault" != 0 ]; then n=256; fi
    vvp -i -N net.vvp "+n=$n" "+fault=$fault" < /dev/null 2>&1 || exit 23
done
"""


def differs(sample, expected, *, binary=False):
    """A control has to produce a known wrong bit. An X alone cannot detect a fault."""
    value, mask = expected
    if "x" not in sample and "z" not in sample:
        return bool((int(sample, 2) ^ value) & mask)
    for i, bit in enumerate(reversed(sample)):
        if mask & (1 << i) and bit != str((value >> i) & 1) and (not binary or bit in "01"):
            return True
    return False


HIGH_CONTROL = "output bit 0 changes while the clock is high"
LOW_CONTROL = "output bit 0 changes while the clock is low"
EDGE_CONTROL = "output bit 0 changes just after the edge"
PRODUCT_CONTROL = "valid product bit 0 held low just after the edge"
CONTROL_PHASES = {HIGH_CONTROL: "while high", LOW_CONTROL: "before edge",
                  EDGE_CONTROL: "after edge", PRODUCT_CONTROL: "after edge"}


def judge(stdout, values, controls, *, counts=None):
    """Compare before the edge, after it and again with changed data while the clock is high."""
    lines = iter(stdout.decode("ascii").split("\n"))
    caught = {}
    phases = ("before edge", "after edge", "while high")
    bits, pads = (dict.fromkeys(phases, 0) for _ in range(2))
    for fault, label in enumerate(["design", *controls]):
        n = len(values) if fault == 0 else 256
        for i in range(n):
            line = next(lines, "")
            require(re.fullmatch(r"[01xz]{30}", line), f"Invalid {label} trace at clock {i + 1}.")
            for j, phase in enumerate(phases):
                if line[24 + j] != "0":
                    raise ValueError(f"Unexpected pad activity {phase} in {label} at clock {i + 1}.")
                if not fault:
                    if line[27 + j] != "0":
                        raise ValueError(f"Unexpected input pins {phase} at clock {i + 1}.")
                    pads[phase] += 1
                if not i and not j:
                    continue  # No defined pre-edge output before the first rising edge.
                observed = line[j * 8:(j + 1) * 8]
                wanted = values[i if j else i - 1]
                if differs(observed, wanted, binary=bool(fault)):
                    if not fault:
                        value, mask = wanted
                        raise ValueError(f"Pin mismatch {phase} at clock {i + 1}. Got {observed}, "
                                         f"expected {value:08b} with mask {mask:08b}.")
                    caught.setdefault(label, {"clock": i + 1, "sample": phase})
                if not fault:
                    bits[phase] += wanted[1].bit_count()
        require(next(lines, None) == f"COMPLETE {fault} {n}", f"Incomplete {label} pin test.")
        require(not fault or label in caught, f"The pin test missed the {label} control.")
        if label in CONTROL_PHASES:
            require(caught[label]["sample"] == CONTROL_PHASES[label], f"Wrong phase for the {label} control.")
    require(list(lines) == [""], "Extra or incomplete pin trace output.")
    if counts is not None:
        for key, totals in (("compared_output_bits", bits), ("pad_checks", pads)):
            counts[key] = {p.replace(" ", "_"): n for p, n in totals.items()}
            counts[key]["total"] = sum(totals.values())
    return caught


class Trial:
    """Only these inputs go to the second simulator. All expected answers stay on the host."""

    script = SCRIPT

    def __init__(self, kind, task, net):
        seq = patterns(kind, task)
        self.values, self.coverage = oracle(kind, task, seq)
        self.clocks = len(seq)
        self.controls = ["data bit 0 stuck low", "output bits 0 and 1 exchanged",
                         "input bit 31 stuck low" if (kind, task) == ("die", "popcount32") else "go stuck low",
                         "inverted clock", HIGH_CONTROL, LOW_CONTROL,
                         PRODUCT_CONTROL if task == "mul16" else EDGE_CONTROL]
        self.inputs = {
            "tmp/in.hex": "".join(f"{word:09x}\n" for word in seq).encode("ascii"),
            "tmp/net.v": net, "tmp/observe.v": bench(kind, task, net),
        }
        self.limit = (self.clocks + len(self.controls) * 256) * 31 + 256

    def validate(self, said):
        counts = {}
        caught = judge(said, self.values, self.controls, counts=counts)
        return {
            "clocks": self.clocks, "coverage": self.coverage, "differences": 0,
            **counts,
            "control_clocks_each": 256, "detected": caught, "trace_sha256": digest(said),
            "inputs_sha256": {name: digest(raw) for name, raw in self.inputs.items()},
        }
