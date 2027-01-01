"""Pin example checks. These tests run without Docker or a process kit."""

import hashlib
import importlib.util
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from harness import die, shuttle

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("replay", ROOT / "scripts/replay_handoff.py")
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)
pins = replay.sibling("pin_examples")
IMAGE = "sha256:" + "1" * 64
SHA = "8" * 64


def design(task):
    return (ROOT / "tasks/digital" / task / "design" / f"{task}.v").read_bytes()


def plan(kind, task):
    # Exercise Silicø's own pin allocation against the independently specified wiring.
    def port(n, direction="input"):
        return dict(direction=direction, bits=list(range(2, n + 2)))

    ports = {
        "crc32": dict(clk=port(1), rst=port(1), en=port(1), data=port(8), crc=port(32, "output")),
        "mul16": dict(clk=port(1), rst=port(1), in_valid=port(1), a=port(16), b=port(16),
                      out_valid=port(1, "output"), p=port(32, "output")),
        "popcount32": dict(clk=port(1), a=port(32), count=port(6, "output")),
    }
    slot = shuttle.PINS if kind == "shuttle" else dict(name="test", input=4, bidir=38)
    return die.plan(die.interface(task, ports[task]), slot)


def example(kind="shuttle", task="crc32", process="sky130A"):
    found = dict(kind=kind, task=task, process=process, image_id=IMAGE, sha256=SHA,
                 top="tt_um_silico_" + task if kind == "shuttle" else "chip_top")
    record = plan(kind, task)
    record["sources"] = {task + ".v": hashlib.sha256(design(task)).hexdigest()}
    return found, record


def trace(values, controls, *, missed=None, high=None, low=None):
    """Make clean output plus one known wrong bit per control."""
    rows = []
    for fault in range(controls + 1):
        n = len(values) if not fault else 256
        for i in range(n):
            old, new = values[max(0, i - 1)][0], values[i][0]
            changed = int(fault != 0 and fault != missed and i == 10)
            if fault == low:
                old ^= changed
                changed = 0
            edge, held = (new, new ^ changed) if fault == high else (new ^ changed, new)
            rows.append(f"{old:08b}{edge:08b}{held:08b}" + "0" * 6)
        rows.append(f"COMPLETE {fault} {n}")
    return ("\n".join(rows) + "\n").encode()


# A plain chip_top around Silicø's own chip_core. The pads are simple behavioral models, not the
# kit's cells: an output driver, a weak pull and an input buffer that reads 0 when disabled.
DIE = """`timescale 1ns/1ps
`default_nettype wire
module chip_top(inout clk_PAD, inout rst_n_PAD, inout [3:0] analog_PAD,
                inout [3:0] input_PAD, inout [37:0] bidir_PAD);
  wire [3:0] ipu, ipd;
  wire [37:0] out, oe, cs, sl, ie, pu, pd;
  wire [37:0] seen = bidir_PAD & ie;
  chip_core core(.clk(clk_PAD), .rst_n(rst_n_PAD), .input_in(input_PAD), .input_pu(ipu), .input_pd(ipd),
    .bidir_in(seen), .bidir_out(out), .bidir_oe(oe), .bidir_cs(cs), .bidir_sl(sl), .bidir_ie(ie),
    .bidir_pu(pu), .bidir_pd(pd), .analog());
  genvar i;
  for (i=0; i<38; i=i+1) begin
    assign bidir_PAD[i] = oe[i] ? out[i] : 1'bz;
    assign (weak0, weak1) bidir_PAD[i] = (pu[i] == pd[i]) ? 1'bz : pu[i];
  end
  gf180mcu_ws_ip__marker marker ();
  gf180mcu_ws_ip__project_id project_id ();
  gf180mcu_ws_ip__qrcode_id qrcode_id ();
  gf180mcu_ws_ip__shuttle_id shuttle_id ();
endmodule
"""
ICARUS = shutil.which("iverilog") and shutil.which("vvp")


def edit(text, old, new):
    if text.count(old) != 1:
        raise AssertionError(f"Expected one {old!r}, found {text.count(old)}")
    return text.replace(old, new)


class Rtl:
    """The pin bench on a design's source and wrapper, with an optional fault in either."""

    def __init__(self, kind, task):
        self.kind, self.task = kind, task
        self.net = DIE.encode() if kind == "die" else b""
        self.trial = pins.Trial(kind, task, self.net)
        layout = plan(kind, task)
        self.wrapper = die.wrapper(layout) if kind == "die" else shuttle.wrapper(layout, "tt_um_silico_" + task)
        self.core = design(task).decode()

    def simulate(self, *, wrapper=None, core=None, chip=DIE, clocks=None, controls=0, bench=None):
        """The bench's output. A short run is enough for a fault that shows early."""
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            files = {"in.hex": self.trial.inputs["tmp/in.hex"].decode(),
                     "observe.v": edit(bench or self.trial.inputs["tmp/observe.v"].decode(), "/tmp/in.hex", "in.hex"),
                     "wrapper.v": wrapper or self.wrapper, "core.v": core or self.core}
            if self.kind == "die":
                files["chip.v"] = chip
            for name, text in files.items():
                (root / name).write_text(text, encoding="utf-8")
            sources = [name for name in files if name.endswith(".v")]
            build = subprocess.run(["iverilog", "-g2012", "-s", "observe", "-o", "sim", *sources],
                                   cwd=root, capture_output=True, timeout=30)
            if build.returncode or build.stderr:
                raise AssertionError(build.stderr.decode())
            said = b""
            for fault in range(controls + 1):
                n = 256 if fault else clocks or self.trial.clocks
                step = subprocess.run(["vvp", "-i", "-N", "sim", f"+n={n}", f"+fault={fault}"],
                                      cwd=root, capture_output=True, timeout=60)
                if step.returncode or step.stderr:
                    raise AssertionError(step.stderr.decode())
                said += step.stdout
        return said


class ExampleTest(unittest.TestCase):
    def test_require_the_exact_examples_and_pads(self):
        for kind, task, process in pins.SUPPORTED:
            with self.subTest(kind=kind, task=task, process=process):
                found, original = example(kind, task, process)
                pins.check_example(found, original)
                pads = original["pads"]
                changed = [{**pads[0], "signal": "wrong"}, *pads[1:]]
                for diff in ({"sources": {}}, {"sources": {task + ".v": SHA}},
                             {"sources": {**original["sources"], "more.v": SHA}}, {"mode": ""},
                             {"pads": changed}, {"pads": pads[:-1]}, {"pads": [*pads, pads[0]]}):
                    with self.assertRaises(ValueError):
                        pins.check_example(found, {**original, **diff})
                for field in ("process", "kind", "task", "top"):
                    with self.assertRaises(ValueError):
                        pins.check_example({**found, field: "other"}, original)

    def test_known_answers_and_schedules(self):
        # The CRC example works through the bus, without reading the package's recorded answers.
        crc = pins.Trial("shuttle", "crc32", b"")
        self.assertEqual(crc.coverage["single_byte_messages"], 256)
        self.assertEqual(bytes(v for v, m in crc.values[14:18]), bytes.fromhex("26 39 f4 cb"))
        i = 18 + 10 * 0x31
        self.assertEqual(bytes(v for v, m in crc.values[i+6:i+10]), bytes.fromhex("b7 ef dc 83"))
        self.assertEqual(crc.values[1], (0, 255))
        mul = pins.Trial("shuttle", "mul16", b"")
        self.assertEqual(mul.coverage["distinct_scripted_pairs"], 4772)
        # All 32 product bits, not just valid, must be checked within the control window.
        first = mul.values[10:15]
        self.assertEqual([m for _, m in first], [255] * 5)
        self.assertEqual(int.from_bytes(bytes(v for v, _ in first), "little"), 2 * 65535**2 + 1)
        self.assertEqual(mul.values[1], (0, 1))  # valid is already defined
        self.assertTrue(pins.differs("xxxxxxx1", mul.values[1]))
        self.assertFalse(pins.differs("xxxxxxx0", mul.values[1]))
        for kind in ("shuttle", "die"):
            values, coverage = pins.oracle(kind, "popcount32", pins.patterns(kind, "popcount32"))
            self.assertEqual(coverage["counts_seen"], 33)
            self.assertEqual(values[0][1], 63 if kind == "die" else 0)

    def test_the_die_adapter_ignores_only_pinless_labels(self):
        labels = ["marker", "project_id", "qrcode_id", "shuttle_id"]
        net = "".join(f"gf180mcu_ws_ip__{x} {x} ();\n" for x in labels).encode()
        for task in ("mul16", "popcount32"):
            bench = pins.bench("die", task, net)
            self.assertIn(b"chip_top dut", bench)
            self.assertNotIn(b"__LOW__", bench)
            self.assertNotIn(b"__SPARES__", bench)
            for changed in (net.replace(b"()", b"(x)", 1), net + b"gf180mcu_ws_ip__foo", b""):
                with self.assertRaises(ValueError):
                    pins.bench("die", task, changed)

    def test_before_after_high_phase_and_spares_are_all_checked(self):
        values = [(0, 255)] * 300
        controls = ["wiring"]
        ok = trace(values, 1)
        self.assertEqual(pins.judge(ok, values, controls)["wiring"]["clock"], 11)
        for label in (pins.HIGH_CONTROL, pins.LOW_CONTROL):
            with self.assertRaisesRegex(ValueError, "Wrong phase"):
                pins.judge(ok, values, [label])
        # Flip a bit before the edge, after the edge, while held or on a spare pad.
        for bit in (0, 7, 10, 23, 24, 25, 26, 27, 28, 29):
            i = 31 + bit
            for bad in (b"1", b"x", b"z"):
                with self.assertRaises(ValueError):
                    pins.judge(ok[:i] + bad + ok[i+1:], values, controls)
        for bad in (ok + b"\n", ok[:-1], ok.replace(b"COMPLETE 0 300", b"COMPLETE 0 299"),
                    ok.replace(b"1" + b"0"*14 + b"\n", b"x" + b"0"*14 + b"\n"), trace(values, 1, missed=1)):
            with self.assertRaises(ValueError):
                pins.judge(bad, values, controls)

    def test_results_say_how_many_bits_were_compared(self):
        # Two defined samples of 8 bits and one with a single defined bit. The first clock has no earlier sample.
        found = {}
        short = [(0, 1), (3, 255), (0, 255)]
        pins.judge(trace(short, 0), short, [], counts=found)
        self.assertEqual(found, {
            "compared_output_bits": {"before_edge": 9, "after_edge": 17, "while_high": 17, "total": 43},
            "pad_checks": {"before_edge": 3, "after_edge": 3, "while_high": 3, "total": 9},
        })
        values = [(0, 255)] * 300
        trial = pins.Trial("shuttle", "crc32", b"")
        trial.values, trial.clocks, trial.controls = values, 300, ["wiring"]
        result = trial.validate(trace(values, 1))
        self.assertEqual(result["compared_output_bits"]["total"], (299 + 300 + 300) * 8)
        self.assertEqual((result["clocks"], result["differences"]), (300, 0))

    def test_the_unused_address_pin_is_driven_high(self):
        for task in ("crc32", "popcount32"):
            _, coverage = pins.oracle("shuttle", task, pins.patterns("shuttle", task))
            self.assertGreater(coverage["clocks_with_unused_uio4_high"], 7000)


@unittest.skipUnless(ICARUS, "needs Icarus")
class FaultTest(unittest.TestCase):
    """Real simulations of the wrappers. The routed cells are not part of these tests."""

    @classmethod
    def setUpClass(cls):
        cls.tiles = {task: Rtl("shuttle", task) for task in ("crc32", "mul16", "popcount32")}
        cls.dies = {task: Rtl("die", task) for task in ("mul16", "popcount32")}

    def caught(self, rtl, message, **change):
        said = rtl.simulate(**change)
        with self.assertRaisesRegex(ValueError, message):
            pins.judge(said, rtl.trial.values, [])

    def test_real_wrappers_and_seven_controls(self):
        for rtl in (*self.tiles.values(), *self.dies.values()):
            with self.subTest(kind=rtl.kind, task=rtl.task):
                said = rtl.simulate(controls=7)
                self.assertLessEqual(len(said), rtl.trial.limit)
                result = rtl.trial.validate(said)
                self.assertEqual(len(result["detected"]), 7)
                for label in rtl.trial.controls[-3:]:
                    self.assertEqual(result["detected"][label]["sample"], pins.CONTROL_PHASES[label])
                self.assertEqual(result["differences"], 0)
                self.assertEqual(result["pad_checks"]["total"], 3 * result["clocks"])

    def test_the_testbench_must_change_the_actual_pins_during_the_high_phase(self):
        for rtl in (self.dies["popcount32"], self.tiles["mul16"]):
            bench = rtl.trial.inputs["tmp/observe.v"].decode()
            mask = "32'hffffffff ^ (32'h1 << n[4:0])" if rtl.kind == "die" else "33'h3fff"
            for none in (["32'h0", "32'hffffffff"] if rtl.kind == "die" else ["33'h0", "33'hff", "33'h1fff"]):
                with self.subTest(kind=rtl.kind, change=none):
                    self.caught(rtl, "Unexpected input pins while high", bench=edit(bench, mask, none), clocks=256)
            self.caught(rtl, "Unexpected input pins while high",
                        bench=edit(bench, ": v[7:0];", ": next_v[7:0];"), clocks=256)

    def test_a_missing_sample_cannot_pass_all_three_phase_controls(self):
        for rtl in (self.dies["popcount32"], self.tiles["mul16"]):
            bench = rtl.trial.inputs["tmp/observe.v"].decode()
            for label, old, new in ((pins.LOW_CONTROL, "low_fault =", "low_fault = 1'b0 &&"),
                                    (pins.HIGH_CONTROL, "high_fault =", "high_fault = 1'b0 &&"),
                                    (rtl.trial.controls[-1], "edge_fault =", "edge_fault = 1'b0 &&")):
                with self.subTest(kind=rtl.kind, label=label):
                    said = rtl.simulate(bench=edit(bench, old, new), clocks=256, controls=7)
                    with self.assertRaisesRegex(ValueError, "missed the " + label):
                        pins.judge(said, rtl.trial.values[:256], rtl.trial.controls)

    def test_valid_is_not_enough_when_the_product_is_wrong(self):
        for rtl in (self.tiles["mul16"], self.dies["mul16"]):
            for wrong in ("0", "a * b & 32'hfffffffe", "$signed(a) * $signed(b)"):
                with self.subTest(kind=rtl.kind, formula=wrong):
                    self.caught(rtl, "Pin mismatch after edge", core=edit(rtl.core, "p <= a * b;", f"p <= {wrong};"), clocks=256)

    def test_each_transparent_count_bit_is_caught(self):
        rtl = self.dies["popcount32"]
        for bad in range(6):
            with self.subTest(bit=bad):
                bits = "\n".join(f"always @{'*  if (clk)' if i == bad else '(posedge clk)'} count[{i}] <= sum[{i}];"
                                 for i in range(6))
                core = edit(rtl.core, "always @(posedge clk) count <= sum;", bits)
                self.caught(rtl, "Pin mismatch while high", core=core, clocks=256)

    def test_changing_31_inputs_always_changes_the_lowest_count_bit(self):
        # Equal parity before and after is why the lowest bit once escaped.
        self.assertEqual(pins.ones(0x12345678) & 1, pins.ones(0x12345678 ^ 0xffffffff) & 1)
        for word in (0, 1, 0x12345678, 0xffffffff):
            for n in range(32):
                self.assertNotEqual(pins.ones(word) & 1, pins.ones(word ^ 0xffffffff ^ (1 << n)) & 1)

    def test_asynchronous_reset_is_caught(self):
        for rtl in (*self.tiles.values(), self.dies["mul16"]):
            with self.subTest(kind=rtl.kind, task=rtl.task):
                wrapper = edit(rtl.wrapper, "always @(posedge clk) begin\n        if (!rst_n)",
                               "always @(posedge clk or negedge rst_n) begin\n        if (!rst_n)")
                self.caught(rtl, "Pin mismatch", wrapper=wrapper, clocks=256)
        rtl = self.tiles["crc32"]
        core = edit(rtl.core, "always @(posedge clk)", "always @(posedge clk or posedge rst)")
        self.caught(rtl, "Pin mismatch", core=core, clocks=256)
        rtl = self.tiles["mul16"]
        core = edit(rtl.core, "always @(posedge clk) begin",
                    "always @(posedge clk or posedge rst) if (rst) out_valid <= 0; else begin")
        self.caught(rtl, "Pin mismatch", core=core, clocks=256)

    def test_dependence_on_the_unused_address_pin_is_caught(self):
        for task in ("crc32", "popcount32"):
            rtl = self.tiles[task]
            for pin, name in enumerate(("we", "go")):
                with self.subTest(task=task, name=name):
                    line = f"wire {name} = uio_in[{pin}];"
                    wrapper = edit(rtl.wrapper, line, line[:-1] + " & ~uio_in[4];")
                    self.caught(rtl, "Pin mismatch", wrapper=wrapper)

    def test_tile_pad_outputs_are_checked_in_both_clock_phases(self):
        for task, rtl in self.tiles.items():
            for port in ("uio_oe", "uio_out"):
                for level in ("clk", "~clk"):
                    with self.subTest(task=task, port=port, level=level):
                        wrapper = edit(rtl.wrapper, f"assign {port} = ", f"assign {port} = {{7'b0, {level}}} | ")
                        phase = "after edge" if level == "clk" else "before edge"
                        self.caught(rtl, f"Unexpected pad activity {phase} in design at clock 1", wrapper=wrapper, clocks=8)

    def test_unused_tile_inputs_are_not_copies_of_data(self):
        for task, rtl in self.tiles.items():
            with self.subTest(task=task):
                wrapper = edit(rtl.wrapper, "wire we = uio_in[0];",
                               "wire we = uio_in[0] && (uio_in[7:5] == ~ui_in[2:0]);")
                self.caught(rtl, "Pin mismatch", wrapper=wrapper, clocks=256)

    def test_die_pad_faults_are_caught(self):
        for task, low in (("mul16", 17), ("popcount32", 34)):
            rtl = self.dies[task]
            output = 8 if task == "mul16" else 28
            swapped = f"i == {output} ? {output + 1} : i == {output + 1} ? {output} : i"
            drive = "assign bidir_PAD[i] = oe[i] ? out[i] : 1'bz;"
            pull = "assign (weak0, weak1) bidir_PAD[i] = (pu[i] == pd[i]) ? 1'bz : pu[i];"
            end = "  gf180mcu_ws_ip__marker marker ();"
            faults = {
                "driven while low": ("Unexpected pad", end, f"assign bidir_PAD[{low}] = clk_PAD ? 1'bz : 1'b0;\n" + end),
                "driven while high": ("Unexpected pad", end, "assign bidir_PAD[37] = clk_PAD ? 1'b0 : 1'bz;\n" + end),
                "no pull-down": ("Unexpected pad", pull, pull.replace("(pu[i]", f"(i == {low} || pu[i]")),
                "analog pad driven": ("Unexpected pad", end, "assign analog_PAD[2] = 1'b0;\n" + end),
                "input pad driven": ("Unexpected pad", end, "assign bidir_PAD[0] = ~clk_PAD;\n" + end),
                "output swapped": ("Pin mismatch", drive, drive.replace("out[i]", f"out[{swapped}]")),
                "output off": ("Pin mismatch", drive, drive.replace("oe[i]", f"(oe[i] && i != {output})")),
            }
            for name, (message, old, new) in faults.items():
                with self.subTest(task=task, fault=name):
                    self.caught(rtl, message, chip=edit(DIE, old, new), clocks=256)


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.home / "handoff.zip"
        self.found, self.record = example()
        self.enterContext(patch.object(replay.checker, "check", return_value=self.found))
        self.verified = self.enterContext(patch.object(replay, "check_image"))
        self.seen = []
        self.original = b"recorded transcript\n"
        self.trial = pins.Trial("shuttle", "crc32", b"")
        self.answer = trace(self.trial.values, 7, high=5, low=6)
        self.enterContext(patch.object(replay, "run", side_effect=self.run_sim))

    def run_sim(self, command, keep, seconds, data):
        self.assertIn("--pull=never", command)
        self.assertEqual(command[command.index("--network") + 1], "none")
        with tarfile.open(fileobj=data, mode="r:") as tar:
            self.seen.append(tar.getnames())
        return 0, self.original if len(self.seen) == 1 else self.answer, b""

    def run_it(self):
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("reports/checks.json", json.dumps(self.record))
            archive.writestr("reports/tb.txt", b"recorded transcript\n")
            archive.writestr("reports/routed.txt", b"recorded transcript\n")
            archive.writestr("reports/tb.v", b"old bench")
            archive.writestr("design/crc32.v", design("crc32"))
            archive.writestr("reports/final/nl/tt_um_silico_crc32.nl.v", b"routed")
        with redirect_stdout(io.StringIO()) as out:
            code = replay.main([str(self.path), "--sha256", SHA, "--expect-image", IMAGE, "--example", "--json"])
        return code, json.loads(out.getvalue())

    def test_second_job_does_not_get_the_first_jobs_answers(self):
        code, result = self.run_it()
        self.assertEqual(code, 0, result)
        self.assertTrue(result["function_checked"])
        self.assertEqual(result["example"]["coverage"]["single_byte_messages"], 256)
        self.assertEqual(len(self.seen), 2)
        self.assertEqual(sorted(self.seen[1]), ["tmp/in.hex", "tmp/net.v", "tmp/observe.v", "tmp/switches.v"])
        self.assertIn("independent model", replay.report(result))

    def test_refuse_an_altered_source_before_starting_any_simulator(self):
        self.record["sources"]["crc32.v"] = SHA
        code, result = self.run_it()
        self.assertEqual((code, result["status"]), (1, "refused"))
        self.verified.assert_not_called()
        self.assertEqual(self.seen, [])

    def test_a_failed_original_never_gets_a_second_attempt(self):
        self.original = b"unexpected"
        code, result = self.run_it()
        self.assertEqual((code, result["status"], len(self.seen)), (1, "mismatch", 1))

    def test_a_missing_control_or_clipped_trace_cannot_pass(self):
        for output in (trace(self.trial.values, 7, high=5, low=6, missed=4), trace(self.trial.values, 5, high=5),
                       self.answer[:80], self.answer + b"bad\n"):
            self.answer = output
            self.seen.clear()
            code, result = self.run_it()
            self.assertEqual((code, result["status"], len(self.seen)), (1, "mismatch", 2))
            self.assertNotIn("function_checked", result)
