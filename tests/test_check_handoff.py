"""The standalone package checker must accept a complete package and refuse any altered one."""

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import die, fab, shuttle

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check_handoff.py"
spec = importlib.util.spec_from_file_location("check_handoff", SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

TOP = "tt_um_silico_demo"
CORNERS = {"nom": 0.25, "max": 0.5}
SOURCES = {"demo.v": b"module demo; endmodule\n", "extra.v": b"module extra; endmodule\n"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def seal(*parts):
    block = hashlib.sha256()
    for part in parts:
        block.update(len(part).to_bytes(8, "big") + part)
    return block.hexdigest()[:16]


def gds(top, count=42):
    name = top.encode() + b"\0" * (len(top) % 2)
    cell = struct.pack(">H", len(name) + 4) + b"\6\6" + name
    gate = b"\0\10\6\6BUF\0"
    for label in (b"A", b"X", b"VDD", b"VSS"):
        label += b"\0" * (len(label) % 2)
        gate += b"\0\4\14\0" + struct.pack(">HH", len(label) + 4, 0x1906) + label + b"\0\4\21\0"
    gate += b"\0\4\7\0"
    instance = b"\0\4\12\0\0\10\22\6BUF\0\0\4\21\0"
    return b"\0\6\0\2\0\7" + gate + cell + instance * count + b"\0\4\7\0\0\4\4\0" + b"\0" * 12


def netlist(top, powered=False):
    supply = ", .VDD(vdd), .VSS(gnd)" if powered else ""
    ports = ", vdd, gnd" if powered else ""
    rails = "inout vdd, gnd;\n" if powered else ""
    gates = "".join(f"BUF b{i} (.A(a), .X(y[{i}]){supply});\n" for i in range(42))
    return f"module {top}(a, y{ports});\ninput a;\noutput [41:0] y;\n{rails}{gates}endmodule\n".encode()


def spef(top, rc):
    """A shared input and a separate output per buffer, each with a small RC network."""
    load = {"min": 1, "nom": 2, "max": 3}[rc]
    pins = [f"y[{i}]" for i in range(42)]
    names = [f"*{i + 2} {pin}" for i, pin in enumerate(pins)]
    rows = ['*SPEF "ieee 1481-1999"', f'*DESIGN "{top}"', "*C_UNIT 1 PF", "*R_UNIT 1 OHM",
            "*NAME_MAP", "*1 a", *names, "*PORTS", "a I", *(f"{p} O" for p in pins)]
    rows += [f"*D_NET *1 {43 * load}", "*CONN", "*P a I", *(f"*I b{i}:A I *D BUF" for i in range(42)),
             "*CAP", f"1 a {load}", *(f"{i + 2} b{i}:A {load}" for i in range(42)), "*RES",
             *(f"{i + 1} a b{i}:A 1" for i in range(42)), "*END"]
    for i, pin in enumerate(pins):
        rows += [f"*D_NET *{i + 2} {2 * load}", "*CONN", f"*P {pin} O", f"*I b{i}:X O *D BUF",
                 "*CAP", f"1 {pin} {load}", f"2 b{i}:X {load}", "*RES", f"1 b{i}:X {pin} 1", "*END"]
    return ("\n".join(rows) + "\n").encode()


def interface(kind, pins):
    rows = "".join(f"{p} |{p}\n" for p in pins) if pins else "(no pins) |(no pins)\n"
    return (f"\nSubcircuit pins:\nCircuit 1: {kind[:31]} |Circuit 2: {kind[:31]}\n" + rows
            + f"Cell pin lists are equivalent.\nDevice classes {kind} and {kind} are equivalent.\n")


def lvs(top):
    both = f"Circuit 1: {top} |Circuit 2: {top}\n"
    ports = ["a", "vdd", "gnd", *(f"y[{i}]" for i in range(42))]
    return ("Netlists do not match.\n" + interface("BUF", ["A", "X", "VDD", "VSS"]) +
            "Subcircuit summary:\n" + both + "BUF (42) |BUF (42)\n"
            "Number of devices: 42 |Number of devices: 42\nNumber of nets: 45 |Number of nets: 45\n"
            "Subcircuit pins:\n" + both + "".join(f"{p} |{p}\n" for p in ports) +
            f"Cell pin lists are equivalent.\nDevice classes {top} and {top} are equivalent.\n\n"
            "Final result: Circuits match uniquely.\n.\n")


def timing(corner, slack, counts, clock, period=20, *, hold=False):
    """One timing report, in the form of a real one: its path, its empty list and its limits."""
    line, path = "=" * 75, "No paths found.\n"
    if hold:
        period = 0
    if slack != float("inf"):
        path = (
            f"Startpoint: a (input port clocked by {clock})\nEndpoint: y[0] (output port clocked by {clock})\n"
            f"Path Group: {clock}\nPath Type: {'min' if hold else 'max'}\n\n"
            f"        0.000000    0.000000   clock {clock} (rise edge)\n"
            f"     1    0.01    0.02    0.0    4.000000 ^ a (in)\n          a (net)\n"
            f"          0.02    0.0    4.000000 ^ b0/A (BUF)\n     1    0.01    0.02    0.1    4.1 ^ b0/X (BUF)\n"
            f"          y[0] (net)\n          0.02    0.0    4.1 ^ y[0] (out)\n          4.1   data arrival time\n\n"
            f"        {period:.6f}   {period:.6f}   clock {clock} (rise edge)\n"
            f"      {4.1 + (-1 if hold else 1) * (slack + 1e-6):.6f}   data required time\n"
            f"      {slack + 1e-6:.6f}   slack (MET)\n"
        )
    if hold:
        return f"{line}\nreport_checks -path_delay min (Hold)\n{line}\n=== {corner} Corner ===\n{path}"
    lists = "".join(
        f"max {name}\n\nPin  Limit  Value  Slack\n-----\n"
        + ("".join(["b0/X    0    1    -1 (VIOLATED)\n", "a    40    42    -2 (VIOLATED)\n"][:n])
           if name == "fanout"
           else "".join(f"b{i}/X    1.0    {2 + i}.0    -{1 + i}.0 (VIOLATED)\n" for i in range(n))) + "\n"
        for name, n in zip(("slew", "fanout", "capacitance"), counts) if n
    )  # fmt: skip
    said = "".join(f"max {name} violation count {n}\n" for name, n in zip(("slew", "fanout", "cap"), counts))
    head = f"======= {corner} Corner =======\n\n"
    return (f"{line}\nreport_checks -unconstrained\n{line}\n{head}{path}\n{line}\nreport_checks --slack_max -0.01\n"
            f"{line}\n{head}No paths found.\n\n{line}\n report_check_types\n{line}\n{head}{lists}\n{line}\n{said}{line}\n"
            f"Found 7 unannotated drivers.\nFound 0 partially unannotated drivers.\n{line}\ncheck_setup -verbose\n{line}\n")


class Evidence:
    """A small package of one kind. Change its parts, then write it with fresh hashes."""

    def __init__(self, kind):
        self.kind, self.top = kind, "chip_top" if kind == "die" else TOP
        self.layout = f"layout/{self.top}.gds"
        self.base = "reports/chip/final/" if kind == "die" else "reports/final/"
        self.metrics = {key: 0 for _, key in checker.CHECKS[kind]}
        self.metrics |= {key: number for number, (_, key) in enumerate(checker.NOTES)}
        self.metrics |= {key: 0.25 for key in checker.READINGS[kind].values()}
        self.metrics["design__instance__count__stdcell"] = 42
        self.metrics.update(design__instance__count=42, design__io=45)
        self.metrics |= dict.fromkeys(checker.CLEAN, 0)
        for suffix, slack in (("", 0.25), *(("__corner:" + c, slack) for c, slack in CORNERS.items())):
            self.metrics["timing__unannotated_net__count" + suffix] = 7
            self.metrics["timing__unannotated_net_filtered__count" + suffix] = 0
            for name in ("setup", "hold", "setup_r2r", "hold_r2r"):
                self.metrics[f"timing__{name}_vio__count" + suffix] = 0
                self.metrics[f"timing__{name}__ws" + suffix] = slack
            for name in ("setup__tns", "setup__wns", "hold__tns", "hold__wns"):
                self.metrics[f"timing__{name}" + suffix] = 0
            for number, (_, key) in enumerate(checker.NOTES):
                self.metrics[key + suffix] = number
        wrapper = b"module wrapper; endmodule\n"
        bench = (b"    assign ref_out[0:0] = port_a;\n"
                 b"    assign ref_out[1:1] = port_b;\n"
                 b"    assign ref_out[2:2] = port_c;\n"
                 b"    wire [2:0] seen = {uo_out[2], uo_out[1], uo_out[0]};\n"
                 b'if (ok) $display("WRAPPER PASS key=%s checks=%%0d");\n')
        key = seal(wrapper, bench % b"none", *SOURCES.values()).encode()
        passed = f"WRAPPER PASS key={key.decode()} checks=4000 known=4000 moved=101\n"
        self.files = {self.layout: gds(self.top), **{"design/" + n: data for n, data in SOURCES.items()}}
        for name in checker.WRITTEN[kind]:
            self.files[name if name.startswith("project/") else "reports/" + name] = b"generated\n"
        self.files |= {
            "reports/tb.v": bench % key,
            "reports/tb.txt": passed.encode(),
            f"{self.base}nl/{self.top}.nl.v": netlist(self.top),
            f"{self.base}pnl/{self.top}.pnl.v": netlist(self.top, True),
        }
        self.result = {
            "task": "demo", "passed": True, "function_checked": False, "wrapper_checks": 4000, "generic_checks": 4000,
            "image_id": "sha256:" + "a" * 64, "outputs_moved": 2, "outputs_still": ["b"], "clock_ns": 20,
            "gds": self.layout, "routed_checks": 4000,
        }  # fmt: skip
        options = {"only_plan": False, "clock_ns": 20.0}
        if kind == "die":
            self.files["reports/chip_core.sv"] = self.files["reports/chip/src/chip_core.sv"] = wrapper
            self.files["reports/pads.v"] = b"module chip_core; endmodule\n"
            self.result |= {"process": "gf180mcuD", "slot": "1x1", "clock_reference": "clk_PAD"}
            options["slot"] = "1x1"
        else:
            rows = [f"{n:02x} 01 02 03 04" for n in range(200)]
            listed = "".join("    (" + ", ".join("0x" + v for v in row.split()) + "),\n" for row in rows)
            build = {"pdk": "sky130A", "tiles": "1x1", "top": TOP, "sources": ["project.v", *SOURCES]}
            self.files |= {
                "reports/project.v": wrapper,
                "project/src/project.v": wrapper,
                **{"project/src/" + name: data for name, data in SOURCES.items()},
                "project/LICENSE": b"licence\n",
                "project/test/test.py": f"\nVECTORS = [\n{listed}]\n".encode(),
                "reports/tb.txt": ("".join(f"VEC {row}\n" for row in rows) + passed).encode(),
                "reports/test.txt": b"** TESTS=1 PASS=1 FAIL=0 SKIP=0 **\n",
                "reports/build.json": json.dumps(build).encode(),
                "reports/precheck/results.xml": b'<testsuites><testcase name="DRC" /><testcase name="Pins" /></testsuites>',
                "reports/precheck/log.txt": (
                    f"INFO: Tech: sky130A\nINFO: Running klayout on /tmp/p/tt_submission/{TOP}.gds\n"
                    f"INFO: Precheck passed for /tmp/p/tt_submission/{TOP}.gds!\n"
                ).encode(),
            }
            self.result |= {
                "process": "sky130A", "tiles": "1x1", "top": TOP, "mode": "direct", "replay_passed": True, "replay_vectors": 200,
                "precheck_passed": True, "precheck": [{"name": "DRC", "ok": True}, {"name": "Pins", "ok": True}],
            }  # fmt: skip
            options |= {"pdk": "sky130A", "tiles": "1x1", "top": None}
        self.files["reports/routed.txt"] = self.files["reports/tb.txt"]
        pdk = self.result["process"]
        self.files["reports/log.txt"] = (
            f"Generating RTLIL representation for module \\{self.top}'\n/foss/pdks/{pdk}/libs.ref\n"
            "Running 'Yosys.Synthesis'\nRunning 'OpenROAD.DetailedRouting'\nRunning 'OpenROAD.RCX'\n"
            "Running 'OpenROAD.STAPostPNR'\nRunning 'Magic.DRC'\n"
            f"Running 'Netgen.LVS'\nFlow complete.\nSaving views to '/work/final'\n{passed}"
        ).encode()
        clock = "clk_PAD" if kind == "die" else "clk"
        library = checker.LIBRARIES[pdk]
        self.result.update(pdk_revision="f" * 40, librelane_version="3.1.0.dev6", cell_library=library)
        config = dict(PDK=pdk, DESIGN_NAME=self.top, CLOCK_PERIOD=20, CLOCK_PORT=clock, CLOCK_NET=clock, STD_CELL_LIBRARY=library, STA_CORNERS=list(CORNERS),
                      MAX_FANOUT_CONSTRAINT=40, meta=dict(librelane_version="3.1.0.dev6"))
        die_rules = ""
        if kind == "die":
            config.update(CLOCK_TRANSITION_CONSTRAINT=0.15, CLOCK_UNCERTAINTY_CONSTRAINT=0.25,
                          IO_DELAY_CONSTRAINT=20, OUTPUT_CAP_LOAD=72.91, TIME_DERATING_CONSTRAINT=5,
                          MAX_TRANSITION_CONSTRAINT=3, MAX_CAPACITANCE_CONSTRAINT=0.2)
            die_rules = (
                "set_clock_transition 0.1500 [get_clocks {clk_PAD}]\nset_clock_uncertainty 0.2500 clk_PAD\n"
                "set_timing_derate -early 0.9500\nset_timing_derate -late 1.0500\n"
                "set_max_transition 3.0000 [current_design]\nset_max_capacitance 0.2000 [current_design]\n"
                "set_load -pin_load 0.0729 [get_ports {a}]\n"
                "set_input_delay 0.0000 -clock [get_clocks {clk_PAD}] -min -add_delay [get_ports {a}]\n"
                "set_input_delay 4.0000 -clock [get_clocks {clk_PAD}] -max -add_delay [get_ports {a}]\n"
            )
            for i in range(42):
                die_rules += f"set_load -pin_load 0.0729 [get_ports {{y[{i}]}}]\n"
                die_rules += f"set_output_delay 4.0000 -clock [get_clocks {{clk_PAD}}] -add_delay [get_ports {{y[{i}]}}]\n"
        self.files["reports/reports/resolved.json"] = json.dumps(config).encode()
        self.files["reports/pdk.txt"] = (pdk + " " + "f" * 40 + "\n").encode()
        self.files[f"{self.base}sdc/{self.top}.sdc"] = (
            f"current_design {self.top}\ncreate_clock -name {clock} -period 20.0000 [get_ports {{{clock}}}]\n"
            f"set_propagated_clock [get_clocks {{{clock}}}]\n"
            "set_max_fanout 40.0000 [current_design]\n" + die_rules
        ).encode()
        for rc in checker.extractions(pdk):
            self.files[f"{self.base}spef/{rc}/{self.top}.{rc}.spef"] = spef(self.top, rc)
        if kind == "shuttle":
            self.result.update(tile_um=[161.0, 111.52])
            self.files[f"{self.base}lef/{self.top}.lef"] = (
                f"MACRO {self.top}\n  SIZE 161.000 BY 111.520 ;\n" + "".join(f"  PIN {p}\n  END {p}\n" for p in ("a", "vdd", "gnd", *(f"y[{i}]" for i in range(42))))
                + f"END {self.top}\nEND LIBRARY\n"
            ).encode()
        self.result["checks"] = [
            {"label": n, "metric": k, "value": 0, "ok": True} for n, k in checker.CHECKS[kind]
        ]
        self.result["notes"] = [
            {"label": n, "metric": k, "value": v} for v, (n, k) in enumerate(checker.NOTES) if v or kind == "die"
        ]
        self.result |= {name: self.metrics[key] for name, key in checker.READINGS[kind].items()}
        self.manifest = {"kind": kind, "task": "demo", "options": options}

    def reports(self):
        """The tools' reports, in the form of real ones and with the values of these metrics."""
        top, metrics = self.top, self.metrics

        def cell(key):
            value = metrics[key]
            return str(value) if "count" in key or value is None else "N/A" if value == float("inf") else f"{value:.4f}"

        rows = [[c or "Overall", *(cell(k + (c and "__corner:" + c)) for k in checker.COLUMNS)] for c in ("", *CORNERS)]
        found = {
            "lvs.netgen.rpt": lvs(top),
            "drc.magic.rpt": f"{top}\n{'-' * 40}\n[INFO] COUNT: 0\n[INFO] Should be divided by 3 or 4\n",
            "overlap.magic.rpt": 'feedback add "Label \\"VSS\\" attached to more than one unconnected node: m5#" pale\n',
            "antenna.rpt": "┃ P / R ┃ Partial ┃ Required ┃ Net ┃ Pin ┃ Layer ┃\n",
            "manufacturability.rpt": "* Antenna\nPassed ✅\n\n* LVS\nPassed ✅\n\n* DRC\nPassed ✅\n",
            "timing-summary.rpt": "┃ Corner/Group ┃ Slack ┃\n" + "".join(f"│ {' │ '.join(row)} │\n" for row in rows),
        }
        for corner in CORNERS:
            counts = [metrics[f"design__max_{name}_violation__count__corner:{corner}"] for name in ("slew", "fanout", "cap")]
            clock = "clk_PAD" if self.kind == "die" else "clk"
            # Real reports round in single precision, and mark slew limits as violated.
            found[f"timing-{corner}.rpt"] = timing(corner, metrics["timing__setup__ws__corner:" + corner], counts, clock)
            if self.kind == "die":
                found[f"timing-hold-{corner}.rpt"] = timing(
                    corner, metrics["timing__hold__ws__corner:" + corner], counts, clock, hold=True)
        if self.kind == "die":
            found |= {name: '{"M1.1": 0, "total": 0}' for name in checker.DIE_REPORTS}
            found["xor.klayout.xml"] = (
                f"<?xml version='1.0'?><report-database><top-cell>{top}</top-cell><items> </items></report-database>"
            )
        return {"reports/reports/" + name: text.encode() for name, text in found.items()}

    def record(self):
        """Hash the files into the two records, as Studio does."""
        self.files = self.reports() | self.files
        self.files.setdefault(self.base + "metrics.json", json.dumps(self.metrics).encode())
        marks = {name: sha(data) for name, data in self.files.items()}
        sources = {name[7:]: mark for name, mark in marks.items() if name.startswith("design/")}
        listing = "".join(f"{sources[name]}  {name}\n" for name in sorted(sources))
        written = checker.WRITTEN[self.kind]
        self.result |= {
            "sources": sources,
            "source_sha256": sha(listing.encode()),
            "gds_sha256": marks[self.layout],
            "generated": {n: marks[n if n.startswith("project/") else "reports/" + n] for n in written},
            "physical_sha256": {
                name[8:]: mark for name, mark in marks.items()
                if name.startswith("reports/") and name[8:] not in written
            },
        }  # fmt: skip
        if self.kind == "shuttle":
            project = {name[8:]: mark for name, mark in marks.items() if name.startswith("project/")}
            self.result["project_sha256"] = project
        self.manifest |= {"sources": sources, "source_sha256": self.result["source_sha256"]}
        return self

    def index(self):
        self.files["reports/checks.json"] = json.dumps(self.result).encode()
        self.manifest["hashes"] = {name: sha(data) for name, data in self.files.items()}
        return self

    def write(self, path):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, data in self.files.items():
                archive.writestr(name, data)
            archive.writestr("manifest.json", json.dumps(self.manifest))


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "private-folder.zip"

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = checker.main([str(self.path), "--json", *extra])
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(str(self.path.parent), out.getvalue())
        return code, json.loads(out.getvalue())

    def refused(self, message, *extra):
        code, found = self.run_main(*extra)
        self.assertEqual((code, found["ok"]), (1, False), found)
        self.assertIn(message, found["error"])
        self.assertEqual(set(found), {"ok", "error"})

    def altered(self, kind, message, files=None, result=None, manifest=None, metrics=None, late=None):
        """Change a complete package, hash it again and expect one message."""
        with self.subTest(kind=kind, message=message):
            made = Evidence(kind)
            made.metrics |= metrics or {}
            for name, data in (files or {}).items():
                made.files[name] = data
            made.record()
            made.result |= result or {}
            made.manifest |= manifest or {}
            if late:
                late(made)
            made.index().write(self.path)
            self.refused(message)

    def test_complete_packages_pass(self):
        for kind in ("die", "shuttle"):
            with self.subTest(kind=kind):
                Evidence(kind).record().index().write(self.path)
                code, found = self.run_main()
                self.assertEqual(code, 0, found)
                self.assertEqual((found["kind"], found["cells"], found["function_checked"]), (kind, 42, False))
                self.assertEqual((found["routed_clocks"], found["unannotated_drivers"]), (4000, 7))
                self.assertEqual((found["instances"], found["port_bits"], found["extracted_nets"]), (42, 45, 43))
                self.assertEqual(found["total_capacitance_pf"], {"min": 127, "nom": 254, "max": 381})
                self.assertEqual((found["outputs_moved"], found["outputs_still"]), (2, ["b"]))
                self.assertEqual((found["lvs_devices"], found["lvs_nets"]), (42, 45))
                self.assertEqual(found["without_supply_pins"], 0)
                fab.check_package(self.path, sha(self.path.read_bytes()))
                self.assertFalse(found["sha256_expected"])
                self.assertIn("Origin not checked", found["limits"][-1])
                code, found = self.run_main("--sha256", sha(self.path.read_bytes()).upper())
                self.assertEqual((code, found["sha256_expected"], len(found["limits"])),
                                 (0, True, 4 if kind == "die" else 3))
                if kind == "die":
                    self.assertEqual(found["clock_reference"], "clk_PAD")
                    self.assertIn("external clk_PAD", found["limits"][-1])
                self.refused("expected SHA-256", "--sha256", "0" * 64)

    def test_runs_isolated_and_hides_arguments(self):
        Evidence("shuttle").record().index().write(self.path)
        command = [sys.executable, "-I", "-B", "-S", str(SCRIPT)]
        done = subprocess.run([*command, str(self.path)], capture_output=True, text=True, cwd=self.path.parent)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("PASS  shuttle package of demo", done.stdout)
        self.assertIn("package integrity only", done.stdout)
        self.assertIn("No change observed on these output pins: b", done.stdout)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [self.path.name])
        missing = self.path.with_name("secret.zip")
        for arguments, code in (
            ([str(missing)], 1),
            ([str(self.path.parent)], 1),
            ([str(self.path), str(missing)], 2),
            ([str(self.path), "--sha256", str(missing)], 2),
        ):
            done = subprocess.run([*command, *arguments], capture_output=True, text=True)
            self.assertEqual((done.returncode, done.stdout), (code, ""))
            self.assertNotIn(self.path.parent.name, done.stderr)
            self.assertNotIn("secret", done.stderr)

    def test_same_contract_as_the_builders(self):
        self.assertEqual(checker.LIBRARIES, shuttle.CELLS)
        self.assertEqual(checker.CHECKS, {"die": die.CHECKS, "shuttle": shuttle.CHECKS})
        self.assertEqual((checker.NOTES, checker.CLOCKS), (die.NOTES, die.CYCLES))
        self.assertEqual(checker.TRANSCRIPT_BYTES, die.PIN_TRANSCRIPT_BYTES)
        self.assertEqual(checker.REPORTS | checker.DIE_REPORTS, {name for _, _, name in die.REPORTS})
        self.assertEqual(checker.WRITTEN["die"], {"chip_core.sv", "tb.v", "tb.txt", *("chip/" + n for n in die.WRITTEN)})
        beside = {"project.v", "tb.v", "tb.txt", "test.txt", "build.json"}
        self.assertEqual(checker.WRITTEN["shuttle"], beside | {"project/" + n for n in shuttle.WRITTEN})
        self.assertEqual(checker.PROCESSES, {"die": (die.PDK,), "shuttle": tuple(shuttle.CELLS)})
        for value, constants in ((b'{"a": 1, "a": 2}', True), (b'{"a": NaN}', False), (b"[]", False), (b"{", False),
                                 (b'{"a": NaN}', True), (b'{"a": -Infinity}', True), (b'{"a": 1e309}', True)):
            with self.subTest(value=value), self.assertRaises(checker.Problem):
                checker.parse(value, "x", constants)

    def test_index(self):
        for late, message in (
            (lambda m: m.files.update({"reports/note.txt": b"x"}), "differ from the list"),
            (lambda m: m.files.pop("reports/log.txt"), "differ from the list"),
            (lambda m: m.files.update({"design/demo.v": b"module other; endmodule\n"}), "A file in design/ does not"),
        ):
            with self.subTest(message=message):
                made = Evidence("die").record().index()
                late(made)
                made.write(self.path)
                self.refused(message)

    def test_entry_names_and_types(self):
        link = zipfile.ZipInfo("reports/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        commented = zipfile.ZipInfo("reports/extra")
        commented.comment = b"hidden"
        for entry, message in (
            ("../outside", "unsafe name"),
            ("/private/secret", "unsafe name"),
            ("reports//twice", "unsafe name"),
            ("reports/a\\b", "unsafe name"),
            ("reports/C:x", "unsafe name"),
            ("reports/line\nbreak", "unsafe name"),
            ("reports/folder/", "unsafe name"),
            ("reports/" + "x" * 240, "unsafe name"),
            ("other/file", "outside the known folders"),
            ("reports/log.txt", "same name"),
            ("reports/LOG.txt", "same name"),
            ("reports/log.txt/below", "both a file and a folder"),
            (link, "link"),
            (commented, "outside its entries"),
        ):
            with self.subTest(entry=entry):
                Evidence("die").record().index().write(self.path)
                with warnings.catch_warnings(), zipfile.ZipFile(self.path, "a") as archive:
                    warnings.simplefilter("ignore")  # zipfile warns about the duplicate
                    archive.writestr(entry, b"x")
                self.refused(message)

    def test_container(self):
        Evidence("die").record().index().write(self.path)
        whole = self.path.read_bytes()
        end = len(whole) - 22
        start = struct.unpack("<L", whole[end + 16 : end + 20])[0]
        moved = whole[:start] + b"hidden" + whole[start : end + 16] + struct.pack("<L", start + 6) + whole[end + 20 :]
        broken = bytearray(whole)
        broken[60] ^= 0xFF
        for data, message in (
            (b"", "not a ZIP"),
            (b"x" * 100, "not a ZIP"),
            (whole[:-30], "not a ZIP"),
            (whole + b"after", "not a ZIP"),
            (b"before" + whole, "not where it should be"),
            (moved, "outside its entries"),
            (bytes(broken), "damaged"),
        ):
            with self.subTest(message=message, size=len(data)):
                self.path.write_bytes(data)
                self.refused(message)
        self.path.write_bytes(whole)
        for limit, value, message in (
            ("ARCHIVE_BYTES", 100, "too large"),
            ("ENTRIES", 3, "too many entries"),
            ("INDEX_BYTES", 100, "too many entries"),
            ("TOTAL_BYTES", 100, "unpacked package is too large"),
            ("LAYOUT_BYTES", 8, "unpacked package is too large"),
            ("FILE_BYTES", 8, "unpacked package is too large"),
        ):
            with self.subTest(limit=limit), patch.object(checker, limit, value):
                self.refused(message)

    def test_record(self):
        for result, message in (
            ({"passed": False}, "did not pass"),
            ({"passed": 1}, "did not pass"),
            ({"error": "stopped"}, "did not pass"),
            ({"function_checked": True}, "function was not checked"),
            ({"function_checked": 0}, "function was not checked"),
            ({"wrapper_checks": 3999}, "4000 clocks"),
            ({"generic_checks": None}, "4000 clocks"),
            ({"image_id": "latest"}, "image ID"),
            ({"folder": "/example/folder/run"}, "path of the computer"),
            ({"task": "other"}, "task names differ"),
            ({"clock_ns": 25}, "requested clock"),
            ({"gds": "layout/other.gds"}, "selected layout is not"),
            ({"gds_sha256": "0" * 64}, "selected layout does not match"),
            ({"source_sha256": "0" * 64}, "source digest"),
            ({"generated": {"tb.v": "0" * 64}}, "generated files is not complete"),
            ({"physical_sha256": {}}, "no valid list"),
            ({"physical_sha256": {"log.txt": "0" * 64}}, "physical evidence is not complete"),
            ({"checks": []}, "recorded checks differ"),
            ({"notes": []}, "recorded warnings differ"),
            ({"cells": 43}, "recorded cells differs"),
            ({"setup_slack_ns": 9.9}, "recorded setup_slack_ns differs"),
            ({"outputs_moved": 3}, "output activity"),
        ):
            for kind in ("die", "shuttle"):
                self.altered(kind, message, result=result)
        self.altered("die", "not a die or shuttle", manifest={"kind": "ring"})
        self.altered("die", "full build", manifest={"options": {"only_plan": True}})
        self.altered("die", "source lists differ", manifest={"sources": {"demo.v": "0" * 64}})
        self.altered("shuttle", "top module", result={"top": "../x"})
        self.altered("shuttle", "Unexpected project file", files={"project/test/tb.gtkw": b"private settings"})
        for name, message in (("extra.txt", "Unexpected physical"), ("tb.v", "Unexpected physical")):
            self.altered("die", message, late=lambda m, n=name: m.result["physical_sha256"].update({n: "0" * 64}))
        self.altered("die", "files that checks.json records",
                     late=lambda m: m.result["physical_sha256"].pop("reports/timing-nom.rpt"))  # fmt: skip

    def test_physical_evidence(self):
        for kind in ("die", "shuttle"):
            base, top = Evidence(kind).base, Evidence(kind).top
            for _, key in checker.CHECKS[kind]:
                for value in (1, None, False, -1, 0.0, "0"):
                    self.altered(kind, "do not pass every physical check", metrics={key: value})
            self.altered(kind, "recorded warnings differ", metrics={checker.NOTES[1][1]: 9})
            self.altered(kind, "recorded hold_slack_ns differs", metrics={"timing__hold__ws": float("inf")})
            self.altered(kind, "violation count", metrics={"timing__setup_r2r_vio__count__corner:nom": 1})
            self.altered(kind, "worst slack", metrics={"timing__hold__ws__corner:nom": 0.01})
            self.altered(kind, "negative or missing", metrics={"timing__setup__ws__corner:nom": -0.5})
            self.altered(kind, "reports differ", metrics={"timing__hold__ws__corner:slow": 0.3})
            self.altered(kind, "physical report is empty", files={"reports/reports/antenna.rpt": b"\n"})
            self.altered(kind, "not readable JSON", files={base + "metrics.json": b"{"})
            self.altered(kind, "netlist", files={f"{base}nl/{top}.nl.v": b"module other;\nendmodule\n"})
            self.altered(kind, "build log is empty", files={"reports/log.txt": b"\n"})
            log = Evidence(kind).files["reports/log.txt"]
            steps, last = log.rsplit(b"WRAPPER PASS", 1)
            for wrong in (steps, b"WRAPPER PASS" + last + steps, log + b"MISMATCH at 1\n",
                          log + b"WRAPPER FAIL\n", log + b"WRAPPER PASS" + last, log.replace(b"4000", b"3999")):
                self.altered(kind, "after layout", files={"reports/log.txt": wrong})
            swapped = log.replace(b"OpenROAD.RCX", b"RC_TEMP").replace(b"Magic.DRC", b"OpenROAD.RCX").replace(b"RC_TEMP", b"Magic.DRC")
            self.altered(kind, "completing layout", files={"reports/log.txt": swapped})
            for data in (b"", b"text", gds("other"), gds(top)[:-16]):
                self.altered(kind, "not a complete GDS", files={f"layout/{top}.gds": data})

    def test_both_netlists_must_agree_with_the_layout_and_totals(self):
        kind = "shuttle"
        nl = f"reports/final/nl/{TOP}.nl.v"
        pnl = f"reports/final/pnl/{TOP}.pnl.v"
        bare, powered = netlist(TOP), netlist(TOP, True)
        extra = b"\0\4\12\0\0\10\22\6BAD\0\0\4\21\0"
        nested = gds(TOP).replace(b"\0\4\7\0", extra + b"\0\4\7\0", 1)
        self.altered(kind, "absent cell", files={f"layout/{TOP}.gds": nested})
        self.altered(kind, "no cells", files={nl: f"module {TOP}(); endmodule".encode()})
        self.altered(kind, "malformed", files={pnl: powered.replace(b".A(a)", b".A(a", 1)})
        self.altered(kind, "other connections", files={pnl: powered.replace(b"y[8]", b"y[9]", 1)})
        self.altered(kind, "supply", files={pnl: powered.replace(b".VSS(gnd)", b".VSS(vdd)", 1)})
        self.altered(kind, "different cells", files={pnl: powered.replace(b"b10 ", b"b100 ", 1)})
        self.altered(kind, "GDS instance counts", files={f"layout/{TOP}.gds": gds(TOP, 41)})
        self.altered(kind, "GDS instance counts",
                     files={nl: bare.replace(b"BUF", b"INV"), pnl: powered.replace(b"BUF", b"INV")})
        self.altered(kind, "netlists differ", metrics={"design__instance__count": 41})
        self.altered(kind, "netlists differ", metrics={"design__io": False})

    def test_inconsistent_layout_inputs_fail_even_with_matching_hashes(self):
        for kind in ("die", "shuttle"):
            copy = Evidence(kind)
            self.altered(kind, "process revision", result={"pdk_revision": "a" * 40})
            self.altered(kind, "layout settings", result={"cell_library": "another_library"})
            self.altered(kind, "layout settings", result={"librelane_version": "3.1.1"})
            name = "reports/reports/resolved.json"
            self.altered(kind, "layout settings", files={name: copy.files[name].replace(b'PERIOD": 20', b'PERIOD": 30')})
            name = f"{copy.base}sdc/{copy.top}.sdc"
            self.altered(kind, "clock constraint", files={name: copy.files[name].replace(b"20.0000", b"19.0000")})
            self.altered(kind, "clock constraint", files={name: copy.files[name] + copy.files[name]})
            name = f"{copy.base}spef/nom/{copy.top}.nom.spef"
            for old, new in ((b"*END", b""), (b"*1 ", b"*2 "), (copy.top.encode(), b"other")):
                self.altered(kind, "extracted wiring", files={name: copy.files[name].replace(old, new)})
        self.altered("shuttle", "tile outline", result={"tile_um": [161.0, 121.52]})

    def test_rehashed_wiring_must_match_each_cell_and_each_terminal(self):
        copy = Evidence("shuttle")
        name = f"{copy.base}spef/nom/{copy.top}.nom.spef"
        data = copy.files[name]
        for old, new in (
            (b"*I b0:X O *D BUF", b"*I b0:X O *D INV"),
            (b"*I b0:X", b"*I b1:X"),
            (b"*I b0:X", b"*I b0:A"),
            (b"*P y[0] O", b"*P y[1] O"),
            (b"*P y[0] O", b"*P y[0] I"),
            (b"*2 y[0]", b"*2 y_other"),
            (b"*D_NET *1 86", b"*D_NET *1 85"),
            (b"1 a b0:A 1", b"1 a b1:A 1"),
            (b"2 b0:X 2", b"2 b0:X -2"),
            (b"2 b0:X 2", b"2 b0:X nan"),
            (b"*R_UNIT 1 OHM", b"*R_UNIT 1 KOHM"),
        ):
            self.assertIn(old, data)
            self.altered("shuttle", "extracted wiring", files={name: data.replace(old, new)})
        self.altered("shuttle", "extracted wiring", files={name: data.split(b"*D_NET *2 ")[0]})
        self.altered("shuttle", "wiring corners", files={name.replace("nom", "max"): data})
        # Two identically wrong netlists still disagree with the actual extracted pins.
        changed = {}
        for folder in ("nl", "pnl"):
            key = f"{copy.base}{folder}/{copy.top}.{folder}.v"
            changed[key] = copy.files[key].replace(b"y[0]", b"y[42]").replace(b"y[1]", b"y[0]").replace(b"y[42]", b"y[1]")
        self.altered("shuttle", "extracted wiring", files=changed)

    def test_coupling_needs_the_same_capacitance_on_the_other_net(self):
        made = Evidence("shuttle")
        key = f"{made.base}spef/nom/{made.top}.nom.spef"
        # Keep each net's total capacitance unchanged. A broken coupling
        # cannot be detected by checking the sum of each net on its own.
        pair = made.files[key].replace(b"2 b0:X 2", b"2 b0:X 1\n3 b0:X b1:X 1")
        self.altered("shuttle", "coupling", files={key: pair})
        pair = pair.replace(b"2 b1:X 2", b"2 b1:X 1\n3 b1:X b0:X 1")
        made.files[key] = pair
        made.record().index().write(self.path)
        self.assertTrue(checker.check(self.path)["ok"])
        self.altered("shuttle", "coupling", files={key: pair.replace(b"3 b1:X b0:X 1", b"3 b1:X ghost:X 1")})
        self.altered("shuttle", "coupling", files={key: pair.replace(b"2 b1:X 1\n3 b1:X b0:X 1",
                                                                      b"2 b1:X 1.5\n3 b1:X b0:X 0.5")})

    def test_the_die_can_list_unconstrained_input_pads_but_not_an_output(self):
        prefix = "check_setup -verbose\n=====\n"
        tail = ("Warning: There are 2 input ports missing set_input_delay.\n  analog_PAD[0]\n  clk_PAD\n"
                "Warning: There are 3 unconstrained endpoints.\n  bidir_PAD[0]\n  input_PAD[0]\n  clk_PAD\n")
        ports = {"clk_PAD", "input_PAD[0]", "bidir_PAD[0]", "bidir_PAD[1]", "analog_PAD[0]"}
        pads = [dict(pad="input[0]", use="in"), dict(pad="bidir[0]", use="unused"),
                dict(pad="bidir[1]", use="out")]
        self.assertEqual(checker.check_endpoints(prefix + tail, "die", pads, ports),
                         (["analog_PAD[0]", "clk_PAD"], ["bidir_PAD[0]", "clk_PAD", "input_PAD[0]"]))
        for old, new in (("3 unconstrained", "2 unconstrained"), ("bidir_PAD[0]", "bidir_PAD[1]"),
                         ("bidir_PAD[0]", "logic/Q"), ("bidir_PAD[0]", "clk_PAD"),
                         ("analog_PAD[0]", "input_PAD[0]"), ("Warning", "Error")):
            with self.assertRaises(checker.Problem):
                checker.check_endpoints(prefix + tail.replace(old, new), "die", pads, ports)
        with self.assertRaises(checker.Problem):
            checker.check_endpoints(prefix + tail, "shuttle", pads, ports)

    def test_routed_pin_receipt_cannot_be_substituted_or_shortened(self):
        for kind in ("shuttle", "die"):
            self.altered(kind, "4000 clocks", result={"routed_checks": 3999})
            self.altered(kind, "4000 clocks", result={"routed_checks": 4000.0})
            self.altered(kind, "recorded build did not pass", result={"routed_error": "timeout"})
            self.altered(kind, "routed pin transcript", files={"reports/routed.txt": b"WRAPPER FAIL\n"})
            self.altered(kind, "routed pin transcript", files={"reports/routed.txt": Evidence(kind).files["reports/tb.txt"] + b"\n"})
        self.altered("die", "pad simulation adapter", files={"reports/pads.v": b"\n"})

    def test_top_level_lvs_counts_and_pins_must_match_both_columns(self):
        name = "reports/reports/lvs.netgen.rpt"
        report = Evidence("die").reports()[name]
        for old, new in ((b"BUF (42)", b"BUF (41)"), (b"BUF (42)", b"INV (42)"),
                         (b"devices: 42", b"devices: 43"), (b"nets: 45 |", b"nets: 42 |"), (b"nets: 45", b"nets: 42"),
                         (b"X |X", b"Q |Q"), (b"VSS |VSS", b"VSS |VDD"), (b"A |A", b"A |A\nA |A"),
                         (b"y[1] |y[1]", b"y[2] |y[2]"), (b"vdd |vdd", b"vss |vdd")):
            self.assertIn(old, report)
            message = "no matching label" if old == b"X |X" else "Netgen device summary"
            self.altered("die", message, files={name: report.replace(old, new)})

    def test_lvs_counts_open_cell_pins_but_not_unconnected_input_ports(self):
        bare = checker.Netlist(netlist(TOP).decode(), TOP, "test")
        power = checker.Netlist(netlist(TOP, True).decode(), TOP, "test")
        power.cells["b0"][1].pop("X")
        bare.cells["b0"][1].pop("X")
        # An unused output pin replaces the net that used to drive y[0].
        self.assertEqual(checker.check_lvs(lvs(TOP), TOP, bare, power)["lvs_nets"], 45)
        # Removing the input from one buffer leaves a still-connected shared
        # input, plus a separate unconnected terminal.
        power.cells["b0"][1].pop("A")
        bare.cells["b0"][1].pop("A")
        with self.assertRaises(checker.Problem):
            checker.check_lvs(lvs(TOP), TOP, bare, power)
        changed = lvs(TOP).replace("nets: 45", "nets: 46")
        self.assertEqual(checker.check_lvs(changed, TOP, bare, power)["lvs_nets"], 46)

    def test_netgen_clips_parallel_fill_caps_only_at_its_column_limit(self):
        bare = checker.Netlist(netlist(TOP).decode(), TOP, "test")
        power = checker.Netlist(netlist(TOP, True).decode(), TOP, "test")
        kind = "gf180mcu_fd_sc_mcu7t5v0__fillcap_64"
        bare.cells.update({f"cap{i}": (kind, {}) for i in range(10557)})
        power.cells.update({f"cap{i}": (kind, {}) for i in range(10557)})
        record = interface(kind, []) + lvs(TOP).replace("devices: 42", "devices: 43")
        row = f"{kind} (10557"
        self.assertEqual(len(row), 42)
        record = record.replace("BUF (42) |BUF (42)", f"BUF (42) |BUF (42)\n{row} |{row} ")

        def verify(text):
            return checker.check_lvs(text, TOP, bare, power)

        self.assertEqual(verify(record)["lvs_devices"], 43)
        for bad in (record.replace("10557", "10556"), record.replace("10557", "1055"),
                    record.replace(row, row + "->2)"), record.replace(row, row + "-", 1),
                    record.replace("devices: 43", "devices: 42"), record.replace("BUF (42)", "BUF (42-")):
            with self.assertRaisesRegex(checker.Problem, "Netgen device summary"):
                verify(bad)
        bare.cells["cap0"] = kind, {"A": "a"}
        with self.assertRaisesRegex(checker.Problem, "Netgen device summary"):
            verify(record)

    def test_parallel_diodes_merge_per_protected_net(self):
        for kind in ("sky130_fd_sc_hd__diode_2", "gf180mcu_fd_sc_mcu7t5v0__antenna"):
            bare = checker.Netlist(netlist(TOP).decode(), TOP, "test")
            power = checker.Netlist(netlist(TOP, True).decode(), TOP, "test")
            for nl in (bare, power):
                for i, pin in enumerate(("A", "A", "X")):
                    nl.cells[f"diode{i}"] = kind, {"I": nl.cells["b0"][1][pin]}
            text = interface(kind, ["I"]) + lvs(TOP).replace("devices: 42", "devices: 44")
            row = f"{kind} (3->2)"
            text = text.replace("BUF (42) |BUF (42)", f"BUF (42) |BUF (42)\n{row} |{row}")
            self.assertEqual(checker.check_lvs(text, TOP, bare, power)["lvs_devices"], 44)
            for n in (1, 3):
                wrong = text.replace("(3->2)", "(3)" if n == 3 else "(3->1)").replace("devices: 44", f"devices: {42 + n}")
                with self.assertRaisesRegex(checker.Problem, "Netgen device summary"):
                    checker.check_lvs(wrong, TOP, bare, power)

    def test_netgen_truncates_a_large_antenna_count_on_gf180(self):
        kind = "gf180mcu_fd_sc_mcu7t5v0__antenna"
        for count, groups in ((101, 100), (150, 120), (1200, 1001)):
            bare = checker.Netlist(netlist(TOP).decode(), TOP, "test")
            power = checker.Netlist(netlist(TOP, True).decode(), TOP, "test")
            for nl in (bare, power):
                for i in range(count):
                    nl.cells[f"diode{i}"] = kind, {"I": f"protect{i % groups}"}
            text = interface(kind, ["I"]) + lvs(TOP).replace("devices: 42", f"devices: {42 + groups}")
            text = text.replace("nets: 45", f"nets: {45 + groups}")
            row = f"{kind} ({count}->{groups})"[:42]
            self.assertEqual(len(row), 42)
            text = text.replace("BUF (42) |BUF (42)", f"BUF (42) |BUF (42)\n{row} |{row}")
            self.assertEqual(checker.check_lvs(text, TOP, bare, power)["lvs_devices"], 42 + groups)
            for wrong in (text.replace(row, row[:-1]), text.replace(row, row[:-1] + "9"),
                          text.replace(f"devices: {42 + groups}", f"devices: {43 + groups}"),
                          text.replace(f"nets: {45 + groups}", f"nets: {44 + groups}")):
                with self.assertRaisesRegex(checker.Problem, "Netgen device summary"):
                    checker.check_lvs(wrong, TOP, bare, power)

    def test_more_raw_metrics(self):
        for kind in ("die", "shuttle"):
            for key in checker.CLEAN:
                for value in (3, None):
                    self.altered(kind, "Another error count", metrics={key: value})
            for key in ("timing__setup__tns", "timing__hold__wns__corner:max"):
                for value in (-0.1, None):
                    self.altered(kind, "negative slack total", metrics={key: value})

    def test_reports_that_contradict_the_metrics(self):
        def swap(made):
            nom, slow = (f"reports/reports/timing-{c}.rpt" for c in CORNERS)
            return {nom: made[slow], slow: made[nom]}

        for kind in ("die", "shuttle"):
            real = Evidence(kind).reports()
            top = Evidence(kind).top.encode()
            for name, old, new, message in (
                ("lvs.netgen", b"Circuits match uniquely.", b"Netlists do not match.", "not a clean match"),
                ("lvs.netgen", b"uniquely.", b"uniquely with port errors.", "not a clean match"),
                ("lvs.netgen", b"uniquely.", b"uniquely.\nProperty errors were found.", "not a clean match"),
                ("lvs.netgen", b"Final result", b"Result", "not a clean match"),
                ("lvs.netgen", top, b"other", "Netgen report does not match the top"),
                ("lvs.netgen", b" and " + top, b" and other", "Netgen report does not match the top"),
                ("drc.magic", b"COUNT: 0", b"COUNT: 7", "does not count zero"),
                ("drc.magic", b"[INFO] COUNT: 0\n", b"", "does not count zero"),
                ("drc.magic", top, b"other", "Magic report is not of the top"),
                ("overlap.magic", b"pale", b"pale\nIllegal overlap between nwell and pwell", "illegal overlap"),
                ("antenna", b"Layer ", "Layer ┃\n│ 1.4 │ 560 │ 400 │ net7 │ _1_/A │ met1 │\n".encode(), "antenna report"),
                ("antenna", b"Required", b"", "antenna report"),
                ("manufacturability", "LVS\nPassed ✅".encode(), "LVS\nFailed 𐄂\nReason: x".encode(), "full pass"),
                ("manufacturability", "* DRC\nPassed ✅\n".encode(), b"", "full pass"),
                ("timing-summary", b"0.5000", b"0.4999", "timing summary differs"),
                ("timing-summary", "│ 0 ".encode(), "│ 5 ".encode(), "timing summary differs"),
                ("timing-summary", "│ 0.0000 ".encode(), "│ -1.000 ".encode(), "timing summary differs"),
                ("timing-summary", "│ max".encode(), "│ slow".encode(), "timing summary differs"),
                ("timing-max", b"max Corner", b"min Corner", "another corner"),
                ("timing-max", b"slack (MET)", b"slack (VIOLATED)", "setup slack in a timing report"),
                ("timing-max", b"0.500001", b"0.500010", "setup slack in a timing report"),
                ("timing-max", b"slack (MET)", b"", "setup slack in a timing report"),
                ("timing-max", b"slew violation count 1", b"slew violation count 2", "warnings in a timing report"),
                ("timing-max", b"20.000000", b"40.000000", "another clock period"),
                ("timing-max", b"(rise edge)", b"(fall edge)", "another clock period"),
                ("timing-max", b" clock clk", b" clock old", "another clock"),
                ("timing-max", b"b0/A (", b"b0/B (", "not in the netlist"),
                ("timing-max", b"(BUF)", b"(INV)", "not in the netlist"),
                ("timing-max", b"b0/X (", b"b1/X (", "differs from the netlist"),
                ("timing-max", b"y[0] (net)", b"y[1] (net)", "differs from the netlist"),
                ("timing-max", b"b0/X    1.0", b"gone/X    1.0", "limits a pin"),
                ("timing-max", b"a    40    42    -2 (VIOLATED)\n", b"", "limits in a timing report is not complete"),
                ("timing-max", b"40    42    -2", b"40    42    -3", "does not add up"),
                ("timing-max", b"40    42    -2", b"40    47    -7", "number of loads"),
                ("timing-max", b"40    42    -2", b"40    41    -1", "number of loads"),
            ):
                name = f"reports/reports/{name}.rpt"
                self.assertIn(old, real[name])
                self.altered(kind, message, files={name: real[name].replace(old, new)})
            self.altered(kind, "another corner", files=swap(real))
        xor = Evidence("die").reports()["reports/reports/xor.klayout.xml"]
        for name, data, message in (
            ("drc.klayout.json", b'{"M1.1": 2, "total": 0}', "does not count zero"),
            ("density.klayout.json", b'{"total": 1}', "does not count zero"),
            ("antenna.klayout.json", b"{}", "does not count zero"),
            ("xor.klayout.xml", xor.replace(b"<items>", b"<items><item />"), "not an empty comparison"),
            ("xor.klayout.xml", xor.replace(b"chip_top", b"other"), "not an empty comparison"),
            ("xor.klayout.xml", b"<report-database>", "not readable XML"),
        ):
            self.altered("die", message, files={"reports/reports/" + name: data})

    def test_rehashed_evidence_that_contradicts_itself(self):
        made = Evidence("shuttle")
        real, base = made.reports(), made.base
        config, sdc, lef = "reports/reports/resolved.json", f"{base}sdc/{TOP}.sdc", f"{base}lef/{TOP}.lef"
        report, lvs_name = "reports/reports/timing-max.rpt", "reports/reports/lvs.netgen.rpt"
        for name, old, new, message in (
            (config, b'"nom", "max"', b'"nom", "max", "slow"', "measured corners differ"),
            (config, b'"nom", "max"', b'"nom"', "measured corners differ"),
            (sdc, b"create_clock", b"set_false_path -from [get_clocks clk]\ncreate_clock", "relax a path"),
            (sdc, b"set_max_fanout 40", b"set_max_fanout 41", "fanout constraint"),
            (config, b'"MAX_FANOUT_CONSTRAINT": 40', b'"MAX_FANOUT_CONSTRAINT": 41', "fanout constraint"),
            (report, b"40    42    -2", b"41    42    -1", "fanout limit"),
            (report, b"40    42    -2", b"39    42    -3", "fanout violations differ"),
            (report, b"a    40    42", b"b0/A    40    42", "instead of its driver"),
            (f"{base}spef/nom/{TOP}.nom.spef", b"b0:A I *D", b"b0:A O *D", "different directions"),
            (f"{base}spef/nom/{TOP}.nom.spef", b":X O *D", b":X I *D", "exactly one driver"),
            (lef, b"  PIN y[7]\n  END y[7]\n", b"", "other pins"),
            (lvs_name, b"Subcircuit pins:", b"Netlists do not match.\nSubcircuit pins:", "Netgen device summary"),
            (lvs_name, b"Cell pin lists", b"foo |(no matching pin)\nCell pin lists", "Netgen device summary"),
            (report, b"   4.1   data arrival", b"   9.9   data arrival", "less its arrival time"),
            (report, b"Found 0 partially", b"Found 5 partially", "without complete extracted values"),
            (report, b"Found 7 unannotated", b"Found 9 unannotated", "unannotated driver count"),
            ("reports/log.txt", b"Running 'OpenROAD.RCX'", b"", "build log does not show"),
            ("reports/log.txt", b"Saving views", b"Flow failed.\nSaving views", "build log does not show"),
        ):
            data = made.files.get(name) or real[name]
            self.assertIn(old, data)
            self.altered("shuttle", message, files={name: data.replace(old, new)})
        self.altered("shuttle", "were not timed", files={report: real[report] + b"There are 5 unconstrained endpoints.\n"})
        self.altered("shuttle", "does not end in a pass", files={
            "reports/precheck/log.txt": made.files["reports/precheck/log.txt"] + b"CRITICAL: stopped\n"})

    def test_netgen_cannot_add_a_pin_and_increase_both_totals_without_a_cell_label(self):
        extra = lvs(TOP).replace("X |X\n", "X |X\nZZ |ZZ\n").replace("nets: 45", "nets: 87")
        self.altered("shuttle", "no matching label", files={"reports/reports/lvs.netgen.rpt": extra.encode()})

    def test_netgen_clips_long_module_names_in_its_two_columns(self):
        top = "tt_um_silico_telemetry_counter_32bits"
        bare = checker.Netlist(netlist(top).decode(), top, "test")
        powered = checker.Netlist(netlist(top, True).decode(), top, "test")
        for size in (31, 32, len(top)):
            with self.subTest(size=size):
                text = lvs(top).replace(": " + top, ": " + top[:size])
                checker.check_lvs(text, top, bare, powered)
        with self.assertRaisesRegex(checker.Problem, "Netgen device summary"):
            checker.check_lvs(lvs(top).replace(": " + top, ": " + top[:30]), top, bare, powered)

    def test_removing_a_fanout_warning_and_both_totals_still_contradicts_the_wiring(self):
        made = Evidence("shuttle")
        metric = "design__max_fanout_violation__count"
        for suffix in ("", *("__corner:" + c for c in CORNERS)):
            made.metrics[metric + suffix] = 1  # leaves just b0/X, omits the 42 loads of a
        for warning in made.result["notes"]:
            if warning["metric"] == metric:
                warning["value"] = 1
        made.record().index().write(self.path)
        self.refused("above the design fanout limit")

    def test_a_missing_fanout_slack_needs_one_extra_load_in_the_netlist(self):
        # b0 drives output y[0] and an extra cell input.
        text = netlist(TOP).decode()
        extra = text.replace("endmodule", "BUF extra (.A(y[0]));\nendmodule")
        one = checker.Netlist(text, TOP, "test")
        two = checker.Netlist(extra, TOP, "test")
        report = timing("max", 0.25, (0, 1, 0), "clk").replace("0    1    -1", "1      2       ")
        ports = checker.port_bits(two, 43, "Unexpected port count")
        rows = checker.check_timing(report, two, "clk", 20, ports)
        self.assertEqual(rows["fanout"], [("b0/X", "1", "2", "-1")])
        for invalid, bare in ((report, one), (report.replace("1      2", "1      3"), two),
                              (report.replace("1      2", "2      3"), two),
                              (report.replace("fanout", "slew"), two),
                              (report.replace("1      2", "1      ?"), two)):
            with self.assertRaises(checker.Problem):
                checker.check_timing(invalid, bare, "clk", 20, ports)

    def test_largest_excess_and_falling_edges(self):
        made = Evidence("shuttle")
        files = made.reports()
        for launch, capture, sound in (("rise", "fall", True), ("fall", "rise", True), ("fall", "fall", True), ("fall", "rise", False)):
            start = 10 * (launch == "fall")
            end = start + (20 if launch == capture else 10) + 20 * (not sound)
            path = "reports/reports/timing-max.rpt"
            text = files[path].decode().replace("0.000000    0.000000   clock clk (rise", f"{start}.0   {start}.0   clock clk ({launch}")
            text = text.replace("20.000000   20.000000   clock clk (rise", f"{end}.0   {end}.0   clock clk ({capture}")
            made = Evidence("shuttle")
            made.files[path] = text.encode()
            made.record().index().write(self.path)
            if sound:
                code, found = self.run_main()
                self.assertEqual(code, 0, found)
                worst = found["largest_excess"]["fanout"]
                self.assertEqual((worst["pin"], worst["over"], worst["corners"]), ("a", 2.0, ["max", "nom"]))
                self.assertNotIn("cap", found["largest_excess"])
            else:
                self.refused("another clock period")

    def test_the_die_clock_must_include_the_input_pad_even_after_reindexing(self):
        made = Evidence("die")
        name = f"{made.base}sdc/{made.top}.sdc"
        sdc = made.files[name]
        for altered in (sdc.replace(b"get_ports {clk_PAD}", b"get_pins {clk_pad/Y}"),
                        sdc.replace(b"get_ports {clk_PAD}", b"get_ports {clk}"),
                        sdc.replace(b"set_propagated_clock", b"# set_propagated_clock"),
                        sdc + b"unset_propagated_clock [all_clocks]\n",
                        sdc.replace(b"set_input_delay 0.0000", b"# set_input_delay 0.0000"),
                        sdc.replace(b"set_input_delay 0.0000", b"set_input_delay 1.0000"),
                        sdc.replace(b"set_output_delay 4.0000", b"set_output_delay 0.0000", 1),
                        sdc.replace(b"-pin_load 0.0729", b"-pin_load 0.0000", 1),
                        sdc.replace(b"0.2500 clk_PAD", b"0.0000 clk_PAD"),
                        sdc + b"set_clock_latency 1 clk_PAD\n"):
            self.altered("die", "external clk_PAD", files={name: altered})
        config = "reports/reports/resolved.json"
        self.altered("die", "external clk_PAD", files={
            config: made.files[config].replace(b'"CLOCK_NET": "clk_PAD"', b'"CLOCK_NET": "clk_pad/Y"')})
        self.altered("die", "external clk_PAD", result={"clock_reference": "clk_pad/Y"})

    def test_the_die_hold_report_must_match_the_corner_paths_and_metrics(self):
        path = "reports/reports/timing-hold-max.rpt"
        original = Evidence("die").reports()[path]
        for old, new, why in (
            (b"max Corner", b"nom Corner", "another corner"),
            (b"Path Type: min", b"Path Type: max", "malformed"),
            (b"3.599999", b"4.600001", "hold slack"),
            (b"0.500001", b"0.499001", "hold slack"),
        ):
            altered = original.replace(old, new)
            self.assertNotEqual(altered, original)
            self.altered("die", why, files={path: altered})
        self.altered("die", "hold slack", files={path: timing("max", 0.6, [], "clk_PAD", hold=True).encode()})

    def test_receiver_is_on_the_right_clock_leg_even_for_an_asynchronous_reset(self):
        net = checker.Netlist(
            "module chip_top(clk_PAD, a);\ninout clk_PAD;\ninput a;\nwire clk;\n"
            "gf180mcu_fd_io__in_s clk_pad (.PAD(clk_PAD), .Y(clk));\n"
            "FF ff (.CLK(clk), .RN(a));\nendmodule\n", "chip_top", "die")
        for hold, what in ((True, "removal check against rising-edge clock"),
                           (False, "recovery check against rising-edge clock"),
                           (False, "rising edge-triggered flip-flop clocked by")):
            edge = 0 if hold else 20
            receiver = (
                f" 0.0 0.0 {edge}.0 ^ clk_PAD (inout)\n   clk_PAD (net)\n"
                f" 0.0 0.0 {edge}.0 ^ clk_pad/PAD (gf180mcu_fd_io__in_s)\n"
                f" 0.1 1.0 {edge + 1}.0 ^ clk_pad/Y (gf180mcu_fd_io__in_s)\n   clk (net)\n"
                f" 0.1 0.0 {edge + 1}.0 ^ ff/CLK (FF)\n")
            msg = timing("nom", 0.25, [], "clk_PAD", hold=hold)
            msg = msg.replace("y[0] (output port clocked by", f"ff ({what}")
            msg = msg[:msg.index("0.02    0.0    4.000000 ^ b0/A")] + "0.02 0.1 4.1 ^ ff/RN (FF)\n 4.1   " + msg[msg.index("data arrival time"):]
            at = msg.index("\n", msg.rindex("clock clk_PAD (rise edge)")) + 1
            msg = msg[:at] + receiver + msg[at:]
            checker.check_timing(msg, net, "clk_PAD", 20, {"a", "clk_PAD"}, hold=hold)
            missing = msg.replace(receiver, "")
            misplaced = missing.replace("    1    0.01", "\n" + receiver + "    1    0.01", 1)
            truncated = msg.replace(f"   clk (net)\n 0.1 0.0 {edge + 1}.0 ^ ff/CLK (FF)\n", "")
            for bad in (missing, msg.replace(" 0.1 1.0 ", " 0.1 0.0 "), misplaced, truncated,
                        msg.replace(" 0.1 1.0 ", " 0.1 0.000001 "),
                        msg.replace(f"{edge}.0 ^ clk_PAD", "5.0 ^ clk_PAD"),
                        msg.replace(f"{edge}.0 ^ clk_pad/PAD", "5.0 ^ clk_pad/PAD")):
                with self.assertRaises(checker.Problem):
                    checker.check_timing(bad, net, "clk_PAD", 20, {"a", "clk_PAD"}, hold=hold)
            if not hold:
                # Actual printed GF180 receiver delays and times with different clock loads.
                for period, delay, end in ((65, 1.034728, 66.034721), (8537, 1.032277, 8538.033203)):
                    sample = msg.replace("20.000000", f"{period}.000000").replace("20.0 ^", f"{period}.0 ^")
                    sample = sample.replace("1.0 21.0", f"{delay:.6f} {end:.6f}").replace("21.0 ^", f"{end:.6f} ^")
                    checker.check_timing(sample, net, "clk_PAD", period, {"a", "clk_PAD"})
                    wrong = sample.replace(f"{delay:.6f}", f"{delay + 0.005:.6f}")
                    with self.assertRaisesRegex(checker.Problem, "pad times"):
                        checker.check_timing(wrong, net, "clk_PAD", period, {"a", "clk_PAD"})

    def test_a_forwarded_clock_starts_at_the_port_and_uses_its_receiver(self):
        net = checker.Netlist(
            "module chip_top(clk_PAD, y);\ninout clk_PAD;\noutput y;\nwire clk;\n"
            "gf180mcu_fd_io__in_s clk_pad (.PAD(clk_PAD), .Y(clk));\n"
            "BUF fwd (.A(clk), .X(y));\nendmodule\n", "chip_top", "die")
        for hold in (False, True):
            msg = (
                "Startpoint: clk_PAD (clock source 'clk_PAD')\nEndpoint: y (output port clocked by clk_PAD)\n"
                f"Path Group: clk_PAD\nPath Type: {'min' if hold else 'max'}\n"
                " 0.0 0.0 clock clk_PAD (rise edge)\n"
                " 0.0 0.0 0.0 ^ clk_PAD (inout)\n   clk_PAD (net)\n"
                " 0.0 0.0 0.0 ^ clk_pad/PAD (gf180mcu_fd_io__in_s)\n"
                " 0.1 1.0 1.0 ^ clk_pad/Y (gf180mcu_fd_io__in_s)\n   clk (net)\n"
                " 0.1 0.0 1.0 ^ fwd/A (BUF)\n 0.1 0.2 1.2 ^ fwd/X (BUF)\n   y (net)\n"
                " 0.1 0.0 1.2 ^ y (out)\n 1.2 data arrival time\n")
            msg += (" 0.0 0.0 clock clk_PAD (rise edge)\n -3.0 data required time\n 4.2 slack (MET)\n"
                    if hold else " 20.0 20.0 clock clk_PAD (rise edge)\n 15.0 data required time\n"
                    " 13.8 slack (MET)\nNo paths found.\n")
            checker.check_timing(msg, net, "clk_PAD", 20, {"clk_PAD", "y"}, hold=hold)

    def test_long_period_rounding_never_excuses_a_material_change_or_a_negative_slack(self):
        # Six-decimal times from OpenSTA setup and hold reports in ns.
        net = checker.Netlist(netlist("chip_top").decode(), "chip_top", "timing")
        for hold, period, arrival, required, slack in (
            (False, 250, 1.028256, 250.482071, 249.453796),
            (False, 1000, 1.854500, 799.750061, 797.895508),
            (True, 1000, 501.482819, -199.750000, 701.232849),
            (False, 10000, 2000.958618, 10001.001953, 8000.043945),
            (True, 10000, 1.677298, -1999.750000, 2001.427246),
        ):
            msg = timing("nom", 0.25, [], "clk_PAD", period=period, hold=hold)
            msg = msg.replace("4.1   data arrival", f"{arrival:.6f}   data arrival")
            msg = msg.replace("3.849999" if hold else "4.350001", f"{required:.6f}")
            msg = msg.replace("0.250001", f"{slack:.6f}")
            checker.check_timing(msg, net, "clk_PAD", period, {"a", "y[0]"}, hold=hold)
            with self.assertRaisesRegex(checker.Problem, "slack"):
                checker.check_timing(msg.replace(f"{slack:.6f}", f"{slack + 0.01:.6f}"),
                                     net, "clk_PAD", period, {"a", "y[0]"}, hold=hold)
        tiny = timing("nom", 0, [], "clk_PAD").replace("0.000001   slack", "-0.000001   slack")
        with self.assertRaisesRegex(checker.Problem, "slack"):
            checker.check_timing(tiny, net, "clk_PAD", 20, {"a", "y[0]"})
        self.assertTrue(checker.sdc_time(9999.9902, 9999.99))
        self.assertFalse(checker.sdc_time(9999.9999, 9999.99))

    def test_a_design_without_a_clock_path_passes(self):
        made = Evidence("die")
        for suffix in ("", *("__corner:" + c for c in CORNERS)):
            made.metrics |= dict.fromkeys((f"timing__setup{p}__ws{suffix}" for p in ("", "_r2r")), float("inf"))
        made.result["setup_slack_ns"] = None
        made.record().index().write(self.path)
        self.assertEqual(self.run_main()[0], 0)

    def test_still_flags_agree_with_vector_samples_of_the_same_pins(self):
        direct = "    wire [1:0] seen = {uio_out[5], uo_out[0]};\n"
        vectors = [(0, 0, 0, 0, 32)] * 8 + [(0, 0, 1, 32, 32)]
        checker.check_vector_motion(direct, "direct", "11", vectors)
        for flags in ("10", "01"):
            with self.assertRaisesRegex(checker.Problem, "output marked still"):
                checker.check_vector_motion(direct, "direct", flags, vectors)
        pins = ", ".join(f"uo_out[{i}]" for i in reversed(range(8)))
        bus = "    wire [7:0] seen = {" + pins + "};\n    uio_in[2] = addr[0];\n"
        # A change on the wire when switching bytes is not activity on either bit.
        rows = [(0, 0, 0, 0, 0)] * 8 + [(0, 4, 1, 0, 0)]
        checker.check_vector_motion(bus, "bus", "0000000010", rows)
        rows.append((0, 4, 0, 0, 0))
        checker.check_vector_motion(bus, "bus", "0100000010", rows)
        with self.assertRaisesRegex(checker.Problem, "output marked still"):
            checker.check_vector_motion(bus, "bus", "0000000010", rows)

    def test_wrapper_transcript(self):
        for kind in ("die", "shuttle"):
            for name in ("not_a_port[99]", "b[0]", "a"):
                self.altered(kind, "output activity", result={"outputs_still": [name]})
            text = Evidence(kind).files["reports/tb.txt"].decode()
            key = re.search("key=(.{16})", text)[1]
            for data, message in (
                ("", "one clean pass"),
                (text + text, "one clean pass"),
                (text + "MISMATCH at 7: x\n", "one clean pass"),
                (text + "WRAPPER FAIL errors=1\n", "one clean pass"),
                (text.replace("checks=4000", "checks=3999"), "4000 clocks"),
                (text.replace("known=4000", "known=3999"), "4000 clocks"),
                (text.replace(key, "0" * 16), "another key"),
                ("circuit banner\n" + text, "unexpected simulator output"),
                (text + "diagnostic\n", "unexpected simulator output"),
                ("x" * checker.TRANSCRIPT_BYTES + text, "too large"),
            ):
                self.altered(kind, message, files={"reports/tb.txt": data.encode()})
            wrapper = b"module changed; endmodule\n"
            names = ("reports/chip_core.sv", "reports/chip/src/chip_core.sv")
            if kind == "shuttle":
                names = ("reports/project.v", "project/src/project.v")
            self.altered(kind, "key does not belong", files=dict.fromkeys(names, wrapper))
            self.altered(kind, "another wrapper", files={names[1]: wrapper})

    def test_replay(self):
        made = Evidence("shuttle")
        text, script = made.files["reports/tb.txt"], made.files["project/test/test.py"]
        for files, message in (
            ({"reports/test.txt": b"TESTS=1 PASS=0 FAIL=1 SKIP=0"}, "replay transcript"),
            ({"reports/test.txt": b"TESTS=1 PASS=1 FAIL=0 SKIP=0\n" * 2}, "replay transcript"),
            ({"reports/tb.txt": text.replace(b"VEC 00 01 02 03 04\n", b"")}, "record 200 clocks"),
            ({"reports/tb.txt": text.replace(b"VEC 00", b"VEC xx")}, "record 200 clocks"),
            ({"project/test/test.py": script.replace(b"0x07", b"0x08", 1)}, "does not hold the recorded clocks"),
            ({"reports/build.json": b"{}"}, "build settings differ"),
            ({"project/src/demo.v": b"module other; endmodule\n"}, "another source file"),
        ):
            self.altered("shuttle", message, files=files)
        for result in ({"replay_passed": False}, {"replay_vectors": 199}):
            self.altered("shuttle", "does not cover 200 clocks", result=result)

    def test_precheck(self):
        self.altered("shuttle", "build log does not show", files={"reports/log.txt": b"Unrelated design\n"})
        log = "reports/precheck/log.txt"
        raw = Evidence("shuttle").files[log]
        self.altered("shuttle", "identify this kit", files={log: raw.splitlines()[-1]})
        self.altered("shuttle", "identify this kit", files={log: raw.replace(b"sky130A", b"ihp-sg13g2")})
        self.altered("shuttle", "does not end in a pass", files={log: raw + b"failure\n"})
        self.altered("shuttle", "does not end in a pass", files={log: raw + b"ERROR: layout did not match\n"})
        self.altered("shuttle", "does not end in a pass", files={log: raw + b"INFO: Precheck failed\n"})
        made = Evidence("shuttle")
        made.files[log] += b"Magic 8.3\nLEF read: Processed 479 lines.\n"
        made.record().index().write(self.path)
        self.assertEqual(self.run_main()[0], 0)
        name = "reports/precheck/results.xml"
        good = Evidence("shuttle").files[name]
        for data, message in (
            (good.replace(b'"DRC" />', b'"DRC"><failure /></testcase>'), "not a clean pass"),
            (good.replace(b'"DRC" />', b'"DRC"><skipped /></testcase>'), "not a clean pass"),
            (good.replace(b"</testsuites>", b"<error /></testsuites>"), "not a clean pass"),
            (b"<testsuites />", "not a clean pass"),
            (good.replace(b"Pins", b"Other"), "precheck differs"),
            (b'<!DOCTYPE x [<!ENTITY a "b">]>' + good, "not allowed"),
            (b"<testsuites>", "not readable XML"),
        ):
            self.altered("shuttle", message, files={name: data})
        self.altered("shuttle", "precheck differs", result={"precheck_passed": False})
        self.altered("shuttle", "does not end in a pass", files={"reports/precheck/log.txt": b"failed\n"})


if __name__ == "__main__":
    unittest.main()
