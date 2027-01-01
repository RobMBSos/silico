"""The final layout files must carry the recorded top, connections, cells, process kit, clock and constraints."""

import struct
import tracemalloc
import unittest

from harness.rtl_evidence import check

CELL = {"sky130A": "sky130_fd_sc_hd__dfxtp_1", "ihp-sg13g2": "sg13g2_dfrbpq_1"}
SUPPLY = {
    "sky130A": ",\n    .VGND(VGND),\n    .VNB(VGND),\n    .VPB(VPWR),\n    .VPWR(VPWR)",
    "ihp-sg13g2": ",\n    .VDD(VPWR),\n    .VSS(VGND)",
}
RULE = "#" * 79 + "\n"


def job(**changes):
    return dict(dict(top="tile", clock="clk", bench="tb", mhz=50, period_ns=20.0, kit="sky130A"), **changes)


def netlist(info, *, rails=False, clock=" input clk;"):
    """The layout of a file written by OpenROAD, including a downward range and an escaped net."""
    names = [clock.rstrip(" ;").split()[-1].lstrip("\\")] if info["clock"] else []
    header = [f"\\{n} " if "$" in n else n for n in names] + ["VPWR", "VGND"] * rails + ["d", "q"]
    top = f"\\{info['top']} " if "$" in info["top"] else info["top"]
    supply = SUPPLY[info["kit"]] if rails else ""
    return (f"module {top} (" + ",\n    ".join(header) + ");\n" + (clock + "\n" if names else "")
            + " inout VPWR;\n inout VGND;\n" * rails
            + " input [7:4] d;\n output [1:4] q;\n\n wire net1;\n wire \\state[0] ;\n\n"
            + f" {CELL[info['kit']]} _1_ (.D(d[7]),\n    .Q(\\state[0] ){supply});\n"
            + f" {CELL[info['kit']]} \\u.a;b  (.D(net1),\n    .Q(q[1]){supply});\nendmodule\n").encode()


DATA = ("d[4]", "d[5]", "d[6]", "d[7]")
RESULT = ("q[1]", "q[2]", "q[3]", "q[4]")


def sdc(info, period=None, port="clk", delay=None, inputs=DATA, outputs=RESULT):
    """A complete file as write_sdc prints it, spelled out here instead of taken from the checked module."""
    period = period or f"{info['period_ns']:.4f}"
    delay = delay or f"{info['period_ns'] / 5:.4f}"
    name = info["clock"] or "__VIRTUAL_CLK__"
    sky = info["kit"] == "sky130A"
    load = "0.0334" if sky else "0.0060"
    drive = ("sky130_fd_sc_hd__inv_2 -pin {Y}" if sky else "sg13g2_buf_4 -pin {X}") \
        + " -input_transition_rise 0.0000 -input_transition_fall 0.0000"
    lines = [f"current_design {info['top']}", "#", "# Timing Constraints", "#"]
    if info["clock"]:
        lines += [f"create_clock -name {name} -period {period} [get_ports {{{port}}}]",
                  f"set_clock_transition 0.1500 [get_clocks {{{name}}}]", f"set_clock_uncertainty 0.2500 {name}",
                  f"set_propagated_clock [get_clocks {{{name}}}]"]
    else:  # OpenSTA leaves a space where the port would be.
        lines += [f"create_clock -name {name} -period {period} ", f"set_clock_uncertainty 0.2500 {name}"]
    lines += [f"set_input_delay {delay} -clock [get_clocks {{{name}}}] -add_delay [get_ports {{{bit}}}]" for bit in inputs]
    lines += [f"set_output_delay {delay} -clock [get_clocks {{{name}}}] -add_delay [get_ports {{{bit}}}]" for bit in outputs]
    lines += ["#", "# Environment", "#"]
    lines += [f"set_load -pin_load {load} [get_ports {{{bit}}}]" for bit in outputs]
    if info["clock"]:
        lines += [f"set_driving_cell -lib_cell {drive.replace('__inv', '__clkinv')} [get_ports {{{port}}}]"]
    lines += [f"set_driving_cell -lib_cell {drive} [get_ports {{{bit}}}]" for bit in reversed(inputs)]
    lines += ["set_timing_derate -early 0.9500", "set_timing_derate -late 1.0500", "#", "# Design Rules", "#"]
    if sky:
        lines += ["set_max_transition 0.7500 [current_design]", "set_max_capacitance 0.2000 [current_design]"]
    lines += ["set_max_fanout 10.0000 [current_design]"]
    return (RULE + "# Created by write_sdc\n" + RULE + "\n".join(lines) + "\n").encode()


def record(kind, value=b""):
    return struct.pack(">HH", len(value) + 4, kind) + value


def padded(name):
    """GDS requires an even length."""
    return name.encode() + b"\0" * (len(name) % 2)


def placement(cell, x=0, y=0, *extra):
    return b"".join((record(0x0A00), record(0x1206, padded(cell)), *extra, record(0x1003, struct.pack(">ii", x, y)), record(0x1100)))


def array(cell, columns, rows):
    return b"".join((record(0x0B00), record(0x1206, padded(cell)), record(0x1302, struct.pack(">HH", columns, rows)),
                     record(0x1003, bytes(24)), record(0x1100)))


def gds(*cells):
    """Cells as (name, references). A reference is a cell name, placed in a row of its own, or a whole record."""
    data = record(0x0002, b"\x02\x58") + record(0x0102, bytes(24)) + record(0x0206, b"LIB\0") + record(0x0305, bytes(16))
    for name, references in cells:
        data += record(0x0502, bytes(24)) + record(0x0606, padded(name))
        for at, reference in enumerate(references):
            data += reference if isinstance(reference, bytes) else placement(reference, 0, 2720 * at)
        data += record(0x0700)
    return data + record(0x0400)


def files(info, **changes):
    cell = CELL[info["kit"]]
    return dict(dict(gds=gds(("VIA_1", []), (cell, []), (info["top"], ["VIA_1", cell, cell])), bare=netlist(info),
                     powered=netlist(info, rails=True), sdc=sdc(info)), **changes)


class RtlEvidence(unittest.TestCase):
    def refused(self, reason, info=None, **changes):
        info = info or job()
        with self.assertRaisesRegex(ValueError, reason):
            check(info, **files(info, **changes))

    def edited(self, reason, name, old, new, info=None):
        info = info or job()
        data = files(info)[name]
        self.assertIn(old, data)
        self.refused(reason, info, **{name: data.replace(old, new)})

    def test_accepts_both_kits_with_and_without_a_clock(self):
        for kit in CELL:
            for clock in ("clk", ""):
                with self.subTest(kit=kit, clock=clock):
                    info = job(kit=kit, clock=clock)
                    ports, cells = check(info, **files(info))
                    self.assertEqual(ports, {**({"clk": ("input", None)} if clock else {}),
                                             "d": ("input", (7, 4)), "q": ("output", (1, 4))})
                    self.assertEqual(cells, {"_1_": CELL[kit], "\\u.a;b": CELL[kit]})

    def test_accepts_dollar_signs_as_openroad_escapes_them(self):
        info = job(top="tile$a", clock="clk$core")
        for clock in (" input \\clk$core ;", " input clk$core;"):
            check(info, **files(info, bare=netlist(info, clock=clock), powered=netlist(info, rails=True, clock=clock),
                                sdc=sdc(info, port="clk$core")))

    def test_one_bit_clock_vector_uses_its_index(self):
        info = job()
        for index in (0, 3, -2):
            clock = f" input [{index}:{index}] clk;"
            found = files(info, bare=netlist(info, clock=clock), powered=netlist(info, rails=True, clock=clock))
            check(info, **{**found, "sdc": sdc(info, port=f"clk[{index}]")})
            with self.assertRaisesRegex(ValueError, "expected clock clk on its input port"):
                check(info, **found)
        for clock in (" input [1:0] clk;", " output clk;"):
            self.refused("no single-bit clock input clk", bare=netlist(info, clock=clock),
                         powered=netlist(info, rails=True, clock=clock))

    def test_period_is_exact_at_four_decimals(self):
        for written in ("40.0000", "20.0001", "19.9999"):
            self.refused("different clock period. Expected 20.0 ns", sdc=sdc(job(), written))
        for written in ("20", "20.00000", "2e1", "+20.0000"):
            self.refused("expected clock clk", sdc=sdc(job(), written))
        # The studio rounds 0.3 MHz to this period. A fifth of it needs a fifth decimal, which the file rounds.
        for period, delay in ((3333.3333, "666.6667"), (30.0003, "6.0001"), (0.5, "0.1000")):
            info = job(period_ns=period)
            check(info, **files(info, sdc=sdc(info, delay=delay)))
        info = job(clock="", period_ns=40.0)
        self.refused("different clock period", info, sdc=sdc(info, "20.0000"))
        info = job(period_ns=300.0003)
        check(info, **files(info))
        self.refused("different clock period", info, sdc=sdc(info, "300.0004"))

    def test_slow_period_allows_only_single_precision_rounding(self):
        info = job(period_ns=33333.3333)
        single = struct.unpack("f", struct.pack("f", info["period_ns"]))[0]
        self.assertNotEqual(f"{single:.4f}", "33333.3333")
        part = struct.unpack("f", struct.pack("f", info["period_ns"] / 5))[0]
        self.assertNotEqual(f"{part:.4f}", "6666.6667")
        found = sdc(info, f"{single:.4f}", delay=f"{part:.4f}")
        check(info, **files(info, sdc=found))
        for written in ("6666.6700", "6666.6600", "33333.3320"):
            self.refused("different input or output delay", info, sdc=sdc(info, f"{single:.4f}", delay=written))
        # Rounding gives one value for the whole file, not a different one on each port.
        self.refused("changed, extra or repeated", info,
                     sdc=found.replace(b"%.4f -clock [get_clocks {clk}] -add_delay [get_ports {q[4]}]" % part,
                                       b"6666.6667 -clock [get_clocks {clk}] -add_delay [get_ports {q[4]}]"))
        for written in ("33333.3500", "33333.3200", "33334.0000"):
            self.refused("different clock period", info, sdc=sdc(info, written))

    def test_clock_name_port_and_kind(self):
        for old, new in ((b"-name clk ", b"-name other "), (b"[get_ports {clk}]", b"[get_ports {d[7]}]"),
                         (b"[get_ports {clk}]", b""), (b"-period 20.0000", b"-period 20.0000 -waveform {0 5}"),
                         (b"-period 20.0000", b"-add -period 20.0000")):
            with self.subTest(new=new):
                self.edited("Final SDC", "sdc", old, new)
        info = job(clock="")
        self.refused("virtual clock", info, sdc=sdc(job()))
        self.refused("expected clock clk", sdc=sdc(info))

    def test_constraints_cannot_be_hidden_or_repeated(self):
        clock = b"create_clock -name clk -period 20.0000 [get_ports {clk}]\n"
        for new in (b"", b"# " + clock, clock * 2, b"  " + clock + b"\t" + clock.replace(b"20.", b"40.")):
            self.edited("exactly one clock", "sdc", clock, new)
        for extra in (b"set_multicycle_path 2 -setup\n", b"set_false_path -from [get_ports {d[7]}]\n", b"set p 40\n",
                      b"set_units -time ps\n", b"source other.sdc\n", b"# hidden \\\n", b"set_load 1 ; create_clock x\n",
                      b"set_load [create_clock -period 40]\n", b"set_load {1\n", b'set_load "1"\n',
                      b"set_max_fanout 1 [current_design other]\n", b"create_generated_clock -name x\n"):
            with self.subTest(extra=extra):
                self.edited("this flow does not write", "sdc", clock, extra + clock)
                self.refused("this flow does not write", sdc=files(job())["sdc"] + extra)
        for top in (b"current_design other", b"", b"current_design tile\ncurrent_design tile"):
            self.edited("different top design. Expected tile", "sdc", b"current_design tile", top)
        for bad in (b"\r\n", b"\x0c", b"\xc2\xa0", b"\xff"):
            self.edited("not plain text", "sdc", b"\n", bad)

    def test_every_command_is_needed_once_and_unchanged(self):
        for kit in CELL:
            for clock in ("clk", ""):
                info = job(kit=kit, clock=clock)
                found = files(info)
                lines = found["sdc"].splitlines(keepends=True)
                for at, line in enumerate(lines):
                    if line.startswith(b"#"):
                        continue
                    before, after = lines[:at], lines[at + 1:]
                    digits = [before + [line[:i] + b"%d" % ((int(line[i:i + 1]) + 1) % 10) + line[i + 1:]] + after
                              for i in range(len(line)) if line[i:i + 1].isdigit()]
                    for changed in (before, before + after, before + [b"# " + line] + after, before + [line, line] + after, *digits):
                        with self.subTest(kit=kit, clock=clock, line=line), self.assertRaisesRegex(ValueError, "Final SDC"):
                            check(info, **{**found, "sdc": b"".join(changed)})

    def test_half_a_file_is_refused(self):
        whole = files(job())["sdc"]
        clock = whole.index(b"set_clock_transition")
        self.refused("missing constraints", sdc=whole[:clock])
        self.refused("missing constraints", sdc=whole[:whole.index(b"set_load")])
        self.refused("missing constraints.*set_max_fanout 10.0000", sdc=whole[:whole.index(b"set_max_fanout")])

    def test_each_port_bit_needs_its_own_lines(self):
        info = job()
        for bits in (DATA[1:], DATA[:-1], DATA[:1] + DATA[2:]):
            self.refused("missing constraints.*set_input_delay", sdc=sdc(info, inputs=bits))
        for bits in (RESULT[1:], RESULT[:-1]):
            self.refused("missing constraints.*set_output_delay", sdc=sdc(info, outputs=bits))
        for changes in (dict(inputs=DATA + ("d[8]",)), dict(outputs=RESULT + ("q",)), dict(inputs=DATA + ("clk",)),
                        dict(inputs=DATA + RESULT), dict(inputs=DATA + DATA[:1]), dict(inputs=RESULT, outputs=DATA)):
            self.refused("changed, extra or repeated", sdc=sdc(info, **changes))

    def test_port_shapes(self):
        """Scalars, one-bit vectors, negative indexes and bidirectional ports."""
        info = job(clock="")
        for shape, bits in (("d", ("d",)), ("[0:0] d", ("d[0]",)), ("[-1:1] d", ("d[-1]", "d[0]", "d[1]"))):
            nets = {name: data.replace(b"[7:4] d", shape.encode()) for name, data in files(info).items() if name in ("bare", "powered")}
            check(info, **files(info, **nets, sdc=sdc(info, inputs=bits)))
            self.refused("Final SDC", info, **nets)
        nets = {name: data.replace(b"input [7:4] d", b"inout [7:4] d") for name, data in files(info).items() if name in ("bare", "powered")}
        check(info, **files(info, **nets, sdc=sdc(info, outputs=RESULT + DATA)))
        self.refused("missing constraints", info, **nets)

    def test_huge_port_is_refused_before_its_bits_are_named(self):
        info = job()
        nets = {name: files(info)[name].replace(b"[7:4]", b"[999999999:-999999999]") for name in ("bare", "powered")}
        tracemalloc.start()
        try:
            self.refused("missing constraints", **nets)
            self.assertLess(tracemalloc.get_traced_memory()[1], 5_000_000)
        finally:
            tracemalloc.stop()

    def test_port_names_must_be_comparable(self):
        nets = {name: files(job())[name].replace(b"\n    d,", b"\n    \\d.x ,").replace(b"[7:4] d;", b"[7:4] \\d.x ;").replace(b"d[7]", b"\\d.x [7]")
                for name in ("bare", "powered")}
        self.refused("port name that this check cannot compare", **nets)

    def test_order_matters_between_groups_only(self):
        info = job()
        check(info, **files(info, sdc=sdc(info, inputs=DATA[::-1], outputs=RESULT[::-1])))
        clock = b"create_clock -name clk -period 20.0000 [get_ports {clk}]\n"
        whole = files(info)["sdc"]
        self.refused("order that this flow does not write", sdc=whole.replace(clock, b"") + clock)

    def test_constraints_follow_the_kit(self):
        for clock in ("clk", ""):
            for kit, other in (("sky130A", "ihp-sg13g2"), ("ihp-sg13g2", "sky130A")):
                self.refused("Final SDC", job(kit=kit, clock=clock), sdc=sdc(job(kit=other, clock=clock)))
        self.edited("does not write", "sdc", b"clkinv_2", b"inv_2")

    def test_delay_is_a_fifth_of_the_period(self):
        for delay in ("0.0000", "3.9999", "4.0001", "20.0000"):
            self.refused("different input or output delay. Expected 4.00 ns", sdc=sdc(job(), delay=delay))
        self.edited("does not write", "sdc", b"set_output_delay 4.0000", b"set_output_delay 1.0000")

    def test_top_names(self):
        for name, label in (("bare", "Routed"), ("powered", "Powered")):
            self.edited(f"{label} netlist has a different top module. Expected tile", name, b"module tile", b"module other")
        self.edited("GDS has a different top cell. Expected tile", "gds", b"tile", b"evil")

    def test_kit_and_cells(self):
        self.refused("cells from outside the ihp-sg13g2 kit", job(kit="ihp-sg13g2"), **files(job()))
        other = job(kit="ihp-sg13g2")
        for name, label in (("bare", "Routed"), ("powered", "Powered"), ("gds", "GDS")):
            self.refused(f"{label}.* cells from outside the sky130A kit", **{name: files(other)[name]})
        self.edited("Powered netlist has different cells", "powered", b"dfxtp_1 _1_", b"dfxtp_2 _1_")
        self.edited("different standard cell types", "gds", b"dfxtp_1", b"dfxtp_2")

    def test_powered_ports(self):
        self.refused("routed ports plus VPWR and VGND", powered=netlist(job()))
        self.refused("routed ports plus VPWR and VGND", bare=netlist(job(), rails=True))
        self.edited("routed ports plus VPWR and VGND", "powered", b"[7:4]", b"[4:7]")

    def test_crossed_and_changed_signals(self):
        """Each change keeps the cells, ports and pin names, so only the connections show it."""
        changes = ((b".D(d[7])", b".D(d[6])"), (b".D(d[7])", b".D(d)"), (b".D(d[7])", b".D(net1)"), (b".D(d[7])", b".D()"),
                   (b".D(d[7])", b".D(1'b0)"), (b".D(d[7])", b".D(VPWR)"), (b".D(d[7]),\n    ", b""), (b".D(d[7])", b".E(d[7])"),
                   (b"(\\state[0] )", b"(q[2])"), (b".D(d[7]),\n    .Q(\\state[0] )", b".D(\\state[0] ),\n    .Q(d[7])"))
        for old, new in changes:
            with self.subTest(new=new):
                self.edited("different signal connections.*First cell: _1_", "powered", old, new)
                if b"VPWR" not in new:
                    self.edited("different signal connections.*First cell: _1_", "bare", old, new)
        self.edited("Routed netlist uses a net that it does not declare", "bare", b".D(d[7])", b".D(VPWR)")
        self.edited("Routed netlist uses a net that it does not declare", "bare", b".Q(\\state[0] )", b".Q(state[0])")
        self.edited("different nets or aliases", "powered", b" wire net1;", b" wire net1;\n wire net2;")
        self.edited("different nets or aliases", "powered", b" wire net1;", b" wire [1:0] net1;")

    def test_open_pins_may_be_written_or_left_out(self):
        found = files(job())
        for old in (b",\n    .Q(\\state[0] )", b".Q(\\state[0] )"):
            for opened in (b"", b".Q()"):
                whole = b",\n    " + opened if opened else b""
                bare = found["bare"].replace(b",\n    .Q(\\state[0] )", whole)
                for other in (b"", b",\n    .Q()"):
                    powered = found["powered"].replace(b",\n    .Q(\\state[0] )", other)
                    check(job(), **{**found, "bare": bare, "powered": powered})

    def test_supply_pins(self):
        for kit, supply in SUPPLY.items():
            info, whole = job(kit=kit), files(job(kit=kit))["powered"].decode()
            pins = [pin.strip() for pin in supply.split(",") if pin.strip()]
            for pin in pins:
                name, rail = pin[1:-1].split("(")
                other = {"VPWR": "VGND", "VGND": "VPWR"}[rail]
                for new in (f".{name}({other})", f".{name}()", f".{name}(net1)", f".{name}(1'b1)", f".{name}X({rail})"):
                    with self.subTest(kit=kit, new=new):
                        for at in (whole.index(pin), whole.rindex(pin)):  # Only one of the two cells is wrong.
                            changed = whole[:at] + new + whole[at + len(pin):]
                            self.refused("missing or wrong supply connection", info, powered=changed.encode())
            swapped = supply.replace("(VPWR)", "(x)").replace("(VGND)", "(VPWR)").replace("(x)", "(VGND)")
            self.refused("missing or wrong supply connection", info, powered=whole.replace(supply, swapped).encode())
            self.refused("missing or wrong supply connection", info, powered=whole.replace(supply, "").encode())
            self.refused("different signal connections", info, powered=whole.replace(supply, supply + ", .VNW(VPWR)").encode())
        pin = b".Q(\\state[0] )"
        self.edited("uses a net that it does not declare", "bare", pin, pin + b", .VPWR(VPWR)")
        self.edited("different signal connections", "bare", pin, pin + b", .VPWR(net1)")

    def test_only_the_known_tap_has_no_well_pins(self):
        tap, info = "sky130_fd_sc_hd__tapvpwrvgnd_1", job()
        found = files(info, gds=gds((CELL["sky130A"], []), (tap, []), ("tile", [CELL["sky130A"]] * 2 + [tap])))
        found["bare"] = found["bare"].replace(b"endmodule", f" {tap} T ();\nendmodule".encode())
        whole = found["powered"]
        for pins, reason in ((".VGND(VGND), .VPWR(VPWR)", None), (".VGND(VPWR), .VPWR(VGND)", "wrong supply"), ("", "wrong supply"),
                             (".VGND(VGND), .VPWR(VPWR), .VPB(VPWR)", "different signal")):
            found["powered"] = whole.replace(b"endmodule", f" {tap} T ({pins});\nendmodule".encode())
            if reason:
                with self.assertRaisesRegex(ValueError, f"{reason} connection.*First cell: T"):
                    check(info, **found)
            else:
                check(info, **found)
        self.edited("wrong supply connection", "powered", b",\n    .VNB(VGND),\n    .VPB(VPWR)", b"")

    def test_netlist_must_be_one_complete_module(self):
        cell = b" sky130_fd_sc_hd__dfxtp_1 _1_ "
        for name in ("bare", "powered"):
            for old, new in ((b"endmodule\n", b""), (b"endmodule\n", b"endmodule\nmodule other (); endmodule\n"),
                             (b"endmodule\n", b"endmodule\nendmodule\n"), (b"module tile", b"`define x\nmodule tile"),
                             (cell, b" /* " + cell), (cell, b" sky130_fd_sc_hd__dfxtp_1 #(1) _1_ "),
                             (b" output [1:4] q;\n", b""), (b"wire net1;", b"wire net1"),
                             (b"));\n sky130", b"))\n sky130"), (b" wire net1;", b" assign net1 = d[7] _x_ ();"),
                             (b"_1_", b"\\u.a;b "), (b" wire net1;", b" wire net1;\n wire net1;"), (b"wire net1;", b"wire d;"),
                             (b".D(net1)", b".D(net1), .D(d[7])"), (b".D(net1),", b".D(net1)"), (b".D(net1)", b"net1"),
                             (b".D(net1)", b".D({net1})"), (b".D(net1)", b".D(d[7:6])"), (b".D(net1)", b".D(net1 d)"),
                             (b" wire net1;", b" wire net1;\n assign net1 = d[7];\n assign net1 = d[6];"),
                             (b" wire net1;", b" wire net1;\n assign 1'b0 = net1;"),
                             (b" input clk;", b" input clk;\n input clk;")):
                with self.subTest(name=name, new=new):
                    self.edited("not a complete flat netlist", name, old, new)
            self.refused("not a complete flat netlist", **{name: b""})
            self.refused("not plain text", **{name: b"\xff"})

    def test_accepts_assigns_and_constants(self):
        lines = b" assign q[1] = \\state[0] ;\n assign net1 = 1'b0;\nendmodule"
        found = files(job())
        both = {k: found[k].replace(b"endmodule", lines) for k in ("bare", "powered")}
        check(job(), **{**found, **both})
        for old, new in ((b"net1 = 1'b0", b"net1 = 1'b1"), (b"net1 = 1'b0", b"net1 = d[4]"), (b"q[1] = ", b"q[2] = "),
                         (b" assign net1 = 1'b0;\n", b""), (b"endmodule", b" assign VGND = VPWR;\nendmodule")):
            for name in ("bare", "powered"):
                if b"VPWR" not in new or name == "powered":
                    with self.subTest(name=name, new=new):
                        self.assertIn(old, both[name])
                        self.refused("different nets or aliases", **{**both, name: both[name].replace(old, new)})

    def test_comments_do_not_name_the_module(self):
        info, found = job(), files(job())
        check(info, **{**found, "bare": b"// written 31 Dec\n/* module other */ " + found["bare"]})
        self.refused("different top module", bare=b"// module tile (\nmodule other (clk); endmodule")

    def test_gds_top_owns_every_cell(self):
        cell = CELL["sky130A"]
        leaf = (cell, [])
        for cells in ((leaf, ("tile", []), ("real", [cell])), (leaf, ("tile", [cell]), ("real", ["tile"])),
                      (leaf, ("tile", [cell]), ("a", ["b"]), ("b", ["a"]))):
            self.refused("only top cell", gds=gds(*cells))
        self.refused("missing cell", gds=gds(("tile", [cell])))
        self.refused("different standard cell types", gds=gds(leaf, ("tile", ["real"]), ("real", [cell])))
        self.refused("outside the sky130A kit", gds=gds(leaf, ("sg13g2_inv_1", []), ("tile", [cell, "sg13g2_inv_1"])))

    def test_gds_places_every_standard_cell(self):
        cell, inverter = CELL["sky130A"], "sky130_fd_sc_hd__inv_2"
        leaves = ((cell, []), ("VIA_1", []))
        number = f"different number of standard cells.*First type: {cell}"
        for count in (1, 3, 9):
            self.refused(number, gds=gds(*leaves, ("tile", ["VIA_1"] + [cell] * count)))
        self.refused("different standard cell types", gds=gds(("VIA_1", []), ("tile", ["VIA_1"])))
        self.refused("twice at one position", gds=gds(*leaves, ("tile", ["VIA_1", placement(cell), placement(cell)])))
        self.refused("standard cells as an array", gds=gds(*leaves, ("tile", ["VIA_1", array(cell, 2, 1)])))
        self.refused("standard cells as an array", gds=gds(*leaves, ("tile", ["VIA_1", cell, array(cell, 1, 1)])))
        for top in ([cell, cell, "box"], [cell, "box"]):
            self.refused("standard cells inside another cell", gds=gds(*leaves, ("box", ["VIA_1", cell]), ("tile", ["VIA_1", *top])))
        # Two cells can share an origin when one is mirrored. Vias are free in number and may be arrays.
        turned = record(0x1A01, b"\x80\0") + record(0x1C05, b"B\xb4" + bytes(6))
        for top in ([placement(cell), placement(cell, 0, 0, turned)], [cell, cell, "VIA_1", "VIA_1"],
                    [cell, cell, array("VIA_1", 4, 3)], [cell, cell, placement("VIA_1"), placement("VIA_1")]):
            check(job(), **files(job(), gds=gds(*leaves, ("tile", ["VIA_1", *top]))))

        # The total and the types stay the same, but one cell was exchanged for another.
        nets = {name: files(job())[name].replace(b"endmodule", b" %s _3_ (.A(net1)%s);\nendmodule" % (
                    inverter.encode(), SUPPLY["sky130A"].encode() if name == "powered" else b"")) for name in ("bare", "powered")}
        check(job(), **files(job(), **nets, gds=gds(*leaves, (inverter, []), ("tile", ["VIA_1", cell, cell, inverter]))))
        self.refused(number, **nets, gds=gds(*leaves, (inverter, []), ("tile", ["VIA_1", cell, inverter, inverter])))

    def test_gds_references_are_complete(self):
        cell = CELL["sky130A"]
        name, place = record(0x1206, padded(cell)), record(0x1003, bytes(8))
        for parts in ((name,), (place,), (name, name, place), (name, place, place), (name, record(0x1003, bytes(24))),
                      (record(0x1206), place), (record(0x0A00), name, place)):
            reference = b"".join((record(0x0A00), *parts, record(0x1100)))
            self.refused("not a complete layout file", gds=gds((cell, []), ("tile", [cell, reference])))

    def test_gds_framing(self):
        whole = files(job())["gds"]
        check(job(), **files(job(), gds=whole + bytes(2044)))
        for data in (b"", whole[:-4], whole[:-1], whole + b"x", whole[4:], whole.replace(record(0x0700), b""),
                     whole.replace(record(0x0A00), b""), gds(("tile", []), ("tile", [])),
                     record(0x0002, b"\0\3") + b"\0\0\0\0"):
            self.refused("not a complete layout file", gds=data)

    def test_job_must_be_usable(self):
        good = files(job())
        for info in (None, {}, job(top="a b"), job(clock=None), job(clock="clk\n"), job(kit="gf180mcuD"), job(period_ns=0),
                     job(period_ns=True), job(period_ns="20"), job(period_ns=float("nan"))):
            with self.assertRaisesRegex(ValueError, "Invalid Verilog job"):
                check(info, **good)


if __name__ == "__main__":
    unittest.main()
