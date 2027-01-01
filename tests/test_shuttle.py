import binascii
import contextlib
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

from harness import cli, die, shuttle
from tests.test_die import COUNTER, DIVIDER, IMAGE_ID, gds, local_container, pinned_tools, surveyed

INFO = """\
project:
  title:        ""      # Project title
  author:       ""      # Your name
  description:  ""      # One line description of what your project does
  clock_hz:     0       # Clock frequency in Hz (or 0 if not applicable)
  tiles: "1x1"          # Valid values: 1x1, 1x2, 2x2
  top_module:  "tt_um_example"
  source_files:
    - "project.v"

pinout:
"""
INFO += "".join(
    f'  {group}[{i}]: ""\n' for group in ("ui", "uo", "uio") for i in range(8)
)
MAKEFILE = "SIM ?= icarus\nPROJECT_SOURCES = project.v\n"
TB = "module tb ();\n  tt_um_example user_project (\n  );\nendmodule\n"
SIZES = 'micro: "0 0 70.38 51.68"\n1x1: "0 0 161.00 111.52"\n1x2: "0 0 161.00 225.76"\n2x2: "0 0 334.88 225.76"\n'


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
CRC32 = dict(
    clk=port("input"),
    rst=port("input"),
    en=port("input"),
    data=port("input", 8),
    crc=port("output", 32),
)
SMALL = dict(
    clk=port("input"),
    rst_n=port("input"),
    a=port("input", 8),
    b=port("input", 4),
    y=port("output", 12),
)


SMALL_V = """\
module adder12 (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  a,
    input  wire [3:0]  b,
    output reg  [11:0] y
);
    always @(posedge clk)
        if (!rst_n) y <= 12'd0;
        else y <= {a, b} + {8'd0, b};
endmodule
"""


# A stand-in for a routed netlist and its kit: registers are cells with the kit's own delay switch.
PRIMITIVES = """\
primitive toy_buf (z, a);
    output z; input a;
    table 0 : 0; 1 : 1; endtable
endprimitive
"""
TOY_CELLS = """\
module toy_dff (input clk, input d, output q);
`ifdef FUNCTIONAL
    reg held;
    always @(posedge clk) held <= `UNIT_DELAY d;
    toy_buf out (q, held);
`endif
endmodule
"""
ROUTED_CORE = """
module routed_core (input wire clk, input wire rst_n, input wire [7:0] a, input wire [3:0] b, output wire [11:0] y);
    wire [11:0] d = rst_n ? {a, b} + {8'd0, b} : 12'd0;
    toy_dff bits [11:0] (.clk(clk), .d(d), .q(y));
endmodule
"""


def routed_netlist(top):
    pins = shuttle.wrapper(layout("adder12", SMALL), top)
    assert pins.count("    adder12 ") == 1
    return pins.replace("    adder12 ", "    routed_core ") + ROUTED_CORE


def kit_container(task, out, name, script, timeout, **_):
    """The routed step on the host's Icarus Verilog, with the stand-in kit for the one in the image."""
    with tempfile.TemporaryDirectory() as work:
        scratch = Path(work).resolve()
        for path in re.findall(r"/foss/pdks/(\S+\.v)", script):
            model = scratch / "pdks" / path
            model.parent.mkdir(parents=True, exist_ok=True)
            first = model.name in ("primitives.v", "sg13g2_udp.v")
            model.write_text(PRIMITIVES if first else TOY_CELLS)
        script = script.replace("/tmp/", f"{scratch}/").replace("/foss/pdks/", f"{scratch}/pdks/")
        return local_container(task, out, name, script, timeout)


def small_task(root):
    """A design narrow enough for one pin per port bit, which no bundled task is."""
    folder = Path(root).resolve() / "adder12"
    (folder / "design").mkdir(parents=True)
    (folder / "design" / "adder12.v").write_text(SMALL_V)
    return {"name": "adder12", "dir": folder, "title": "Small adder"}


def layout(name, ports):
    return die.plan(die.interface(name, ports), shuttle.PINS)


def signals(plan, group):
    return [p["signal"] for p in plan["pads"] if p["pad"].startswith(group + "[")]


def fake_template(root):
    folder = root / "template"
    for name in ("src", "docs", "test"):
        (folder / name).mkdir(parents=True)
    (folder / "info.yaml").write_text(INFO)
    (folder / "src" / "project.v").write_text("module tt_um_example; endmodule\n")
    (folder / "src" / "config.json").write_text(
        '{\n  "PL_TARGET_DENSITY_PCT": 60,\n  "CLOCK_PERIOD": 20,\n  "CLOCK_PORT": "clk"\n}\n'
    )
    (folder / "docs" / "info.md").write_text("## How it works\n")
    (folder / "test" / "Makefile").write_text(MAKEFILE)
    (folder / "test" / "tb.v").write_text(TB)
    (folder / "test" / "test.py").write_text("# example\n")
    return folder


def command(*argv):
    out = io.StringIO()
    status = 0
    with patch("sys.argv", ["chip", *argv]), contextlib.redirect_stdout(out):
        try:
            cli.main()
        except SystemExit as exc:
            status = exc.code
    return status, out.getvalue()


class PlanTest(unittest.TestCase):
    def test_a_small_design_gets_one_pin_for_each_bit(self):
        plan = layout("small", SMALL)
        self.assertEqual(plan["mode"], "direct")
        self.assertEqual(signals(plan, "ui"), [f"a[{i}]" for i in range(8)])
        self.assertEqual(signals(plan, "uo"), [f"y[{i}]" for i in range(8)])
        self.assertEqual(
            signals(plan, "uio"),
            [f"b[{i}]" for i in range(4)] + [f"y[{i}]" for i in range(8, 12)],
        )

    def test_a_wide_design_gets_a_byte_bus_on_the_fixed_pins(self):
        plan = layout("mul16", MUL16)
        self.assertEqual(
            (plan["mode"], plan["in_bytes"], plan["out_bytes"]), ("bus", 5, 5)
        )
        self.assertEqual(signals(plan, "ui"), [f"din[{i}]" for i in range(8)])
        self.assertEqual(signals(plan, "uo"), [f"dout[{i}]" for i in range(8)])
        self.assertEqual(
            signals(plan, "uio"),
            ["we", "go", "addr[0]", "addr[1]", "addr[2]", "", "", ""],
        )

    def test_the_clock_and_reset_use_the_shuttle_pins_not_data_pins(self):
        for plan in (layout("small", SMALL), layout("mul16", MUL16)):
            used = {p["signal"] for p in plan["pads"]}
            self.assertFalse(used & {"clk", "rst", "rst_n"})

    def test_a_design_too_wide_for_the_address_pins_is_refused(self):
        wide = dict(clk=port("input"), d=port("input", 8 * 65), q=port("output"))
        with self.assertRaisesRegex(ValueError, "signal pads for a byte bus"):
            layout("wide", wide)


class WrapperTest(unittest.TestCase):
    def test_direct_wrapper_drives_only_its_output_pins(self):
        text = shuttle.wrapper(layout("small", SMALL), "tt_um_silico_small")
        self.assertIn("module tt_um_silico_small (", text)
        self.assertIn("assign uio_oe = 8'b11110000;", text)
        self.assertIn(
            "assign uo_out = {"
            + ", ".join(f"design_out[{i}]" for i in range(7, -1, -1))
            + "};",
            text,
        )
        self.assertIn(
            "assign uio_out = {design_out[11], design_out[10], design_out[9],"
            " design_out[8], 1'b0, 1'b0, 1'b0, 1'b0};",
            text,
        )
        self.assertIn(".rst_n(rst_n)", text)
        self.assertIn("uio_in[3], uio_in[2], uio_in[1], uio_in[0], ui_in[7]", text)

    def test_bus_wrapper_keeps_the_two_way_pins_as_inputs(self):
        text = shuttle.wrapper(layout("mul16", MUL16), "tt_um_silico_mul16")
        self.assertIn("assign uio_oe = 8'b00000000;", text)
        self.assertIn("wire we = uio_in[0];", text)
        self.assertIn("wire go = uio_in[1];", text)
        self.assertIn("wire [2:0] addr = {uio_in[4], uio_in[3], uio_in[2]};", text)
        self.assertIn("assign uo_out = {dout[7],", text)
        self.assertIn(".rst(~rst_n)", text)
        self.assertIn("if (go) live <= stage;", text)

    def test_bench_records_the_pins_before_each_clock(self):
        text = shuttle.bench(layout("mul16", MUL16), "tt_um_silico_mul16", vectors=7)
        self.assertEqual(text.count("VEC %h %h %h %h %h"), 1)
        self.assertIn("if (checks <= 7)", text)
        self.assertLess(text.index("if (checks <= 7)"), text.index("            @(negedge clk);"))
        self.assertIn("tt_um_silico_mul16 dut (", text)
        self.assertNotIn("VEC", shuttle.bench(layout("mul16", MUL16), "tt_um_x"))
        # The replay resets once, so it cannot reach the bench's second reset.
        with self.assertRaisesRegex(ValueError, "second reset"):
            shuttle.bench(layout("mul16", MUL16), "tt_um_x", vectors=2001)

    def test_the_reference_starts_like_the_wrapper(self):
        # Behind the bus the wrapper's input register starts unknown and follows the
        # reset. The reference must too, or a design without a reset wakes up one event
        # apart. With one pin for each bit it is set to 0 together with the pins.
        bus = shuttle.bench(layout("mul16", MUL16), "tt_um_x")
        direct = shuttle.bench(layout("small", SMALL), "tt_um_x")
        for text in (bus, direct):
            self.assertIn("] ref_in;", text)
            self.assertIn("        #1;\n        ui_in = 0;\n        uio_in = 0;\n", text)
        self.assertNotIn("ref_in = 0;", bus)
        self.assertIn("ref_in = 0;", direct)


class RecordTest(unittest.TestCase):
    """Rows of the transcript: ui_in, uio_in, uo_out, uio_out, uio_oe."""

    def recorded(self, *rows, count=2):
        text = "".join(f"{row}\n" for row in (*rows, "WRAPPER PASS", "tb.v:85: $finish"))
        return shuttle.recorded(text, layout("small", SMALL), count)

    def test_every_vector_must_be_there_whole_and_known(self):
        good = "VEC 0a 01 ff 30 f0"
        self.assertEqual(
            self.recorded(good, "design says hello", good), [(10, 1, 255, 48, 240)] * 2
        )
        self.assertEqual(self.recorded(count=0), [])
        for rows in (
            (), (good,), (good, good, good), (good, "VEC 0a 01 fx 30 f0"),
            (good, "VEC 0a 01 XX 30 f0"), (good, "note " + good), (good, good + " 00"),
            (good, "VEC 0a 01 ff 30"),
        ):  # fmt: skip
            with self.subTest(rows=rows):
                self.assertIsNone(self.recorded(*rows))

    def test_a_two_way_pin_that_points_the_wrong_way_is_refused(self):
        good = "VEC 0a 01 ff 30 f0"
        self.assertIsNone(self.recorded(good, "VEC 0a 01 ff 30 f1"))
        self.assertIsNone(self.recorded(good, "VEC 0a 01 ff 30 70"))

    def test_the_replay_needs_one_clean_summary(self):
        good = "   ** TESTS=1 PASS=1 FAIL=0 SKIP=0      20350.00    0.01   3496169.67  **\n"
        self.assertTrue(shuttle.replayed("** test.test_replay  PASS **\n" + good))
        for text in (
            "", good + good, good.replace("PASS=1 FAIL=0", "PASS=0 FAIL=1"),
            good.replace("TESTS=1", "TESTS=2"), "PASS=1 FAIL=0\n",
            good.replace("TESTS=1 PASS=1", "TESTS=0 PASS=0"),
            good.replace("PASS=1 FAIL=0 SKIP=0", "PASS=0 FAIL=0 SKIP=1"),
        ):  # fmt: skip
            with self.subTest(text=text):
                self.assertFalse(shuttle.replayed(text))


class ReplayTest(unittest.TestCase):
    def test_the_replay_is_valid_python_with_every_vector(self):
        text = shuttle.replay([(1, 2, 3, 4, 5), (255, 0, 16, 0, 0)], 0)
        compile(text, "test.py", "exec")
        self.assertIn("(0x01, 0x02, 0x03, 0x04, 0x05),", text)
        self.assertIn("(0xff, 0x00, 0x10, 0x00, 0x00),", text)
        self.assertIn("Replays 2 clocks", text)
        self.assertNotIn("left out", text)
        self.assertIn("not that the design does what it should", text)
        self.assertIn("3 clocks with unknown bits were left out", shuttle.replay([], 3))


class ProjectTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.template = fake_template(self.root)
        self.task = cli.load_task("mul16")

    def write(self, plan, tiles="1x2", clock_ns=None):
        work = self.root / "project"
        shuttle.project(
            self.template, work, self.task, plan, "tt_um_silico_mul16", tiles,
            [(1, 2, 3, 4, 5)], 0, clock_ns,
        )  # fmt: skip
        return work

    def test_the_project_names_the_design_its_files_and_its_pins(self):
        (self.template / "test/tb.gtkw").write_text("settings from another computer")
        (self.template / "test/README.md").write_text("Use gtkwave tb.fst tb.gtkw\n")
        work = self.write(layout("mul16", MUL16))
        self.assertFalse((work / "test/tb.gtkw").exists())
        self.assertEqual((work / "test/README.md").read_text(), "Use gtkwave tb.fst\n")
        info = (work / "info.yaml").read_text()
        self.assertIn('  tiles: "1x2"', info)
        self.assertIn('  top_module:  "tt_um_silico_mul16"', info)
        self.assertIn(f"  clock_hz:     {shuttle.CLOCK_HZ} ", info)
        self.assertIn('  author:       ""', info)
        self.assertRegex(info, r'title: +"[^"]+"')
        names = [path.name for path in die.sources(self.task)]
        self.assertIn(
            '    - "project.v"' + "".join(f'\n    - "{n}"' for n in names), info
        )
        self.assertIn('  ui[0]: "din[0]"', info)
        self.assertIn('  uo[7]: "dout[7]"', info)
        self.assertIn('  uio[1]: "go"', info)
        self.assertIn('  uio[7]: ""', info)
        for name in names:
            self.assertTrue((work / "src" / name).is_file())
        self.assertIn(
            "module tt_um_silico_mul16", (work / "src" / "project.v").read_text()
        )
        self.assertEqual(
            (work / "test" / "Makefile").read_text().splitlines()[1],
            "PROJECT_SOURCES = project.v " + " ".join(names),
        )
        self.assertIn(
            "  tt_um_silico_mul16 user_project (", (work / "test" / "tb.v").read_text()
        )
        self.assertIn("(0x01, 0x02", (work / "test" / "test.py").read_text())
        page = (work / "docs" / "info.md").read_text()
        for heading in ("## How it works", "## How to test", "## External hardware"):
            self.assertIn(heading, page)
        self.assertIn("byte bus", page)
        self.assertNotIn("—", info + page)

    def test_a_design_without_a_clock_asks_for_none(self):
        plan = layout("gates", dict(a=port("input", 4), y=port("output", 4)))
        info = (self.write(plan) / "info.yaml").read_text()
        self.assertIn("  clock_hz:     0 ", info)
        self.assertIn('  uo[3]: "y[3]"', info)

    def test_a_longer_clock_period_reaches_the_build_and_the_board(self):
        work = self.write(layout("mul16", MUL16))
        self.assertIn('"CLOCK_PERIOD": 20,', (work / "src" / "config.json").read_text())
        shutil.rmtree(work)
        work = self.write(layout("mul16", MUL16), clock_ns=40)
        self.assertEqual(
            json.loads((work / "src" / "config.json").read_text())["CLOCK_PERIOD"], 40
        )
        self.assertIn(
            f"  clock_hz:     {shuttle.CLOCK_HZ} ", (work / "info.yaml").read_text()
        )
        shutil.rmtree(work)
        work = self.write(layout("mul16", MUL16), clock_ns=250)
        self.assertIn("  clock_hz:     4000000 ", (work / "info.yaml").read_text())

    def test_a_changed_template_is_refused_by_name(self):
        path = self.template / "info.yaml"
        path.write_text(path.read_text().replace("tt_um_example", "tt_um_other"))
        with self.assertRaisesRegex(ValueError, "the top module is not where it was"):
            self.write(layout("mul16", MUL16))

    def test_tile_sizes_come_from_the_tools(self):
        (self.root / "tech" / "sky130A").mkdir(parents=True)
        (self.root / "tech" / "sky130A" / "tile_sizes.yaml").write_text(SIZES)
        sizes = shuttle.tile_sizes(self.root, "sky130A")
        self.assertEqual(list(sizes), ["1x1", "1x2", "2x2"])
        self.assertEqual(sizes["1x2"], [161.0, 225.76])
        (self.root / "tech" / "sky130A" / "tile_sizes.yaml").write_text("none\n")
        with self.assertRaisesRegex(ValueError, "tile sizes are not readable"):
            shuttle.tile_sizes(self.root, "sky130A")


class PageTest(unittest.TestCase):
    """docs/info.md for each kind of pin plan. BusPageTest checks the same rules in simulation."""

    def page(self, name, ports):
        return shuttle.describe(layout(name, ports), {})

    def test_the_worked_example_is_only_for_the_exact_crc32_ports(self):
        page = self.page("crc32", CRC32)
        self.assertIn("### One byte through `crc32`", page)
        self.assertIn("Edges 3 and 4 must be consecutive", page)
        self.assertIn("With the design that comes with the task, edges 5 to 8", page)
        self.assertIn("compare its actual output with this example", page)
        others = (
            ("crc32c", CRC32),
            ("crc32", {**CRC32, "data": port("input", 16)}),
            ("crc32", {("valid" if name == "en" else name): bits for name, bits in CRC32.items()}),
            ("crc32", {("rst_n" if name == "rst" else name): bits for name, bits in CRC32.items()}),
            ("crc32", {name: CRC32[name] for name in ("clk", "rst", "data", "en", "crc")}),
            ("mul16", MUL16),
        )
        for name, ports in others:
            with self.subTest(top=name, ports=list(ports)):
                page = self.page(name, ports)
                self.assertNotIn("One byte through", page)
                self.assertNotIn("83DCEFB7", page)
                self.assertIn("When it must act only once", page)

    def test_the_rules_follow_the_pin_plan(self):
        page = self.page("mul16", MUL16)
        self.assertIn("`addr[2]` is `uio[4]`", page)
        self.assertIn("Writes to addresses 5 to 7 are ignored.", page)
        self.assertIn("It reads 0 at addresses 5 to 7.", page)
        page = self.page("crc32", CRC32)
        self.assertIn("Writes to addresses 2 and 3 are ignored.", page)
        self.assertNotIn("It reads 0 at", page)
        source = self.page("source", dict(q=port("output", 40)))
        self.assertIn("no inputs to write", source)
        self.assertIn("No reset port was found", source)
        for absent in ("With `we` high", "must act only once", "Write each input byte"):
            self.assertNotIn(absent, source)
        gates = self.page("gates", dict(a=port("input", 32), y=port("output", 32)))
        self.assertIn("Write each input byte", gates)
        self.assertNotIn("must act only once", gates)
        direct = self.page("adder12", SMALL)
        self.assertIn("connected pin for pin", direct)
        for absent in ("`we`", "`go`", "`addr`", "byte bus"):
            self.assertNotIn(absent, direct)

    def test_the_text_keeps_to_the_plain_style(self):
        for name, ports in (("crc32", CRC32), ("mul16", MUL16), ("adder12", SMALL)):
            page = self.page(name, ports)
            for mark in (";", "\u2014", "\u2013"):
                self.assertNotIn(mark, page)
            self.assertNotRegex(page, r":(\s|$)")


class RulesTest(unittest.TestCase):
    def test_the_setup_script_fetches_the_pinned_revisions(self):
        text = (cli.ROOT / "scripts" / "setup-shuttle.sh").read_text()
        for name, rev in (shuttle.TOOLS, *shuttle.TEMPLATES.values()):
            self.assertIn(f"TinyTapeout/{name}", text)
            self.assertIn(rev, text)
        self.assertEqual(set(shuttle.CELLS), set(shuttle.TEMPLATES))

    def test_missing_tools_name_the_setup_command(self):
        with tempfile.TemporaryDirectory() as empty:
            with patch.object(shuttle, "DEPS", Path(empty)):
                for fetch in (shuttle.tools, lambda: shuttle.template("sky130A")):
                    with self.assertRaisesRegex(ValueError, "chip packages install shuttle"):
                        fetch()

    def test_bad_requests_are_refused_before_anything_runs(self):
        with self.assertRaisesRegex(ValueError, "needs a digital design"):
            shuttle.run("ota")
        with self.assertRaisesRegex(ValueError, "must start with tt_um_"):
            shuttle.run("mul16", top="multiplier")
        with self.assertRaisesRegex(ValueError, "Unknown process 'tsmc'"):
            shuttle.template("tsmc")
        with self.assertRaisesRegex(ValueError, "clock period from 1 to 1000 ns"):
            shuttle.run("mul16", clock_ns=0.5)

    def test_a_design_that_relies_on_an_initial_value_gets_no_replay(self):
        for name, module, register in (("counter", COUNTER, "q"), ("divider", DIVIDER, "d")):
            image, resolved = pinned_tools()
            with self.subTest(name=name), tempfile.TemporaryDirectory() as work:
                root = Path(work).resolve()
                (root / "task" / "design").mkdir(parents=True)
                (root / "task" / "design" / f"{name}.v").write_text(f"module {name}; endmodule\n")
                with (
                    patch.object(die, "container", surveyed(name, module)),
                    patch.object(shuttle, "template", return_value=root),
                    patch.object(shuttle, "tools", return_value=root),
                    patch.object(shuttle, "tile_sizes", return_value={"1x1": [161.0, 111.52]}),
                    patch.object(cli, "RUNS", root / "runs"), image, resolved,
                    self.assertRaisesRegex(ValueError, f"Register {register} in {name} relies on an initial value"),
                ):  # fmt: skip
                    shuttle.run(dict(name=name, dir=root / "task"), only_plan=True)
                made = {p.name for p in (root / "runs").rglob("*")}
                self.assertIn("registers.json", made)
                self.assertFalse(made & {"tb.v", "project", "test.py", "shuttle.json"})

    def test_every_count_must_be_zero_and_present(self):
        clean = {key: 0 for _, key in shuttle.CHECKS}
        self.assertTrue(all(check["ok"] for check in shuttle.judge(clean)))
        del clean["design__lvs_error__count"]
        clean["timing__hold_vio__count"] = 3
        self.assertEqual(
            [c["label"] for c in shuttle.judge(clean) if not c["ok"]],
            ["Layout against schematic", "Hold violations"],
        )

    def test_a_placement_that_ran_out_of_room_is_read_from_the_log(self):
        log = "[GPL-0301] Utilization 105.558 % exceeds\n                    100%."
        self.assertAlmostEqual(shuttle.overflow(log), 1.05558)
        self.assertIsNone(shuttle.overflow("Routing finished."))


class CommandTest(unittest.TestCase):
    def result(self, **more):
        plan = layout("mul16", MUL16)
        return dict(
            task="mul16", process="sky130A", tiles="1x1", tile_um=[161.0, 111.52],
            top="tt_um_silico_mul16", mode="bus", in_bytes=5, out_bytes=5,
            pads=plan["pads"], wrapper_checks=4000, replay_vectors=200,
            replay_passed=True, project="/x/project", log="/x/log.txt", duration_s=9.5,
        ) | more  # fmt: skip

    def test_a_design_that_does_not_fit_says_so_and_names_larger_tiles(self):
        result = self.result(
            passed=False, error="exited with status 2", needs=1.05558,
            larger=["1x2", "2x2"], checks=shuttle.judge({}),
        )  # fmt: skip
        with patch.object(shuttle, "run", return_value=result):
            status, text = command("shuttle", "mul16")
        self.assertEqual(status, 1)
        self.assertIn(
            "does not fit: it needs 106% of the room in 1x1 tiles."
            " Larger --tiles: 1x2, 2x2.",
            text,
        )
        self.assertNotIn("CHECK", text)
        self.assertNotIn("GitHub Actions", text)

    def test_a_clean_tile_lists_its_checks_and_what_comes_next(self):
        clean = {key: 0 for _, key in shuttle.CHECKS}
        result = self.result(
            tiles="1x2", passed=True, checks=shuttle.judge(clean), utilization=0.61,
            precheck=[{"name": "Magic DRC", "ok": True}, {"name": "Pin check", "ok": True}],
            precheck_passed=True, setup_slack_ns=3.4812, hold_slack_ns=0.117, clock_ns=20,
            notes=[{"label": "Maximum slew warnings", "metric": "m", "value": 531}],
        )  # fmt: skip
        with patch.object(shuttle, "run", return_value=result) as run:
            status, text = command("shuttle", "mul16", "--tiles", "1x2")
        self.assertEqual(status, 0)
        self.assertEqual(run.call_args.kwargs["tiles"], "1x2")
        self.assertEqual(run.call_args.kwargs["pdk"], "sky130A")
        self.assertIn("mul16 as tt_um_silico_mul16 on sky130A, 1x2 tiles", text)
        self.assertRegex(text, r"ui\[0\]\s+in\s+din\[0\]")
        self.assertRegex(text, r"Layout against schematic\s+0\s+pass")
        self.assertIn("The design fills 61% of the tile", text)
        self.assertRegex(text, r"TINY TAPEOUT PRECHECK\s+RESULT\nMagic DRC\s+pass")
        self.assertIn("Setup slack 3.48 ns, hold slack 0.12 ns at a 20 ns clock", text)
        self.assertIn("Notes, not failures: maximum slew warnings 531", text)
        self.assertIn("8 of 8 checks pass [9.5s]", text)
        self.assertIn("GitHub Actions", text)
        self.assertNotIn("pull-down", text)

    def test_a_failed_precheck_fails_the_command(self):
        clean = {key: 0 for _, key in shuttle.CHECKS}
        result = self.result(
            passed=False, checks=shuttle.judge(clean), precheck_passed=False,
            precheck=[{"name": "Magic DRC", "ok": True}, {"name": "Pin check", "ok": False}],
        )  # fmt: skip
        with patch.object(shuttle, "run", return_value=result):
            status, text = command("shuttle", "mul16")
        self.assertEqual(status, 1)
        self.assertRegex(text, r"Pin check\s+FAIL")
        self.assertIn("7 of 8 checks pass", text)
        self.assertNotIn("GitHub Actions", text)

    def test_the_routed_simulation_is_named_for_what_it_covers(self):
        clean = {key: 0 for _, key in shuttle.CHECKS}
        done = dict(checks=shuttle.judge(clean), precheck_passed=True, precheck=[{"name": "Pin check", "ok": True}])
        with patch.object(shuttle, "run", return_value=self.result(**done, passed=True, routed_checks=4000)):
            status, text = command("shuttle", "mul16")
        self.assertEqual(status, 0)
        self.assertIn("Routed netlist simulation: 4000 clocks match the bare design", text)
        self.assertIn("functional cell models. It does not include wire or cell delays.", text)
        with patch.object(shuttle, "run", return_value=self.result(**done, passed=False, routed_error="mismatch")):
            status, text = command("shuttle", "mul16")
        self.assertEqual(status, 1)
        self.assertIn("Routed netlist simulation: FAILS (mismatch)", text)
        self.assertIn("The routed netlist simulation did not pass. See routed.txt and the log.", text)
        self.assertIn("7 of 7 checks pass", text)
        self.assertNotIn("GitHub Actions", text)

    def test_the_routed_command_names_the_models_of_each_kit(self):
        self.assertEqual({pdk: shuttle.models(pdk) for pdk in shuttle.TEMPLATES}, {
            "sky130A": [f"/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd/verilog/{n}.v"
                        for n in ("primitives", "sky130_fd_sc_hd")],
            "gf180mcuD": [f"/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_sc_mcu7t5v0/verilog/{n}.v"
                          for n in ("primitives", "gf180mcu_fd_sc_mcu7t5v0")],
            "ihp-sg13g2": [f"/foss/pdks/ihp-sg13g2/libs.ref/sg13g2_stdcell/verilog/{n}.v"
                           for n in ("sg13g2_udp", "sg13g2_stdcell")],
        })  # fmt: skip

    def test_a_timing_miss_points_at_the_clock_option(self):
        slow = {key: 0 for _, key in shuttle.CHECKS} | {"timing__setup_vio__count": 18}
        result = self.result(
            passed=False, checks=shuttle.judge(slow), clock_ns=20, precheck_passed=True,
            precheck=[{"name": "Pin check", "ok": True}],
        )  # fmt: skip
        with patch.object(shuttle, "run", return_value=result) as run:
            status, text = command("shuttle", "mul16", "--clock", "40")
        self.assertEqual(status, 1)
        self.assertEqual(run.call_args.kwargs["clock_ns"], 40.0)
        self.assertRegex(text, r"Setup violations\s+18\s+FAIL")
        self.assertIn("6 of 7 checks pass", text)
        self.assertIn("Setup timing fails at a 20 ns clock. Try a longer period", text)

    def test_the_precheck_report_is_read_case_by_case(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "results.xml"
            path.write_text(
                '<testsuites><testsuite name="Tiny Tapeout Prechecks">'
                '<testcase name="Magic DRC" time="1.2" />'
                '<testcase name="Pin check" time="0.1"><error message="bad" /></testcase>'
                "</testsuite></testsuites>"
            )
            self.assertEqual(
                shuttle.prechecked(path),
                [{"name": "Magic DRC", "ok": True}, {"name": "Pin check", "ok": False}],
            )
            self.assertEqual(shuttle.prechecked(Path(work) / "absent.xml"), [])

    def test_a_precheck_case_passes_only_with_nothing_reported_inside(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "results.xml"
            for inside, marks in (
                ("<testcase name='a'/>", [True]),
                ("<testcase name='a'><system-out>ok</system-out></testcase>", [True]),
                ("<testcase name='a'><error/></testcase>", [False]),
                ("<testcase name='a'><failure/></testcase>", [False]),
                ("<testcase name='a'><skipped/></testcase>", [False]),
                ("<testcase name='a'/><testcase name='b'><skipped/></testcase>", [True, False]),
                ("<testcase name='a'/><error message='stopped'/>", [True, False]),
                ("<testcase name='a'", []),
                ("", []),
            ):
                path.write_text(f"<testsuites><testsuite>{inside}</testsuite></testsuites>")
                with self.subTest(inside=inside):
                    self.assertEqual([c["ok"] for c in shuttle.prechecked(path)], marks)

    def test_the_test_command_keeps_the_exit_status_of_make(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            (root / "test").mkdir()
            (root / "make").write_text('#!/bin/sh\necho "TESTS=1 PASS=1 FAIL=0 SKIP=0"\nexit $CODE\n')
            (root / "make").chmod(0o755)
            script = shuttle.TEST.replace("/work/", f"{root}/").replace("/out/", f"{root}/")
            for code in (0, 2):
                env = {"PATH": f"{root}:/usr/bin:/bin", "CODE": str(code)}
                done = subprocess.run(["/bin/bash", "-c", script], env=env, capture_output=True, check=False)
                self.assertEqual(done.returncode, code)
                self.assertTrue(shuttle.replayed((root / "test.txt").read_text()))

    def test_json_output_is_the_result(self):
        result = self.result(passed=True)
        with patch.object(shuttle, "run", return_value=result):
            status, text = command("shuttle", "mul16", "--plan", "--json")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(text)["top"], "tt_um_silico_mul16")


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class LocalSimulationTest(unittest.TestCase):
    """The shipped bench and command on the host's Icarus Verilog."""

    def simulate(self, name, ports, text, change=lambda pins: pins, vectors=50):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            (folder / "design").mkdir()
            (folder / "design" / f"{name}.v").write_text(text)
            out = folder / "result"
            out.mkdir()
            plan, top = layout(name, ports), f"tt_um_silico_{name}"
            pins = change(shuttle.wrapper(plan, top))
            with (
                patch.object(die, "container", local_container),
                patch.object(shuttle, "wrapper", return_value=pins),
            ):
                return shuttle.simulate(
                    dict(name=name, dir=folder), plan, top, out, "test", vectors=vectors
                )

    def test_a_design_with_no_output_activity_cannot_prove_the_wrapper(self):
        ports = dict(addr=port("input", 32), sel=port("output"))
        decoder = "module decode(input [31:0] addr, output sel); assign sel = addr[31:12] == 20'h40013; endmodule"
        with self.assertRaisesRegex(ValueError, "constant wiring"):
            self.simulate("decode", ports, decoder)
        wider = decoder.replace("addr[31:12] == 20'h40013", "addr[31:30] == 2'b01")
        self.assertEqual(self.simulate("decode", ports, wider)[0], 4000)

    def test_both_pin_plans_match_and_record_every_vector(self):
        mul16 = (cli.ROOT / "tasks/digital/mul16/design/mul16.v").read_text()
        for name, ports, text in (("adder12", SMALL, SMALL_V), ("mul16", MUL16, mul16)):
            with self.subTest(design=name):
                clocks, vectors, count = self.simulate(name, ports, text)
                self.assertEqual((clocks, len(vectors), count), (4000, 50, 50))
                self.assertEqual(vectors[0][:2], (0, 0))
                self.assertGreater(len({row[:2] for row in vectors}), 40)

    def test_the_recorded_vectors_exercise_the_upper_population_count_bit(self):
        source = (cli.ROOT / "tasks/digital/popcount32/design/popcount32.v").read_text()
        ports = dict(clk=port("input"), a=port("input", 32), count=port("output", 6))
        _, vectors, count = self.simulate("popcount32", ports, source, vectors=200)
        self.assertEqual(count, 200)
        values = [row[2] for row in vectors]
        self.assertIn(32, values[64:])
        self.assertIn(0, values[values.index(32) + 1:])

    def test_a_rare_flag_must_reach_the_addressed_output_byte(self):
        # A pulse on the internal reference can be missed if another byte
        # is selected on that clock. Tie the real pin low as a control.
        ports = dict(clk=port("input"), rst_n=port("input"), a=port("input", 32), count=port("output", 6))
        source = """\
module sparse(input clk, input rst_n, input [31:0] a, output reg [5:0] count);
    reg [11:0] t;
    always @(posedge clk) begin
        t <= (!rst_n || t == 1500) ? 0 : t + 1;
        count <= {t == 1499, a[4:0]};
    end
endmodule
"""
        self.assertEqual(self.simulate("sparse", ports, source)[0], 4000)
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.simulate("sparse", ports, source, lambda pins: pins.replace("dout[5]", "1'b0"))

    def test_a_forwarded_clock_cannot_starve_bus_writes_after_the_recorded_vectors(self):
        # The clock is low at each probe, high at each sample. Repeating
        # the same read leaves the input word frozen before q[0] can move.
        ports = dict(clk=port("input"), rst_n=port("input"), a=port("input", 32), q=port("output", 24))
        source = """\
module forwarded(input clk, input rst_n, input [31:0] a, output [23:0] q);
    reg [11:0] t;
    reg answer;
    always @(posedge clk) begin
        t <= !rst_n ? 0 : t + 1;
        answer <= t > 300 && a[3:0] == 4'h9;
    end
    assign q = {clk, 22'd0, answer};
endmodule
"""
        self.assertEqual(self.simulate("forwarded", ports, source, vectors=200)[0], 4000)

    def test_an_extra_root_cannot_add_vectors_or_a_result(self):
        stray = """\
module stray;
    initial begin
        repeat (50) $display("VEC 00 00 00 00 f0");
        $display("WRAPPER PASS checks=4000 known=4000");
        $finish;
    end
endmodule
"""
        clean = self.simulate("adder12", SMALL, SMALL_V)
        self.assertEqual(self.simulate("adder12", SMALL, SMALL_V + stray), clean)

    def test_a_design_held_in_reset_is_refused(self):
        with self.assertRaisesRegex(ValueError, r"\(stuck\).*rst_n is taken to reset the design at 0\."):
            self.simulate("adder12", SMALL, SMALL_V.replace("!rst_n", "rst_n"))

    def test_one_moving_bit_does_not_hide_a_reversed_reset(self):
        # The top bit has no reset and moves either way. The others have it in their data.
        text = SMALL_V.replace("if (!rst_n) y <= 12'd0;\n        else y <= {a, b} + {8'd0, b};",
                               "y <= {b[0], ({a, b[3:1]} + {7'd0, b}) & {11{rst_n}}};")  # fmt: skip
        self.assertIn("{11{rst_n}}", text)
        self.assertEqual(self.simulate("adder12", SMALL, text)[0], 4000)
        with self.assertRaisesRegex(ValueError, r"looks reversed \(reversed\).*reset the design at 0\."):
            self.simulate("adder12", SMALL, text.replace("{rst_n}", "{!rst_n}"))

    def test_a_design_that_prints_vectors_is_refused(self):
        body = 'initial $display("VEC 00 00 00 00 f0");\nendmodule'
        with self.assertRaisesRegex(ValueError, r"\(vectors\)"):
            self.simulate("adder12", SMALL, SMALL_V.replace("endmodule", body))

    def test_the_first_simulation_catches_output_that_would_prevent_routed_replay(self):
        banner = SMALL_V.replace("endmodule", 'initial $display("parameter banner");\nendmodule')
        with self.assertRaisesRegex(ValueError, "Unexpected simulator output at line 1"):
            self.simulate("adder12", SMALL, banner)
        narrow = SMALL_V.replace("endmodule", "sink8 u(.d(clk));\nendmodule\nmodule sink8(input [7:0] d); endmodule")
        with self.assertRaisesRegex(ValueError, "compiler errors and warnings"):
            self.simulate("adder12", SMALL, narrow)

    def test_wrong_wiring_and_wrong_directions_are_refused(self):
        for old, new, reason in (
            ("design_out[1], design_out[0]", "design_out[0], design_out[1]", "mismatch"),
            ("8'b11110000", "8'b01110000", "mismatch"),
            # The bare design has no opinion on an input pin, but the pin plan does.
            ("8'b11110000", "8'b11110001", "mismatch"),
            ("8'b11110000", "8'bz1110000", "mismatch"),
            ("\nendmodule", "\n    assign uio_in[7] = 1'b1;\nendmodule", "mismatch"),
            ("\nendmodule", "\n    assign ena = 1'b0;\n    assign clk = 1'b1;\nendmodule", "mismatch"),
        ):
            expected = rf"\({reason}\)"
            if old == "\nendmodule":  # An extra driver can cause an input coercion warning.
                expected += "|compiler errors and warnings"
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, expected):
                self.simulate("adder12", SMALL, SMALL_V, lambda pins: pins.replace(old, new))


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class BusPageTest(unittest.TestCase):
    """What docs/info.md says about the byte bus, on the generated wrapper."""

    RESET = [(0, 0, 0, 0, 0)] * 2

    def drive(self, name, ports, source, edges):
        """dout after each rising edge. An edge is rst_n, we, go, addr, din, on the pins that the page names."""
        plan, top = layout(name, ports), f"tt_um_silico_{name}"
        page = shuttle.describe(plan, {})
        self.assertIn("`din[7:0]` is `ui[7:0]` and `dout[7:0]` is `uo[7:0]`", page)
        pin = {signal: int(bit) for signal, bit in re.findall(r"`(we|go|addr\[\d\])` is `uio\[(\d)\]`", page)}
        self.assertEqual(len(pin), 2 + plan["address_bits"])
        rows = []
        for rst_n, we, go, addr, din in edges:
            uio = we << pin["we"] | go << pin["go"]
            uio |= sum((addr >> i & 1) << pin[f"addr[{i}]"] for i in range(plan["address_bits"]))
            rows.append(f"{rst_n << 16 | uio << 8 | din:05x}\n")
        bench = f"""\
`timescale 1ns/1ps
module tb;
    reg [16:0] rows [0:{len(rows) - 1}];
    reg pin_clk = 0, pin_rst_n = 0;
    reg [7:0] pin_ui_in = 0, pin_uio_in = 0;
    integer i;
{shuttle.harness(top)}
    initial begin
        $readmemh("edges.hex", rows);
        for (i = 0; i < {len(rows)}; i = i + 1) begin
            {{pin_rst_n, pin_uio_in, pin_ui_in}} = rows[i];
            #5 pin_clk = 1;
            #5 $display("%h", uo_out);
            pin_clk = 0;
        end
        $finish(0);
    end
endmodule
"""
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            files = {"tb.v": bench, "project.v": shuttle.wrapper(plan, top), "design.v": source}
            for file, text in {**files, "edges.hex": "".join(rows)}.items():
                (folder / file).write_text(text)
            for step in (["iverilog", "-g2012", "-s", "tb", "-o", "sim", *files], ["vvp", "-n", "sim"]):
                done = subprocess.run(step, cwd=folder, capture_output=True, text=True, timeout=120, check=False)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        seen = done.stdout.split()
        self.assertEqual(len(seen), len(rows))
        return seen

    def crc32(self, edges):
        return self.drive("crc32", CRC32, (cli.ROOT / "tasks/digital/crc32/design/crc32.v").read_text(), edges)

    def steps(self):
        """The rows of the printed table as a function of the byte."""
        page = shuttle.describe(layout("crc32", CRC32), {})
        rows = re.findall(r"^\| (\d) \| ([01]) \| ([01]) \| (\d) \| `([^`]+)` \|", page, re.M)
        self.assertEqual([row[0] for row in rows], [str(n) for n in range(1, 9)])
        din = {
            "0": lambda byte: 0,
            "(2 * byte + 1) % 256": lambda byte: (2 * byte + 1) % 256,
            "byte // 128": lambda byte: byte // 128,
        }
        return lambda byte: [(1, int(we), int(go), int(addr), din[text](byte)) for _, we, go, addr, text in rows]

    @staticmethod
    def word(seen):
        """Four bytes of dout, lowest first, as a number. Unknown bits do not convert."""
        return int("".join(reversed(seen)), 16)

    def test_the_printed_steps_give_the_crc_of_every_byte(self):
        steps = self.steps()
        page = shuttle.describe(layout("crc32", CRC32), {})
        said = re.search(r"Byte 0x(\w\w) needs `din` 0x(\w\w) on edge 1 and 0x(\w\w) on edge 2", page)
        byte, low, high = (int(value, 16) for value in said.groups())
        self.assertEqual([row[4] for row in steps(byte)[:2]], [low, high])
        seen = self.crc32([edge for value in range(256) for edge in self.RESET + steps(value)])
        answers = [seen[start + 6 : start + 10] for start in range(0, len(seen), 10)]
        self.assertEqual([self.word(answer) for answer in answers], [binascii.crc32(bytes([n])) for n in range(256)])
        read = re.search(r"read (\w\w), (\w\w), (\w\w) and (\w\w), which is 0x(\w{8})", page).groups()
        self.assertEqual([value.upper() for value in answers[byte]], list(read[:4]))
        self.assertEqual(self.word(answers[byte]), int(read[4], 16))

    def test_a_message_continues_without_a_reset_and_restarts_with_one(self):
        steps, message = self.steps(), b"123456789"
        # Read after every byte, then only after the last one.
        seen = self.crc32(self.RESET + [edge for byte in message for edge in steps(byte)])
        for count in range(1, len(message) + 1):
            answer = seen[2 + 8 * count - 4 : 2 + 8 * count]
            self.assertEqual(self.word(answer), binascii.crc32(message[:count]))
        for message in (b"123456789", bytes(range(255, -1, -1))):
            edges = steps(0x5A) + self.RESET + [edge for byte in message for edge in steps(byte)[:4]] + steps(0)[4:]
            self.assertEqual(self.word(self.crc32(self.RESET + edges)[-4:]), binascii.crc32(message))

    def test_an_enable_left_high_takes_the_byte_on_every_clock(self):
        # The page used to say write, go, wait, then read. That is not the CRC of one byte.
        write = self.steps()(0x31)[:2]
        read = [(1, 0, 0, addr, 0) for addr in range(4)]
        seen = self.crc32(self.RESET + write + [(1, 0, 1, 0, 0), (1, 0, 0, 0, 0)] + read)
        # Each byte read belongs to a message that is one byte longer.
        running = [binascii.crc32(b"1" * count) for count in range(1, 5)]
        self.assertEqual([int(value, 16) for value in seen[-4:]], [crc >> 8 * i & 255 for i, crc in enumerate(running)])
        self.assertEqual(self.word(seen[-4:]), 0xDB6B15B7)
        self.assertEqual(binascii.crc32(b"1"), 0x83DCEFB7)

    def test_the_general_rules_hold_on_the_wrapper(self):
        # The design returns its input at once, with a free-running count in the top byte.
        ports = dict(clk=port("input"), a=port("input", 24), q=port("output", 40))
        source = """\
module echo(input clk, input [23:0] a, output [39:0] q);
    reg [7:0] count = 0;
    always @(posedge clk) count <= count + 1;
    assign q = {count, 8'hEE, a};
endmodule
"""
        def write(addr, din, go=0):
            return (1, 1, go, addr, din)

        def read(addr):
            return (1, 0, 0, addr, 0)

        go = (1, 0, 1, 0, 0)
        steps = [
            *((edge, None) for edge in self.RESET),
            (write(0, 0x11), None), (write(1, 0x22), None), (write(2, 0x33), None),
            # Stored bytes wait for go.
            (read(0), "00"), (read(2), "00"),
            # go passes on all of them. The byte written on the same edge waits.
            (write(0, 0x44, go=1), None),
            (read(0), "11"), (read(1), "22"), (read(2), "33"),
            (go, None), (read(0), "44"), (read(1), "22"),
            # Writes past the inputs are ignored and reads past the outputs give 0.
            *((write(addr, 0xFF), None) for addr in range(3, 8)),
            (go, None), (read(0), "44"), (read(1), "22"), (read(2), "33"), (read(3), "ee"),
            *((read(addr), "00") for addr in range(5, 8)),
            # Reset clears the bytes at the design and the stored ones, and wins over we and go.
            (write(1, 0x55), None), ((0, 1, 1, 0, 0x66), None), (read(0), "00"), (read(2), "00"),
            (go, None), (read(0), "00"), (read(1), "00"), (read(2), "00"),
        ]  # fmt: skip
        seen = self.drive("echo", ports, source, [edge for edge, _ in steps])
        for index, (value, (edge, expected)) in enumerate(zip(seen, steps)):
            if expected is not None:
                self.assertEqual(value, expected, f"edge {index} {edge}")
        # A read takes no snapshot, so the count moves between two reads.
        first, second = (int(value, 16) for value in self.drive("echo", ports, source, self.RESET + [read(4)] * 2)[-2:])
        self.assertEqual(second, first + 1)


@unittest.skipUnless(shutil.which("iverilog") and shutil.which("vvp"), "needs Icarus Verilog")
class RunTest(unittest.TestCase):
    """The whole step with the real simulation and stand-ins for the other tools."""

    def test_what_the_tools_add_during_a_build_is_not_a_change(self):
        def adds(out):
            for name in ("src/config_merged.json", "runs/silico/resolved.json", "test/results.xml"):
                (out / "project" / name).parent.mkdir(parents=True, exist_ok=True)
                (out / "project" / name).write_text("{}")

        result = self.run_tile(during=adds)
        self.assertTrue(result["passed"], result.get("error"))

    def test_the_reports_of_a_passing_tile_outlive_its_step_folders(self):
        def adds(out):
            run = out / "project" / "runs" / "silico"
            for name in (
                "62-magic-drc/reports/drc.magic.rpt", "66-netgen-lvs/reports/lvs.netgen.rpt",
                "72-misc-reportmanufacturability/manufacturability.rpt",
                "55-openroad-stapostpnr/summary.rpt", "55-openroad-stapostpnr/nom_tt/checks.rpt",
            ):  # fmt: skip
                (run / name).parent.mkdir(parents=True, exist_ok=True)
                (run / name).write_text(name)

        result = self.run_tile(during=adds)
        self.assertTrue(result["passed"], result.get("error"))
        out = Path(result["project"]).parent
        self.assertEqual(result["reports"], str(out / "reports"))
        self.assertEqual({p.name for p in (out / "reports").iterdir()}, {
            "drc.magic.rpt", "lvs.netgen.rpt", "manufacturability.rpt", "timing-summary.rpt", "timing-nom_tt.rpt",
        })  # fmt: skip
        self.assertFalse((out / "project" / "runs").exists())
        self.assertEqual(json.loads((out / "shuttle.json").read_text()), result)
        # A failed build keeps the step folders themselves.
        self.live.write_text(SMALL_V)
        result = self.run_tile(during=adds, precheck="exited with status 1")
        self.assertNotIn("reports", result)
        self.assertTrue((Path(result["project"]).parent / "runs" / "silico" / "66-netgen-lvs").is_dir())

    PASS = "** TESTS=1 PASS=1 FAIL=0 SKIP=0 **\n"
    CLEAN = "<testsuites><testsuite><testcase name='Magic DRC'/></testsuite></testsuites>"

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.task = small_task(self.root / "tasks")
        self.live = self.task["dir"] / "design" / "adder12.v"
        self.template = fake_template(self.root)

    def run_tile(self, layout=None, report=CLEAN, metrics=None, during=lambda out: None, test=None, said=PASS, precheck=None, netlist=None, routed=kit_container, **options):
        top = "tt_um_silico_adder12"
        self.folders, self.steps = set(), []
        image, resolved = pinned_tools()

        def tools(task, out, name, script, timeout, *, mounts=(), **_):
            self.folders.add(task["dir"])
            self.steps.append(name.rsplit("-", 3)[0])
            if "-sim-" in name:
                failed = local_container(task, out, name, script, timeout)
                self.live.write_text(SMALL_V.replace("} + {", "} - {"))
                return failed
            if "-test-" in name:
                if said is not None:
                    (out / "test.txt").write_text(said)
                return test
            if "-precheck-" in name:
                (out / "precheck").mkdir()
                (out / "precheck" / "results.xml").write_text(report)
                return precheck
            if "-routed-" in name:
                return routed(task, out, name, script, timeout)
            work = mounts[0][0]
            (work / "final" / "gds").mkdir(parents=True)
            clean = {key: 0 for _, key in shuttle.CHECKS}
            (work / "final" / "metrics.json").write_text(json.dumps(clean if metrics is None else metrics))
            if layout != b"":
                (work / "final" / "gds" / f"{top}.gds").write_bytes(gds(top) if layout is None else layout)
            if netlist != "":
                (work / "final" / "nl").mkdir()
                (work / "final" / "nl" / f"{top}.nl.v").write_text(netlist or routed_netlist(top))
            during(out)
            return None

        with (
            patch.object(die, "container", tools),
            patch.object(die, "read_ports", return_value=SMALL),
            patch.object(die, "gate_reference", return_value=self.live.read_text().replace("module adder12", "module __silico_power_on")),
            patch.object(die, "read_clocks", return_value=Counter({("input", "clk"): 12})),
            image, resolved,
            patch.object(shuttle, "template", return_value=self.template),
            patch.object(shuttle, "tools", return_value=self.root),
            patch.object(shuttle, "tile_sizes", return_value={"1x1": [161.0, 111.52]}),
            patch.object(cli, "RUNS", self.root / "runs"),
        ):
            result = shuttle.run(self.task, **options)
        json.dumps(result, allow_nan=False)
        return result

    def test_the_project_holds_the_design_that_was_simulated(self):
        before = dict(self.task)
        for options in ({}, {"only_plan": True}):
            self.live.write_text(SMALL_V)
            result = self.run_tile(**options)
            self.assertTrue(result["passed"], result.get("error"))
            self.assertNotEqual(self.live.read_text(), SMALL_V)
            project = Path(result["project"])
            self.assertEqual((project / "src" / "adder12.v").read_text(), SMALL_V)
            self.assertEqual(self.folders, {project.parent / "source"})
            self.assertEqual(list(result["sources"]), ["adder12.v"])
            self.assertEqual(result["mode"], "direct")
            self.assertNotIn("bus_guide", result)
            self.assertEqual(result["source_sha256"], die.fingerprint(result["sources"]))
            self.assertEqual((result["clock"], result["reset"]), ("clk", "rst_n"))
            self.assertIs(result["function_checked"], False)
            self.assertIn(die.SCOPE, shuttle.report(result))
            self.assertEqual((result["silico"], result["image_id"]), (cli.VERSION, IMAGE_ID))
            self.assertEqual((result["reset_active_low"], result["registers"], result["outputs_moved"]), (True, 12, 11))
            self.assertEqual(result["outputs_still"], ["y[0]"])  # b + b is even
            text = "\n".join(shuttle.report(result))
            self.assertIn("Reset: rst_n, taken as active low from its name", text)
            self.assertIn(IMAGE_ID, text)
            self.assertIn("`rst_n` is taken as active low", (project / "docs" / "info.md").read_text())
            self.assertEqual(set(result["generated"]), {
                "project.v", "tb.v", "tb.txt", "test.txt", "project/src/project.v", "project/src/config.json",
                "project/info.yaml", "project/docs/info.md",
                "project/test/Makefile", "project/test/tb.v", "project/test/test.py",
            } | (set() if options else {"build.json"}))  # fmt: skip
            for name, mark in result["generated"].items():
                self.assertEqual(die.digest(project.parent / name), mark)
        self.assertEqual(self.task, before)

    def test_the_routed_cells_answer_the_same_bench_as_the_wrapper(self):
        for pdk in shuttle.TEMPLATES:
            with self.subTest(pdk=pdk):
                self.live.write_text(SMALL_V)
                result = self.run_tile(pdk=pdk)
                self.assertTrue(result["passed"], result.get("routed_error"))
                self.assertEqual(result["routed_checks"], 4000)
                self.assertNotIn("routed_error", result)
                self.assertEqual(self.steps[-1], "chip-shuttle-routed")
                out = Path(result["project"]).parent
                self.assertEqual((out / "routed.txt").read_bytes(), (out / "tb.txt").read_bytes())
                self.assertNotIn("routed.txt", result["generated"])
                self.assertIn("Routed netlist simulation: 4000 clocks match", "\n".join(shuttle.report(result)))

    def refused(self, reason, **options):
        self.live.write_text(SMALL_V)
        result = self.run_tile(**options)
        self.assertFalse(result["passed"])
        self.assertRegex(result["routed_error"], reason)
        self.assertNotIn("routed_checks", result)
        # What was measured before stays in the result.
        self.assertTrue(result["precheck_passed"] and result["replay_passed"] and result["gds_sha256"])
        self.assertEqual([c["value"] for c in result["checks"]], [0] * len(shuttle.CHECKS))
        self.assertEqual(json.loads((Path(result["project"]).parent / "shuttle.json").read_text()), result)
        return result

    def test_a_routed_netlist_that_differs_or_does_not_compile_is_refused(self):
        good = routed_netlist("tt_um_silico_adder12")
        for text, reason in (
            (good.replace("} + {", "} - {"), "^mismatch$"),
            (good.replace(".d(d)", ".d({d[11:1], 1'bx})"), "^(unknown|mismatch)"),
            (good.replace("toy_dff", "missing_cell"), "^The routed circuit could not be compiled"),
            (good + SMALL_V, "^The routed circuit could not be compiled"),
            ("", "^no routed netlist$"),
        ):  # fmt: skip
            with self.subTest(reason=reason):
                self.assertNotEqual(text, good)
                result = self.refused(reason, netlist=text)
                self.assertNotIn("error", result)

    def test_only_a_fresh_and_identical_routed_transcript_passes(self):
        def says(change, status=None):
            def tool(task, out, *_):
                self.assertFalse((out / "routed.txt").exists())
                said = change((out / "tb.txt").read_text())
                if said is not None:
                    (out / "routed.txt").write_text(said)
                return status
            return tool

        def leaves(out):
            (out / "routed.txt").write_bytes((out / "tb.txt").read_bytes())

        self.refused("already exists", during=leaves, routed=says(lambda text: text))
        self.assertTrue(self.run_tile(routed=says(lambda text: text))["passed"])
        vector = re.compile(r"^VEC .*\n", re.M)
        key = re.compile(r"key=\w+")
        moved = re.compile(r"moved=[01]+")
        for name, change, status, reason in (
            ("missing", lambda text: None, None, "^incomplete$"),
            ("empty", lambda text: "", None, "^incomplete$"),
            ("other key", lambda text: key.sub("key=0", text), None, "^incomplete$"),
            ("short", lambda text: text.replace("checks=4000", "checks=3999"), None, "^incomplete$"),
            ("unknown", lambda text: text.replace("known=4000", "known=3999"), None, "^incomplete$"),
            ("twice", lambda text: text + text, None, "^conflicting$"),
            ("both", lambda text: "MISMATCH at 1: pads 00, design 01\n" + text, None, "^conflicting$"),
            ("lost vector", lambda text: vector.sub("", text, count=1), None, "differs from tb.txt"),
            ("other motion", lambda text: moved.sub("moved=1", text), None, "differs from tb.txt"),
            ("extra line", lambda text: text + "note\n", None, "extra output at line"),
            ("status", lambda text: text, "exited with status 1", "^exited with status 1$"),
            ("time", lambda text: text, "timed out", "^timed out$"),
            ("mismatch before timeout", lambda text: "MISMATCH at 11: pads 00, design 01\n", "timed out", "^mismatch$"),
        ):  # fmt: skip
            with self.subTest(name=name):
                self.refused(reason, routed=says(change, status))

    def test_files_changed_during_the_routed_check_do_not_pass(self):
        for name in ("tb.v", "tb.txt", "source/design/adder12.v", "final/nl/tt_um_silico_adder12.nl.v"):
            with self.subTest(name=name):
                def changes(task, out, *rest):
                    failed = kit_container(task, out, *rest)
                    (out / name).write_text("changed\n")
                    return failed

                self.live.write_text(SMALL_V)
                result = self.run_tile(routed=changes)
                self.assertEqual((result["passed"], result["error"]), (False, die.CHANGED))
                self.assertNotIn("routed_checks", result)

    def test_the_routed_check_runs_only_after_everything_else_passed(self):
        slow = {key: 0 for _, key in shuttle.CHECKS} | {"timing__setup_vio__count": 1}
        for options in (
            dict(only_plan=True), dict(layout=b""), dict(metrics=slow), dict(said=""),
            dict(precheck="exited with status 1"),
        ):  # fmt: skip
            with self.subTest(options=options):
                self.live.write_text(SMALL_V)
                result = self.run_tile(**options)
                self.assertNotIn("chip-shuttle-routed", self.steps)
                self.assertFalse({"routed_checks", "routed_error"} & set(result))
                self.assertNotIn("Routed netlist", "\n".join(shuttle.report(result)))

    def test_a_tile_without_a_finished_layout_does_not_reach_the_precheck(self):
        for layout, reason in ((b"", "no final layout"), (b"x", "not a complete GDS")):
            with self.subTest(layout=layout):
                result = self.run_tile(layout=layout)
                self.assertFalse(result["passed"])
                self.assertIn(reason, result["error"])
                self.assertNotIn("precheck", result)

    def test_a_skipped_check_a_failed_step_or_an_odd_count_does_not_pass(self):
        skipped = self.CLEAN.replace("/></t", "><skipped/></testcase></t")
        clean = {key: 0 for _, key in shuttle.CHECKS}
        for name, options in dict(
            skipped=dict(report=skipped), empty=dict(report="<testsuites/>"),
            precheck_status=dict(precheck="exited with status 1"),
            test_status=dict(test="exited with status 2"),
            false=dict(metrics=dict.fromkeys(clean, False)), listed=dict(metrics=[]),
        ).items():  # fmt: skip
            with self.subTest(name=name):
                result = self.run_tile(**options)
                self.assertFalse(result["passed"])
                shuttle.report(result)

    def test_a_build_that_lost_a_pin_transcript_does_not_pass(self):
        for name in ("tb.txt", "test.txt"):
            with self.subTest(name=name):
                result = self.run_tile(during=lambda out: (out / name).unlink())
                self.assertEqual((result["passed"], result["error"]), (False, die.CHANGED))

    def test_a_replay_that_failed_or_never_reported_is_a_failure_and_not_a_change(self):
        failing = self.PASS.replace("PASS=1 FAIL=0", "PASS=0 FAIL=1")
        self.assertNotEqual(failing, self.PASS)
        for said, test in ((failing, "exited with status 2"), (None, "timed out"), (None, None)):
            for options in ({}, {"only_plan": True}):
                with self.subTest(said=said, test=test, options=options):
                    self.live.write_text(SMALL_V)
                    result = self.run_tile(said=said, test=test, **options)
                    self.assertEqual((result["passed"], result["replay_passed"]), (False, False))
                    self.assertNotIn("error", result)
                    self.assertEqual("test.txt" in result["generated"], said is not None)

    def test_a_build_that_changed_its_own_sources_does_not_pass(self):
        for name in (
            "source/design/adder12.v", "project/src/adder12.v", "project/src/project.v",
            "project/test/test.py", "project/test/tb.v", "project/test/Makefile",
            "project/src/config.json", "project/info.yaml", "project/docs/info.md", "build.json",
            "tb.txt", "test.txt",
        ):  # fmt: skip
            with self.subTest(name=name):
                result = self.run_tile(during=lambda out: (out / name).write_text("module x; endmodule\n"))
                self.assertFalse(result["passed"])
                self.assertEqual(result["error"], die.CHANGED)


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class SimulationTest(unittest.TestCase):
    """The wrapper against the bare design in Icarus Verilog. No template is needed."""

    def test_both_pin_plans_match_the_bare_design_and_record_their_pins(self):
        for name, mode in (("mul16", "bus"), ("popcount32", "bus")):
            with self.subTest(task=name), tempfile.TemporaryDirectory() as work:
                out = Path(work).resolve()
                task = cli.load_task(name)
                plan = die.plan(
                    die.interface(name, die.read_ports(task, out, "test")),
                    shuttle.PINS,
                )
                plan["gate_reference"] = die.gate_reference(out)
                self.assertEqual(plan["mode"], mode)
                clocks, vectors, recorded = shuttle.simulate(
                    task, plan, f"tt_um_silico_{name}", out, "test", vectors=50
                )
                self.assertEqual((clocks, recorded), (4000, 50))
                self.assertGreater(len(vectors), 25)
                self.assertTrue(all(len(row) == 5 for row in vectors))

    def test_one_pin_for_each_bit_matches_the_bare_design(self):
        with tempfile.TemporaryDirectory() as work:
            task, out = small_task(work), Path(work).resolve()
            ports = die.read_ports(task, out, "test")
            self.assertEqual(set(ports), set(SMALL))
            plan = die.plan(die.interface("adder12", ports), shuttle.PINS)
            self.assertEqual(plan["mode"], "direct")
            clocks, vectors, _ = shuttle.simulate(
                task, plan, "tt_um_silico_adder12", out, "test", vectors=50
            )
            self.assertEqual(clocks, 4000)
            # The upper four two-way pins carry y[11:8], so they are always driven.
            self.assertTrue(vectors and all(row[4] == 0xF0 for row in vectors))
            self.assertGreater(len({row[2] for row in vectors}), 10)


@unittest.skipUnless(
    os.getenv("TEST_SHUTTLE") == "1",
    "builds a tile with Tiny Tapeout's tools, about 10 minutes",
)
class BuildTest(unittest.TestCase):
    def test_a_one_tile_build_of_the_multiplier_reports_that_it_does_not_fit(self):
        status, text = command("shuttle", "mul16", "--json")
        result = json.loads(text)
        self.assertEqual(status, 1)
        self.assertTrue(result["replay_passed"])
        self.assertGreater(result["needs"], 1)
        self.assertIn("1x2", result["larger"])

    def test_a_tile_with_one_pin_for_each_bit_is_clean(self):
        with tempfile.TemporaryDirectory() as work:
            result = shuttle.run(small_task(work))
        self.addCleanup(shutil.rmtree, cli.RUNS / "adder12", True)
        self.assertTrue(result["passed"], result.get("error"))
        self.assertEqual(result["mode"], "direct")
        self.assertTrue(result["replay_passed"])
        self.assertTrue(result["precheck_passed"])
        info = (Path(result["project"]) / "info.yaml").read_text()
        self.assertIn('  ui[0]: "a[0]"', info)
        self.assertIn('  uio[7]: "y[11]"', info)

    def test_the_popcount_tile_is_clean(self):
        status, text = command("shuttle", "popcount32", "--json")
        result = json.loads(text)
        self.assertEqual(status, 0, result.get("error"))
        self.assertEqual((result["mode"], result["bus_guide"]), ("bus", 1))
        self.assertTrue(result["replay_passed"])
        self.assertEqual(
            [c["value"] for c in result["checks"]], [0] * len(shuttle.CHECKS)
        )
        self.assertTrue(result["precheck_passed"])
        self.assertGreater(len(result["precheck"]), 10)
        self.assertEqual(len(result["gds_sha256"]), 64)
        self.assertTrue(Path(result["gds"]).is_file())
        project = Path(result["project"])
        self.assertFalse((project / "runs").exists())
        self.assertFalse((project / "src" / "config_merged.json").exists())


if __name__ == "__main__":
    unittest.main()
