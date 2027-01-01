"""The guided OTA verifier against a complete set of made-up raw files. No number below is a measurement."""

import csv
import itertools
import json
import math
import shutil
import struct
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import build, cli, context
from scripts import verify_ota as ota

ROOT = Path(__file__).resolve().parents[1]
SCHEMATIC = context.inputs(ROOT / "tasks/analog/ota")
LAYOUT = {**SCHEMATIC, "task.toml": build.config_for(SCHEMATIC["task.toml"], "ota", {"samples": 8})}
NETS = [*ota.PINS.split(), "n1", "tail"]
PLACES = dict(xmb=4, xmt=9, xm1=16, xm2=24, xm3=30, xm4=35)  # Centre of each gate in um.


def row(shift=0.0):
    """One simulation in which power, phase and FOM follow from what ngspice would print."""
    raw = dict(idd=float(f"{2.9e-5 * (1 + shift):.5E}"), iin=-0.0, vbias=0.78, vout_dc=round(0.89 + shift, 6),
               gain_db=round(43 + shift, 4), ugb=float(f"{1.6e7 * (1 + shift):.5E}"), phase_dc_rad=1e-4, phase_rad=-1.76)  # fmt: skip
    return ota.figures(raw)


def worst(rows):
    pick = {k: max if k == "power_uw" else min for k in ota.WORST}
    return dict(corners=rows, **{k: pick[k](r[k] for r in rows.values()) for k in ota.WORST})


def made_up(files):
    """Consistent metrics for the design in `files`."""
    area = math.fsum(w * l for w, l in ota.design(files[ota.DESIGN]).values())
    metrics = dict(illegal_lines=0, gate_area_um2=area, **worst({k: row(i / 100) for i, k in enumerate(ota.CORNERS)}))
    if "implementation" not in tomllib.loads(files["task.toml"]):
        return metrics
    codes = [min(7, (i + 16) // 20) for i in range(161)]
    return metrics | dict(
        width_mm=0.039, height_mm=0.0505, footprint_mm2=0.039 * 0.0505, drc_errors=0, lvs_errors=0, parasitic_caps=28,
        pre_layout=worst({k: row(0.005 + i / 100) for i, k in enumerate(ota.CORNERS)}),
        adc=dict(transitions_mv=[820 + codes.index(i) for i in range(1, 8)], codes=codes),
        mismatch=dict(samples={str(s): row((s - 100) / 1000) for s in ota.SEEDS}, passed=8, count=8, corner="tt_mm", temperature=27),
        sample_pass_pct=100.0,
    )  # fmt: skip


def simulation(files, key, values):
    """The log of one testbench, as run.py prints it."""
    process, temp = key.rsplit("_", 1)
    title = files[ota.BENCH].splitlines()[0].replace("@CORNER@", process).replace("@TEMP@", temp).lower()
    shown = dict(idd=values["vdd_ua"] / 1e6, iin=values["input_ua"] / 1e6, vbias=values["bias_v"], vout_dc=values["output_v"],
                 gain_db=values["gain_db"], ugb=values["ugb_mhz"] * 1e6, phase_dc_rad=1e-4,
                 phase_rad=math.radians(values["pm_deg"] - 180))  # fmt: skip
    lines = [f"METRIC {k} {v!r}" for k, v in shown.items()]
    analysis = f"Doing analysis at TEMP = {int(temp)}.000000 and TNOM = 27.000000"
    return "\n".join([f"--- {process} {temp}C", "", f"Circuit: {title}", "", analysis, "No. of Data Rows : 1", *lines[:4],
                      analysis, "No. of Data Rows : 501", *lines[4:], "ngspice-47 done", "", "", ""])  # fmt: skip


def gdsii(boxes):
    def record(kind, body=b""):
        return struct.pack(">HH", len(body) + 4, kind) + body

    data = record(0x0002, struct.pack(">h", 600))
    data += record(0x0102, bytes(24)) + record(0x0206, b"test")
    data += record(0x0305, bytes.fromhex("3e4189374bc6a7f03944b82fa09b5a54"))
    data += record(0x0502, bytes(24)) + record(0x0606, b"ota\0")
    for layer, kind, x1, y1, x2, y2 in boxes:
        points = [x1, y1, x2, y1, x2, y2, x1, y2, x1, y1]
        data += record(0x0800) + record(0x0D02, struct.pack(">h", layer)) + record(0x0E02, struct.pack(">h", kind))
        data += record(0x1003, struct.pack(">10i", *points)) + record(0x1100)
    return data + record(0x0700) + record(0x0400)


def write_layout(raw, files, metrics):
    sizes, boxes, listed, transistors = ota.design(files[ota.DESIGN]), [], [], []
    nets = dict(n1="a_2960_2200#", tail="a_1540_2200#")
    for index, (name, (w, l)) in enumerate(sizes.items()):
        x, half = PLACES[name], l / 2
        listed.append([f"{name.upper()} · W {w:g} × L {l:g} µm", x - half - 0.8, 11.0, x + half + 0.8, 11.0 + w])
        poly = (x - half, 10.0, x + half, 11.25 + w)
        boxes += [(layer, 20, *(round(1000 * v) for v in box)) for layer, box in ((65, listed[-1][1:]), (66, poly))]
        kind = "p" if name in ("xm3", "xm4") else "n"
        ends = " ".join(nets.get(n, n) for n in ota.DEVICES[name].split())
        transistors.append(f"X{index} {ends} sky130_fd_pr__{kind}fet_01v8 ad=1 pd=1 as=1 ps=1 w={w:g} l={l:g}\n")
    boxes.append((64, 20, 27500, 9400, 39600, 11000 + round(1000 * sizes["xm3"][0]) + 1000))
    outline = {k: metrics.get(k, 0.05) for k in ("width_mm", "height_mm", "footprint_mm2")}
    boxes.append((69, 20, 600, 750, 600 + round(outline["width_mm"] * 1e6), 750 + round(outline["height_mm"] * 1e6)))
    (raw / "ota.gds").write_bytes(gdsii(boxes))
    (raw / "devices.json").write_text(json.dumps(listed))
    (raw / "bounds.json").write_text(json.dumps(outline))
    (raw / "ota.spice").write_text(files[ota.DESIGN])
    pairs = [tuple(nets.get(n, n) for n in p) for p in itertools.combinations(NETS, 2)][: metrics.get("parasitic_caps", 28)]
    head = f"* NGSPICE file created from ota.ext - technology: sky130A\n\n.subckt ota {ota.PINS}\n" + "".join(transistors)
    (raw / "layout.spice").write_text(head + ".ends\n\n")
    (raw / "extracted.spice").write_text(head + "".join(f"C{i} {a} {b} {1 + i / 8:g}f\n" for i, (a, b) in enumerate(pairs)) + ".ends\n\n")
    ext = ""
    for i, pair in enumerate(pairs):
        value = f"{1000 + 125 * i:g}"
        other = next((n for n in pair if n != "vss"), None)
        ext += f'node "{other}" 1 {value} 0 0 m2\n' if "vss" in pair else 'cap "{}" "{}" {}\n'.format(*pair, value)
    (raw / "ota.ext").write_text(ext + 'substrate "vss" 1 0 0 0 m2\n')
    (raw / "violations.tsv").write_text("")
    (raw / "magic.log").write_text(
        'Loading "/task/eval/extract.tcl" from command line.\nReading "ota".\nDRC style is now "drc(full)"\nNo errors found.\n'
        "Extracting ota into ota.ext:\nexttospice finished.\nexttospice finished.\n"
    )
    parts = [["sky130_fd_pr__pfet_01v8", 2], ["sky130_fd_pr__nfet_01v8", 4]]
    top = dict(name=["ota", "ota"], devices=[parts, parts], nets=[8, 8], badnets=[], badelements=[], pins=[ota.PINS.split()] * 2)
    (raw / "lvs.json").write_text(json.dumps([{}, {}, top]))
    (raw / "lvs.log").write_text("Cell pin lists are equivalent.\nDevice classes ota and ota are equivalent.\n\n"
                                 "Final result: Circuits match uniquely.\n.\n")  # fmt: skip
    (raw / "netgen.log").write_text("Reading netlist file layout.spice for layout.spice ota\n"
                                    "Reading netlist file ota.spice for ota.spice ota\nFinal result: \nCircuits match uniquely.\n")  # fmt: skip


def write_adc(raw, codes):
    deck = ["3-bit flash reference at TT / 27 C", ".lib /foss/pdks/sky130A/libs.tech/ngspice/sky130.lib.spice tt",
            ".include extracted.spice", ".temp 27", "Vdd vdd 0 1.8", "Vin ain 0 0.9"]  # fmt: skip
    for i in range(1, 8):
        deck += [f"Vref{i} ref{i} 0 {0.82 + i * 0.02:.3f}", f"Ib{i} vdd bias{i} 10u", f"Xcmp{i} ain ref{i} out{i} vdd 0 bias{i} ota"]
    deck += [".control", "dc Vin 0.82 0.98 0.001", "set wr_singlescale",
             "wrdata analog.txt v(out1) v(out2) v(out3) v(out4) v(out5) v(out6) v(out7)", "quit", ".endc", ".end"]  # fmt: skip
    (raw / "adc.spice").write_text("\n".join(deck) + "\n")
    rows = [[(820 + i) / 1000, *(1.7 if n < code else 0.2 for n in range(7))] for i, code in enumerate(codes)]
    (raw / "analog.txt").write_text("".join(" " + "  ".join(f"{v:.8e}" for v in r) + " \n" for r in rows))
    words = [f"{'1' * code:0>7}" for code in codes]
    (raw / "therm.mem").write_text("\n".join(words) + "\n")
    (raw / "encode").write_text("#! /foss/tools/iverilog/bin/vvp\n")
    with open(raw / "adc.csv", "w") as stream:
        csv.writer(stream).writerows([["input_V", "thermometer", "code"], *([r[0], w, c] for r, w, c in zip(rows, words, codes))])


def write_evidence(raw, files, metrics=None):
    """Write every raw file that check_evidence needs into the folder `raw`. Returns the metrics.

    The kind of run follows from files["task.toml"]. The log and the ADC sweep follow from `metrics`, so
    a test can pass values of its own. Parts missing there leave a gap in the log.
    """
    physical = "implementation" in tomllib.loads(files["task.toml"])
    metrics = made_up(files) if metrics is None else metrics
    raw.mkdir(parents=True, exist_ok=True)
    for name, deck in ota.decks(files, physical).items():
        (raw / name).write_text(deck)

    def corners(part):
        return "".join(simulation(files, key, values) for key, values in part.get("corners", {}).items())

    log = "[INFO] made up\n"
    if physical:
        write_layout(raw, files, metrics)
        write_adc(raw, metrics.get("adc", {}).get("codes", []))
        log += corners(metrics.get("pre_layout", {}))
    log += corners(metrics)
    if physical:
        log += ("\nCircuit: 3-bit flash reference at tt / 27 c\n\nDoing analysis at TEMP = 27.000000 and TNOM = 27.000000\n"
                "No. of Data Rows : 161\nngspice-47 done\n")  # fmt: skip
        log += "".join(simulation(files, "tt_mm_27", r) for r in metrics.get("mismatch", {}).get("samples", {}).values())
    (raw / "log.txt").write_text(log)
    (raw / "metrics.json").write_text(json.dumps(metrics))
    return metrics


class VerifyOtaTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.raw = self.home / "raw"
        self.metrics = write_evidence(self.raw, LAYOUT)
        # Reading evidence starts no tool, whatever is wrong with it.
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("started a program")))

    def refuse(self, message="", metrics=None, files=LAYOUT, physical=True, raw=None):
        with self.assertRaisesRegex(ValueError, message):
            ota.check_evidence(raw or self.raw, metrics or self.metrics, files, physical)

    def accept(self):
        self.assertIsNone(ota.check_evidence(self.raw, self.metrics, LAYOUT, True))

    def change(self, name, old, new, count=1):
        """Replace the first `count` places in a raw file for the length of one check."""
        path = self.raw / name
        before = path.read_bytes()
        old, new = (v.encode() if isinstance(v, str) else v for v in (old, new))
        self.assertIn(old, before, name)
        path.write_bytes(before.replace(old, new, count))
        self.refuse()
        path.write_bytes(before)

    def test_complete_evidence_passes_and_stays_untouched(self):
        before = {p: p.read_bytes() for p in self.raw.iterdir()}
        self.accept()
        self.assertEqual({p: p.read_bytes() for p in self.raw.iterdir()}, before)
        for physical, files, count in ((True, LAYOUT, 47), (False, SCHEMATIC, 7)):
            raw = self.home / str(physical)
            metrics = write_evidence(raw, files)
            ota.check_evidence(raw, metrics, files, physical)
            names = ota.required_files(physical)
            self.assertEqual((len(names), set(names)), (count, {p.name for p in raw.iterdir()} - {"log.txt", "metrics.json"}))
            self.refuse(metrics=metrics, files=files, physical=not physical, raw=raw)
        # The benchmark collects metrics.json for every task in addition to the OTA-specific files.
        from scripts import benchmark

        collected = set(benchmark.raw_files("ota", tomllib.loads(LAYOUT["task.toml"])))
        self.assertIn("metrics.json", build.OUTPUTS["ota"])
        self.assertLessEqual(set(build.OUTPUTS["ota"]), collected)

    def test_every_guided_size_is_understood(self):
        from harness import trials

        for index in range(len(trials.SIZING)):
            work = self.home / f"work-{index}"
            context.materialize(SCHEMATIC, work)
            trials.propose(work, index)
            files = {**LAYOUT, ota.DESIGN: context.inputs(work)[ota.DESIGN]}
            raw = self.home / f"raw-{index}"
            ota.check_evidence(raw, write_evidence(raw, files), files, True)
            # The evidence of one design does not back another.
            self.refuse(raw=raw, metrics=json.loads((raw / "metrics.json").read_text()))

    def test_lost_linked_and_extra_files_are_refused(self):
        aside = self.home / "aside"
        for name in ("log.txt", "metrics.json", *ota.required_files(True)):
            path = self.raw / name
            path.rename(aside)
            with self.subTest(name=name):
                self.refuse(name)
                path.symlink_to(aside)
                self.refuse(f"linked evidence: {name}")
            path.unlink()
            aside.rename(path)
        (self.raw / "log-2.txt").touch()
        self.refuse("log-2.txt")
        (self.raw / "log-2.txt").unlink()
        (self.home / "link").symlink_to(self.raw)
        self.refuse("linked folder", raw=self.home / "link")
        self.accept()

    def test_metrics_that_the_raw_files_do_not_show_are_refused(self):
        def numbers(value, path=()):
            for key, item in value.items() if isinstance(value, dict) else enumerate(value):
                if isinstance(item, (dict, list)):
                    yield from numbers(item, (*path, key))
                elif not isinstance(item, str):
                    yield (*path, key)

        # benchmark.py compares these with the rows.
        elsewhere = {(*part, k) for part in ((), ("pre_layout",)) for k in ota.WORST}
        elsewhere |= {("mismatch", "passed"), ("sample_pass_pct",)}
        checked = 0
        for path in numbers(self.metrics):
            if path in elsewhere or path[:2] == ("adc", "codes") and path[2] % 40:
                continue
            for value in (lambda v: v + 1e-3, lambda v: None, lambda v: True, lambda v: math.nan, lambda v: str(v)):
                metrics = json.loads(json.dumps(self.metrics))
                part = metrics
                for key in path[:-1]:
                    part = part[key]
                part[path[-1]] = value(part[path[-1]])
                with self.subTest(path=path, value=part[path[-1]]):
                    self.refuse(metrics=metrics)
                checked += 1
        self.assertGreater(checked, 900)
        for path in ("adc", "pre_layout", "mismatch", "corners", "parasitic_caps"):
            metrics = {k: v for k, v in self.metrics.items() if k != path}
            self.refuse(metrics=metrics)
        self.refuse("Unexpected", metrics={**self.metrics, "yield_pct": 100})
        for metrics in ([1], "x", 1):
            self.refuse(metrics=metrics)

    def test_swapped_and_reused_simulations_are_refused(self):
        def swapped(*paths):
            metrics = json.loads(json.dumps(self.metrics))
            (one, a), (two, b) = (((metrics if len(p) == 1 else metrics[p[0]] if len(p) == 2 else metrics[p[0]][p[1]]), p[-1]) for p in paths)
            one[a], two[b] = two[b], one[a]
            return metrics

        self.refuse("log", metrics=swapped(("corners", "tt_27"), ("corners", "ss_27")))
        self.refuse("log", metrics=swapped(("pre_layout", "corners"), ("corners",)))
        self.refuse("out of turn", metrics=swapped(("mismatch", "samples", "101"), ("mismatch", "samples", "108")))
        for change, message in (
            (lambda m: m["pre_layout"].update(corners=m["corners"]), "repeats the pre-layout"),
            (lambda m: m["mismatch"]["samples"].update({"104": m["mismatch"]["samples"]["103"]}), "sample"),
            (lambda m: m["mismatch"]["samples"].pop("104"), "simulation"),
            (lambda m: m["corners"].pop("fs_27"), "simulation"),
            (lambda m: m.update(corners=dict(reversed(m["corners"].items()))), "seven extracted corners"),
        ):
            metrics = json.loads(json.dumps(self.metrics))
            change(metrics)
            raw = self.home / "other"
            write_evidence(raw, LAYOUT, metrics)
            self.refuse(message, metrics=metrics, raw=raw)
            shutil.rmtree(raw)

    def test_the_log_must_show_the_condition_of_its_heading(self):
        for old, new in (("--- ss 27C", "--- ff 27C"), ("testbench. ss and 27", "testbench. tt and 27"),
                         ("TEMP = 125.0", "TEMP = 27.0"), ("Rows : 501", "Rows : 12"), ("ngspice-47 done", "aborted"),
                         ("METRIC ugb", "ugb"), ("METRIC iin 0.0\n", "METRIC iin 0.0\nMETRIC iin 0.0\n"),
                         ("METRIC iin 0.0", "METRIC iin nan"), ("METRIC phase_dc_rad 0.0001", "METRIC phase_dc_rad 3.1"),
                         ("reference at tt / 27 c", "reference at ss / 27 c"), ("Rows : 161", "Rows : 160")):  # fmt: skip
            with self.subTest(new=new):
                self.change("log.txt", old, new)

    def test_every_tool_input_is_checked(self):
        for name in ota.decks(LAYOUT, True):
            self.change(name, "\n", " \n")
        self.change("tb_1_ss_27_0_1.8.spice", "/out/extracted.spice", "/task/design/ota.spice")
        self.change("seed_104.spice", "setseed 104", "setseed 103")
        self.change("adc.spice", "sky130.lib.spice tt", "sky130.lib.spice ff")
        self.change("adc.spice", "ref4 0 0.900", "ref4 0 0.905")
        self.change("ota.spice", "w=20", "w=21")

    def test_the_drawing_must_be_the_design(self):
        def box(*v):
            return struct.pack(">10i", *(v[i] for i in (0, 1, 2, 1, 2, 3, 0, 3, 0, 1)))

        # The gate of XMB, 2 um wide and 1 um long, then the outline.
        self.change("ota.gds", box(3500, 10000, 4500, 13250), box(3500, 10000, 4495, 13250))
        self.change("ota.gds", box(3500, 10000, 4500, 13250), box(3500, 10000, 4500, 12500))
        self.change("ota.gds", box(600, 750, 39600, 51250), box(600, 750, 39600, 51000))
        self.change("ota.gds", box(600, 750, 39600, 51250), struct.pack(">10i", *(600, 750, 39600, 750, 39000, 51250, 600, 51250, 600, 750)))
        self.change("ota.gds", bytes.fromhex("3e4189374bc6a7f0"), bytes.fromhex("3e4189374bc6a7f1"))
        self.change("ota.gds", b"ota\0", b"otb\0")
        self.change("ota.gds", struct.pack(">HH", 4, 0x0700), struct.pack(">HH", 4, 0x0A00))
        whole = (self.raw / "ota.gds").read_bytes()
        for damaged in (b"", whole[:-4], whole[:-7], whole[:100], b"\0" * 64, whole + b"x"):
            (self.raw / "ota.gds").write_bytes(damaged)
            self.refuse()
        (self.raw / "ota.gds").write_bytes(whole)
        self.change("bounds.json", "0.039", "0.038")
        self.change("devices.json", "W 2 ", "W 3 ")
        self.change("devices.json", "2.7", "2.8")
        self.accept()

    def test_the_extraction_must_be_the_design_and_its_capacitors(self):
        for name in ("layout.spice", "extracted.spice"):
            self.change(name, "w=20 l=1", "w=21 l=1")
        for old, new in (("C3 ", "C3 vdd "), ("C3 ", "R3 "), ("1.25f", "1.35f"), ("C0 ", "* C0 "), (".ends", "V1 vdd 0 1\n.ends")):
            self.change("extracted.spice", old, new)
        self.change("ota.ext", " 1250", " 1350")
        # Both netlists changed alike: another connection, then a wrong size.
        for old, new in ((b"ibias ibias vss vss", b"vdd ibias vss vss"), (b"w=20 l=1", b"w=20 l=2")):
            before = {n: (self.raw / n).read_bytes() for n in ("layout.spice", "extracted.spice")}
            for name, data in before.items():
                self.assertIn(old, data)
                (self.raw / name).write_bytes(data.replace(old, new))
            self.refuse("extracted transistors are not")
            for name, data in before.items():
                (self.raw / name).write_bytes(data)
        self.accept()

    def test_drain_and_source_may_be_extracted_the_other_way_round(self):
        for name in ("layout.spice", "extracted.spice"):
            path = self.raw / name
            data = path.read_text()
            self.assertIn("X1 a_1540_2200# ibias vss vss", data)
            path.write_text(data.replace("X1 a_1540_2200# ibias vss vss", "X1 vss ibias a_1540_2200# vss"))
        self.accept()

    def test_failed_physical_reports_are_refused(self):
        path = self.raw / "violations.tsv"
        path.write_text("Metal1 spacing < 0.14um\t0 0 1 1\n")
        self.refuse("Magic")
        path.write_text("")
        for name, old, new in (
            ("magic.log", "No errors found.", "Total DRC errors found: 2"), ("magic.log", "drc(full)", "drc(fast)"),
            ("lvs.json", '"badnets": []', '"badnets": [1]'), ("lvs.json", '"nets": [8, 8]', '"nets": [8, 7]'),
            ("lvs.json", '"badnets"', '"properties": [1], "badnets"'), ("lvs.json", '", 4]', '", 3]'),
            ("lvs.log", "match uniquely", "do not match"), ("lvs.log", "ota and ota are", "ota and ota are not"),
            ("netgen.log", "layout.spice ota", "other.spice ota"), ("netgen.log", "match uniquely", "match"),
        ):  # fmt: skip
            with self.subTest(name=name, new=new):
                self.change(name, old, new)
        self.accept()

    def test_every_step_of_the_adc_is_checked(self):
        for name, old, new in (
            ("analog.txt", "8.21000000e-01", "8.22000000e-01"), ("analog.txt", "1.70000000e+00", "2.00000000e-01"),
            ("analog.txt", "2.00000000e-01", "nan"), ("analog.txt", "2.00000000e-01", ""),
            ("therm.mem", "0000001", "0000000"), ("adc.csv", "0000001,1", "0000001,2"), ("adc.csv", "0.821", "0.822"),
        ):  # fmt: skip
            with self.subTest(name=name, new=new):
                self.change(name, old, new)
        # A sweep that never reaches the last code, consistent in every file.
        codes = [min(c, 6) for c in self.metrics["adc"]["codes"]]
        write_adc(self.raw, codes)
        self.refuse("misses a code", metrics={**self.metrics, "adc": dict(codes=codes, transitions_mv=[])})

    def test_the_circuit_and_settings_must_be_the_guided_ones(self):
        source = LAYOUT[ota.DESIGN]
        for old, new in (("XMB", "R1"), ("w=20 l=1", "w=20 l=1 m=2"), ("nfet_01v8", "nfet_01v8_lvt"), ("XM2 vout", "XM2 n1")):
            self.assertIn(old, source)
            self.refuse(files={**LAYOUT, ota.DESIGN: source.replace(old, new, 1)})
        self.refuse("settings", files={**LAYOUT, "task.toml": LAYOUT["task.toml"].replace("samples=8", "samples=9")})
        self.refuse(files={})

    def test_the_fixed_lists_follow_the_evaluator(self):
        run, layout = (cli.load_task("ota")["dir"].joinpath("eval", n).read_text() for n in ("run.py", "layout.py"))
        for key in ota.CORNERS:
            process, temp = key.split("_")
            self.assertIn(f'("{process}", {temp})', run)
        self.assertEqual(run.count(f"max_workers={ota.WORKERS})"), 2)
        for name, nets in ota.DEVICES.items():
            self.assertIn(f'"{name}": "{nets}"', layout)


if __name__ == "__main__":
    unittest.main()
