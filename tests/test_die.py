import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from harness import cli, die

SLOT = dict(name="0p5x0p5", define="SLOT_0P5X0P5", input=4, bidir=38, analog=4, power=8)
SLOT["die_um"] = [1936, 2531]
DEFINES = """\
`ifdef SLOT_1X1
`define NUM_DVDD_PADS 6
`define NUM_DVSS_PADS 8
`define NUM_VDD_PADS 2
`define NUM_VSS_PADS 2
`define NUM_INPUT_PADS 12
`define NUM_BIDIR_PADS 40
`define NUM_ANALOG_PADS 2
`endif

`ifdef SLOT_0P5X0P5
`define NUM_DVDD_PADS 3
`define NUM_DVSS_PADS 3
`define NUM_VDD_PADS 1
`define NUM_VSS_PADS 1
`define NUM_INPUT_PADS 4
`define NUM_BIDIR_PADS 38
`define NUM_ANALOG_PADS 4
`endif
"""
CONFIG = """\
DESIGN_NAME: chip_top
VERILOG_FILES:
- dir::../src/chip_top.sv
- dir::../src/chip_core.sv

IGNORE_DISCONNECTED_MODULES:
- gf180mcu_ws_ip__marker
- gf180mcu_ws_ip__logo

CLOCK_PORT: clk_PAD
CLOCK_NET: clk_pad/Y
CLOCK_PERIOD: 40 # 25 MHz
"""
MACROS = (
    "MACROS:\n  gf180mcu_ws_ip__marker:\n    gds: x\n\n"
    "  gf180mcu_ws_ip__logo:\n    gds: x\n\n  # 5V SRAM\n  sram:\n    gds: y\n"
)
TOP = (
    "module chip_top;\n    (* keep *) gf180mcu_ws_ip__marker marker ();\n"
    "    (* keep *) gf180mcu_ws_ip__logo wafer_space_logo ();\nendmodule\n"
)
GRID = (
    "set a 1\n\ndefine_pdn_grid \\\n    -macro \\\n    -default \\\n    -name macro\n"
)


def port(direction, width=1):
    return {"direction": direction, "bits": list(range(2, 2 + width))}


MUL16 = dict(
    clk=port("input"),
    rst=port("input"),
    in_valid=port("input"),
    a=port("input", 16),
    b=port("input", 16),
    out_valid=port("output"),
    p=port("output", 32),
)
POPCOUNT = dict(clk=port("input"), a=port("input", 32), count=port("output", 6))


def fake_template(root):
    folder = root / "template"
    for name in (
        "src",
        "librelane/slots",
        "librelane/macros",
        "librelane/pdn",
        "cocotb",
    ):
        (folder / name).mkdir(parents=True)
    (folder / "src" / "slot_defines.svh").write_text(DEFINES)
    (folder / "src" / "chip_core.sv").write_text("module chip_core; endmodule\n")
    (folder / "src" / "chip_top.sv").write_text(TOP)
    (folder / "librelane" / "slots" / "slot_1x1.yaml").write_text(
        "DIE_AREA: [0, 0, 3932, 5122]\n"
    )
    (folder / "librelane" / "slots" / "slot_0p5x0p5.yaml").write_text(
        "DIE_AREA: [0, 0, 1936, 2531]\n"
    )
    (folder / "librelane" / "config.yaml").write_text(CONFIG)
    (folder / "librelane" / "macros" / "macros_5v.yaml").write_text(MACROS)
    (folder / "librelane" / "pdn" / "pdn_cfg.tcl").write_text(GRID)
    (folder / "cocotb" / "tb.py").write_text("")
    return folder


IMAGE_ID = "sha256:" + "5" * 64


def pinned_tools():
    """Stand-ins for the local image: a tag and the ID it resolves to."""
    return (
        patch.object(cli, "image_for", return_value="tools:1"),
        patch.object(cli, "image_id", side_effect=lambda name: IMAGE_ID),
    )


def repository(folder):
    """Make a folder a clean Git checkout, away from the settings of this account. Returns its revision."""
    git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]  # fmt: skip
    for words in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run([*git, *words], check=True, capture_output=True)
    return subprocess.run(
        [*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def netlist(ports, *cells, **nets):
    """A flat module as Yosys writes it: cells are (type, output bit, {pin: bit}).

    Nets are name=(bits, init), with None for a net without an initial value.
    """
    found = {}
    for at, (kind, out, pins) in enumerate(cells):
        name = "Q" if die.SEQUENTIAL.match(kind) else "Y"
        found[f"c{at}"] = dict(
            type=kind,
            port_directions={**dict.fromkeys(pins, "input"), name: "output"},
            connections={**{pin: [bit] for pin, bit in pins.items()}, name: [out]},
        )
    named = {
        name: dict(hide_name=0, bits=bits, attributes={} if init is None else dict(init=init))
        for name, (bits, init) in nets.items()
    }
    return dict(ports=ports, cells=found, netnames=named)


# What Yosys 0.71 wrote for two designs that pass the wrapper simulation and rely on a start value.
# module counter(input clk, output reg [3:0] q); initial q = 0; always @(posedge clk) q <= q + 1; endmodule
COUNTER = netlist(
    dict(clk=dict(direction="input", bits=[2]), q=dict(direction="output", bits=[3, 4, 5, 6])),
    ("$_NOT_", 7, dict(A=3)), ("$_AND_", 8, dict(A=3, B=4)), ("$_NAND_", 9, dict(A=5, B=8)),
    ("$_XNOR_", 10, dict(A=6, B=9)), ("$_XOR_", 11, dict(A=5, B=8)), ("$_XOR_", 12, dict(A=3, B=4)),
    *(("$_DFF_P_", q, dict(C=2, D=d)) for q, d in ((3, 7), (4, 12), (5, 11), (6, 10))),
    clk=([2], None), q=([3, 4, 5, 6], "0000"),
)  # fmt: skip
# module divider(input clk, rst, output reg [1:0] q, output reg [2:0] d = 0);
# always @(posedge clk) begin if (rst) q <= 0; else q <= q + 1; d <= d + 1; end endmodule
DIVIDER = netlist(
    dict(clk=dict(direction="input", bits=[2]), rst=dict(direction="input", bits=[3]),
         q=dict(direction="output", bits=[4, 5]), d=dict(direction="output", bits=[6, 7, 8])),
    ("$_NOT_", 9, dict(A=4)), ("$_XOR_", 10, dict(A=5, B=4)), ("$_NOT_", 11, dict(A=6)),
    ("$_NAND_", 12, dict(A=7, B=6)), ("$_XNOR_", 13, dict(A=8, B=12)), ("$_XOR_", 14, dict(A=7, B=6)),
    *(("$_SDFF_PP0_", q, dict(C=2, D=d, R=3)) for q, d in ((4, 9), (5, 10))),
    *(("$_DFF_P_", q, dict(C=2, D=d)) for q, d in ((6, 11), (7, 14), (8, 13))),
    clk=([2], None), d=([6, 7, 8], "000"), q=([4, 5], None), rst=([3], None),
)  # fmt: skip


def surveyed(name, module):
    """A container that answers the first step, the survey, with a netlist, and refuses any other."""
    def answer(task, out, step, script, timeout, **_):
        assert step.startswith("chip-die-ports-"), f"{step} ran after the survey"
        for file in ("ports.json", "registers.json"):
            (out / file).write_text(json.dumps(dict(modules={name: module})))
    return answer


def used(layout, use):
    return [p for p in layout["pads"] if p["use"] == use]


class InterfaceTest(unittest.TestCase):
    def test_clock_and_reset_are_found_by_name(self):
        face = die.interface("mul16", MUL16)
        self.assertEqual((face["clock"], face["reset"]), ("clk", "rst"))
        self.assertFalse(face["reset_active_low"])
        self.assertEqual(face["inputs"], [("in_valid", 1), ("a", 16), ("b", 16)])
        self.assertEqual(face["outputs"], [("out_valid", 1), ("p", 32)])
        low = die.interface("x", dict(rst_n=port("input"), y=port("output")))
        self.assertTrue(low["reset_active_low"])
        self.assertIsNone(low["clock"])

    def test_a_wide_port_named_like_a_clock_is_data(self):
        face = die.interface("x", dict(clk=port("input", 2), y=port("output")))
        self.assertIsNone(face["clock"])
        self.assertEqual(face["inputs"], [("clk", 2)])

    def test_only_one_reset_can_be_driven(self):
        ports = dict(rst_ni=port("input"), y=port("output"))
        self.assertTrue(die.interface("x", ports)["reset_active_low"])
        with self.assertRaisesRegex(ValueError, "one reset"):
            die.interface("x", dict(ports, reset=port("input")))

    def test_ports_a_die_cannot_carry_are_refused(self):
        for ports, reason in (
            (dict(a=port("input")), "no outputs"),
            (dict(a=port("inout"), y=port("output")), "two-way"),
            (dict(a=port("input") | {"offset": 4}, y=port("output")), r"\[N-1:0\]"),
        ):
            with self.assertRaisesRegex(ValueError, reason):
                die.interface("x", ports)
        with self.assertRaisesRegex(ValueError, "chip_core"):
            die.interface("chip_core", POPCOUNT)


class ClockTest(unittest.TestCase):
    """What clocks the registers, read from a flat netlist of single-bit cells."""

    IN = dict(clk=dict(direction="input", bits=[2]), d=dict(direction="input", bits=[3]),
              en=dict(direction="input", bits=[4]))  # fmt: skip

    def check(self, *cells, clock="clk", ports=None):
        ports = {**(ports or self.IN), "q": dict(direction="output", bits=[9])}
        face = dict(top="x", clock=clock)
        return die.clocked(face, die.clock_sources(netlist(ports, *cells)))

    def test_every_register_on_the_clock_port_is_counted(self):
        flops = [
            ("$_DFF_P_", 9, dict(C=2, D=3)), ("$_SDFFCE_PP0P_", 10, dict(C=2, D=3, E=4, R=3)),
            ("$_ALDFF_PP_", 11, dict(C=2, D=3, L=4, AD=3)), ("$_DFFSR_PPP_", 12, dict(C=2, D=3, S=3, R=4)),
        ]  # fmt: skip
        self.assertEqual(self.check(*flops), 4)
        # The other edge, a buffer and a latch that the clock opens are the same clock.
        self.assertEqual(self.check(
            ("$_NOT_", 20, dict(A=2)), ("$_BUF_", 21, dict(A=20)),
            ("$_DFF_N_", 9, dict(C=21, D=3)), ("$_DLATCH_P_", 10, dict(E=2, D=3)),
        ), 2)  # fmt: skip

    def test_reset_level_on_each_register_including_the_valid_bit(self):
        ports = dict(self.IN, rst_n=port("input") | {"bits": [5]}, y=port("output"))
        face = die.interface("x", ports)
        path = [("$_NOT_", 20, dict(A=5)), ("$_BUF_", 21, dict(A=20))]
        datapath = ("$_DFF_P_", 8, dict(C=2, D=3))
        for kind in ("$_DFF_PN0_", "$_SDFF_NN1_", "$_SDFFCE_PN0P_", "$_DFFE_PN1N_"):
            with self.subTest(kind=kind):
                pins = dict(C=2, D=3, E=4, R=5)
                self.assertEqual(die.check_reset(face, netlist(ports, datapath, (kind, 9, pins))), 1)
                with self.assertRaisesRegex(ValueError, "resets when rst_n is 1"):
                    die.check_reset(face, netlist(ports, datapath, *path, (kind, 9, dict(pins, R=21))))
        die.check_reset(face, netlist(ports, *path, ("$_SDFF_PP0_", 9, dict(C=2, D=3, R=21))))
        # A non-reset input that synchronously clears data is not the reset port.
        self.assertEqual(die.check_reset(face, netlist(ports, ("$_SDFF_PP0_", 9, dict(C=2, D=3, R=4)))), 0)
        # A reset behind logic confirms nothing, whichever level it has.
        mixed = ("$_ANDNOT_", 20, dict(A=5, B=4)), ("$_SDFF_PN0_", 9, dict(C=2, D=3, R=20))
        self.assertEqual(die.check_reset(face, netlist(ports, *mixed)), 0)

    def start(self, *cells, reset="rst", **nets):
        """What the survey makes of registers beside a net with an initial value."""
        ports = dict(self.IN, y=dict(direction="output", bits=[9]))
        ports[reset] = dict(direction="input", bits=[5])
        with tempfile.TemporaryDirectory() as work:
            task, out = dict(name="x", dir=Path(work)), Path(work)
            with patch.object(die, "container", surveyed("x", netlist(ports, *cells, **nets))):
                return die.survey(task, out, "test")["registers"]

    def test_a_register_that_relies_on_an_initial_value_is_refused(self):
        plain, latch = ("$_DFF_P_", 9, dict(C=2, D=3)), ("$_DLATCH_P_", 9, dict(E=2, D=3))
        for name, cells, nets, said in (
            ("zero", [plain], dict(q=([9], "0")), "q"),
            ("one", [plain], dict(q=([9], "1")), "q"),
            ("latch", [latch], dict(q=([9], "0")), "q"),
            # The highest bit comes first, so only bit 0 of s has a value.
            ("one bit", [plain], {"u.s": ([9, 10], "x1")}, "u.s"),
            ("reset through logic", [("$_OR_", 20, dict(A=5, B=4)), ("$_SDFF_PP0_", 9, dict(C=2, D=3, R=20))], dict(q=([9], "0")), "q"),
            ("cleared by an input", [("$_SDFF_PP0_", 9, dict(C=2, D=3, R=4))], dict(q=([9], "0")), "q"),
            ("reset only when enabled", [("$_SDFFCE_PP0P_", 9, dict(C=2, D=3, E=4, R=5))], dict(q=([9], "0")), "q"),
        ):  # fmt: skip
            with self.subTest(name=name), self.assertRaises(ValueError) as caught:
                self.start(*cells, **nets)
            self.assertEqual(
                str(caught.exception),
                f"Register {said} in x relies on an initial value. The simulation starts from it,"
                " but a register in a chip powers up with an unknown value."
                " Remove the initial value and set the register with the reset.",
            )

    def test_a_name_from_the_design_is_preferred(self):
        module = netlist(self.IN, **{"$auto$1": ([9], "0"), "q": ([9], "0")})
        module["netnames"]["$auto$1"]["hide_name"] = 1
        self.assertEqual(die.initial_values(module), {9: "q"})

    def test_an_initial_value_that_the_chip_does_not_depend_on_is_accepted(self):
        plain = ("$_DFF_P_", 9, dict(C=2, D=3))
        for name, cells, nets in (
            ("none", [plain], dict(q=([9], None))),
            ("no known bit", [plain], dict(q=([9], "x"))),
            ("the other bit", [plain], dict(s=([9, 10], "1x"))),
            ("logic", [plain, ("$_AND_", 10, dict(A=3, B=4))], dict(w=([10], "0"))),
            ("a constant", [plain], dict(rom=(["0", "1"], "10"))),
            *((kind, [(kind, 9, dict(C=2, D=3, E=4, R=5))], dict(q=([9], "0")))
              for kind in ("$_SDFF_PP0_", "$_SDFF_PP1_", "$_SDFFE_PP0P_", "$_DFF_PP0_", "$_DFFE_PP0P_")),
        ):  # fmt: skip
            with self.subTest(name=name):
                self.assertEqual(self.start(*cells, **nets), 1)
        low = ("$_NOT_", 20, dict(A=5)), ("$_SDFF_PP0_", 9, dict(C=2, D=3, R=20))
        self.assertEqual(self.start(*low, reset="rst_n", q=([9], "0")), 1)

    def test_the_two_designs_that_passed_by_their_start_value_are_refused(self):
        for name, module, register in (("counter", COUNTER, "q"), ("divider", DIVIDER, "d")):
            with (
                self.subTest(name=name), tempfile.TemporaryDirectory() as work,
                patch.object(die, "container", surveyed(name, module)),
            ):
                with self.assertRaisesRegex(ValueError, f"Register {register} in {name} relies on an initial value"):
                    die.survey(dict(name=name, dir=Path(work)), Path(work), "test")

    def test_a_die_build_stops_at_an_initial_value_before_the_simulation(self):
        image, resolved = pinned_tools()
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            (root / "task" / "design").mkdir(parents=True)
            (root / "task" / "design" / "counter.v").write_text("module counter; endmodule\n")
            with (
                patch.object(die, "container", surveyed("counter", COUNTER)),
                patch.object(die, "template", return_value=fake_template(root)),
                patch.object(cli, "RUNS", root / "runs"), image, resolved,
                self.assertRaisesRegex(ValueError, "Register q in counter relies on an initial value"),
            ):  # fmt: skip
                die.run(dict(name="counter", dir=root / "task"))
            self.assertEqual([p.name for p in (root / "runs").rglob("*") if p.name in ("tb.v", "die.json")], [])

    def test_a_design_without_registers_is_free_of_clock_rules(self):
        gate = ("$_AND_", 9, dict(A=2, B=3))
        for clock in ("clk", None):
            self.assertEqual(self.check(gate, ("$scopeinfo", 30, {}), clock=clock), 0)

    def test_registers_on_anything_else_are_refused_with_the_reason(self):
        flop = lambda pin, out=9: ("$_DFF_P_", out, dict(C=pin, D=3))
        for name, cells, reason in (
            ("second clock", [flop(2), flop(4, 10)], "on the input en, not on the clock clk"),
            ("gated", [("$_AND_", 20, dict(A=2, B=4)), flop(20)], "through logic"),
            ("gated with a latch", [("$_DLATCH_N_", 21, dict(E=2, D=4)), ("$_AND_", 20, dict(A=2, B=21)), flop(20)], "through logic"),
            ("mux of clock and divider", [flop(2, 21), ("$_MUX_", 20, dict(A=2, B=21, S=4)), flop(20)], "through logic"),
            ("divided", [flop(2, 21), flop(21)], "clocked by other registers"),
            ("loop", [("$_NOT_", 20, dict(A=21)), ("$_NOT_", 21, dict(A=20)), flop(20)], "have no clock"),
            ("constant", [flop("0")], "have no clock"),
            ("undriven", [flop("x")], "have no clock"),
            ("global", [("$_FF_", 9, dict(D=3))], "have no clock"),
            ("latch", [flop(2, 10), ("$_DLATCH_P_", 9, dict(E=4, D=3))], "contains latches"),
            ("set and reset latch", [("$_SR_PP_", 9, dict(S=3, R=4))], "contains latches"),
            ("memory", [flop(2, 10), ("$mem_v2", 9, dict(WR_CLK=2))], r"contains \$mem_v2"),
            ("black box", [("pll", 9, dict(ref=2))], "contains pll"),
        ):  # fmt: skip
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, reason):
                self.check(*cells)

    def test_a_clock_under_an_unknown_name_is_named(self):
        ports = dict(sysclk=dict(direction="input", bits=[2]), d=dict(direction="input", bits=[3]))
        with self.assertRaisesRegex(ValueError, "input sysclk, which is not a known clock name.*clk, clock"):
            self.check(("$_DFF_P_", 9, dict(C=2, D=3)), clock=None, ports=ports)
        # Each bit of a bus can be a clock of its own.
        ports = dict(clk=dict(direction="input", bits=[2, 3]))
        with self.assertRaisesRegex(ValueError, r"input clk\[1\]"):
            self.check(("$_DFF_P_", 9, dict(C=3, D=2)), clock=None, ports=ports)

    def test_a_netlist_that_is_missing_or_damaged_is_refused(self):
        with tempfile.TemporaryDirectory() as work:
            out, task = Path(work), dict(name="x")
            good = json.dumps(dict(modules=dict(x=netlist(self.IN, ("$_DFF_P_", 9, dict(C=2, D=3))))))
            (out / "registers.json").write_text(good)
            self.assertEqual(die.read_clocks(task, out), Counter({("input", "clk"): 1}))
            face = dict(top="x", clock="clk", reset=None)
            die.read_clocks(task, out, face)
            self.assertIs(face["reset_confirmed"], False)
            bad = json.dumps(dict(modules=dict(x=netlist(self.IN, q=([9], "zero")))))
            for text in (None, "", "[]", "{}", good[:-3], good.replace('"x"', '"y"'), '{"modules": {"x": {}}}',
                         good.replace("netnames", "nets"), bad):  # fmt: skip
                (out / "registers.json").unlink(missing_ok=True)
                if text is not None:
                    (out / "registers.json").write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, "Could not synthesize x"):
                    die.read_clocks(task, out)

    def test_yosys_flattens_the_design_before_the_clocks_are_read(self):
        seen = []
        with tempfile.TemporaryDirectory() as work, patch.object(die, "container", lambda *a, **k: seen.append(a[3])):
            out = Path(work)
            (out / "ports.json").write_text(json.dumps(dict(modules=dict(x=dict(ports=self.IN)))))
            self.assertEqual(die.read_ports(dict(name="x"), out, "test"), self.IN)
        steps = [step.strip(" '") for step in seen[0].split(";")]
        at = steps.index("synth -top x -flatten")
        self.assertLess(steps.index("write_json /out/ports.json"), at)
        self.assertLess(steps.index("setattr -unset keep_hierarchy"), at)
        self.assertEqual(steps[at + 1], "write_json /out/registers.json")


class PinTest(unittest.TestCase):
    def test_one_image_is_resolved_and_every_step_uses_it(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(cli, "image_for", return_value="tools:1") as chosen,
            patch.object(cli, "image_id", return_value=IMAGE_ID) as resolved,
            patch.object(cli, "run_as", return_value=[]),
            patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as ran,
        ):
            given = dict(name="x", dir=Path(work))
            task, tools = die.pin(given)
            for _ in range(2):
                self.assertIsNone(die.container(task, Path(work), "a", "true", 5))
        self.assertNotIn("image_id", given)
        self.assertEqual((tools["image"], tools["image_id"]), ("tools:1", IMAGE_ID))
        self.assertEqual(tools["silico"], cli.VERSION)
        self.assertEqual((chosen.call_count, resolved.call_count), (1, 1))
        for call in ran.call_args_list:
            self.assertIn(IMAGE_ID, call.args[0])
            self.assertNotIn("tools:1", call.args[0])


class PlanTest(unittest.TestCase):
    def test_a_small_design_gets_one_pad_for_each_bit(self):
        layout = die.plan(die.interface("popcount32", POPCOUNT), SLOT)
        self.assertEqual(layout["mode"], "direct")
        self.assertEqual([p["signal"] for p in used(layout, "in")][:5], [
            "a[0]", "a[1]", "a[2]", "a[3]", "a[4]",
        ])  # fmt: skip
        self.assertEqual(len(used(layout, "in")), 32)
        outs = used(layout, "out")
        self.assertEqual([p["signal"] for p in outs], [f"count[{i}]" for i in range(6)])
        self.assertTrue(all(p["pad"].startswith("bidir") for p in outs))
        self.assertEqual(len(used(layout, "unused")), 4)

    def test_outputs_never_land_on_input_only_pads(self):
        ports = dict(a=port("input"), y=port("output", 38))
        layout = die.plan(die.interface("x", ports), SLOT)
        self.assertEqual(layout["mode"], "direct")
        self.assertEqual(used(layout, "in")[0]["pad"], "input[0]")
        self.assertEqual(
            {p["pad"].split("[")[0] for p in used(layout, "out")}, {"bidir"}
        )
        wide = dict(a=port("input"), y=port("output", 39))
        self.assertEqual(die.plan(die.interface("x", wide), SLOT)["mode"], "bus")

    def test_a_wide_design_gets_a_byte_bus(self):
        layout = die.plan(die.interface("mul16", MUL16), SLOT)
        self.assertEqual(
            (
                layout["mode"],
                layout["in_bytes"],
                layout["out_bytes"],
                layout["address_bits"],
            ),
            ("bus", 5, 5, 3),
        )
        by_signal = {p["signal"]: p["pad"] for p in layout["pads"] if p["signal"]}
        self.assertEqual(by_signal["we"], "input[0]")
        self.assertEqual(by_signal["go"], "input[1]")
        self.assertEqual([by_signal[f"din[{i}]"] for i in range(8)], [
            f"bidir[{i}]" for i in range(8)
        ])  # fmt: skip
        self.assertEqual(by_signal["dout[7]"], "bidir[15]")
        self.assertEqual(by_signal["addr[2]"], "bidir[16]")
        self.assertEqual(len(set(by_signal.values())), len(by_signal))

    def test_a_slot_that_is_too_small_is_refused(self):
        tiny = SLOT | dict(input=1, bidir=16)
        with self.assertRaisesRegex(ValueError, "needs 21 signal pads"):
            die.plan(die.interface("mul16", MUL16), tiny)


class WrapperTest(unittest.TestCase):
    def test_direct_wrapper_wires_every_pad(self):
        layout = die.plan(die.interface("popcount32", POPCOUNT), SLOT)
        text = die.wrapper(layout)
        self.assertIn("popcount32 u_design (", text)
        self.assertIn(".clk(clk)", text)
        self.assertIn(".a(design_in[31:0])", text)
        self.assertIn(".count(design_out[5:0])", text)
        enable = re.search(r"assign bidir_oe = 38'b([01]+);", text)[1]
        # Bit 0 is the last character: pads 28 to 33 drive out.
        self.assertEqual(enable[::-1], "0" * 28 + "1" * 6 + "0" * 4)
        pull = re.search(r"assign bidir_pd = 38'b([01]+);", text)[1]
        self.assertEqual(pull, "".join("1" if c == "0" else "0" for c in enable))
        self.assertNotIn("stage", text)
        self.assertTrue(text.rstrip().endswith("`default_nettype wire"))

    def test_bus_wrapper_stages_bytes_and_commits_them_together(self):
        text = die.wrapper(die.plan(die.interface("mul16", MUL16), SLOT))
        self.assertIn(".rst(~rst_n)", text)
        self.assertIn("if (we && addr == 3'd4) stage[39:32] <= din;", text)
        self.assertIn("if (go) live <= stage;", text)
        self.assertIn("wire [39:0] out_bytes = {7'b0, design_out};", text)
        self.assertIn("3'd4: dout <= out_bytes[39:32];", text)
        self.assertIn(".p(design_out[32:1])", text)

    def test_whole_bytes_need_no_padding_and_active_low_reset_passes_through(self):
        ports = dict(rst_n=port("input"), a=port("input", 48), y=port("output", 16))
        text = die.wrapper(die.plan(die.interface("x", ports), SLOT))
        self.assertIn("wire [15:0] out_bytes = design_out;", text)
        self.assertIn(".rst_n(rst_n)", text)
        self.assertNotIn(
            "0'b0", text + die.bench(die.plan(die.interface("x", ports), SLOT))
        )

    def test_bench_compares_every_output_pad_with_the_bare_design(self):
        layout = die.plan(die.interface("popcount32", POPCOUNT), SLOT)
        text = die.bench(layout)
        self.assertIn("popcount32 golden (", text)
        self.assertIn("ref_in = {$random};", text)
        self.assertIn("bidir_in[27] = ref_in[31];", text)
        self.assertIn("wire [5:0] seen = {bidir_out[33],", text)
        self.assertIn("WRAPPER PASS", text)
        self.assertIn("errors == 0 && checks == 4000 && known == checks", text)


BENCH_ID = hashlib.sha256(b"example pin comparison").hexdigest()[:16]
GOOD = f"WRAPPER PASS key={BENCH_ID} checks=4000 known=4000 moved=0110"
BANNER = "/out/tb.v:84: $finish called at 40040000 (1ps)"
FAILED = "WRAPPER FAIL errors=2 checks=4000 known=4000 moved=0110"


class RefusalTest(unittest.TestCase):
    def refusal(self, *lines):
        return die.refusal("".join(f"{line}\n" for line in lines), BENCH_ID)

    def test_only_the_bench_and_the_simulator_finish_line_may_print(self):
        self.assertIsNone(self.refusal(GOOD, BANNER))
        self.assertIsNone(die.refusal(f"VEC 00 00 00 00 00\n{GOOD}\n{BANNER}\n", BENCH_ID, vectors=True))
        for line in ("VCD info: dumpfile x.vcd opened for output.", "VEC 00 00 00 00 00",
                     "design: buffer ready", "design.v:84: $finish called at 40040000 (1ps)", BANNER):
            with self.subTest(line=line):
                self.assertEqual(self.refusal(line, GOOD, BANNER), "extra output at line 1")
        self.assertIsNotNone(self.refusal(GOOD, BANNER, BANNER))

    def test_replay_and_the_first_simulation_use_the_same_size_limit(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "tb.txt"
            path.write_bytes(b"x" * (die.PIN_TRANSCRIPT_BYTES + 1))
            self.assertEqual(die.snapshot(path), ("", None))
            self.assertEqual(die.pin_result(path, BENCH_ID, None)[2], "pin transcript over 1 MiB")

    def test_pass_requires_motion_and_a_timeout_cannot_hide_a_difference(self):
        self.assertEqual(self.refusal(GOOD.replace("moved=0110", "moved=0000")), "stuck")
        self.assertEqual(self.refusal("note " + GOOD, BANNER), "extra output at line 1")
        for script in (die.pin_command("chip_core.sv", "cat"), die.ROUTED):
            self.assertIn("vvp -i -N ", script)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "tb.txt"
            for record, reason in ((GOOD, "timed out"), ("MISMATCH at 11: pads 00, design 01", "mismatch"),
                                   ("MISMATCH at 11: synthesized 3, source 1", "synthesized")):
                path.write_text(record + "\n")
                self.assertEqual(die.pin_result(path, BENCH_ID, "timed out")[2], reason)

    def test_a_result_that_is_missing_partial_or_not_this_benchs_own_is_refused(self):
        for line in (
            "", BANNER, "WRAPPER PASS", "WRAPPER PASS checks=4000 known=4000",
            GOOD.replace(BENCH_ID, BENCH_ID[::-1]), GOOD.replace("checks=4000", "checks=400"),
            GOOD.replace("known=4000", "known=3999"), GOOD.replace("4000", "0"),
            GOOD + " ", " " + GOOD, GOOD + BANNER,
            "WRAPPER FAIL errors=0 checks=12 known=12 moved=00", "WRAPPER FAIL",
            GOOD.replace(" moved=0110", ""), GOOD.replace("0110", "01x0"), GOOD.replace("0110", ""),
        ):  # fmt: skip
            with self.subTest(line=line):
                self.assertEqual(self.refusal(line, BANNER), "incomplete")

    def test_a_second_result_or_a_mismatch_beside_a_pass_is_refused(self):
        for lines in (
            (GOOD, GOOD), (GOOD, FAILED), (FAILED, GOOD), (GOOD, "x WRAPPER PASS"),
            ("WRAPPER PASS checks=4000 known=4000", GOOD),
            ("MISMATCH at 50000: pads 00, design 01", GOOD),
        ):  # fmt: skip
            with self.subTest(lines=lines):
                self.assertEqual(self.refusal(*lines, BANNER), "conflicting")

    def test_a_failed_comparison_says_what_failed(self):
        self.assertEqual(self.refusal(FAILED, BANNER), "mismatch")
        self.assertEqual(
            self.refusal("WRAPPER FAIL errors=0 checks=4000 known=3990 moved=00", BANNER),
            "unknown: 10/4000",
        )
        self.assertEqual(
            self.refusal("WRAPPER FAIL errors=0 checks=4000 known=4000 moved=00", BANNER), "stuck"
        )
        for known, moved, opposite, reason in (
            (4000, "001", "011", "reversed"), (3999, "001", "011", "reversed"),  # also why it began unknown
            (4000, "000", "011", "stuck"), (3999, "000", "011", "unknown: 1/4000"),
            (3999, "101", "011", "unknown: 1/4000"), (3999, "011", "011", "unknown: 1/4000"),
            (4000, "101", "011", "incomplete"),  # the bench passes this, so the line is not its own
        ):  # fmt: skip
            line = f"WRAPPER FAIL errors=0 checks=4000 known={known} moved={moved} opposite={opposite}"
            with self.subTest(line=line):
                self.assertEqual(self.refusal(line, BANNER), reason)


class BranchTest(unittest.TestCase):
    """Code that the simulation and the layout tools would read differently."""

    def check(self, text, name="x.v"):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "design" / name
            path.parent.mkdir()
            path.write_text(text)
            die.check_branches(dict(name="x", dir=work))

    def test_a_branch_on_a_name_that_one_tool_defines_is_refused(self):
        for text, said in (
            ("`ifdef SYNTHESIS\n`endif", "`ifdef SYNTHESIS"),
            ("`ifndef  SYNTHESIS\n`endif", "`ifndef SYNTHESIS"),
            ("`ifdef A\n`elsif YOSYS\n`endif", "`elsif YOSYS"),
            ("`ifdef /* why */ __ICARUS__\n`endif", "`ifdef __ICARUS__"),
            ('initial $display("//"); `ifdef SYNTHESIS\n`endif', "`ifdef SYNTHESIS"),
            ("`ifdef __pnr__\n`endif", "`ifdef __pnr__"),
            ("`ifdef USE_POWER_PINS\n`endif", "`ifdef USE_POWER_PINS"),
            ("`ifdef PDK_sky130A\n`endif", "`ifdef PDK_sky130A"),
            ("`ifdef SCL_sg13g2_stdcell\n`endif", "`ifdef SCL_sg13g2_stdcell"),
            ("// synopsys translate_off\n// synopsys translate_on", "// synopsys translate_off"),
            ("/*synthesis translate_off*/", "/*synthesis translate_off"),
            ("case (a) // synopsys full_case parallel_case\n", "// synopsys full_case"),
            ("case (a) // synthesis parallel_case\n", "// synthesis parallel_case"),
            ("case (a) /* synopsys infer_mux full_case */", "/* synopsys infer_mux full_case"),
            ("(* full_case *) case (a)", "(* full_case"),
            ("(*parallel_case*) case (a)", "(*parallel_case"),
            ("(* full_case, parallel_case *)\ncase (a)", "(* full_case"),
            ("(* keep = 1,\n   parallel_case = 1 *) case (a)", "(* keep = 1, parallel_case"),
            ("(* /* why */ full_case *) case (a)", "(* full_case"),
            ("always @(*) (* full_case *) case (a)", "(* full_case"),
            ("(* \\full_case *) case (a)", "(* \\full_case"),
        ):
            for name in ("x.v", "x.vh"):
                with self.subTest(text=text, name=name), self.assertRaises(ValueError) as caught:
                    self.check(text, name)
                self.assertIn(f"{name} selects code with {said}. The simulation", str(caught.exception))

    def test_other_directives_and_plain_mentions_are_not_refused(self):
        for text in (
            "`ifndef SIZE_VH\n`define SIZE_VH\n`endif", "`ifdef FORMAL\n`endif", "`ifdef SCL_PIN\n`endif",
            "`ifndef PAD_WIDTH\n`define PAD_WIDTH 8\n`endif", "`ifdef SYNTHESIS_NOTES\n`endif",
            "// `ifdef SYNTHESIS is not used here", '/* `ifdef SYNTHESIS */ initial $display("`ifdef SYNTHESIS");',
            "// let the synthesis tool build it", "// translate_off is a synopsys comment",
            "// a full_case for synopsys\n// synopsys\nwire full_case;", "// synopsys full_cases",
            "// (* full_case *)", '/* (* parallel_case *) */ initial $display("(* full_case *)");',
            "(* keep *) wire full_case;", "(* full_cases, my_parallel_case *) wire a;",
            "always @(*) f(a, full_case);\nalways @( * ) g(b, parallel_case);", '(* note = "full_case" *) wire a;',
            "unique case (a)\nendcase\npriority case (a)\nendcase",
        ):
            with self.subTest(text=text):
                self.check(text)
        self.check("`ifdef SYNTHESIS", "NOTES.md")
        for name in ("popcount32", "mul16", "crc32"):
            die.check_branches(cli.load_task(name))


    def files(self, **texts):
        with tempfile.TemporaryDirectory() as work:
            design = Path(work) / "design"
            design.mkdir()
            for name, text in texts.items():
                (design / name.replace("_dot_", ".")).write_text(text)
            die.check_branches(dict(name="x", dir=work))

    def test_a_case_attribute_spelled_with_macros_is_refused(self):
        for text in (
            "`define FC full_case\n(* `FC *) case (a)", "(* keep, `FC *) case (a)\n`define FC parallel_case // why",
            "`define A `B\n`define B full_case\n(* `A *) case (a)", "`define OPEN (*\n`OPEN full_case *) case (a)",
            "`define TWO keep, \\\n  full_case\n(* `TWO *) case (a)", "`define F(x) (* x *)\n`F(full_case) case (a)",
            "`define F(x) x``_case\n`define G(x) full_case\n(* `G(1) *) case (a)",
            "`define FC full_case\n`define ON\n`ON (* `FC *) case (a)",
            "`ifdef A\n`define FC keep\n`else\n`define FC full_case\n`endif\n(* `FC *) case (a)",
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, "x.v selects code with"):
                self.check(text)
        for text in (
            "`define FC full_case\nwire `FC;", "`define FC full_case\n// (* `FC *)\nalways @(*) f(a, `FC);",
            "// `define FC full_case\n(* `FC *) wire a;", "`define KEEP keep\n(* `KEEP *) wire full_case;",
            '`define NOTE "full_case"\n(* note = `NOTE *) wire a;', "`define A `A `A\n(* `A *) wire a;",
            "`define U unique\n`U case (a)\nendcase\npriority case (a)\nendcase",
        ):
            with self.subTest(text=text):
                self.check(text)

    def test_a_file_with_any_ending_counts_once_it_is_included(self):
        for texts, name in (
            (dict(x_dot_v='`include "a.txt"\n', a_dot_txt="(* full_case *) case (a)"), "a.txt"),
            (dict(x_dot_v='`include "a.txt"\n(* `FC *) case (a)', a_dot_txt="`define FC full_case\n"), "x.v"),
            (dict(x_dot_v='`include "a.txt"\n', a_dot_txt='`include "sub/b"\n', b="`ifdef SYNTHESIS\n`endif"), "b"),
            (dict(x_dot_v='`define H "a.txt"\n`include `H\n', a_dot_txt="// synopsys full_case\n"), "a.txt"),
        ):
            with self.subTest(texts=texts), self.assertRaisesRegex(ValueError, f"^{name} selects code with"):
                self.files(**texts)
        self.files(x_dot_v='// `include "a.txt"\n', a_dot_txt="(* full_case *) case (a)")
        self.files(x_dot_v='`include "a.txt"\n', a_dot_txt="// a full_case note\nunique case (a)\nendcase")


class TemplateTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.folder = fake_template(self.root)

    def test_only_a_clean_checkout_of_the_pinned_revision_counts(self):
        probe = "src/slot_defines.svh"
        check = lambda rev: die.pinned(self.folder, probe, rev, die.SETUP)
        with self.assertRaisesRegex(ValueError, "Git cannot confirm the revision"):
            check("f" * 40)
        (self.folder / ".git").mkdir()  # a folder of that name is not a repository
        with self.assertRaisesRegex(ValueError, "Git cannot confirm the revision|not the pinned revision"):
            check("f" * 40)
        (self.folder / ".git").rmdir()
        rev = repository(self.folder)
        self.assertEqual(check(rev), self.folder)
        with self.assertRaisesRegex(ValueError, "not the pinned revision"):
            check("f" * 40)
        with (
            patch.object(subprocess, "run", side_effect=FileNotFoundError("git")),
            self.assertRaisesRegex(ValueError, "Git cannot confirm the revision"),
        ):
            check(rev)
        (self.folder / "librelane" / "new.tcl").write_text("")
        with self.assertRaisesRegex(ValueError, "has local changes, first in librelane/new.tcl"):
            check(rev)

    def test_a_file_that_git_was_told_to_hide_still_counts(self):
        probe = "src/slot_defines.svh"
        (self.folder / ".gitignore").write_text("final/\n*.log\n")
        rev = repository(self.folder)
        check = lambda: die.pinned(self.folder, probe, rev, die.SETUP)
        git = lambda *words: subprocess.run(["git", "-C", str(self.folder), *words], check=True, capture_output=True)
        status = lambda: subprocess.run(
            ["git", "-C", str(self.folder), "status", "--porcelain"], check=True, capture_output=True
        ).stdout
        (self.folder / "src" / ".DS_Store").write_text("Finder")
        self.assertEqual(check(), self.folder)
        (self.folder / "src" / ".DS_Store").unlink()
        git("config", "status.showUntrackedFiles", "no")
        (self.folder / ".git" / "info").mkdir(exist_ok=True)
        (self.folder / ".git" / "info" / "exclude").write_text("mine.v\n")
        for name in ("run.log", "final/x.v", "src/mine.v", "src/stray.v"):
            with self.subTest(name=name):
                path = self.folder / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("x")
                self.assertEqual(status(), b"")
                with self.assertRaisesRegex(ValueError, f"has local changes, first in {name}"):
                    check()
                path.unlink()
        link = self.folder / "src" / "linked.log"
        link.symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "first in src/linked.log"):
            check()
        link.unlink()
        self.assertEqual(check(), self.folder)
        for flag in ("assume-unchanged", "skip-worktree"):
            with self.subTest(flag=flag):
                path = self.folder / "src" / "chip_top.sv"
                before = path.read_text()
                git("update-index", f"--{flag}", "src/chip_top.sv")
                path.write_text("module chip_top; endmodule\n")
                self.assertEqual(status(), b"")
                with self.assertRaisesRegex(ValueError, "first in src/chip_top.sv"):
                    check()
                path.write_text(before)
                git("update-index", f"--no-{flag}", "src/chip_top.sv")
                self.assertEqual(check(), self.folder)
        (self.folder / "src" / "chip_core.sv").unlink()
        with self.assertRaisesRegex(ValueError, "first in src/chip_core.sv"):
            check()

    def test_a_folder_inside_another_repository_does_not_borrow_its_revision(self):
        rev = repository(self.root)
        with self.assertRaisesRegex(ValueError, "Git cannot confirm the revision"):
            die.pinned(self.folder, "src/slot_defines.svh", rev, die.SETUP)

    def test_slots_come_from_the_template(self):
        found = die.slots(self.folder)
        self.assertEqual(sorted(found), ["0p5x0p5", "1x1"])
        self.assertEqual(found["0p5x0p5"], SLOT)
        self.assertEqual(found["1x1"]["power"], 18)
        self.assertEqual(found["1x1"]["die_um"], [3932, 5122])

    def test_a_request_that_names_wafer_space_gets_its_process_and_slots(self):
        self.assertIsNone(die.named("an SPI slave on SKY130", self.folder))
        (self.folder / "librelane" / "slots" / "slot_1x1.yaml").write_text(
            "DIE_AREA: [0, 0, 3932, 5122]\nCORE_AREA: [442, 442, 3490, 4680]\n"
        )
        with patch.object(die, "pinned", return_value=self.folder):
            note = die.named("a RISC-V chip for https://wafer.space/price, 1x1 slot", self.folder)
        self.assertIn("GF180MCU", note["process"])
        self.assertEqual(note["slots"]["1x1"]["die_um"], [3932, 5122])
        self.assertEqual(note["slots"]["1x1"]["room_inside_the_pad_ring_um"], [3048, 4238])
        self.assertEqual(note["slots"]["1x1"]["pads"]["power_and_ground"], 18)
        self.assertNotIn("room_inside_the_pad_ring_um", note["slots"]["0p5x0p5"])
        # Without the package the process is still known, and the note says what is missing.
        self.assertIn("not installed", die.named("a GF180 counter", self.root / "none")["slots"])

    def test_a_missing_template_names_the_setup_command(self):
        with self.assertRaisesRegex(ValueError, "chip packages install ring"):
            die.template(self.root / "absent")

    def test_the_setup_script_fetches_the_pinned_revision(self):
        script = (cli.ROOT / "scripts" / "setup-die.sh").read_text()
        self.assertIn(f"rev={die.REV}", script)
        self.assertIn(f"repo={die.REPO}", script)
        self.assertEqual(len(die.REV), 40)

    def test_prepare_puts_the_design_and_its_wrapper_in_a_copy(self):
        task = dict(name="popcount32", dir=self.root / "task")
        (task["dir"] / "design").mkdir(parents=True)
        (task["dir"] / "design" / "popcount32.v").write_text(
            "module popcount32; endmodule\n"
        )
        layout = die.plan(die.interface("popcount32", POPCOUNT), SLOT)
        work = self.root / "chip"
        die.prepare(self.folder, work, task, layout, 25)
        self.assertIn(
            "popcount32 u_design", (work / "src" / "chip_core.sv").read_text()
        )
        self.assertTrue((work / "src" / "design" / "popcount32.v").is_file())
        self.assertIn(
            "`define SLOT_0P5X0P5", (work / "src" / "generated_defines.svh").read_text()
        )
        config = (work / "librelane" / "config.yaml").read_text()
        self.assertIn(
            "- dir::../src/chip_core.sv\n- dir::../src/design/popcount32.v\n", config
        )
        self.assertIn("CLOCK_PERIOD: 25 ", config)
        self.assertIn("CLOCK_PORT: clk_PAD\nCLOCK_NET: clk_PAD\n", config)
        self.assertNotIn("CLOCK_NET: clk_pad/Y", config)
        # Delay cells are kept out of the fan-out repair, where each costs about 2 ns.
        self.assertTrue(
            config.endswith("EXTRA_EXCLUDED_CELLS:\n- gf180mcu_fd_sc_mcu7t5v0__dly*\n")
        )
        macros = (work / "librelane" / "macros" / "macros_5v.yaml").read_text()
        self.assertNotIn("SRAM", macros)
        # The removable logo is left out. The required marker stays.
        top = (work / "src" / "chip_top.sv").read_text()
        for text in (macros, top, config):
            self.assertNotIn("logo", text)
            self.assertIn("gf180mcu_ws_ip__marker", text)
        self.assertNotIn(
            "define_pdn_grid", (work / "librelane" / "pdn" / "pdn_cfg.tcl").read_text()
        )
        self.assertFalse((work / "cocotb").exists())
        # The fetched template itself is left as it was.
        self.assertEqual(
            (self.folder / "librelane" / "config.yaml").read_text(), CONFIG
        )

    def test_a_changed_template_is_refused_by_name(self):
        (self.folder / "librelane" / "macros" / "macros_5v.yaml").write_text(
            "MACROS:\n"
        )
        task = dict(name="popcount32", dir=self.root / "task")
        (task["dir"] / "design").mkdir(parents=True)
        (task["dir"] / "design" / "popcount32.v").write_text("")
        layout = die.plan(die.interface("popcount32", POPCOUNT), SLOT)
        with self.assertRaisesRegex(ValueError, "template changed: the memory macro"):
            die.prepare(self.folder, self.root / "chip", task, layout, 40)

    def test_reports_survive_the_cleanup(self):
        run = self.root / "chip" / "librelane" / "runs" / "RUN_1"
        for name in (
            "54-openroad-stapostpnr/nom_tt",
            "79-misc-reportmanufacturability",
        ):
            (run / name).mkdir(parents=True)
        (run / "12-openroad-staprepnr" / "nom_tt").mkdir(parents=True)
        (run / "12-openroad-staprepnr" / "nom_tt" / "checks.rpt").write_text(
            "before routing"
        )
        (run / "54-openroad-stapostpnr" / "nom_tt" / "checks.rpt").write_text(
            "after routing"
        )
        (run / "79-misc-reportmanufacturability" / "manufacturability.rpt").write_text(
            "ok"
        )
        folder = Path(die.keep_reports(self.root / "chip", self.root))
        self.assertEqual(
            sorted(p.name for p in folder.iterdir()),
            ["manufacturability.rpt", "timing-nom_tt.rpt"],
        )
        self.assertEqual((folder / "timing-nom_tt.rpt").read_text(), "after routing")
        self.assertIsNone(die.keep_reports(self.root / "absent", self.root))

    def test_the_sign_off_reports_of_the_last_step_are_kept_without_the_path_dumps(self):
        run = self.root / "chip" / "librelane" / "runs" / "RUN_1"
        for name, text in {
            "45-openroad-checkantennas/reports/antenna_summary.rpt": "early",
            "99-openroad-checkantennas-1/reports/antenna_summary.rpt": "late",
            "100-openroad-checkantennas-2/reports/antenna_summary.rpt": "last",
            "41-openroad-repairantennas/2-openroad-checkantennas/reports/antenna_summary.rpt": "nested",
            "54-openroad-stapostpnr/summary.rpt": "corners",
            "54-openroad-stapostpnr/nom_tt/checks.rpt": "tt", "54-openroad-stapostpnr/max_ss/checks.rpt": "ss",
            "54-openroad-stapostpnr/nom_tt/max.rpt": "paths",
            "54-openroad-stapostpnr/nom_tt/min.rpt": "hold data",
            "60-klayout-antenna/reports/antenna.klayout.json": "{}", "65-klayout-density/reports/density.klayout.json": "{}",
            "67-magic-drc/reports/drc.magic.rpt": "", "68-klayout-drc/reports/drc.klayout.json": "{}",
            "58-klayout-xor/xor.xml": "<x/>", "71-magic-spiceextraction/feedback.txt": "",
            "73-netgen-lvs/reports/lvs.netgen.rpt": "match", "73-netgen-lvs/netgen-lvs.log": "log",
            "79-misc-reportmanufacturability/manufacturability.rpt": "ok",
        }.items():  # fmt: skip
            (run / name).parent.mkdir(parents=True, exist_ok=True)
            (run / name).write_text(text)
        folder = Path(die.keep_reports(self.root / "chip", self.root))
        self.assertEqual({p.name for p in folder.iterdir()}, {
            *(kept for _, _, kept in die.REPORTS), "timing-nom_tt.rpt", "timing-max_ss.rpt", "timing-hold-nom_tt.rpt",
        })  # fmt: skip
        self.assertEqual((folder / "antenna.rpt").read_text(), "last")
        self.assertEqual((folder / "timing-hold-nom_tt.rpt").read_text(), "hold data")
        self.assertEqual((folder / "drc.magic.rpt").read_text(), "")  # clean, and still there
        self.assertFalse((self.root / "log.txt").exists())

    def test_a_link_or_a_huge_report_is_not_kept_and_the_log_says_so(self):
        run = self.root / "chip" / "librelane" / "runs" / "RUN_1"
        private = self.root / "private"
        (private / "reports").mkdir(parents=True)
        (private / "checks.rpt").write_text("private")
        (private / "reports" / "lvs.netgen.rpt").write_text("private")
        for name in ("54-openroad-stapostpnr/nom_tt", "67-magic-drc/reports", "73-netgen-lvs", "79-misc-reportmanufacturability"):
            (run / name).mkdir(parents=True)
        (run / "54-openroad-stapostpnr" / "nom_tt" / "checks.rpt").symlink_to(private / "checks.rpt")
        (run / "54-openroad-stapostpnr" / "max_ss").symlink_to(private)
        (run / "73-netgen-lvs" / "reports").symlink_to(private / "reports")
        os.link(private / "checks.rpt", run / "79-misc-reportmanufacturability" / "manufacturability.rpt")
        (run / "67-magic-drc" / "reports" / "drc.magic.rpt").write_text("x" * 11)
        (run / "68-klayout-drc").symlink_to(private)
        with patch.object(die, "REPORT_BYTES", 10):
            folder = Path(die.keep_reports(self.root / "chip", self.root))
        self.assertEqual(list(folder.iterdir()), [])
        log = (self.root / "log.txt").read_text()
        for name in ("nom_tt/checks.rpt", "max_ss/checks.rpt", "lvs.netgen.rpt", "manufacturability.rpt", "drc.magic.rpt"):
            self.assertIn(name, log)
        self.assertNotIn("private", log)
        # Nor is a run folder that is a link, or a report folder that was there before.
        self.assertIsNone(die.keep_reports(self.root / "chip", self.root))
        self.assertIn("already there", (self.root / "log.txt").read_text())
        (self.root / "chip" / "link").symlink_to(run)
        (self.root / "other").mkdir()
        self.assertIsNone(die.keep_reports(self.root / "chip", self.root / "other", self.root / "chip" / "link"))
        self.assertEqual(list((self.root / "other").iterdir()), [])

    def test_an_analog_task_is_refused(self):
        with self.assertRaisesRegex(ValueError, "needs a digital design"):
            die.run("ota")


class JudgeTest(unittest.TestCase):
    def test_every_count_must_be_zero_and_present(self):
        clean = {key: 0 for _, key in die.CHECKS}
        checks, notes = die.judge(clean | {"design__max_cap_violation__count": 82})
        self.assertTrue(all(check["ok"] for check in checks))
        self.assertEqual(notes[0]["value"], 82)
        checks, _ = die.judge(clean | {"design__lvs_error__count": 2})
        self.assertEqual(
            [c["label"] for c in checks if not c["ok"]], ["Layout against schematic"]
        )
        del clean["klayout__density_error__count"]
        checks, _ = die.judge(clean)
        self.assertEqual([c["label"] for c in checks if not c["ok"]], ["Metal density"])

    def test_only_a_whole_number_is_a_count(self):
        clean = {key: 0 for _, key in die.CHECKS}
        for value in (False, True, 0.0, "0", "", None, [], {}, -1, float("nan")):
            checks, _ = die.judge(clean | {"magic__drc_error__count": value})
            with self.subTest(value=value):
                self.assertFalse(checks[0]["ok"])
                self.assertIsNone(checks[0]["value"])
                self.assertTrue(all(check["ok"] for check in checks[1:]))

    def test_report_lists_pads_checks_and_notes(self):
        layout = die.plan(die.interface("mul16", MUL16), SLOT)
        checks, notes = die.judge(
            {key: 0 for _, key in die.CHECKS} | {"design__max_cap_violation__count": 3}
        )
        result = dict(
            task="mul16", process="gf180mcuD", slot="0p5x0p5", die_um=[1936, 2531],
            mode="bus", in_bytes=5, out_bytes=5, wrapper_checks=4000, pads=layout["pads"],
            checks=checks, notes=notes, setup_slack_ns=12.345, hold_slack_ns=0.4, clock_ns=40, clock_reference="clk_PAD",
        )  # fmt: skip
        text = "\n".join(die.report(result))
        self.assertIn("slot 0p5x0p5: 1.936 mm by 2.531 mm", text)
        self.assertIn("byte bus, 5 input bytes and 5 output bytes", text)
        self.assertIn("21 signal pads spare", text)
        self.assertRegex(text, r"Design rules, Magic\s+0\s+pass")
        self.assertRegex(text, r"Maximum load warnings\s+3\s+note")
        self.assertNotIn("Maximum slew", text)
        self.assertIn("Setup slack 12.35 ns", text)
        self.assertIn(die.CLOCK_NOTE, text)
        result.pop("clock_reference")
        previous = "\n".join(die.report(result))
        self.assertIn(die.CLOCK_ERROR, previous)
        self.assertNotIn("Setup slack", previous)

    def test_external_clock_requires_one_propagated_clock_at_the_pad_port(self):
        source = ("create_clock -name clk_PAD -period 40.0000 [get_ports {clk_PAD}]\n"
                  "set_propagated_clock [get_clocks {clk_PAD}]\n")
        with tempfile.TemporaryDirectory() as work:
            path = Path(work).resolve() / "chip_top.sdc"
            self.assertFalse(die.external_clock(path, 40))
            path.write_text(source)
            self.assertTrue(die.external_clock(path, 40))
            self.assertFalse(die.external_clock(path, 39))
            for bad in (source.replace("get_ports {clk_PAD}", "get_pins {clk_pad/Y}"),
                        source.replace("get_ports {clk_PAD}", "get_ports {rst_n_PAD}"),
                        source + source, source.splitlines()[0], source + "set_clock_latency 1 clk_PAD",
                        source + "unset_propagated_clock [all_clocks]",
                        source + "set_max_transition 1 [unset_propagated_clock [all_clocks]]",
                        source + "set_clock_uncertainty -5 clk_PAD",
                        source + "set_output_delay 100 [get_ports {a}]",
                        "# skip this \\\n" + source, source + "set_false_path -from clk_PAD",
                        source + "   create_clock -name second -period 5 [get_ports {a}]"):
                with self.subTest(bad=bad):
                    path.write_text(bad)
                    self.assertFalse(die.external_clock(path, 40))


def command(*argv):
    out = io.StringIO()
    status = 0
    with patch("sys.argv", ["chip", *argv]), contextlib.redirect_stdout(out):
        try:
            cli.main()
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


def local_container(task, out, name, script, timeout, **_):
    """The same command on the host's own Icarus Verilog, for tests without the image."""
    script = script.replace("/task/", f"{task['dir']}/").replace("/out/", f"{out}/")
    done = subprocess.run(
        ["/bin/bash", "-c", script], capture_output=True, text=True, timeout=timeout, check=False
    )
    (out / "log.txt").write_text(done.stdout + done.stderr)
    return f"exited with status {done.returncode}" if done.returncode else None


CORE = f"{die.CELLS}__stand_in"


def routed_netlist(layout, analog=4):
    """A small chip_top in the form of the routed one. One made-up cell stands for all the logic."""
    n_in, n_bidir = (sum(p["pad"].startswith(group) for p in layout["pads"]) for group in ("input", "bidir"))
    ways = ("in", "out", "oe", "cs", "sl", "ie", "pu", "pd")
    lines = ["module chip_top (clk_PAD,\n    rst_n_PAD,\n    analog_PAD,\n    bidir_PAD,\n    input_PAD);"]
    lines += [" inout clk_PAD;", " inout rst_n_PAD;", f" inout [{analog - 1}:0] analog_PAD;"]
    lines += [f" inout [{n_bidir - 1}:0] bidir_PAD;", f" inout [{n_in - 1}:0] input_PAD;", "", " wire clk;", " wire rst_n;"]
    lines += [f" wire [{n_bidir - 1}:0] b_{way};" for way in ways]
    lines += [f" wire [{n_in - 1}:0] i_{way};" for way in ("in", "pu", "pd")]
    lines += [f" {die.PADS}__in_s clk_pad (.PAD(clk_PAD),\n    .Y(clk));", f" {die.PADS}__in_c rst_n_pad (.PAD(rst_n_PAD),\n    .Y(rst_n));"]
    lines += [f" {die.PADS}__asig_5p0 \\analog[{i}].pad  (.ASIG5V(analog_PAD[{i}]));" for i in range(analog)]
    lines += [
        f" {die.PADS}__in_c \\inputs[{i}].pad  (.PAD(input_PAD[{i}]),\n    .PD(i_pd[{i}]),\n    .PU(i_pu[{i}]),\n    .Y(i_in[{i}]));"
        for i in range(n_in)
    ]
    lines += [
        f" {die.PADS}__bi_24t \\bidir[{i}].pad  (.A(b_out[{i}]),\n    .PAD(bidir_PAD[{i}]),\n    .Y(b_in[{i}]),\n    "
        + ",\n    ".join(f".{way.upper()}(b_{way}[{i}])" for way in ways[2:]) + ");"
        for i in range(n_bidir)
    ]
    lines += [f" {name} {name.split('__')[1]} ();" for name in die.DRAWINGS] + [f" {die.CELLS}__fill_1 FILLER_0 ();"]
    pins = [".clk(clk)", ".rst_n(rst_n)"] + [f".bidir_{way}(b_{way})" for way in ways]
    pins += [f".input_{way}(i_{way})" for way in ("in", "pu", "pd")]
    lines += [f" {CORE} core (" + ",\n    ".join(pins) + ");", "endmodule"]
    return "\n".join(lines) + "\n"


def routed_models(layout):
    """Stand-ins for the kit's models. The logic is the wrapper itself under another name."""
    return f"""\
module {die.PADS}__in_s (inout PAD, input PU, PD, output Y); buf (Y, PAD); endmodule
module {die.PADS}__in_c (inout PAD, input PU, PD, output Y); buf (Y, PAD); endmodule
module {die.PADS}__asig_5p0 (inout ASIG5V); endmodule
module {die.PADS}__bi_24t (inout PAD, input A, OE, CS, SL, IE, PU, PD, output Y);
    assign PAD = OE ? A : 1'bz;
    assign Y = PAD & IE;
endmodule
module {die.CELLS}__fill_1 (); endmodule
""" + die.wrapper(layout).replace("module chip_core", f"module {CORE}")


def routed_container(models):
    """The command for the routed die on the host, with these models in place of the kit's."""

    def step(task, out, name, script, timeout, **_):
        (out / "scratch-models.v").write_text(models)
        script = script.replace("/tmp/", f"{out}/scratch-")
        for path in die.MODELS:
            script = script.replace(path, str(out / "scratch-models.v") if path == die.MODELS[0] else "")
        return local_container(task, out, name, script, timeout)

    return step


# What a stray module in design/ can print on its own, before the comparison is over.
FORGED = 'initial begin $display("WRAPPER PASS checks=4000 known=4000"); $finish; end\n'
LATE = """\
module late (input wire clk, input wire rst_n, input wire [3:0] a, output reg [3:0] y);
    reg [11:0] n;
    always @(posedge clk)
        if (!rst_n) n <= 0;
        else begin
            n <= n + 1;
            if (n > 1500) y <= a;
        end
endmodule
"""
LATE_PORTS = dict(
    clk=port("input"), rst_n=port("input"), a=port("input", 4), y=port("output", 4)
)


def pair(width):
    """Two inputs and two outputs of one width, so a swap of either still compiles."""
    ports = dict(clk=port("input"), rst=port("input"))
    ports |= {n: port("input", width) for n in "ab"} | {n: port("output", width) for n in "xy"}
    bus = f"[{width - 1}:0]"
    return ports, f"""\
module pair (input clk, input rst, input {bus} a, input {bus} b, output reg {bus} x, output reg {bus} y);
    always @(posedge clk)
        if (rst) begin x <= 0; y <= 0; end
        else begin x <= x + a; y <= y ^ b; end
endmodule
"""


def gds(top="chip_top", end=b"\0\x04\x04\0"):
    """The least that counts as a finished layout: a header, the cell's name and the end."""
    name = top.encode() + b"\0" * (len(top) % 2)
    return b"\0\x06\0\x02\x02\x58" + bytes([0, len(name) + 4, 6, 6]) + name + b"\0\x04\x07\0" + end


class PlanCheckTest(unittest.TestCase):
    """What the bench takes from the pad plan, read without the wrapper's helpers."""

    def test_the_reset_level_follows_from_the_name(self):
        for name, low in die.RESETS.items():
            face = die.interface("x", {name: port("input"), "y": port("output")})
            text, _ = die._reference(die.plan(face, SLOT))
            with self.subTest(name=name):
                self.assertIn(f"wire port_{name} = {'rst_n' if low else '!rst_n'};", text)

    def test_a_plan_that_loses_or_repeats_a_signal_is_refused(self):
        for name, ports in (("popcount32", POPCOUNT), ("mul16", MUL16)):
            good = die.plan(die.interface(name, ports), SLOT)
            die.bench(good)
            for field, value in (("signal", "a[99]"), ("use", "unused"), ("pad", "bidir[37]")):
                bad = json.loads(json.dumps(good))
                next(p for p in bad["pads"] if p["use"] == "in")[field] = value
                with self.subTest(task=name, field=field), self.assertRaisesRegex(ValueError, "pad plan"):
                    die.bench(bad)
        with self.assertRaisesRegex(ValueError, "pad plan"):
            die.bench({**good, "address_bits": 2})

    def test_the_bench_does_not_use_the_wrappers_helpers(self):
        layouts = [
            die.plan(die.interface(name, ports), SLOT)
            for name, ports in (("popcount32", POPCOUNT), ("mul16", MUL16))
        ]
        for name in ("_instance", "_source", "_concat", "_mask", "_driven", "_group", "_expr", "_bits"):
            with self.subTest(name=name), patch.object(die, name, side_effect=AssertionError):
                for layout in layouts:
                    die.bench(layout)


class LayoutFileTest(unittest.TestCase):
    def test_only_a_whole_gds_file_of_the_top_cell_counts(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "chip_top.gds"
            self.assertEqual(die.unfinished(path, "chip_top"), "no final layout")
            for data in (gds(), gds(end=b"\0\x04\x04\0" + b"\0" * 900)):
                path.write_bytes(data)
                self.assertIsNone(die.unfinished(path, "chip_top"))
            for data in (
                b"", b"\0" * 64, b"x", b"HEADER 600", gds()[:-1], gds()[:-4], gds()[4:], gds("chip_core"),
            ):  # fmt: skip
                path.write_bytes(data)
                with self.subTest(data=data):
                    self.assertIn("not a complete GDS", die.unfinished(path, "chip_top"))


class FreezeTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.design = self.root / "task" / "design"
        (self.design / "inc").mkdir(parents=True)
        (self.design / "b.v").write_text("module b; endmodule\n")
        (self.design / "a.v").write_text("module a; endmodule\n")
        (self.design / "inc" / "size.vh").write_text("`define N 4\n")
        (self.design / ".DS_Store").write_text("x")
        self.task = dict(name="a", dir=self.root / "task", title="A")

    def test_the_copy_holds_the_same_bytes_and_the_task_is_left_alone(self):
        before = dict(self.task)
        frozen, hashes = die.freeze(self.task, self.root / "out")
        self.assertEqual(self.task, before)
        self.assertEqual(frozen, {**before, "dir": self.root / "out" / "source"})
        self.assertEqual(list(hashes), ["a.v", "b.v", "inc/size.vh"])
        for name, mark in hashes.items():
            data = (self.design / name).read_bytes()
            self.assertEqual((frozen["dir"] / "design" / name).read_bytes(), data)
            self.assertEqual(hashlib.sha256(data).hexdigest(), mark)
        listing = "".join(f"{mark}  {name}\n" for name, mark in hashes.items())
        self.assertEqual(die.fingerprint(hashes), hashlib.sha256(listing.encode()).hexdigest())
        # A task from Studio's worker gives its folder as text in some callers.
        die.freeze({**self.task, "dir": str(self.task["dir"])}, self.root / "again")

    def test_a_link_is_refused_and_never_read(self):
        outside = self.root / "private.v"
        outside.write_text("SECRET")
        for name, target in (("c.v", outside), ("notes", self.root), ("d.v", self.design / "a.v"), ("e.v", "gone")):
            link = self.design / name
            link.symlink_to(target)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, f"not links: design/{name}"):
                die.freeze(self.task, self.root / f"out-{name}")
            link.unlink()
            for path in (self.root / f"out-{name}").rglob("*"):
                self.assertFalse(path.is_symlink() or (path.is_file() and "SECRET" in path.read_text()))
        moved = self.root / "moved"
        moved.mkdir()
        (moved / "design").symlink_to(self.design)
        with self.assertRaisesRegex(ValueError, "not links: design$"):
            die.freeze({**self.task, "dir": moved}, self.root / "out-folder")

    def test_a_change_in_a_copy_is_noticed(self):
        frozen, hashes = die.freeze(self.task, self.root / "out")
        built = self.root / "built.v"
        shutil.copy(self.design / "a.v", built)
        self.assertTrue(die.intact(frozen, hashes, (built, hashes["a.v"])))
        built.write_text("other")
        self.assertFalse(die.intact(frozen, hashes, (built, hashes["a.v"])))
        self.assertTrue(die.intact(frozen, hashes))
        (frozen["dir"] / "design" / "new.v").write_text("")
        self.assertFalse(die.intact(frozen, hashes))


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class RunTest(unittest.TestCase):
    """The whole step with the real simulation and a stand-in for the layout tools."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.ports, self.text = pair(3)
        self.clocks = Counter({("input", "clk"): 6})
        (self.root / "task" / "design").mkdir(parents=True)
        self.live = self.root / "task" / "design" / "pair.v"
        self.live.write_text(self.text)
        self.task = dict(name="pair", dir=self.root / "task")
        self.template = fake_template(self.root)

    def run_die(self, metrics=None, layout=None, during=lambda out: None, error=None, after=lambda out: None, **options):
        clean = {key: 0 for _, key in die.CHECKS}
        self.seen = []
        image, resolved = pinned_tools()

        def tools(task, out, name, script, timeout, *, mounts=(), **_):
            self.seen.append(task["dir"])
            if "-sim-" in name:
                failed = local_container(task, out, name, script, timeout)
                self.live.write_text(self.text.replace("x + a", "x - a"))
                return failed
            chip = die.plan(die.interface("pair", self.ports), SLOT)
            if "-routed-" in name:
                failed = routed_container(routed_models(chip))(task, out, name, script, timeout)
                after(out)
                return failed
            work = mounts[0][0]
            (work / "final" / "nl").mkdir(parents=True)
            (work / "final" / "nl" / "chip_top.nl.v").write_text(routed_netlist(chip))
            (work / "final" / "gds").mkdir(parents=True)
            (work / "final" / "sdc").mkdir()
            period = options.get("clock_ns", 40)
            (work / "final/sdc/chip_top.sdc").write_text(
                f"create_clock -name clk_PAD -period {period:.4f} [get_ports {{clk_PAD}}]\n"
                "set_propagated_clock [get_clocks {clk_PAD}]\n"
            )
            measured = clean if metrics is None else metrics
            if isinstance(measured, dict):
                measured = {**measured, "timing__setup__ws__corner:nom": 1, "timing__hold__ws__corner:nom": 0.2}
            (work / "final" / "metrics.json").write_text(json.dumps(measured))
            timing = work / "librelane/runs/RUN_1/54-openroad-stapostpnr/nom"
            timing.mkdir(parents=True)
            (timing / "min.rpt").write_text("hold paths")
            (timing / "checks.rpt").write_text("setup paths")
            if layout != b"":
                (work / "final" / "gds" / "chip_top.gds").write_bytes(gds() if layout is None else layout)
            during(out)
            return error

        with (
            patch.object(die, "container", tools),
            patch.object(die, "template", return_value=self.template),
            patch.object(die, "read_ports", return_value=self.ports),
            patch.object(die, "gate_reference", return_value=self.live.read_text().replace("module pair", "module __silico_power_on")),
            patch.object(die, "read_clocks", return_value=self.clocks),
            patch.object(cli, "RUNS", self.root / "runs"),
            image, resolved,
        ):
            result = die.run(self.task, **options)
        json.dumps(result, allow_nan=False)
        self.assertEqual(json.loads((Path(result["folder"]) / "die.json").read_text()), result)
        return result

    def test_every_step_reads_the_copy_taken_at_the_start(self):
        before = dict(self.task)
        result = self.run_die()
        self.assertTrue(result["passed"], result.get("error"))
        # The design was edited after the simulation. The die holds what was simulated.
        folder = Path(result["folder"])
        self.assertNotEqual(self.live.read_text(), self.text)
        self.assertEqual((folder / "chip" / "src" / "design" / "pair.v").read_text(), self.text)
        self.assertEqual(set(self.seen), {folder / "source"})
        self.assertEqual(result["sources"], {"pair.v": hashlib.sha256(self.text.encode()).hexdigest()})
        self.assertEqual(result["source_sha256"], die.fingerprint(result["sources"]))
        self.assertEqual(self.task, before)

    def test_every_result_says_that_the_function_is_not_checked(self):
        for options in ({}, {"only_plan": True}):
            self.live.write_text(self.text)
            result = self.run_die(**options)
            self.assertIs(result["function_checked"], False)
            self.assertIn("not what the design does", result["scope"])
            self.assertIn(die.SCOPE, die.report(result))
        self.assertNotIn("passed", result)

    def test_internal_clock_reference_prevents_a_pass_despite_zero_violations(self):
        def move_clock(out):
            sdc = out / "chip/final/sdc/chip_top.sdc"
            sdc.write_text(sdc.read_text().replace("get_ports {clk_PAD}", "get_pins {clk_pad/Y}"))
        result = self.run_die(during=move_clock)
        self.assertFalse(result["passed"])
        self.assertEqual(result["error"], die.CLOCK_ERROR)
        self.assertNotIn("clock_reference", result)
        self.assertNotIn("routed_checks", result)

    def test_a_result_names_its_tools_its_files_and_what_it_assumed(self):
        for options in ({}, {"only_plan": True}):
            self.live.write_text(self.text)
            result = self.run_die(**options)
            folder = Path(result["folder"])
            self.assertEqual(
                (result["silico"], result["image"], result["image_id"]), (cli.VERSION, "tools:1", IMAGE_ID)
            )
            for name, mark in result["generated"].items():
                self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), mark)
            built = set() if options else {
                "chip/src/chip_core.sv", "chip/src/chip_top.sv", "chip/src/generated_defines.svh",
                "chip/librelane/config.yaml", "chip/librelane/macros/macros_5v.yaml", "chip/librelane/pdn/pdn_cfg.tcl",
            }  # fmt: skip
            self.assertEqual(set(result["generated"]), {"chip_core.sv", "tb.v", "tb.txt"} | built)
            self.assertEqual(
                [result[k] for k in ("clock", "reset", "reset_active_low", "registers", "outputs_moved", "outputs_still")],
                ["clk", "rst", False, 6, 6, []],
            )
            text = "\n".join(die.report(result))
            self.assertIn("Clock: clk, for all 6 registers", text)
            self.assertIn("Reset: rst, taken as active high from its name", text)
            self.assertIn("released: 6 of 6", text)
            self.assertIn(f"Silicø {cli.VERSION}, tool image {IMAGE_ID}", text)

    def test_a_design_on_another_clock_never_reaches_the_simulation(self):
        self.clocks = Counter({("input", "clk"): 3, ("input", "a[0]"): 3})
        with self.assertRaisesRegex(ValueError, r"input a\[0\], not on the clock clk"):
            self.run_die()
        self.assertEqual(self.seen, [])

    def test_clean_counts_without_a_finished_layout_do_not_pass(self):
        for layout, reason in ((b"", "no final layout"), (b"x", "not a complete GDS"), (gds("other"), "not a complete GDS")):
            with self.subTest(layout=layout):
                result = self.run_die(layout=layout)
                self.assertTrue(all(check["ok"] for check in result["checks"]))
                self.assertFalse(result["passed"])
                self.assertIn(reason, result["error"])

    def test_metrics_that_are_not_counts_do_not_pass(self):
        clean = {key: 0 for _, key in die.CHECKS}
        for metrics in (dict.fromkeys(clean, False), {**clean, "design__lvs_error__count": "0"}, [], {}):
            with self.subTest(metrics=metrics):
                result = self.run_die(metrics=metrics)
                self.assertFalse(result["passed"])
                die.report(result)
        odd = {**clean, "timing__setup__ws": float("inf"), "timing__hold__ws": "1", "design__max_cap_violation__count": True}
        result = self.run_die(metrics=odd)
        self.assertTrue(result["passed"])
        self.assertEqual((result["setup_slack_ns"], result["hold_slack_ns"]), (None, None))
        self.assertNotIn("Setup slack", "\n".join(die.report(result)))

    def test_a_build_that_changed_its_own_sources_does_not_pass(self):
        for name in (
            "source/design/pair.v", "chip/src/design/pair.v", "chip/src/chip_core.sv", "chip_core.sv", "tb.v", "tb.txt",
            "chip/src/chip_top.sv", "chip/src/generated_defines.svh", "chip/librelane/config.yaml",
            "chip/librelane/macros/macros_5v.yaml", "chip/librelane/pdn/pdn_cfg.tcl",
            # From the template and not edited, but the build reads them.
            "chip/src/slot_defines.svh", "chip/librelane/slots/slot_0p5x0p5.yaml",
        ):  # fmt: skip
            with self.subTest(name=name):
                result = self.run_die(during=lambda out: (out / name).write_text("module pair; endmodule\n"))
                self.assertFalse(result["passed"])
                self.assertEqual(result["error"], die.CHANGED)

    def test_a_build_that_lost_its_pin_transcript_does_not_pass(self):
        result = self.run_die(during=lambda out: (out / "tb.txt").unlink())
        self.assertEqual((result["passed"], result["error"]), (False, die.CHANGED))
        # A build that failed by itself still says why.
        result = self.run_die(during=lambda out: (out / "tb.txt").unlink(), error="exited with status 2")
        self.assertEqual((result["passed"], result["error"]), (False, "exited with status 2"))

    def test_what_the_tools_add_during_a_build_is_not_a_change(self):
        def adds(out):
            for name in ("librelane/runs/RUN_1/resolved.json", "librelane/runs/RUN_1/tmp/a.v", "final/pnl/chip_top.pnl.v"):
                (out / "chip" / name).parent.mkdir(parents=True, exist_ok=True)
                (out / "chip" / name).write_text("x")

        result = self.run_die(during=adds)
        self.assertTrue(result["passed"], result.get("error"))

    def test_a_passing_build_keeps_its_reports_and_drops_the_step_folders(self):
        def adds(out):
            step = out / "chip" / "librelane" / "runs" / "RUN_1" / "73-netgen-lvs" / "reports"
            step.mkdir(parents=True)
            (step / "lvs.netgen.rpt").write_text("match")

        result = self.run_die(during=adds)
        self.assertTrue(result["passed"], result.get("error"))
        folder = Path(result["folder"])
        self.assertEqual(result["reports"], str(folder / "reports"))
        self.assertEqual((folder / "reports" / "lvs.netgen.rpt").read_text(), "match")
        self.assertFalse((folder / "chip" / "librelane" / "runs").exists())

    def test_missing_hold_paths_retain_the_work_and_prevent_a_pass(self):
        steps = "chip/librelane/runs/RUN_1/54-openroad-stapostpnr/nom"
        result = self.run_die(during=lambda out: (out / steps / "min.rpt").rename(out / "other.rpt"))
        self.assertFalse(result["passed"])
        self.assertEqual(result["error"], die.TIMING_ERROR)
        self.assertTrue((Path(result["folder"]) / steps / "checks.rpt").is_file())
        self.assertIn(die.TIMING_ERROR, (Path(result["folder"]) / "log.txt").read_text())

    def test_a_passing_build_was_simulated_from_its_pads_after_the_layout(self):
        result = self.run_die()
        folder = Path(result["folder"])
        self.assertEqual((result["passed"], result["routed_checks"]), (True, 4000))
        self.assertNotIn("routed_error", result)
        self.assertEqual((folder / "routed.txt").read_bytes(), (folder / "tb.txt").read_bytes())
        self.assertIn("chip_top die (", (folder / "pads.v").read_text())
        self.assertIn("Routed netlist simulation: 4000 clocks match", "\n".join(die.report(result)))
        for options in ({"only_plan": True}, {"error": "exited with status 2"}, {"layout": b""}):
            self.live.write_text(self.text)
            result = self.run_die(**options)
            with self.subTest(options=options):
                self.assertFalse({"routed_checks", "routed_error"} & set(result))
                self.assertFalse((Path(result["folder"]) / "pads.v").exists())

    def test_a_routed_die_that_is_refused_keeps_its_measurements(self):
        def swap(out):
            path = out / "chip" / "final" / "nl" / "chip_top.nl.v"
            path.write_text(path.read_text().replace(".A(b_out[7])", ".A(b_out[8])"))
            (out / "chip" / "librelane" / "runs" / "RUN_1").mkdir(parents=True, exist_ok=True)

        def lose(out):
            (out / "chip" / "final" / "nl" / "chip_top.nl.v").unlink()

        def stale(out):
            (out / "routed.txt").write_bytes((out / "tb.txt").read_bytes())

        for during, reason in ((swap, "mismatch"), (lose, "no routed netlist"), (stale, "already there")):
            self.live.write_text(self.text)
            with self.subTest(reason=reason):
                result = self.run_die(during=during)
                folder = Path(result["folder"])
                self.assertIs(result["passed"], False)
                self.assertIn(reason, result["routed_error"])
                self.assertFalse({"routed_checks", "error"} & set(result))
                self.assertTrue(all(check["ok"] for check in result["checks"]))
                self.assertIn("gds_sha256", result)
                self.assertIn("Routed netlist simulation: FAILS", "\n".join(die.report(result)))
                if during is swap:
                    self.assertTrue((folder / "chip" / "librelane" / "runs" / "RUN_1").is_dir())
                if during is stale:
                    self.assertEqual((folder / "routed.txt").read_bytes(), (folder / "tb.txt").read_bytes())
        with patch.object(die, "run", return_value=result):
            status, text = command("die", "mul16")
        self.assertEqual(status, 1)
        self.assertIn("The routed netlist simulation did not pass", text)
        self.assertNotIn(die.ADVICE, text)

    def test_a_file_that_changes_during_the_routed_simulation_is_noticed(self):
        for name in ("tb.v", "tb.txt", "pads.v", "chip/final/nl/chip_top.nl.v", "chip/final/gds/chip_top.gds", "source/design/pair.v"):
            self.live.write_text(self.text)
            with self.subTest(name=name):
                result = self.run_die(after=lambda out: (out / name).write_text("x"))
                self.assertEqual((result["passed"], result["error"]), (False, die.CHANGED))
                self.assertNotIn("routed_checks", result)

    def test_the_verdict_and_the_hash_of_a_transcript_come_from_one_read(self):
        real, passed = die.simulate, []

        def swapped(task, layout, out, run_id):
            checks = real(task, layout, out, run_id)
            passed.append((out / "tb.txt").read_bytes())
            (out / "tb.txt").write_text("WRAPPER PASS key=x checks=1 known=1 moved=0\n")
            return checks

        with patch.object(die, "simulate", swapped):
            result = self.run_die()
        self.assertEqual(result["generated"]["tb.txt"], hashlib.sha256(passed[0]).hexdigest())
        self.assertEqual(result["outputs_moved"], 6)
        self.assertEqual((result["passed"], result["error"]), (False, die.CHANGED))
        path = self.root / "a.txt"
        path.write_bytes(b"one\r\ntwo\r")
        self.assertEqual(die.snapshot(path), ("one\ntwo\n", die.digest(path)))
        (self.root / "b.txt").symlink_to(path)
        for other in (self.root / "b.txt", self.root / "absent", self.root):
            self.assertEqual(die.snapshot(other), ("", None))

    def test_a_design_with_a_tool_branch_is_refused_before_anything_runs(self):
        self.live.write_text("`ifdef SYNTHESIS\n`endif\n" + self.text)
        with self.assertRaisesRegex(ValueError, "pair.v selects code with `ifdef SYNTHESIS"):
            self.run_die()
        self.assertEqual(self.seen, [])

    def test_the_exit_status_of_the_flow_is_kept(self):
        result = self.run_die(error="exited with status 2")
        self.assertFalse(result["passed"])
        self.assertEqual(result["error"], "exited with status 2")
        with patch.object(die, "run", return_value=result):
            status, text = command("die", "mul16")
        self.assertEqual(status, 1)
        self.assertNotIn(die.ADVICE, text)


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class RoutedTest(unittest.TestCase):
    """The unchanged bench on a chip_top with its pads. The cells are stand-ins for the kit's."""

    SLOTS = (("0p5x0p5", 4, 38, 4), ("0p5x1", 4, 44, 6), ("1x0p5", 4, 46, 4), ("1x1", 12, 40, 2))

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def simulated(self, width=3, slot=SLOTS[0]):
        """A design whose wrapper passed, with its layout and its run folder."""
        ports, text = pair(width)
        folder = Path(tempfile.mkdtemp(dir=self.root))
        (folder / "design").mkdir()
        (folder / "design" / "pair.v").write_text(text)
        out = folder / "result"
        (out / "chip" / "final" / "nl").mkdir(parents=True)
        name, n_in, n_bidir, analog = slot
        layout = die.plan(die.interface("pair", ports), dict(SLOT, name=name, input=n_in, bidir=n_bidir, analog=analog))
        task = dict(name="pair", dir=folder)
        with patch.object(die, "container", local_container):
            die.simulate(task, layout, out, "test")
        return task, layout, analog, out

    def routed(self, case, text, models=None):
        task, layout, analog, out = case
        for name in ("pads.v", "routed.txt"):
            (out / name).unlink(missing_ok=True)
        (out / "chip" / "final" / "nl" / "chip_top.nl.v").write_text(text)
        with patch.object(die, "container", routed_container(models or routed_models(layout))):
            return die.routed(task, layout, analog, out, "test")

    def test_every_slot_passes_with_one_pad_for_each_bit_and_with_a_bus(self):
        for slot in self.SLOTS:
            for width, mode in ((3, "direct"), (30, "bus")):
                with self.subTest(slot=slot[0], mode=mode):
                    case = self.simulated(width, slot)
                    _, layout, analog, out = case
                    self.assertEqual(layout["mode"], mode)
                    error, files = self.routed(case, routed_netlist(layout, analog))
                    self.assertIsNone(error)
                    self.assertEqual([path.name for path, _ in files], ["chip_top.nl.v", "pads.v", "routed.txt"])
                    self.assertTrue(all(die.digest(path) == mark for path, mark in files))
                    self.assertEqual((out / "routed.txt").read_bytes(), (out / "tb.txt").read_bytes())

    def test_a_fault_between_the_pads_and_the_logic_is_caught(self):
        case = self.simulated()
        good = routed_netlist(case[1])
        uses = {use: [p["pad"][6:-1] for p in case[1]["pads"] if p["use"] == use and p["pad"].startswith("bidir")] for use in ("in", "out", "unused")}
        a, b = uses["in"][0], uses["out"][0]
        spare, other = uses["unused"][0], uses["out"][1]
        faults = {
            "output data": (f".A(b_out[{b}])", f".A(b_out[{other}])"),
            "output enable": (f".OE(b_oe[{b}])", f".OE(b_oe[{a}])"),
            "input data": (f".Y(b_in[{a}])", ".Y()"),
            "input enable": (f".IE(b_ie[{a}])", f".IE(b_ie[{b}])"),
            "input drives": (f".OE(b_oe[{a}])", f".OE(b_oe[{b}])"),
            "spare pull": (f".PD(b_pd[{spare}])", f".PD(b_pd[{b}])"),
            "spare data": (f".A(b_out[{spare}])", f".A(b_out[{b}])"),
            "input pad": (".Y(i_in[0])", ".Y()"),
            "reset": (" rst_n_pad (.PAD(rst_n_PAD),\n    .Y(rst_n));", " rst_n_pad (.PAD(rst_n_PAD),\n    .Y());"),
        }
        for name, (old, new) in faults.items():
            with self.subTest(fault=name):
                self.assertEqual(good.count(old), 1)
                error, _ = self.routed(case, good.replace(old, new))
                self.assertRegex(str(error), "^(mismatch|unknown)")
        models = routed_models(case[1]).replace("(inout ASIG5V);", "(inout ASIG5V); assign ASIG5V = 0;")
        self.assertEqual(self.routed(case, good, models)[0], "mismatch")

    def test_only_the_drawings_are_stubbed(self):
        case = self.simulated()
        text = die.pad_adapter(case[1], 4)
        self.assertEqual(re.findall(r"^module (\w+)", text, re.M), ["chip_core", *die.DRAWINGS])
        good = routed_netlist(case[1])
        for kind in (f"{die.CELLS}__fill_1", f"{die.PADS}__in_s", CORE):
            models = routed_models(case[1]).replace(kind, f"{kind}_gone")
            with self.subTest(kind=kind):
                self.assertRegex(self.routed(case, good, models)[0], "exited with status")

    def test_a_netlist_that_is_not_the_flat_die_of_the_slot_is_refused_before_it_runs(self):
        case = self.simulated()
        good = routed_netlist(case[1])
        marker = f" {die.DRAWINGS[0]} marker ();"
        for old, new, reason in (
            # The bare design is compiled too, so this one would match itself.
            ("endmodule", " pair u_design (.clk(clk));\nendmodule", "not a net or a cell"),
            ("endmodule", "endmodule\nmodule other ();\nendmodule", "not a net or a cell"),
            ("endmodule\n", "", "ports of the routed netlist"),
            ("module chip_top", "module chip_other", "does not start with chip_top"),
            (marker, marker.replace("()", "(.A(clk))"), "has pins"),
            (marker, marker + "\n" + marker, "two cells named marker"),
            (marker, " gf180mcu_other__buf b ();", "unknown cell"),
            (marker, ' initial $display("WRAPPER PASS");', "not a net or a cell"),
            ("bidir_PAD[0]", "bidir_PAD[1]", r"pad \\bidir\[0\]"),
            ("[3:0] analog_PAD", "[5:0] analog_PAD", "ports of the routed netlist"),
            (f"{die.PADS}__in_s clk_pad", f"{die.PADS}__in_c clk_pad", "pad clk_pad"),
            (f" {die.PADS}__asig_5p0 \\analog[3].pad  (.ASIG5V(analog_PAD[3]));\n", "", r"analog\[3\]"),
        ):
            with self.subTest(new=new[:60]):
                self.assertIn(old, good)
                error, files = self.routed(case, good.replace(old, new, 1))
                self.assertRegex(error, reason)
                self.assertFalse((case[3] / "routed.txt").exists() or (case[3] / "pads.v").exists())
                self.assertEqual([path.name for path, _ in files], ["chip_top.nl.v"])

    def test_nets_that_the_router_writes_are_read(self):
        case = self.simulated()
        extra = " wire \\i_chip_core.a[0] ;\n wire net7;\n assign \\i_chip_core.a[0]  = net7;\n assign net7 = 1'b0;\n"
        self.assertIsNone(self.routed(case, routed_netlist(case[1]).replace("endmodule", extra + "endmodule"))[0])

    def test_files_that_are_stale_linked_or_missing_are_refused_and_left_alone(self):
        task, layout, analog, out = self.simulated()
        netlist = out / "chip" / "final" / "nl" / "chip_top.nl.v"

        def answer():
            with patch.object(die, "container", side_effect=AssertionError):
                return die.routed(task, layout, analog, out, "test")

        self.assertEqual(answer(), ("no routed netlist", []))
        (out / "other.v").write_text(routed_netlist(layout))
        netlist.symlink_to(out / "other.v")
        self.assertEqual(answer(), ("the routed files cannot be read", []))
        netlist.unlink()
        netlist.write_text(routed_netlist(layout))
        for name in ("routed.txt", "pads.v"):
            (out / name).write_text("older")
            with self.subTest(name=name):
                self.assertEqual(answer(), ("pads.v or routed.txt was already there", []))
                self.assertEqual((out / name).read_text(), "older")
            (out / name).unlink()
        (out / "routed.txt").symlink_to(out / "absent")
        self.assertIn("already there", answer()[0])

    def test_only_the_same_transcript_passes(self):
        case = self.simulated()
        key = case[1]["transcript"]["key"]
        good = f"WRAPPER PASS key={key} checks=4000 known=4000 moved=1\n"
        for said, reason in ((good, "differs from tb.txt"), (good.replace(key, "0" * 16), "incomplete"), (None, "incomplete")):

            def writes(task, out, *_, **__):
                if said:
                    (out / "routed.txt").write_text(said)

            for name in ("pads.v", "routed.txt"):
                (case[3] / name).unlink(missing_ok=True)
            (case[3] / "chip" / "final" / "nl" / "chip_top.nl.v").write_text(routed_netlist(case[1]))
            with self.subTest(said=said), patch.object(die, "container", writes):
                self.assertIn(reason, die.routed(*case, "test")[0])

    def test_the_command_is_fixed(self):
        self.assertNotIn("{", die.ROUTED)
        self.assertIn("-s tb -o /tmp/gates.vvp /out/tb.v ", die.ROUTED)
        self.assertNotIn("chip_core.sv", die.ROUTED)


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class LocalSimulationTest(unittest.TestCase):
    """The shipped bench and command on the host's Icarus Verilog."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def simulate(self, name, ports, text, change=lambda wrapper: wrapper, registers=None, confirmed=False):
        folder = Path(tempfile.mkdtemp(dir=self.root))
        (folder / "design").mkdir()
        (folder / "design" / f"{name}.v").write_text(text)
        self.out = folder / "result"
        self.out.mkdir()
        layout = die.plan(die.interface(name, ports), SLOT)
        if registers is not None:
            layout["registers"] = registers
        layout["reset_confirmed"] = confirmed
        self.layout = layout
        core = change(die.wrapper(layout))
        with (
            patch.object(die, "container", local_container),
            patch.object(die, "wrapper", return_value=core),
        ):
            return die.simulate(dict(name=name, dir=folder), layout, self.out, "test")

    def bundled(self, name):
        return (cli.ROOT / "tasks" / "digital" / name / "design" / f"{name}.v").read_text()

    def test_the_bundled_designs_match_with_every_output_known(self):
        for name, ports in (("popcount32", POPCOUNT), ("mul16", MUL16)):
            with self.subTest(task=name):
                self.assertEqual(self.simulate(name, ports, self.bundled(name)), 4000)
                text = (self.out / "tb.txt").read_text()
                self.assertRegex(text, r"\AWRAPPER PASS key=\w{16} checks=4000 known=4000 moved=[01]+\n")
                self.assertIn("$finish called at 40041000", text)
                if name == "popcount32":
                    self.assertIn("moved=111111", text)

    def test_a_banner_or_port_warning_fails_before_building_the_die(self):
        source = self.bundled("popcount32")
        banner = source.replace("endmodule", 'initial $display("design ready");\nendmodule')
        with self.assertRaisesRegex(ValueError, "Unexpected simulator output at line 1"):
            self.simulate("popcount32", POPCOUNT, banner)
        with self.assertRaisesRegex(ValueError, "Unexpected simulator output at line 1"):
            self.simulate("popcount32", POPCOUNT, banner.replace("$display", "$write"))
        narrow = source.replace("endmodule", "sink8 u(.d(clk));\nendmodule\nmodule sink8(input [7:0] d); endmodule")
        with self.assertRaisesRegex(ValueError, "compiler errors and warnings"):
            self.simulate("popcount32", POPCOUNT, narrow)

    def test_the_same_files_give_the_same_bench_and_transcript(self):
        seen = set()
        for _ in range(2):
            self.simulate("popcount32", POPCOUNT, self.bundled("popcount32"))
            seen.add((self.out / "tb.v").read_text())
        self.assertEqual(len(seen), 1)

    def test_an_extra_root_neither_prints_nor_ends_the_comparison(self):
        text = self.bundled("popcount32") + f"module stray; {FORGED} endmodule\n"
        self.assertEqual(self.simulate("popcount32", POPCOUNT, text), 4000)
        said = (self.out / "tb.txt").read_text()
        self.assertNotIn("WRAPPER PASS checks", said)
        self.assertIn("$finish called at 40041000", said)

    def test_an_extra_root_does_not_hide_a_miswired_pad(self):
        text = self.bundled("popcount32") + f"module stray; {FORGED} endmodule\n"
        with self.assertRaisesRegex(ValueError, r"\(mismatch\)"):
            self.simulate("popcount32", POPCOUNT, text, lambda core: core.replace(
                "design_out[1], design_out[0]", "design_out[0], design_out[1]"
            ))  # fmt: skip

    def test_a_design_that_prints_a_result_or_stops_early_is_refused(self):
        whole = self.bundled("popcount32")
        for body, reason in (
            (FORGED, "conflicting|incomplete"),
            ("initial #200 $finish;\n", "incomplete"),
            ("initial #200 $fatal(1);\n", "exited with status"),
            (FORGED.replace(" $finish;", ""), "conflicting"),
        ):
            with self.subTest(body=body), self.assertRaisesRegex(ValueError, rf"\(({reason})"):
                self.simulate("popcount32", POPCOUNT, whole.replace("endmodule", body + "endmodule"))

    def test_a_lone_forged_result_is_not_this_benchs_own(self):
        # The bench holds two copies of the design. Here only the wrapped one prints.
        body = """\
    reg [8*64-1:0] where;
    initial begin
        $swrite(where, "%m");
        if (where[8*8-1:0] == "u_design") begin
            $display("WRAPPER PASS checks=4000 known=4000");
            $finish;
        end
    end
"""
        with self.assertRaisesRegex(ValueError, r"\(incomplete\)"):
            self.simulate(
                "popcount32", POPCOUNT,
                self.bundled("popcount32").replace("endmodule", body + "endmodule"),
            )  # fmt: skip
        self.assertEqual((self.out / "tb.txt").read_text().count("WRAPPER PASS"), 1)

    def test_a_fault_in_the_shared_generator_does_not_cancel_out(self):
        # The bench wires its bare copy on its own. When both sides used _instance, all of
        # these faults were in both copies and passed.
        real = die._instance
        faults = dict(
            reset_inverted=lambda *a: real(*a).replace("~rst_n", "rst_n"),
            reset_tied_off=lambda *a: real(*a).replace("~rst_n", "1'b0"),
            inputs_swapped=lambda l, *a: real({**l, "inputs": l["inputs"][::-1]}, *a),
            outputs_swapped=lambda l, *a: real({**l, "outputs": l["outputs"][::-1]}, *a),
        )
        for width in (3, 17):  # one pad for each bit, then the byte bus
            ports, text = pair(width)
            self.assertEqual(self.simulate("pair", ports, text), 4000)
            for name, fault in faults.items():
                with (
                    self.subTest(width=width, fault=name),
                    patch.object(die, "_instance", fault),
                    self.assertRaisesRegex(ValueError, r"\(mismatch\)"),
                ):
                    self.simulate("pair", ports, text)

    def test_every_pad_control_must_hold_the_constant_of_the_plan(self):
        whole = self.bundled("popcount32")
        for name, width in (
            *((f"bidir_{c}", 38) for c in ("oe", "ie", "pu", "pd", "cs", "sl")),
            ("input_pu", 4), ("input_pd", 4),
        ):  # fmt: skip
            # The plan asks for all 1 on input_pd and for all 0 on the pull-ups, cs and sl.
            asked = "1" if name == "input_pd" else "0" if name[-2:] in ("pu", "cs", "sl") else ""
            for level in {"0", "1", "z"} - {asked}:
                value = f"{{{width}{{1'b{level}}}}}"
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaisesRegex(ValueError, r"\(mismatch\)"),
                ):
                    self.simulate("popcount32", POPCOUNT, whole, lambda core: re.sub(
                        rf"(assign {name} = )[^;]+;", rf"\g<1>{value};", core
                    ))  # fmt: skip

    def test_a_second_driver_is_caught_on_a_pad_a_clock_or_an_input(self):
        whole = self.bundled("popcount32")
        # Icarus may diagnose coerced input ports before simulation starts.
        conflict = r"\(mismatch\)|compiler errors and warnings"
        for extra in (
            "bidir_out[37] = 1'b1", "bidir_in[0] = 1'b1", "bidir_in[37] = 1'b1",
            "input_in[1] = 1'b0", "analog = 1'b0", "clk = 1'b1", "rst_n = 1'b0",
        ):  # fmt: skip
            with self.subTest(wrapper=extra), self.assertRaisesRegex(ValueError, conflict):
                self.simulate("popcount32", POPCOUNT, whole, lambda core: core.replace(
                    "\nendmodule", f"\n    assign {extra};\nendmodule"
                ))  # fmt: skip
        # A design that drives its own input does so in both copies.
        for extra in ("a[0] = 1'b1", "clk = 1'b0"):
            with self.subTest(design=extra), self.assertRaisesRegex(ValueError, conflict):
                self.simulate("popcount32", POPCOUNT, whole.replace(
                    "endmodule", f"assign {extra};\nendmodule"
                ))  # fmt: skip

    def test_a_pin_check_needs_a_transition_even_for_combinational_designs(self):
        for width in (4, 32):
            ports = dict(
                clk=port("input"), rst=port("input"), a=port("input", width), q=port("output", width)
            )
            bus = f"[{width - 1}:0]"
            head = f"module kind (input clk, input rst, input {bus} a, output"
            for body in (
                f"{head} reg {bus} q = 0);",  # never changes, so it never wakes always @*
                f"{head} {bus} q); assign q = 0;",
            ):
                with self.subTest(body=body), self.assertRaisesRegex(ValueError, "constant wiring"):
                    self.simulate("kind", ports, body + " endmodule\n", registers=0)
            moving = f"{head} {bus} q); assign q = a ^ 1; endmodule\n"
            self.assertEqual(self.simulate("kind", ports, moving, registers=0), 4000)
            for body in (
                f"{head} {bus} q); assign q = a ^ {{{width}{{clk}}}};",
                f"{head} reg {bus} q); always @(negedge clk) if (rst) q <= 0; else q <= q + a;",
                f"{head} reg {bus} q); always @(posedge clk or posedge rst) if (rst) q <= 0; else q <= q + a;",
                f"{head} reg {bus} q); always @* if (rst) q = 0; else if (clk) q = a;",
                f"{head} reg {bus} q); reg {bus} s; always @(posedge clk) begin s <= a; q <= ~s; end",
            ):
                with self.subTest(body=body):
                    self.assertEqual(self.simulate("kind", ports, body + " endmodule\n"), 4000)

    HELD = """\
module held (input clk, input {name}, input [{top}:0] a, output reg [{top}:0] q);
    always @(posedge clk) if ({test}) q <= 0; else q <= ~a;
endmodule
"""

    def held(self, name, test, width, text=None):
        ports = dict(clk=port("input"), a=port("input", width), q=port("output", width))
        ports[name] = port("input")
        return self.simulate("held", ports, (text or self.HELD).format(name=name, test=test, top=width - 1))

    def test_a_design_held_in_reset_is_refused(self):
        for width in (4, 32):  # one pad for each bit, then the byte bus
            for name, right, wrong in (("rst", "rst", "!rst"), ("rst_n", "!rst_n", "rst_n")):
                with self.subTest(width=width, name=name):
                    self.assertEqual(self.held(name, right, width), 4000)
                    level = "0" if name == "rst_n" else "1"
                    with self.assertRaisesRegex(ValueError, rf"\(stuck\).*{name} is taken to reset the design at {level}\."):
                        self.held(name, wrong, width)

    def test_what_a_design_did_in_reset_is_not_activity(self):
        # The registers behind the counter have no reset, so they still move after it is released.
        text = """\
module held (input clk, input {name}, input [{top}:0] a, output [{top}:0] q);
    reg [{top}:0] n = 0;
    reg [{top}:0] s [0:4];
    always @(posedge clk) begin
        if ({test}) n <= 0; else n <= n + 1 + a;
        s[0] <= n; s[1] <= s[0]; s[2] <= s[1];
    end
    assign q = s[2];
endmodule
"""
        with self.assertRaisesRegex(ValueError, r"\((stuck|unknown)"):
            self.held("rst", "!rst", 4, text)
        whole = text.replace("reg [{top}:0] s [0:4];", "reg [{top}:0] s [0:4]; initial begin s[0] = 0; s[1] = 0; s[2] = 0; end")
        with self.assertRaisesRegex(ValueError, r"\(stuck\)"):
            self.held("rst", "!rst", 4, whole)
        self.assertEqual(self.held("rst", "rst", 4, whole), 4000)

    # One output bit that moves in and out of reset, beside registers with the reset in {body}.
    BESIDE = """\
module beside (input clk, input {name}, input clear, input [{top}:0] a, output reg tick, output reg [{top}:0] q);
    always @(posedge clk) begin tick <= a[0]; {body} end
endmodule
"""
    BODIES = dict(
        combined="if ({on} | clear) q <= 0; else q <= q + a;",
        folded="q <= (q + a) & {{{width}{{~({on} | clear)}}}};",
        loaded="q <= {on} ? 5 : clear ? 0 : q ^ a;",
    )

    def beside(self, name, on, body, width, **options):
        ports = dict(clk=port("input"), clear=port("input"), a=port("input", width), tick=port("output"), q=port("output", width))
        ports[name] = port("input")
        text = self.BESIDE.format(name=name, top=width - 1, body=self.BODIES[body].format(on=on, width=width))
        return self.simulate("beside", ports, text, **options)

    def test_one_moving_bit_does_not_hide_a_reversed_reset(self):
        for width, name, on, off, level in (
            (8, "rst", "rst", "!rst", 1),  # one pad for each bit
            (32, "rst_n", "!rst_n", "rst_n", 0),  # the byte bus
        ):
            for body in self.BODIES:
                with self.subTest(width=width, name=name, body=body):
                    self.assertEqual(self.beside(name, on, body, width), 4000)
                    with self.assertRaises(ValueError) as caught:
                        self.beside(name, off, body, width)
                    said = str(caught.exception)
                    self.assertIn("The reset of beside looks reversed (reversed).", said)
                    self.assertIn(f"{name} is taken to reset the design at {level}.", said)
                    self.assertIn(f"changed only with it at {level}, and none changed only with it at {1 - level}.", said)

    def test_a_reset_that_a_register_confirmed_is_not_compared_again(self):
        # Right, but it takes data only until its first start, which here never ends. Its reset
        # looks reversed from outside. The netlist of such a design settles it.
        text = """\
module once (input clk, input rst, input start, input [3:0] a, output reg tick, output reg [3:0] q);
    reg busy;
    always @(posedge clk) begin
        tick <= a[0];
        if (rst) busy <= 0; else if (start) busy <= 1;
        if (!busy) q <= a;
    end
endmodule
"""
        ports = dict(clk=port("input"), rst=port("input"), start=port("input"), a=port("input", 4),
                     tick=port("output"), q=port("output", 4))  # fmt: skip
        with self.assertRaisesRegex(ValueError, r"\(reversed\).*accepted when the port resets a register directly"):
            self.simulate("once", ports, text)
        self.assertEqual(self.simulate("once", ports, text, confirmed=True), 4000)
        self.assertNotIn("opposite", (self.out / "tb.v").read_text())

    def test_sound_resets_are_not_called_reversed(self):
        ports = dict(clk=port("input"), rst=port("input"), en=port("input"), a=port("input", 4),
                     f=port("output"), q=port("output", 4))  # fmt: skip
        head = "module kind (input clk, input rst, input en, input [3:0] a, output {0} f, output {1} [3:0] q);\n"
        for name, regs, body in (
            ("no reset on the data", ("reg", "reg"), "always @(posedge clk) begin f <= ~(rst | a[1]) & en; q <= a; end"),
            ("an output that shows the reset", ("", "reg"), "assign f = rst & en; always @(posedge clk) q <= (q + a) & {4{~rst}};"),
            ("a flag that sets once", ("reg", "reg"), "always @(posedge clk) begin f <= ~rst & (f | &q); q <= (q + en) & {4{~rst}}; end"),
            ("a synchronized reset", ("reg", "reg"),
             "reg [1:0] s; always @(posedge clk) begin s <= {s[0], rst}; if (s[1]) begin f <= 0; q <= 0; end else begin f <= en; q <= q + a; end end"),
            ("a reset that nothing uses", ("reg", "reg"), "always @(posedge clk) begin f <= en; q <= a; end"),
        ):  # fmt: skip
            with self.subTest(name=name):
                self.assertEqual(self.simulate("kind", ports, head.format(*regs) + body + "\nendmodule\n"), 4000)

    def test_a_quiet_address_decoder_without_a_reset_does_not_confirm_the_pins(self):
        for clocked in (False, True):
            ports = dict(addr=port("input", 32), sel=port("output"))
            decl, drive = "output sel", "assign sel ="
            if clocked:
                ports["clk"] = port("input")
                decl, drive = "input clk, output reg sel", "always @(posedge clk) sel <="
            decoder = f"module decode(input [31:0] addr, {decl}); {drive} addr[31:12] == 20'h40013; endmodule"
            with self.assertRaisesRegex(ValueError, "constant wiring"):
                self.simulate("decode", ports, decoder)
            self.assertNotIn("WRAPPER PASS", (self.out / "tb.txt").read_text())
            wider = decoder.replace("addr[31:12] == 20'h40013", "addr[31:30] == 2'b01")
            self.assertEqual(self.simulate("decode", ports, wider), 4000)

    def test_outputs_that_stay_constant_beside_a_moving_one_are_named(self):
        ports = dict(clk=port("input"), rst=port("input"), a=port("input", 2), q=port("output", 2), id=port("output", 2))
        text = """\
module some (input clk, input rst, input [1:0] a, output reg [1:0] q, output [1:0] id);
    assign id = 2'b10;
    always @(posedge clk) if (rst) q <= 0; else q <= a;
endmodule
"""
        self.assertEqual(self.simulate("some", ports, text), 4000)
        found = die.motion(self.layout, (self.out / "tb.txt").read_text())
        self.assertEqual(found, {"outputs_moved": 2, "outputs_still": ["id[0]", "id[1]"]})
        lines = die.assumptions({**self.layout, "registers": 2, **found})
        self.assertIn("Output bits that changed with reset released: 2 of 4", lines)
        self.assertIn("Routing is unconfirmed for these bits: id[0], id[1].", lines[-1])

    def test_activity_on_one_byte_does_not_count_for_a_quiet_bit_on_another_byte(self):
        ports = dict(clk=port("input"), a=port("input", 32), q=port("output", 32))
        text = """\
module mixed(input clk, input [31:0] a, output reg [31:0] q);
    always @(posedge clk) q <= {a[31:16], 1'b0, a[14:0]};
endmodule
"""
        self.assertEqual(self.simulate("mixed", ports, text), 4000)
        self.assertEqual(self.layout["mode"], "bus")
        observed = die.motion(self.layout, (self.out / "tb.txt").read_text())
        self.assertEqual(observed, {"outputs_moved": 31, "outputs_still": ["q[15]"]})

    def test_a_start_value_counts_only_where_the_design_sees_known_inputs(self):
        # Behind the bus the inputs are unknown until the first clock, as in silicon, and
        # an accumulator without a reset never recovers. That is refused, not hidden.
        text = "module acc (input clk, input {0} a, output reg {0} q = 0); always @(posedge clk) q <= q + a; endmodule\n"
        ports = lambda n: dict(clk=port("input"), a=port("input", n), q=port("output", n))
        self.assertEqual(self.simulate("acc", ports(4), text.format("[3:0]")), 4000)
        with self.assertRaisesRegex(ValueError, r"\(unknown: 4000/4000\)"):
            self.simulate("acc", ports(32), text.format("[31:0]"))

    def test_a_wrong_design_matches_itself(self):
        # Why every result says that the function is not checked.
        ports, text = pair(3)
        self.assertEqual(self.simulate("pair", ports, text.replace("x + a", "x - a")), 4000)

    def test_outputs_that_stay_unknown_are_refused(self):
        with self.assertRaisesRegex(ValueError, r"\(unknown: 1501/4000\).*rst_n is taken to reset the design at 0"):
            self.simulate("late", LATE_PORTS, LATE)


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class SimulationTest(unittest.TestCase):
    """The wrapper against the bare design in Icarus Verilog. No template is needed."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.out = Path(work.name).resolve()

    def layout(self, name):
        task = cli.load_task(name)
        ports = die.read_ports(task, self.out, "test")
        return task, dict(die.plan(die.interface(name, ports), SLOT), gate_reference=die.gate_reference(self.out))

    def test_both_pad_plans_match_the_bare_design(self):
        for name, mode in (("popcount32", "direct"), ("mul16", "bus")):
            with self.subTest(task=name):
                task, layout = self.layout(name)
                self.assertEqual(layout["mode"], mode)
                self.assertEqual(die.simulate(task, layout, self.out, "test"), 4000)

    def test_synthesized_reference_exposes_two_state_power_on(self):
        source = self.out / "task/design/dut.v"
        source.parent.mkdir(parents=True)
        task = {"name": "dut", "dir": source.parent.parent}
        for reset in (False, True):
            folder = self.out / ("reset" if reset else "floating")
            folder.mkdir()
            source.write_text("module dut(input clk, rst, output bit [3:0] q); always @(posedge clk) "
                              + ("if(rst) q<=0; else " if reset else "") + "q<=q+1; endmodule\n")
            face = die.survey(task, folder, "test")
            layout = dict(die.plan(face, SLOT), gate_reference=die.gate_reference(folder))
            if reset:
                self.assertEqual(die.simulate(task, layout, folder, "test"), 4000)
            else:
                with self.assertRaisesRegex(ValueError, "source and synthesized circuit"):
                    die.simulate(task, layout, folder, "test")

    def test_the_clock_of_the_registers_is_read_through_the_hierarchy(self):
        leaf = "module leaf (input ck, input d, output reg q); always @(posedge ck) q <= d; endmodule\n"
        for name, top, reason in (
            ("good", "module x (input clk, input d, output q); (* keep_hierarchy *) leaf u (.ck(clk), .d(d), .q(q)); endmodule", None),
            ("name", "module x (input sysclk, input d, output q); leaf u (.ck(sysclk), .d(d), .q(q)); endmodule", "input sysclk"),
            ("two", "module x (input clk, input ck2, input d, output q); wire w; leaf u (clk, d, w); leaf v (ck2, w, q); endmodule", "input ck2"),
            ("gated", "module x (input clk, input en, input d, output q); leaf u (.ck(clk & en), .d(d), .q(q)); endmodule", "through logic"),
            ("divided", "module x (input clk, input d, output q); wire w; leaf u (clk, !w, w); leaf v (w, d, q); endmodule", "other registers"),
            ("latch", "module x (input clk, input en, input d, output reg q); always @* if (en) q = d; endmodule", "contains latches"),
            ("gates", "module x (input sysclk, input d, output q); assign q = d & sysclk; endmodule", None),
        ):  # fmt: skip
            with self.subTest(name=name):
                task, out = dict(name="x", dir=self.out / name), self.out / name / "result"
                (task["dir"] / "design").mkdir(parents=True)
                out.mkdir()
                (task["dir"] / "design" / "x.v").write_text(leaf + top + "\n")
                if reason:
                    with self.assertRaisesRegex(ValueError, reason):
                        die.survey(task, out, "test")
                else:
                    self.assertEqual(die.survey(task, out, "test")["registers"], name == "good")

    def test_the_bundled_designs_have_one_clock(self):
        for name in ("popcount32", "mul16", "crc32"):
            with self.subTest(task=name):
                face = die.survey(cli.load_task(name), self.out, "test")
                self.assertEqual(face["clock"], "clk")
                self.assertGreater(face["registers"], 0)

    def test_a_moving_product_cannot_hide_a_valid_bit_stuck_in_reset(self):
        source = cli.load_task("mul16")["dir"] / "design"
        task = dict(name="mul16", dir=self.out / "reversed")
        design = task["dir"] / "design"
        design.mkdir(parents=True)
        rtl = next(source.glob("*.v")).read_text()
        self.assertIn("rst ?", rtl)
        (design / "mul16.v").write_text(rtl.replace("rst ?", "!rst ?"))
        with self.assertRaisesRegex(ValueError, "resets when rst is 0"):
            die.survey(task, self.out, "test")

    def test_a_miswired_pad_is_caught(self):
        for name, first, second in (
            ("popcount32", "bidir[28]", "bidir[29]"),
            ("mul16", "bidir[8]", "bidir[9]"),
        ):
            with self.subTest(task=name):
                task, layout = self.layout(name)
                good = die.wrapper(layout)
                pads = {p["pad"]: p for p in layout["pads"]}
                pads[first]["signal"], pads[second]["signal"] = (
                    pads[second]["signal"],
                    pads[first]["signal"],
                )
                bad = die.wrapper(layout)
                self.assertNotEqual(good, bad)
                # The bench is written from the same swapped plan, so break the wrapper only.
                with patch.object(die, "wrapper", return_value=good):
                    with self.assertRaisesRegex(
                        ValueError, "does not match the bare design"
                    ):
                        die.simulate(task, layout, self.out, "test")


@unittest.skipUnless(
    os.getenv("TEST_DIE") == "1", "builds a whole die, about 20 minutes"
)
class BuildTest(unittest.TestCase):
    def test_the_multiplier_die_is_clean(self):
        status, text = command("die", "mul16", "--json")
        result = json.loads(text)
        self.assertEqual(status, 0, result.get("error"))
        self.assertTrue(result["passed"])
        self.assertEqual([c["value"] for c in result["checks"]], [0] * len(die.CHECKS))
        self.assertEqual(result["pad_cells"], 420)
        self.assertEqual(len(result["gds_sha256"]), 64)
        self.assertTrue(Path(result["gds"]).is_file())


if __name__ == "__main__":
    unittest.main()
