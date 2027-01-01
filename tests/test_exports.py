"""Independent export readback, strict archived limits and comparison of reruns."""

import contextlib
import hashlib
import io
import json
import math
import struct
import tempfile
import tomllib
import unittest
import warnings
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from harness import build, cli, context, export_checks, exports, provenance, rtl_views, verilog
from tests import test_rtl_evidence as physical
from tests.test_structured_verdicts import mapped, receipt, seal

IMAGE = "sha256:" + "5" * 64


def gds(dates=1, coordinate=10):
    """Minimal framed bytes to isolate exactly which records may change."""
    def record(kind, value=b""):
        return struct.pack(">HH", len(value) + 4, kind) + value

    when = bytes([dates]) * 24
    return b"".join((
        record(0x0002, b"\x00\x03"), record(0x0102, when), record(0x0206, b"test"),
        record(0x0305, bytes(16)), record(0x0502, when), record(0x0606, b"cell"),
        record(0x0800), record(0x1003, struct.pack(">ii", coordinate, 20)),
        record(0x1100), record(0x0700), record(0x0400),
    ))


def encoded(value):
    return json.dumps(value).encode()


def hashes(files):
    return {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}


def routed(row):
    return encoded({**{v: row[k] for k, v in export_checks.SIGNOFF.items()},
                    **dict.fromkeys(export_checks.FLOW_COUNTS, 0), "power__total": .001,
                    "design__die__bbox": "0.0 0.0 120.0 100.0", "design__die__area": 12000.0})


def write_routed_multiplier(final, row):
    """Keep simulated layout reports consistent for tests of the enclosing workflows."""
    width, height = (round(row[k] * 1e6) for k in ("width_mm", "height_mm"))
    measured = {v: row[k] for k, v in export_checks.SIGNOFF.items()}
    measured.update(dict.fromkeys(export_checks.FLOW_COUNTS, 0))
    measured.update(design__die__bbox=f"0 0 {width / 1000} {height / 1000}",
                    design__die__area=width * height / 1e6)
    (final / "metrics.json").write_text(json.dumps(measured))
    (final / "gds/mul16.gds").write_bytes(gds())
    (final / "def/mul16.def").write_text(f"UNITS DISTANCE MICRONS 1000 ;\nDIEAREA ( 0 0 ) ( {width} {height} ) ;\n")


def ota_data():
    row = dict(gain_db=45, ugb_mhz=5, power_uw=36, vdd_ua=20, input_ua=0, bias_v=0.7,
               output_v=0.85, pm_deg=72, fom=500)
    corners = dict.fromkeys(("tt_27", "ss_27", "ff_27", "sf_27", "fs_27", "tt_-40", "tt_125"), row)
    measured = {k: row[k] for k in export_checks.WORST}
    measured["corners"] = corners
    samples = {str(k): dict(row, output_v=0.8 + k / 1000) for k in range(101, 109)}
    return dict(measured, pre_layout=measured, mismatch=dict(count=8, passed=8, samples=samples,
                temperature=27, corner="tt_mm"), sample_pass_pct=100)


def complete_metrics(job, metrics):
    clock = job["clock"]
    raw = {**metrics, **dict.fromkeys(verilog.layout_flow.DETAIL_COUNTS, 0), "design__instance__count": 1,
           "design__instance__count__class:sequential_cell" if clock else "design__instance__count__class:inverter": 1}
    for mode in ("setup", "hold"):
        if f"timing__{mode}__ws" in raw:
            raw[f"timing__{mode}__wns"] = raw[f"timing__{mode}__tns"] = 0
            raw[f"timing__{mode}_r2r__ws"] = raw[f"timing__{mode}__ws"] if clock else math.inf
    for k, v in list(raw.items()):
        if k.startswith(("timing__", "design__max_")) and not k.startswith("timing__drv__"):
            for corner in verilog.layout_flow.FINAL_CORNERS[job["kit"]]:
                raw[k + "__corner:" + corner] = v
    return raw


def view_files(job, pin, cell):
    top, kit = job["top"], job["kit"]
    a, y = ("CLK", "Q") if job["clock"] else ("A", "Y")
    lef = f"VERSION 5.7 ;\nMACRO {top}\n  SIZE 120.000 BY 100.000 ;\n"
    for name, direction, use in ((pin, "INPUT", "SIGNAL"), ("y", "OUTPUT", "SIGNAL"),
                                 ("VPWR", "INOUT", "POWER"), ("VGND", "INOUT", "GROUND")):
        lef += (f"  PIN {name}\n    DIRECTION {direction} ;\n    USE {use} ;\n    PORT\n"
                f"      LAYER met1 ;\n        RECT 1 1 2 2 ;\n    END\n  END {name}\n")
    yield f"lef/{top}.lef", (lef + f"END {top}\nEND LIBRARY\n").encode()
    for name, rc in verilog.layout_flow.wire_views(top, kit).items():
        cap = {"min": 0.125, "nom": 0.25, "max": 0.5}[rc]
        text = (f'*SPEF "ieee 1481-1999"\n*DESIGN "{top}"\n*C_UNIT 1 PF\n*R_UNIT 1 OHM\n'
                f'*NAME_MAP\n*1 u\n*PORTS\n{pin} I\ny O\n')
        for port, sense, term, kind in ((pin, "I", a, "I"), ("y", "O", y, "O")):
            text += (f"*D_NET {port} {2 * cap}\n*CONN\n*P {port} {sense}\n*I *1:{term} {kind} *D {cell}\n"
                     f"*CAP\n1 {port} {cap}\n2 *1:{term} {cap}\n*RES\n1 {port} *1:{term} 2.5\n*END\n")
        yield name, text.encode()
    checks = ("  (TIMINGCHECK\n    (SETUP (posedge D) (posedge CLK) (0.1:0.1:0.1))\n"
              "    (HOLD (posedge D) (posedge CLK) (-0.1:0.0:0.1))\n  )\n") if job["clock"] else ""
    for name, corner in verilog.layout_flow.delay_views(top, kit).items():
        rc, lib = corner.split("_", 1)
        voltage, temp = rtl_views.PVT[lib]
        delay = {"min": "0.1", "nom": "0.2", "max": "0.3"}[rc]
        yield name, (f'(DELAYFILE\n (DESIGN "{top}")\n (VOLTAGE {voltage}::{voltage})\n'
                     f' (TEMPERATURE {temp}::{temp})\n (TIMESCALE 1ns)\n (CELL\n  (CELLTYPE "{top}")\n'
                     f'  (INSTANCE)\n  (DELAY (ABSOLUTE\n    (INTERCONNECT {pin} u.{a} ({delay}:{delay}:{delay}))\n'
                     f'    (INTERCONNECT u.{y} y (0.1:0.1:0.1))\n  )))\n (CELL\n  (CELLTYPE "{cell}")\n'
                     f'  (INSTANCE u)\n  (DELAY (ABSOLUTE\n    (IOPATH {a} {y} (0.2:0.2:0.2))\n  ))\n{checks} )\n)\n').encode()


def view_metrics(job, outputs):
    flow = verilog.layout_flow
    top, kit = job["top"], job["kit"]
    return dict(slew_typical=0, cap_typical=0, fanout_typical=0, output_load_ff=33.442 if kit == "sky130A" else 6,
                spef_sum_pf={rc: flow.spef_total(outputs[name])[1] for name, rc in flow.wire_views(top, kit).items()},
                sdf_sum_ns={corner: flow.delay_total(outputs[name]) for name, corner in flow.delay_views(top, kit).items()})


def rtl_outputs(job, metrics):
    """Small OpenROAD-style files, shared with the saved-run tests."""
    top, clock = job["top"], job["clock"]
    pin = clock or "a"
    cell = physical.CELL[job["kit"]] if clock else "sky130_fd_sc_hd__inv_2"
    bare = (f"module {top} ({pin}, y);\n input {pin};\n output y;\n"
            f" {cell} u (.{'CLK' if clock else 'A'}({pin}), .{'Q' if clock else 'Y'}(y));\nendmodule\n")
    powered = bare.replace(", y);", ", y, VPWR, VGND);\n inout VPWR;\n inout VGND;")
    powered = powered.replace("(y));", "(y)" + physical.SUPPLY[job["kit"]] + ");")
    metrics = dict(metrics, route__net=2, design__inferred_latch__count=0)
    record = physical.record
    boundary = (record(0x0800) + record(0x0D02, b"\0\x01") + record(0x0E02, bytes(2))
                + record(0x1003, struct.pack(">10i", 1, 1, 1, 9, 9, 9, 9, 1, 1, 1)) + record(0x1100))
    label = record(0x2B02, b"\x00=") + record(0x2C06, b"u\0")
    placement = physical.placement(cell, 300, 400, label)
    shapes = physical.gds((cell, [boundary]), (top, [boundary, placement]))
    shapes = shapes.replace(record(0x0305, bytes(16)), record(0x0305, bytes.fromhex("3e4189374bc6a7f03944b82fa09b5a54")))
    return {
        f"gds/{top}.gds": shapes,
        f"nl/{top}.nl.v": bare.encode(), f"pnl/{top}.pnl.v": powered.encode(),
        f"sdc/{top}.sdc": physical.sdc(job, port=pin, inputs=() if clock else (pin,), outputs=("y",)),
        "metrics.json": encoded(complete_metrics(job, metrics)),
        **dict(view_files(job, pin, cell)),
    }


def rtl_files(clock="clk"):
    job = dict(top="shift", clock=clock, mhz=50, period_ns=20.0, kit="sky130A", bench="tb")
    layout = dict.fromkeys(verilog.CHECKS, 0)
    layout.update(setup_ns=1.5, hold_ns=0.1, area_um2=12000, width_um=120, height_um=100, power_w=.001)
    outputs = rtl_outputs(job, json.loads(routed(layout)))
    layout.update(view_metrics(job, outputs))
    layout.update(finished=True, gates="pass", gate_result=receipt(), flow_errors=0,
                  gds_sha256=hashes(outputs)["gds/shift.gds"], output_sha256=hashes(outputs))
    result = dict(simulation=receipt(), gates=mapped(),
                  test_mark=context.digest(["module shift; endmodule", "module tb; endmodule", job]),
                  synthesis=dict(cells=8, flops=int(bool(clock)), latches=[], area_um2=25.0),
                  timing=dict(slow=dict(setup=1., period=2.), typical=dict(setup=2., period=1.6),
                              unclocked=0, generated=0, gated=0, loops=0), layout=layout)
    seal(result)
    recipe = (verilog.RECIPE / "run.py").read_bytes()
    info = dict(image_id=IMAGE, recipe_sha256=hashlib.sha256(recipe).hexdigest(), **provenance.describe(None))
    readme = (f"shift: files and results from Silicø\n{verilog.constraint_line(job)} on sky130A.\n"
              "The testbench reported 4 checks in each RTL, mapped and startup simulation. "
              "The routed gates reported the same 4 checks. "
              "For timing replay use 33.442 fF per output. The SDC rounds loads to four decimal places in pF.")
    return {"job.json": encoded(job), "job-layout.json": encoded(dict(job, layout=True)),
            "design.v": b"module shift; endmodule", "tb.v": b"module tb; endmodule", "run.py": recipe,
            "result.json": encoded(result), "provenance.json": encoded(info), "README.txt": readme.encode(),
            **{"layout/" + k: v for k, v in outputs.items()}}


class ExportTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.home / "example.zip"
        self.enterContext(patch.object(cli.subprocess, "run", side_effect=AssertionError("external command")))
        self.enterContext(patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError("unpacked")))
        self.enterContext(patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError("unpacked")))

    def write(self, files, extra=()):
        with zipfile.ZipFile(self.path, "w", zipfile.ZIP_DEFLATED) as z:
            for k, v in [*files.items(), *extra]:
                z.writestr(k, v)
        return self.path

    def example(self, name="mul16"):
        task = cli.load_task(name)
        files = context.inputs(task["dir"])
        files["task.toml"] = build.config_for(files["task.toml"], name, {})
        spec = tomllib.loads(files["task.toml"])
        metrics = {limit["metric"]: limit.get("min", 0) for limit in spec["constraints"]}
        metrics[spec["objective"]["metric"]] = 3.25
        if name == "ota":
            metrics.update(ota_data())
        else:
            metrics.update(clock_ns=20, latency_cycles=1, tmin_ns=3.25, delay_ns=3.25, area_um2=1000,
                           width_mm=.12, height_mm=.1, footprint_mm2=.012)
        info = dict(cli.judge(spec, metrics), metrics=metrics, task=name, state="Passed",
                    snapshot=context.digest(files), image_id=IMAGE, clock=None if name == "ota" else 20,
                    **provenance.describe(None))
        payload = {"task/" + k: v.encode() for k, v in files.items()}
        payload["README.txt"] = b"Fixture"
        for k in build.OUTPUTS[name]:
            if k != "violations.tsv":
                payload["results/" + k] = gds() if k.endswith(".gds") else b"fixture"
        payload["results/metrics.json"] = encoded(metrics)
        if name == "ota":
            payload["results/lvs.log"] = b"Cell pin lists are equivalent.\nFinal result: Circuits match uniquely."
            payload["results/extracted.spice"] = b".subckt ota vinp vinn vout vdd vss ibias\nC1 x y 1f\n.ends\n"
        else:
            payload["results/gate.log"] = b"METRIC latency_cycles 1\nTB PASS\n"
            payload["results/" + build.FINAL + "metrics.json"] = routed(metrics)
            if name == "popcount32":
                payload["results/netlist.v"] = b"module popcount32(clk, a, count);"
                payload["results/obligation.v"] = payload["task/eval/obligation.v"]
                payload["results/word.aig"] = b"aig 99 70 0 1 29\n"
                payload["results/reduced.aig"] = b"aig 70 70 0 1 0\n0\nc\n"
                payload["results/proof.log"] = b"UNSATISFIABLE  Time = 0.02 sec\n"
        return info, payload

    def write_example(self, info, payload):
        return self.write({**payload, "manifest.json": encoded(dict(info, hashes=hashes(payload)))})

    def write_rtl(self, payload):
        sums = "".join(f"{h}  {k}\n" for k, h in hashes(payload).items())
        return self.write({**payload, "SHA256SUMS": sums.encode()})

    def test_population_count_requires_the_recorded_proof(self):
        info, payload = self.example("popcount32")
        proof = exports.verify(self.write_example(info, payload))["checks"]["count_proof"]
        self.assertEqual(proof, dict(words=2**32, state_bits=6))
        for file, value in (("word.aig", b"aig 99 64 0 1 29\n"), ("netlist.v", b"unrelated"),
                            ("reduced.aig", b"aig 70 70 0 1 0\n1\n"), ("proof.log", b"SATISFIABLE Time = 0"),
                            ("proof.log", b"TIMEOUT\nUNSATISFIABLE Time = 0"), ("obligation.v", b"assign diff = 0;")):
            with self.subTest(file=file), self.assertRaises(ValueError):
                exports.verify(self.write_example(info, {**payload, "results/" + file: value}))

    def test_examples_are_read_without_execution_or_extraction(self):
        for name in (*build.GATES, "ota"):
            with self.subTest(name=name):
                info, payload = self.example(name)
                path = self.write_example(info, payload)
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                report = exports.verify(path, expected=digest.upper())
                self.assertEqual(report["name"], name)
                self.assertEqual(report["checked_files"], len(payload))
                self.assertTrue(report["expected_sha256_checked"])
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    exports.verify(path, expected="0" * 64)

    def candidate(self, folder, name):
        info, files = self.example(name)
        info["image"] = "image:1"
        for key, data in files.items():
            path = folder / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return info

    def test_all_supported_layouts_are_checked_before_the_download_is_offered(self):
        for name in (*build.GATES, "ota"):
            with self.subTest(name=name):
                folder = self.home / name
                info = self.candidate(folder, name)
                build.package(folder, folder / "results", info)
                archive = folder / "verified.zip"
                self.assertEqual(info["archive"], build.sha(archive))
                self.assertEqual(exports.verify(archive, expected=info["archive"])["name"], name)

    def test_unmeasured_or_failed_checks_never_get_a_verified_filename(self):
        for name in (*build.GATES, "ota"):
            with self.subTest(name=name):
                folder = self.home / name
                info = self.candidate(folder, name)
                if name == "ota":
                    (folder / "results/lvs.log").write_text("Circuits do not match")
                else:
                    final = folder / "results" / build.FINAL / "metrics.json"
                    data = json.loads(final.read_text())
                    data["design__power_grid_violation__count"] = 1
                    final.write_bytes(encoded(data))
                with self.assertRaisesRegex(ValueError, "flow check|OTA match"):
                    build.package(folder, folder / "results", info)
                self.assertFalse((folder / "verified.zip").exists())
                self.assertNotIn("archive", info)

    def test_secondary_flow_checks_are_required_on_every_digital_example(self):
        key = "results/" + build.FINAL + "metrics.json"
        for task in build.GATES:
            info, files = self.example(task)
            original = json.loads(files[key])
            for source in export_checks.FLOW_COUNTS:
                for bad in (None, 1, False):
                    with self.subTest(task=task, check=source, count=bad):
                        data = original.copy()
                        if bad is None:
                            del data[source]
                        else:
                            data[source] = bad
                        files[key] = encoded(data)
                        with self.assertRaisesRegex(ValueError, source):
                            exports.verify(self.write_example(info, files))

    def test_zero_cycle_multiplier_is_allowed_only_if_the_routed_bench_agrees(self):
        info, files = self.example("mul16")
        info["metrics"]["latency_cycles"] = 0
        files["results/metrics.json"] = encoded(info["metrics"])
        with self.assertRaisesRegex(ValueError, "latency"):
            exports.verify(self.write_example(info, files))
        files["results/gate.log"] = b"METRIC latency_cycles 0\nTB PASS\n"
        self.assertEqual(exports.verify(self.write_example(info, files))["name"], "mul16")

    def test_a_missing_path_sentinel_cannot_pass_as_positive_slack(self):
        info, files = self.example("mul16")
        for key in ("setup_ns", "hold_ns"):
            info["metrics"][key] = 1e30
            files["results/metrics.json"] = encoded(info["metrics"])
            files["results/" + build.FINAL + "metrics.json"] = routed(info["metrics"])
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "timing"):
                exports.verify(self.write_example(info, files))
            info["metrics"][key] = 0

    def test_changing_measurements_or_losing_limits_cannot_create_a_pass(self):
        info, files = self.example()
        for change in (dict(passed=1), dict(score=True), dict(rank=[1, 0]), dict(failed=["x"]),
                       dict(state="Failed"), dict(metrics={}), dict(snapshot="bad"), dict(clock=0)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                exports.verify(self.write_example({**info, **change}, files))
        metrics = dict(info["metrics"], setup_ns=-0.1)
        files["results/metrics.json"] = encoded(metrics)
        # Recompute the manifest and remove all limits from the archived task.
        files["task/task.toml"] = files["task/task.toml"].split(b"[[constraints]]")[0] + b"\n[implementation]\nlayout=true\nclock=20\n"
        info.update(metrics=metrics, snapshot=context.digest({k[5:]: v.decode() for k, v in files.items() if k.startswith("task/")}))
        with self.assertRaisesRegex(ValueError, "did not pass"):
            exports.verify(self.write_example(info, files))

    def test_source_and_raw_results_are_bound(self):
        info, original = self.example()
        for path in ("task/design/mul16.v", "results/metrics.json", "task/eval/run.py", "task/spec.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                exports.verify(self.write_example(info, {**original, path: b"{}"}))
        with self.assertRaises(ValueError):
            exports.verify(self.write_example(info, {**original, "extra": b"x"}))

    def test_tool_information_keeps_only_the_public_registry_location(self):
        digest = "hpretl/iic-osic-tools@" + IMAGE
        meta = provenance.describe("internal/dev:one", "linux/arm64", [digest, "internal/dev@" + IMAGE])
        self.assertEqual(meta["image_digests"], [digest])
        text = provenance.instructions(dict(meta, image_id=IMAGE))
        self.assertIn(cli.VERSION, text)
        self.assertIn("docker pull --platform linux/arm64 " + digest, text)
        self.assertNotIn("internal/dev", text)

    def test_a_passing_summary_cannot_contradict_its_supporting_files(self):
        info, files = self.example("ota")
        for owner, key, value in ((info["metrics"]["mismatch"], "passed", 0),
                                  (info["metrics"]["corners"]["tt_27"], "gain_db", 1),
                                  (info["metrics"]["mismatch"]["samples"]["101"], "power_uw", 39)):
            with self.subTest(key=key), patch.dict(owner, {key: value}), self.assertRaises(ValueError):
                files["results/metrics.json"] = encoded(info["metrics"])
                exports.verify(self.write_example(info, files))
        for row in info["metrics"]["mismatch"]["samples"].values():
            row["gain_db"] = 20
        info["metrics"]["mismatch"]["passed"] = 0
        info["metrics"]["sample_pass_pct"] = 0
        files["results/metrics.json"] = encoded(info["metrics"])
        report = exports.verify(self.write_example(info, files))
        self.assertEqual(report["checks"]["mismatch"], dict(count=8, passed=0, minimum_pct=0, advisory=True))
        with self.assertRaisesRegex(ValueError, "threshold"):
            exports.verify(self.write_example(dict(info, min_pass=50), files))
        with self.assertRaisesRegex(ValueError, "sample count"):
            exports.verify(self.write_example(dict(info, samples=9), files))
        for path in ("results/lvs.log", "results/extracted.spice"):
            with self.subTest(name=path), self.assertRaises(ValueError):
                exports.verify(self.write_example(info, {**files, path: b"unrelated"}))
        info, files = self.example()
        for path, value in (("results/gate.log", b"TB FAIL"),
                            ("results/" + build.FINAL + "metrics.json", routed(dict(info["metrics"], setup_ns=9.9)))):
            with self.subTest(name=path), self.assertRaises(ValueError):
                exports.verify(self.write_example(info, {**files, path: value}))

    def test_a_studio_objective_survives_the_export(self):
        info, files = self.example()
        spec = files["task/task.toml"].replace(b'metric = "adp"', b'metric = "area_um2"')
        files["task/task.toml"] = spec
        info.update(cli.judge(tomllib.loads(spec.decode()), info["metrics"]))
        info["snapshot"] = context.digest({k[5:]: v.decode() for k, v in files.items() if k.startswith("task/")})
        self.assertEqual(exports.verify(self.write_example(info, files))["checks"]["score"], 1000)

    def test_an_ambiguous_or_oversized_zip_fails_closed(self):
        info, files = self.example()
        body = {**files, "manifest.json": encoded(dict(info, hashes=hashes(files)))}
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        for extra in ("../out", "/tmp/file", "a\\b", "a//b", "a/./b", "a:b", "Readme.txt", "README.txt", link):
            with warnings.catch_warnings(), self.subTest(path=extra), self.assertRaises(ValueError):
                warnings.simplefilter("ignore", UserWarning)
                exports.verify(self.write(body, [(extra, b"data")]))
        with patch.object(exports, "FILE_LIMIT", 40), self.assertRaises(ValueError):
            exports.verify(self.write(body))
        for bad in (b"{", b'{"a": 4, "a": 5}', b'{"a": NaN}', b'{"a": 1e500}', b'[]'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                exports.verify(self.write({**body, "manifest.json": bad}))
        self.path.write_bytes(b"not an archive")
        with self.assertRaises(ValueError):
            exports.verify(self.path)

    def test_gds_dates_only(self):
        a = exports.gds_digest(gds())
        self.assertEqual(a, exports.gds_digest(gds(2)))
        self.assertNotEqual(a, exports.gds_digest(gds(1, 6)))
        for broken in (b"", gds()[:50], gds() + b"x", gds().replace(b"\x00\x1c\x05\x02", b"\x00\x1a\x05\x02"),
                       gds()[:-4], gds().replace(b"\x00\x0c\x10\x03", b"\x00\x0c\x05\x02")):
            with self.subTest(size=len(broken)), self.assertRaises(ValueError):
                exports.gds_digest(broken)

    def test_rerun_checks_measurements_and_every_other_gds_byte(self):
        info, files = self.example("ota")
        path = self.write_example(info, files)
        results = self.home / "metrics.json"
        layout = self.home / "ota.gds"
        results.write_bytes(files["results/metrics.json"])
        for key in ("extracted.spice", "lvs.log"):
            (self.home / key).write_bytes(files["results/" + key])
        layout.write_bytes(gds(2))
        result = exports.verify(path, rerun=self.home)
        self.assertFalse(result["comparison"]["gds_identical"])
        self.assertFalse(result["comparison"]["checked_inputs"])
        layout.write_bytes(gds(3, 60))
        with self.assertRaisesRegex(ValueError, "beyond dates"):
            exports.verify(path, rerun=self.home)
        self.assertIsNone(result["comparison"]["netlists_match"])
        layout.write_bytes(gds())
        results.write_bytes(encoded(dict(info["metrics"], power_uw=1)))
        with self.assertRaisesRegex(ValueError, "Inconsistent OTA corner measurements"):
            exports.verify(path, rerun=self.home)
        results.write_bytes(files["results/metrics.json"])
        (self.home / "lvs.log").write_text("Circuits do not match")
        with self.assertRaisesRegex(ValueError, "Missing OTA match"):
            exports.verify(path, rerun=self.home)

    def test_verilog_zip_requires_a_complete_passing_layout(self):
        files = rtl_files()
        original = exports.verify(self.write_rtl(files))
        self.assertEqual(original["name"], "shift")
        self.assertEqual(original["checks"]["testbench_checks"], 4)
        again = exports.verify(self.write_rtl(files))
        exports.compare(again, original)
        self.assertTrue(again["comparison"]["gds_identical"])
        self.assertTrue(again["comparison"]["checked_inputs"])
        for key in ("run.py", "provenance.json", "layout/gds/shift.gds", "layout/nl/shift.nl.v", "job-layout.json"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                exports.verify(self.write_rtl({**files, key: b"{}"}))
        for section, change in (("layout", {"slew_errors": 1}), ("layout", {"finished": False}),
                                ("layout", {"hold_ns": None}), ("simulation", {"verdict": "silent"}),
                                ("gates", {"startup": {}}), ("timing", {"unclocked": 1}), ("synthesis", {"cells": 0})):
            data = json.loads(files["result.json"])
            data[section].update(change)
            seal(data)
            with self.subTest(section=section, change=change), self.assertRaises(ValueError):
                exports.verify(self.write_rtl({**files, "result.json": encoded(data)}))

    def test_virtual_clock_is_separate_from_a_design_clock_in_the_receipt_and_cli(self):
        files = rtl_files(clock="")
        path = self.write_rtl(files)
        checks = exports.verify(path)["checks"]
        self.assertEqual(checks["virtual_clock_ns"], 20)
        self.assertNotIn("clock_ns", checks)
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            exports.command(SimpleNamespace(archive=path, sha256=None, compare=None, rerun=None, json=False))
        self.assertIn("No clock input", text.getvalue())
        self.assertNotIn("Clock 20 ns", text.getvalue())

    def test_a_repacked_zip_needs_all_five_matching_test_results(self):
        files = rtl_files()
        for field in ("design.v", "tb.v"):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Open Verilog"):
                exports.verify(self.write_rtl({**files, field: files[field] + b"\n"}))
        for change in (None, receipt(5), {"checks": 4.0}, {"protocol": None}, {"lines": ["PASS"]},
                       {"lines": ["T=1 FAIL 0", "SILICO_RESULT PASS 4/4"]}, {"verdict": "fail"}):
            for path in (("simulation",), ("gates",), ("gates", "startup_results", "0"),
                         ("gates", "startup_results", "1"), ("layout", "gate_result")):
                data = json.loads(files["result.json"])
                parent = data
                for key in path[:-1]:
                    parent = parent[key]
                if change is None:
                    del parent[path[-1]]
                else:
                    parent[path[-1]].update(change)
                # Even if the checksums and test digest are rebuilt, the
                # verifier still has to re-read every individual result.
                seal(data)
                with self.subTest(stage=path, change=change), self.assertRaisesRegex(ValueError, "Open Verilog"):
                    exports.verify(self.write_rtl({**files, "result.json": encoded(data)}))

    def test_same_version_different_recipe_identifies_the_exact_build_needed(self):
        files = rtl_files()
        installed = hashlib.sha256(files["run.py"]).hexdigest()
        files["run.py"] += b"\n# earlier version\n"
        with self.assertRaisesRegex(ValueError, "differs from the export record"):
            exports.verify(self.write_rtl(files))
        archived = hashlib.sha256(files["run.py"]).hexdigest()
        info = json.loads(files["provenance.json"])
        files["provenance.json"] = encoded(dict(info, recipe_sha256=archived))
        with self.assertRaisesRegex(ValueError, f"Different Verilog recipe.*{archived}.*{installed}"):
            exports.verify(self.write_rtl(files))

    def test_output_trials_must_name_the_routed_bits_even_after_resealing(self):
        files = rtl_files()
        key = "layout/nl/shift.nl.v"
        for change in (b"output [7:0] y", b"output z", b"input y", b"output y; output z"):
            data = json.loads(files["result.json"])
            net = files[key].replace(b"output y", change)
            data["layout"]["output_sha256"]["nl/shift.nl.v"] = hashlib.sha256(net).hexdigest()
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "routed ports"):
                exports.verify(self.write_rtl({**files, key: net, "result.json": encoded(seal(data))}))
        for signal in ("clk", "y[0]", "y[42]", "unknown"):
            data = json.loads(files["result.json"])
            data["gates"]["output_test"]["trials"][0]["signal"] = signal
            with self.subTest(signal=signal), self.assertRaisesRegex(ValueError, "routed ports"):
                exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))

    def test_output_ports_can_be_reordered_and_wide_buses_can_be_sampled(self):
        job = dict(top="wide", clock="clk")
        net = (b"// generated\nmodule wide (clk, ready, d, q, rst_n);\n input clk; output ready;"
               b" output [2:-1] d; /* output ghost; */ output [1:80] q; input rst_n;\nendmodule\n")
        # The original Yosys order was q, ready, d. Bit 0 is the right end.
        names = [f"q[{i}]" for i in range(80, 0, -1)] + ["ready", "d[-1]", "d[0]", "d[1]", "d[2]"]
        widths = [80, 1, 4]
        sampled = verilog.layout_flow.sampled_bits(len(names), widths)
        trials = [dict(bit=i, signal=names[i]) for i in sampled]
        self.assertEqual(len(trials), 64)
        probe = dict(widths=widths, bits=len(names), trials=trials, resets={"rst_n": 0, "internal_reset_42": 1})
        export_checks.rtl_pins(net, job, probe)
        for edit in (dict(resets={"ghost": 0}), dict(resets={"ready": 0}), dict(widths=[80, 4, 1]),
                     dict(widths=[80, 1, 2, 2]), dict(trials=[dict(trials[0], signal="q[1]"), *trials[1:]])):
            with self.subTest(change=edit.keys()), self.assertRaisesRegex(ValueError, "routed ports"):
                export_checks.rtl_pins(net, job, {**probe, **edit})
        for bad in (net.replace(b"[1:80]", b"[80:1]"), net.replace(b"input clk", b"input [1:0] clk"),
                    net.replace(b"endmodule", b""), net.replace(b"ready,", b"clk,"), b"module wide; endmodule"):
            with self.subTest(net=bad), self.assertRaisesRegex(ValueError, "routed ports"):
                export_checks.rtl_pins(bad, job, probe)

    def test_contradictions_in_the_enclosing_reports_do_not_certify_a_pass(self):
        files = rtl_files()
        for path in ("", "synthesis", "timing", "timing.slow", "timing.typical", "timing.path", "layout"):
            for flag in (dict(timed_out=True), dict(exit_code=23), dict(error="tool failed")):
                data = json.loads(files["result.json"])
                data["timing"]["path"] = dict(ends=[], lines=[])
                row = data
                for key in path.split(".") if path else ():
                    row = row[key]
                row.update(flag)
                with self.subTest(path=path, flag=flag), self.assertRaisesRegex(ValueError, "Open Verilog"):
                    exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))
        data = json.loads(files["result.json"])
        data["lint"] = [dict(code="MULTIDRIVEN", text="multiple combinational drivers")]
        with self.assertRaisesRegex(ValueError, "Open Verilog"):
            exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))

    def test_estimate_reconciles_slack_with_the_job_period_and_measured_path(self):
        files = rtl_files()
        for key in ("slow", "typical"):
            for edit in (dict(setup=1., period=25.), dict(setup=-1., period=7.79),
                         dict(setup=9.8681, period=19.999), dict(setup=1., period=0.000001)):
                data = json.loads(files["result.json"])
                data["timing"][key].update(edit)
                with self.subTest(corner=key, edit=edit), self.assertRaisesRegex(ValueError, "Open Verilog"):
                    exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))
        data = json.loads(files["result.json"])
        data["timing"]["slow"] = dict(setup=0.0001, period=20.0003)
        data["timing"]["path"] = dict(ends=[], lines=["   0.0000   slack (MET)"])
        exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))
        data["timing"]["slow"] = dict(setup=1., period=19.)
        for line in ("  2.001   slack (MET)", " -0.5  slack (VIOLATED)", " 1.0 slack (VIOLATED)"):
            data["timing"]["path"]["lines"] = [line]
            with self.subTest(line=line), self.assertRaisesRegex(ValueError, "Open Verilog"):
                exports.verify(self.write_rtl({**files, "result.json": encoded(seal(data))}))

    def test_selected_retry_must_match_the_actual_layout_even_with_rebuilt_checksums(self):
        files = rtl_files()
        saved = json.loads(files["result.json"])
        first = dict(saved["layout"], cap_errors=1, clock_buffer_spacing_um=150)
        saved["layout"]["clock_buffer_spacing_um"] = 50
        saved.update(attempt=2, repair="clock", chosen_attempt=2, first_layout=first, second_layout=saved["layout"])
        exports.verify(self.write_rtl({**files, "result.json": encoded(seal(saved))}))
        combined = dict(saved, first_layout=dict(first, route_errors=1), repair="routing_clock")
        exports.verify(self.write_rtl({**files, "result.json": encoded(seal(combined))}))
        for repair in ("routing", "clock"):
            with self.subTest(repair=repair), self.assertRaisesRegex(ValueError, "Open Verilog"):
                exports.verify(self.write_rtl({**files, "result.json": encoded(seal(dict(combined, repair=repair)))}))
        without_history = {k: v for k, v in saved.items() if k not in verilog.REPAIR_FIELDS}
        with self.assertRaisesRegex(ValueError, "Open Verilog"):
            exports.verify(self.write_rtl({**files, "result.json": encoded(seal(without_history))}))
        wrong_spacing = dict(saved["layout"], clock_buffer_spacing_um=150)
        for edit in (dict(chosen_attempt=1), dict(chosen_attempt=2.0), dict(second_layout=dict(saved["layout"], hold_ns=0.3)),
                     dict(layout=wrong_spacing, second_layout=wrong_spacing), dict(first_layout=dict(first, clock_buffer_spacing_um=50)),
                     dict(repair_error="stopped"), dict(first_layout=None), dict(first_layout=saved["layout"]),
                     dict(repair="routing"), dict(first_layout=dict(saved["first_layout"], timed_out=True)),
                     dict(first_layout=dict(saved["first_layout"], gate_result=dict(receipt(), timed_out=True)))):
            with self.subTest(change=edit.keys()), self.assertRaisesRegex(ValueError, "Open Verilog"):
                exports.verify(self.write_rtl({**files, "result.json": encoded(seal({**saved, **edit}))}))

    def test_verilog_receipt_rechecks_the_outline_power_and_the_other_flow_counts(self):
        files = rtl_files()
        for key in ("area_um2", "width_um", "height_um", "power_w"):
            result = json.loads(files["result.json"])
            result["layout"][key] *= 2
            seal(result)
            with self.subTest(key=key), self.assertRaises(ValueError):
                exports.verify(self.write_rtl({**files, "result.json": encoded(result)}))
        for key in export_checks.FLOW_COUNTS:
            for value in (None, False, 1):
                raw = json.loads(files["layout/metrics.json"])
                raw[key] = value
                result = json.loads(files["result.json"])
                result["layout"]["output_sha256"]["metrics.json"] = hashlib.sha256(encoded(raw)).hexdigest()
                seal(result)
                changed = {**files, "result.json": encoded(result), "layout/metrics.json": encoded(raw)}
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "flow check"):
                    exports.verify(self.write_rtl(changed))

    def late(self):
        """A layout with late input paths in two of three corners, as in the connected multipliers."""
        files = rtl_files()
        made = json.loads(files["result.json"])["layout"]
        raw = json.loads(routed(made))
        # This small three-corner diagnostic has no nominal electrical report.
        for key in ("slew_typical", "cap_typical", "fanout_typical"):
            del made[key]
        for corner, count, slack in (("ss", 9, -2.5), ("sf", 8, -2.1), ("tt", 0, 6.0)):
            raw["timing__setup_vio__count__corner:" + corner] = count
            raw["timing__setup__ws__corner:" + corner] = slack
        raw.update(timing__setup_vio__count=17, timing__setup__ws=-2.5, timing__setup_r2r__ws=2.5, timing__hold_r2r__ws=0.1)
        made.update(setup_ns=-2.5, flow_errors=17, finished=False)
        return files, made, raw

    def test_timing_failures_can_be_diagnosed_but_never_approved(self):
        files, made, raw = self.late()
        export_checks.rtl_layout(made, raw, clean=False)
        with self.assertRaisesRegex(ValueError, "flow check: timing__setup_vio__count"):
            export_checks.rtl_layout(made, raw)
        # Even if every summary field claims success, the raw report blocks the download.
        for claims in ({}, dict(flow_errors=0, finished=True), dict(flow_errors=0, finished=True, setup_ns=1.5)):
            result = json.loads(files["result.json"])
            result["layout"].update({**made, **claims})
            result["layout"]["output_sha256"]["metrics.json"] = hashlib.sha256(encoded(raw)).hexdigest()
            seal(result)
            changed = {**files, "result.json": encoded(result), "layout/metrics.json": encoded(raw)}
            with self.subTest(claims=claims), self.assertRaisesRegex(ValueError, "Open Verilog|flow check"):
                exports.verify(self.write_rtl(changed))

    def test_a_diagnosis_still_needs_every_count_and_passing_physical_checks(self):
        _, made, raw = self.late()
        corner = "timing__setup_vio__count__corner:ss"
        for key in (*export_checks.FLOW_COUNTS, corner):
            for value in (None, False, True, -1, 1.0, "1"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "flow check"):
                    export_checks.rtl_layout(made, {**raw, key: value}, clean=False)
        for key in export_checks.FLOW_COUNTS:
            missing = {k: v for k, v in raw.items() if k != key}
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, "flow check"):
                export_checks.rtl_layout(made, missing, clean=False)
            if key not in export_checks.TIMING:
                with self.subTest(failed=key), self.assertRaisesRegex(ValueError, "flow check"):
                    export_checks.rtl_layout(dict(made, flow_errors=35), {**raw, key: 1}, clean=False)
        for change in (dict(setup_ns=-2.4), dict(setup_ns=0), dict(hold_ns=0.2), dict(flow_errors=0), dict(flow_errors=34),
                       dict(flow_errors=None), dict(slew_errors=1), dict(unmeasured=["timing__hold_vio__count"])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                export_checks.rtl_layout({**made, **change}, raw, clean=False)

    def test_violation_counts_must_agree_with_slack_overall_and_in_each_corner(self):
        _, made, raw = self.late()
        for change, reason in (
            (dict(timing__setup__ws=2.5), "disagree"),                              # violations with positive slack
            (dict(timing__setup__ws=-2.1), "disagree"),                             # hides the worst corner
            ({"timing__hold__ws__corner:ff": 0.1}, "disagree"),                     # absent count
            (dict(timing__setup_r2r_vio__count=18, timing__setup_r2r__ws=-1.1), "disagree"),
            ({"timing__setup__ws__corner:tt": -0.1}, "disagree"),                   # late corner without a violation
            ({"timing__setup__ws__corner:ss": 0.1}, "disagree"),
            ({"timing__setup__ws__corner:ss": None}, "disagree"),
            ({"timing__setup__ws__corner:fs": -3.0}, "disagree"),                   # late corner that was never counted
            (dict(timing__hold__ws=-0.1), "disagree"),
            (dict(timing__setup_r2r__ws=-0.1), "disagree"),
            (dict(timing__setup_r2r_vio__count=2), "disagree"),
            (dict(timing__setup_r2r_vio__count=2, timing__setup_r2r__ws=math.inf), "disagree"),
            (dict(timing__setup_vio__count=16), "corner total"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                export_checks.timing_agrees({**raw, **change})
        # Rounding at zero and a group without paths are not contradictions.
        for change in (dict(timing__setup_r2r__ws=-0.0, timing__setup_r2r_vio__count=1), dict(timing__hold_r2r__ws=-1e-7),
                       dict(timing__setup_r2r__ws=None), dict(timing__setup_r2r__ws=math.inf)):
            with self.subTest(change=change):
                export_checks.timing_agrees({**raw, **change})
        # A clean export cannot hide negative slack behind counts of zero either.
        zero = {k: 0 if "_vio__count" in k else v for k, v in raw.items()}
        with self.assertRaisesRegex(ValueError, "disagree"):
            export_checks.rtl_layout(dict(made, flow_errors=0), zero)

    def test_a_smaller_footprint_needs_the_corresponding_routed_box(self):
        info, files = self.example()
        info["metrics"]["width_mm"] /= 2
        info["metrics"]["footprint_mm2"] /= 2
        files["results/metrics.json"] = encoded(info["metrics"])
        with self.assertRaisesRegex(ValueError, "footprint"):
            exports.verify(self.write_example(info, files))

    def test_routing_can_recover_an_estimate_but_never_replace_a_missing_check(self):
        files = rtl_files()
        data = json.loads(files["result.json"])
        data["timing"]["slow"] = dict(setup=-0.3, period=20.32)
        with self.assertRaisesRegex(ValueError, "Open Verilog"):
            exports.verify(self.write_rtl({**files, "result.json": encoded(data)}))
        seal(data)
        report = exports.verify(self.write_rtl({**files, "result.json": encoded(data)}))
        self.assertEqual(report["checks"]["before_layout"], "slow")
        for stage, key in (("gates", "startup"), ("timing", "typical"), ("timing", "loops"), ("synthesis", "flops")):
            broken = json.loads(files["result.json"])
            del broken[stage][key]
            seal(broken)
            with self.subTest(stage=stage, key=key), self.assertRaises(ValueError):
                exports.verify(self.write_rtl({**files, "result.json": encoded(broken)}))

    def test_different_optimization_corners_are_different_experiments(self):
        files = rtl_files()
        original = exports.verify(self.write_rtl(files))
        job = json.loads(files["job.json"])
        files["job-layout.json"] = encoded(verilog.layout_job(job, True))
        with self.assertRaisesRegex(ValueError, "Open Verilog"):
            exports.verify(self.write_rtl(files))
        saved = json.loads(files["result.json"])
        saved["layout"]["optimizer"] = verilog.corner_settings(True)
        seal(saved)
        files["result.json"] = encoded(saved)
        changed = exports.verify(self.write_rtl(files))
        self.assertTrue(changed["checks"]["optimize_corners"])
        with self.assertRaisesRegex(ValueError, "Different design"):
            exports.compare(original, changed)
        for use in (dict(clock=""), dict(kit="ihp-sg13g2")):
            with self.assertRaises(ValueError):
                verilog.layout_job({**job, **use}, True)
        for value in ("yes", 1, None):
            with self.assertRaises(ValueError):
                verilog.layout_job(job, value)

    def test_empty_register_groups_survive_raw_and_exported_corner_checks(self):
        # A multiplier with only one stage has output timing but no
        # register-to-register paths in any corner.
        _, _, raw = self.late()
        key, count = "timing__setup_r2r__ws", "timing__setup_r2r_vio__count"
        ff, ss = "__corner:ff", "__corner:ss"
        raw.update({key: math.inf, key + ff: math.inf, key + ss: math.inf, count + ff: 0, count + ss: 0})
        for sample in (raw, {**raw, key: 0.25, key + ss: 0.25}):
            exported = exports.document(json.dumps(sample).encode(), routed=True)
            self.assertIsNone(exported[key + ff])
            for record in (sample, exported):
                export_checks.timing_agrees(record)
                self.assertEqual(verilog.layout_flow.flow_checks(sample, True), ([], 17))
                for change in ({count + ff: 1}, {count + ff: False}, {count + ff: None},
                               {key + ff: -math.inf}, {key + ff: math.nan}, {key + ff: -1}, {key: 1.5}):
                    with self.subTest(change=change), self.assertRaisesRegex(ValueError, "disagree"):
                        export_checks.timing_agrees({**record, **change})
                for missing in (key, key + ff, count + ff):
                    with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "disagree"):
                        export_checks.timing_agrees({k: v for k, v in record.items() if k != missing})

    def test_only_the_unused_raw_register_group_can_have_no_reported_slack(self):
        aux = b'{"timing__setup_r2r__ws": Infinity, "timing__setup__ws": 0.42}'
        with self.assertRaises(ValueError):
            exports.document(aux)
        self.assertIsNone(exports.document(aux, routed=True)["timing__setup_r2r__ws"])
        for invalid in (aux.replace(b"_r2r", b""), aux.replace(b"Infinity", b"NaN"),
                        aux.replace(b"Infinity", b"-Infinity"), aux.replace(b"Infinity", b"null"), aux.replace(b"Infinity", b"1e309"),
                        b'{"timing__hold__ws": Infinity}'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                exports.document(invalid, routed=True)

    def test_verilog_rerun_rechecks_the_layout_file(self):
        files = rtl_files()
        z = self.write_rtl(files)
        out = self.home / build.FINAL / "gds"
        for key, data in files.items():
            if key.startswith("layout/"):
                target = out.parent / key[7:]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        layout = out / "shift.gds"
        dated = layout.read_bytes().replace(bytes(24), bytes([3]) * 24)
        net = out.parent / "nl/shift.nl.v"
        (self.home / "result.json").write_bytes(files["result.json"])
        self.assertTrue(exports.verify(z, rerun=self.home)["comparison"]["gds_identical"])
        layout.write_bytes(dated)
        with self.assertRaisesRegex(ValueError, "after measurement"):
            exports.verify(z, rerun=self.home)
        # A fresh GDS file can differ only in its dates. Each measurement
        # and its own file hashes must still agree.
        original = exports.verify(z)
        data = json.loads(files["result.json"])
        changed = hashlib.sha256(dated).hexdigest()
        data["layout"]["gds_sha256"] = data["layout"]["output_sha256"]["gds/shift.gds"] = changed
        (self.home / "result.json").write_bytes(encoded(data))
        with self.assertRaisesRegex(ValueError, "layout record"):
            exports.verify(z, rerun=self.home)
        (self.home / "result.json").write_bytes(encoded(seal(data)))
        repeated = exports.verify(z, rerun=self.home)["comparison"]
        self.assertTrue(repeated["gds_match_except_dates"])
        self.assertFalse(repeated["gds_identical"])
        net.write_bytes(b"edited")
        with self.assertRaisesRegex(ValueError, "files changed"):
            exports.verify(z, rerun=self.home)
        files.update({"layout/gds/shift.gds": dated, "result.json": encoded(data)})
        exports.compare(original, exports.verify(self.write_rtl(files)))
        self.assertTrue(original["comparison"]["measurements_match"])

    def rerun(self, files, edits=()):
        """Write a complete Verilog output folder whose own hashes agree with every edit."""
        root = Path(tempfile.mkdtemp(dir=self.home))
        data = json.loads(files["result.json"])
        for key, value in {**files, **dict(edits)}.items():
            if key.startswith("layout/"):
                name = key.removeprefix("layout/")
                path = root / build.FINAL / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value)
                data["layout"]["output_sha256"][name] = hashlib.sha256(value).hexdigest()
        data["layout"]["gds_sha256"] = data["layout"]["output_sha256"]["gds/shift.gds"]
        (root / "result.json").write_bytes(encoded(seal(data)))
        return root

    def test_verilog_rerun_summary_must_agree_with_its_own_routed_report(self):
        files = rtl_files()
        z = self.write_rtl(files)
        exports.verify(z, rerun=self.rerun(files))
        raw = json.loads(files["layout/metrics.json"])
        for change, reason in (({"timing__setup__ws": -3.0}, "differs from the routed timing"),
                               ({"magic__drc_error__count": 1}, "differs from the routed timing"),
                               ({"design__xor_difference__count": 1}, "flow check"),
                               ({"power__total": 0.5}, "power"), ({"design__die__area": 1.0}, "area disagree")):
            root = self.rerun(files, {"layout/metrics.json": encoded({**raw, **change})})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, reason):
                exports.verify(z, rerun=root)

    def test_artifacts_belong_to_the_job_even_after_all_hashes_are_rebuilt(self):
        files = rtl_files()
        z = self.write_rtl(files)
        for key, old, new, reason in (
            ("sdc/shift.sdc", b"period 20.", b"period 40.", "period"),
            ("sdc/shift.sdc", b"[get_ports {clk}]", b"[get_ports {q}]", "clock"),
            ("sdc/shift.sdc", b"set_output_delay 4.", b"set_output_delay 1.", "delay"),
            ("pnl/shift.pnl.v", b"module shift", b"module wrong", "top module"),
            ("gds/shift.gds", b"shift", b"wrong", "top cell"),
            ("gds/shift.gds", struct.pack(">ii", 300, 400), struct.pack(">ii", 300, 5_000_000), "outside the die"),
            ("gds/shift.gds", physical.record(0x2C06, b"u\0"), physical.record(0x2C06, b"v\0"), "instance names"),
            ("gds/shift.gds", physical.record(0x0800), physical.record(0x0C00), "missing geometry"),
            ("lef/shift.lef", b"shift", b"wrong", "mismatched"),
            ("lef/shift.lef", b"120.000", b"121.000", "mismatched"),
            ("lef/shift.lef", b"DIRECTION OUTPUT", b"DIRECTION INPUT", "mismatched"),
            ("lef/shift.lef", b"USE POWER", b"USE GROUND", "mismatched"),
            ("lef/shift.lef", b"RECT 1 1 2 2", b"RECT 1 1 405 602", "mismatched"),
            ("spef/min/shift.min.spef", b"shift", b"wrong", "mismatched"),
            ("spef/min/shift.min.spef", b"*1:CLK", b"*1:Q", "mismatched"),
            ("spef/min/shift.min.spef", b"*CONN", b"*NONE", "mismatched"),
            ("spef/min/shift.min.spef", b"1 clk *1:CLK", b"1 y *1:CLK", "mismatched"),
            ("spef/min/shift.min.spef", b"2 *1:Q 0.125", b"2 *1:Q 0.625", "mismatched"),
            ("spef/min/shift.min.spef", b"2.5", b"-2.5", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"shift", b"wrong", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"1.600", b"1.800", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"100.000", b"25.000", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"u.CLK", b"u.Q", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"INSTANCE u", b"INSTANCE a", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"__dfxtp_1", b"__dfxtp_2", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"0.3:0.3:0.3", b"9.9:9.9:9.9", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"IOPATH", b"NO_PATH", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"IOPATH CLK Q", b"IOPATH Q CLK", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"IOPATH CLK Q", b"IOPATH CLK ZZ", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"HOLD", b"FAKE", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"0.2:0.2:0.2", b"-9.999:nan:junk", "mismatched"),
            ("sdf/max_ss_100C_1v60/shift__max_ss_100C_1v60.sdf", b"0.2:0.2:0.2", b"1.0:1.0:1.0", "mismatched"),
        ):
            key = "layout/" + key
            self.assertIn(old, files[key])
            edits = {key: files[key].replace(old, new)}
            root = self.rerun(files, edits)
            with self.subTest(key=key, mode="rerun"), self.assertRaisesRegex(ValueError, reason):
                exports.verify(z, rerun=root)
            repacked = {**files, **edits, "result.json": (root / "result.json").read_bytes()}
            with self.subTest(key=key, mode="zip"), self.assertRaisesRegex(ValueError, reason):
                exports.verify(self.write_rtl(repacked))
            z = self.write_rtl(files)
        for key in ("pnl/shift.pnl.v", "sdc/shift.sdc", "spef/min/shift.min.spef"):
            result = json.loads(files["result.json"])
            del result["layout"]["output_sha256"][key]
            remaining = {k: v for k, v in files.items() if k != "layout/" + key}
            with self.subTest(missing=key), self.assertRaisesRegex(ValueError, "layout file"):
                exports.verify(self.write_rtl({**remaining, "result.json": encoded(seal(result))}))

    def test_unwired_ports_complementary_outputs_and_latches(self):
        source = rtl_files()
        job = json.loads(source["job.json"])
        raw = json.loads(source["layout/metrics.json"])
        ports = {"clk": ("input", None), "y": ("output", None)}

        def verify(files, cell, synthesis, **extra):
            pins = {"u": {"CLK": "clk", "Q": "y", **extra}}
            rtl_views.check(files, job, raw, view_metrics(job, files), synthesis, ports, {"u": cell}, pins, {})

        # A latch can originate in always_latch without any inferred-latch warning.
        latch = "sky130_fd_sc_hd__dlxtp_1"
        files = dict(view_files(job, "clk", latch))
        verify(files, latch, dict(flops=0, latches=["y"]))
        flop = dict(flops=1, latches=[])
        with self.assertRaisesRegex(ValueError, "measurement report"):
            verify(files, latch, flop)

        # An unused input port has no wire. The other output of a set/reset
        # flip-flop can have a named net without a receiver. OpenRCX omits both.
        cell = "sky130_fd_sc_hd__dfbbp_1"
        files = dict(view_files(job, "clk", cell))
        ports["spare"] = ("input", None)
        raw["route__net"] += 2
        for key, data in files.items():
            if key.endswith(".sdf"):
                files[key] = data.replace(b"(IOPATH CLK Q ", b"(IOPATH CLK Q_N (0.0:0.0:0.0))\n    (IOPATH CLK Q ")
            elif key.endswith(".spef"):
                files[key] = data.replace(b"*PORTS\n", b"*PORTS\nspare I\n")
            elif key.endswith(".lef"):
                block = b"  PIN clk\n" + data.split(b"  PIN clk\n")[1].split(b"  PIN y\n")[0]
                files[key] = data.replace(block, block + block.replace(b"clk", b"spare"))
        verify(files, cell, flop, Q_N="unused")
        for pin in ("D", "WRONG"):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                verify(files, cell, flop, **{pin: "unused"})
        with self.assertRaises(ValueError):
            verify({k: v.replace(b"CLK Q_N ", b"CLK Q ") for k, v in files.items()}, cell, flop, Q_N="unused")
        raw["route__net"] -= 1
        with self.assertRaises(ValueError):
            verify(files, cell, flop, Q_N="unused")

    def test_a_diode_has_a_wire_arc_but_no_cell_arcs(self):
        source = rtl_files()
        job = json.loads(source["job.json"])
        raw = json.loads(source["layout/metrics.json"])
        raw["design__instance__count"] += 1
        cell, diode = physical.CELL[job["kit"]], "sky130_fd_sc_hd__diode_2"
        files = dict(view_files(job, "clk", cell))
        for key, data in files.items():
            if key.endswith(".spef"):
                data = data.replace(b"*PORTS\n", b"*2 ant\n*PORTS\n")
                data = data.replace(b"*CAP\n1 y", b"*I *2:DIODE I *D " + diode.encode() + b"\n*CAP\n1 y")
                data = data.replace(b"*RES\n1 y", b"3 *2:DIODE 0\n*RES\n1 y")
                files[key] = data.replace(b"1 y *1:Q 2.5\n", b"1 y *1:Q 2.5\n2 y *2:DIODE 1\n")
            if key.endswith(".sdf"):
                link = b"(INTERCONNECT u.Q ant.DIODE (0.0:0.0:0.0))\n    "
                files[key] = data.replace(b"(INTERCONNECT u.Q y", link + b"(INTERCONNECT u.Q y")

        def verify(data):
            rtl_views.check(data, job, raw, view_metrics(job, data), dict(flops=1, latches=[]),
                            {"clk": ("input", None), "y": ("output", None)}, {"u": cell, "ant": diode},
                            {"u": {"CLK": "clk", "Q": "y"}, "ant": {"DIODE": "y"}}, {})

        verify(files)
        with self.assertRaises(ValueError):
            verify({k: v.replace(link, b"") for k, v in files.items()})

    def test_wire_and_cell_delays_are_counted_separately_including_single_edges(self):
        flow = verilog.layout_flow
        data = (b"   (INTERCONNECT a x/A (1.0:2.0:3.0))\n"
                b"   (IOPATH A Z (2.0:3.0:4.0) (1.0:1.0:1.0))\n"
                b"   (IOPATH RESET_B Q () (0.0:0.0:0.0))\n")
        self.assertEqual(flow.delay_total(data), {"interconnect": 6., "cell": 12., "checks": 0.})
        with self.assertRaisesRegex(ValueError, "Incomplete SDF timing checks"):
            flow.delay_total(data + b"    (WIDTH (posedge CLK) (:))\n")
        for invalid in (b"() ()", b"(1.0:2.0)", b"(1.0:x:3.0)"):
            with self.subTest(value=invalid), self.assertRaisesRegex(ValueError, "Incomplete SDF"):
                flow.delay_total(data.replace(b"() (0.0:0.0:0.0)", invalid))

    def test_wire_corners_are_not_interchangeable_even_for_the_same_temperature(self):
        files = rtl_files()
        for key in ("layout/spef/min/shift.min.spef", "layout/sdf/min_tt_025C_1v80/shift__min_tt_025C_1v80.sdf"):
            other = key.replace("min", "max")
            changes = {key: files[other], other: files[key]}
            root = self.rerun(files, changes)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "layout file"):
                exports.verify(self.write_rtl({**files, **changes, "result.json": (root / "result.json").read_bytes()}))

    def test_check_registered_cells_inferred_latches_net_counts_and_nominal_limits(self):
        files = rtl_files()
        raw = json.loads(files["layout/metrics.json"])
        for change in ({"design__inferred_latch__count": 2}, {"design__inferred_latch__count": False},
                       {"route__net": 1}, {"route__net": 2.0},
                       {"design__instance__count__class:sequential_cell": 2, "design__instance__count": 2}):
            edits = {"layout/metrics.json": encoded({**raw, **change})}
            root = self.rerun(files, edits)
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "disagree|layout file"):
                exports.verify(self.write_rtl({**files, **edits, "result.json": (root / "result.json").read_bytes()}))
        for key in ("slew_typical", "fanout_typical", "cap_typical", "output_load_ff", "latches"):
            found = json.loads(files["result.json"])
            if key == "latches":
                found["synthesis"]["latches"] = ["unexpected"]
            else:
                del found["layout"][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "disagree"):
                exports.verify(self.write_rtl({**files, "result.json": encoded(seal(found))}))

    def test_raw_corner_coverage_and_details_are_checked_on_both_sides_of_the_archive(self):
        files = rtl_files()
        raw = json.loads(files["layout/metrics.json"])
        cases = [
            {k: v for k, v in raw.items() if not (k.startswith("timing__") and "__corner:" in k)},
            {k: v for k, v in raw.items() if not (k.startswith("design__max_") and "__corner:" in k)},
            {k: v for k, v in raw.items() if not k.endswith("max_ss_100C_1v60")},
            {k.replace("min_ff_n40C_1v95", "made_up"): v for k, v in raw.items()},
            {**raw, "timing__setup__wns": -0.5},
            {**raw, "timing__hold__tns__corner:nom_tt_025C_1v80": -3},
            {**raw, "timing__setup_r2r__ws": 0.1, "timing__setup_r2r__ws__corner:max_ss_100C_1v60": 0.1},
            {**raw, "design__instance__count": 10},
            *({**raw, k: 3} for k in verilog.layout_flow.DETAIL_COUNTS),
        ]
        for i, bad in enumerate(cases):
            with self.subTest(case=i):
                missing, errors = verilog.layout_flow.flow_checks(bad, True, kit="sky130A")
                self.assertTrue(missing and errors > 0)
                edits = {"layout/metrics.json": encoded(bad)}
                root = self.rerun(files, edits)
                with self.assertRaisesRegex(ValueError, "typical corner" if i == 1 else "flow check"):
                    exports.verify(self.write_rtl({**files, **edits, "result.json": (root / "result.json").read_bytes()}))
        for kit, n in (("sky130A", 9), ("ihp-sg13g2", 3)):
            job = dict(clock="clk", kit=kit)
            full = complete_metrics(job, json.loads(routed(json.loads(files["result.json"])["layout"])))
            self.assertEqual(len([k for k in full if k.startswith("timing__setup__ws__corner:")]), n)
            self.assertEqual(verilog.layout_flow.flow_checks(full, True, kit=kit), ([], 0))
            other = "ihp-sg13g2" if kit == "sky130A" else "sky130A"
            self.assertTrue(verilog.layout_flow.flow_checks(full, True, kit=other)[0])

    def test_inconsistent_human_and_machine_claims_are_refused(self):
        files = rtl_files()
        load = json.loads(files["result.json"])["layout"]["output_load_ff"]
        for old, new in ((b"50 MHz", b"500 MHz"), (b"4 checks", b"9999 checks"), (b"sky130A", b"an unknown kit"),
                         (f"{load:g} fF".encode(), f"{load:.1f} fF".encode())):
            self.assertIn(old, files["README.txt"])
            self.assertNotEqual(old, new)
            with self.subTest(claim=old), self.assertRaisesRegex(ValueError, "README"):
                exports.verify(self.write_rtl({**files, "README.txt": files["README.txt"].replace(old, new)}))
        found = json.loads(files["result.json"])
        found["synthesis"]["flops"] = 0
        with self.assertRaisesRegex(ValueError, "registers"):
            exports.verify(self.write_rtl({**files, "result.json": encoded(seal(found))}))
        for time in (0, 20, 40):
            found = json.loads(files["result.json"])
            found["timing"]["path"] = dict(lines=[f"    {time:.4f}   {time:.4f}   clock clk (rise edge)"])
            path = self.write_rtl({**files, "result.json": encoded(seal(found))})
            if time <= 20:
                exports.verify(path)
            else:
                with self.assertRaisesRegex(ValueError, "Open Verilog"):
                    exports.verify(path)

    def test_a_changed_routed_netlist_is_rejected_even_if_the_gds_matches(self):
        files = rtl_files()
        z = self.write_rtl(files)
        original = exports.verify(z)
        key = "layout/nl/shift.nl.v"
        gds_key = "layout/gds/shift.gds"
        dated = {key: b"// Written 2026-12-30\n" + files[key], gds_key: files[gds_key].replace(bytes(24), bytes([3]) * 24)}
        changed = {k: files[k].replace(b"endmodule", b" wire x;\nendmodule") for k in (key, "layout/pnl/shift.pnl.v")}
        root = self.rerun(files, dated)
        self.assertTrue(exports.verify(z, rerun=root)["comparison"]["netlists_match"])
        again = exports.verify(self.write_rtl({**files, **dated, "result.json": (root / "result.json").read_bytes()}))
        exports.compare(dict(original), again)
        z = self.write_rtl(files)
        root = self.rerun(files, changed)
        with self.assertRaisesRegex(ValueError, "GDS matches apart from dates\nRouted netlist differs"):
            exports.verify(z, rerun=root)
        again = exports.verify(self.write_rtl({**files, **changed, "result.json": (root / "result.json").read_bytes()}))
        with self.assertRaisesRegex(ValueError, "Routed netlist differs"):
            exports.compare(dict(original), again)

    def test_a_digital_example_also_compares_its_routed_netlist(self):
        info, files = self.example()
        z = self.write_example(info, files)
        for key, value in files.items():
            if key.startswith("results/"):
                path = self.home / key.removeprefix("results/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(value)
        self.assertTrue(exports.verify(z, rerun=self.home)["comparison"]["netlists_match"])
        raw = self.home / build.FINAL / "metrics.json"
        original = raw.read_bytes()
        for key in ("timing__hold_vio__count", "timing__setup_vio__count__corner:slow"):
            raw.write_bytes(encoded({**json.loads(original), key: 1}))
            with self.assertRaisesRegex(ValueError, "failed physical flow check"):
                exports.verify(z, rerun=self.home)
        raw.write_bytes(original)
        (self.home / "gate.log").write_text("TB FAIL")
        with self.assertRaisesRegex(ValueError, "did not confirm"):
            exports.verify(z, rerun=self.home)
        (self.home / "gate.log").write_bytes(files["results/gate.log"])
        net = self.home / build.FINAL / "nl/mul16.nl.v"
        net.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "Routed netlist differs"):
            exports.verify(z, rerun=self.home)
        net.unlink()
        with self.assertRaisesRegex(ValueError, "Missing"):
            exports.verify(z, rerun=self.home)

    def test_only_comments_and_spacing_are_left_out_of_a_netlist_comparison(self):
        base = b"module a (y);\n buf \\u//1  (y);\nendmodule\n"
        same = exports.netlist_digest(base)
        for text in (b"// 2026\n" + base, b"/* 30 Dec\n */" + base, base.replace(b"\n", b"\r\n"),
                     base.replace(b";\n", b"; // later\n", 1)):
            with self.subTest(text=text):
                self.assertEqual(exports.netlist_digest(text), same)
        for text in (base.replace(b"//1", b"//2"), base.replace(b"(y)", b"(z)"), b"/* open " + base,
                     base.replace(b" buf", b"// buf"), b"`define y z\n" + base):
            with self.subTest(text=text):
                self.assertNotEqual(exports.netlist_digest(text), same)
        for a, b in ((b'p = "//1";', b'p = "//2";'), (b"/* a", b"/* b"), (b"`define y // 1\n", b"`define y\n")):
            with self.subTest(text=a):
                self.assertNotEqual(exports.netlist_digest(a), exports.netlist_digest(b))
        for empty in (b"", b"// nothing\n"):
            with self.assertRaisesRegex(ValueError, "Empty"):
                exports.netlist_digest(empty)
