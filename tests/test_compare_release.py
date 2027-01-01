"""Two release runs must match in every result. Only names, times, host details and tool dates may differ."""

import hashlib
import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from scripts import compare_release as cr

IMAGE = "sha256:" + "a" * 64
FINAL = "runs/full/final"
SPEF_DATES = ('*DATE "15:07:33 Wednesday December 30, 2026"', '*DATE "00:00:01 Tuesday February 29, 2028"')
SDF_DATES = (' (DATE "Wed Dec 30 16:08:48 2026")', ' (DATE "Tue Feb  1 09:00:00 2028")')


def gds(year, coordinate=10):
    def record(kind, data=b""):
        return struct.pack(">HH", len(data) + 4, kind) + data

    dates = struct.pack(">12h", *(year, 1, 2, 3, 4, 5) * 2)
    return b"".join((record(0x0002, b"\x02\x58"), record(0x0102, dates), record(0x0305, bytes(16)), record(0x0502, dates),
                     record(0x1003, struct.pack(">4i", 0, 0, coordinate, 0)), record(0x0700), record(0x0400)))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pack(value):
    return json.dumps(value).encode()


class Fixture:
    """A small release run. Every value named in `change` replaces the default before the files are hashed."""

    def __init__(self, root, number, **change):
        self.root, self.number, self.change = root, number, change
        self.listed, self.count = {}, 0
        root.mkdir()
        self.build()

    def value(self, key, default):
        return self.change.get(key, default)

    def save(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if path.suffix != ".gds":  # As in a real report, the run record holds this hash instead.
            self.listed[name] = sha(data)
        return sha(data)

    def new_id(self):
        self.count += 1
        return f"2026123{self.number}-1200{self.count:02}-{self.number * 4096 + self.count:06x}"

    def routed(self, top):
        n = self.number
        return {
            f"gds/{top}.gds": gds(2025 + n, self.value("coordinate", 10)),
            f"nl/{top}.nl.v": self.value("netlist", b"module routed; endmodule\n"),
            f"spef/nom/{top}.nom.spef": "\n".join(('*SPEF "ieee 1481-1999"', '*DESIGN "x"', self.value("spef_date", SPEF_DATES[n]),
                                                   self.value("spef", "*C_UNIT 1 PF"), "")).encode(),
            f"sdf/nom/{top}.sdf": "\n".join(("(DELAYFILE", ' (SDFVERSION "3.0")', ' (DESIGN "x")', SDF_DATES[n],
                                             self.value("sdf", " (VOLTAGE 1.8)"), "")).encode(),
            "metrics.json": pack({"timing__setup__ws": self.value("routed_setup", 3.2),
                                  "global_route__fastroute__run_s": n / 7, "dpl__legalize__runtime": n / 9}),
        }

    def record(self, base, *, layout=False, **extra):
        run, n = self.new_id(), self.number
        home = f"{base}/runs/mul16/{run}"
        files = {"metrics.json": pack({"adp": 52.4}), "log.txt": f"took {n}".encode(), "yosys.log": f"CPU {n}".encode(),
                 "netlist.v": b"module mapped; endmodule\n"}
        if layout:
            files.update({f"{FINAL}/{k}": v for k, v in self.routed("mul16").items() if "sdf" not in k})
        row = dict(run_id=run, image_id=IMAGE, duration_s=1.5 + n, metrics={"adp": self.value("adp", 52.4), "clock_ns": 20},
                   passed=True, score=52.4, evidence={k: self.save(f"{home}/{k}", v) for k, v in files.items()}, **extra)
        if layout:
            members = {f"results/{k}": v for k, v in files.items() if k.startswith(FINAL)}
            members["README.txt"] = self.value("readme", b"Layout export")
            members["manifest.json"] = pack(dict(run_id=run, duration_s=n, hashes={k: sha(v) for k, v in members.items()}))
            row["archive"] = dict(sha256=self.zip(f"{base}/verified.zip", members), gds_sha256=row["evidence"][f"{FINAL}/gds/mul16.gds"])
        return row

    def zip(self, name, members):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for key, data in members.items():
                archive.writestr(key, data)
        return self.save(name, out.getvalue())

    def frame(self, wrong):
        run, home = self.new_id(), f"rtl-1/frame_guard-{'wrong-' if wrong else ''}sky130A"
        self.save(f"{home}/runs/{run}/info.json", b"{}")
        trace = self.value("trace", "1!") if not wrong else "0!"
        self.save(f"{home}/runs/{run}/wave.vcd", (
            f"$date\n\tWed Dec 30 12:00:0{self.number} 2026\n$end\n$version\nIcarus Verilog\n$end\n#1\n{trace}\n"
        ).encode())
        data = dict(run=run, seconds=2.0 + self.number, verdict="fails" if wrong else "pass", first_layout=None, second_layout=None,
                    layout=None, simulation=[self.value("fault", "60 checks failed")] if wrong else ["PASS"])
        members = {"result.json": pack(dict(verdict=data["verdict"])), "SHA256SUMS": f"sums {self.number}".encode()}
        if not wrong:
            files = self.routed("frame_guard")
            for folder, key in (("first", "first_layout"), ("full", "second_layout")):
                hashes = {k: self.save(f"{home}/runs/{run}/layout/runs/{folder}/final/{k}", v) for k, v in files.items()}
                data[key] = dict(finished=self.value("finished", True), gds_sha256=hashes["gds/frame_guard.gds"], output_sha256=hashes)
            data["layout"] = data["second_layout"]
            members["result.json"] = pack(dict(layout=data["layout"], layout_sha256=sha(pack(data["layout"]))))
            members.update({"layout/" + k: v for k, v in files.items()})
        data["archive"] = dict(sha256=self.zip(home + "/frame_guard.zip", members))
        self.save(home + "/summary.json", pack(data))
        return data["archive"]

    def build(self):
        n = self.number
        layout = self.record("guided/run-1/mul16/layout", layout=True)
        trials = [self.record(f"guided/run-1/mul16/trial-{i}", status=status, design="d" * 64)
                  for i, status in enumerate(("baseline", self.value("status", "keep")))]
        toolchain = dict(id=IMAGE, versions={"sta": "3.2.0"}, docker=f"29.8.{n}", docker_cpus=4 + n)
        toolchain["digests"] = ["reference"] + (["other alias"] if n == 2 else [])
        self.save("guided/report.json", pack(dict(
            host={"python": f"3.1{n}"}, toolchain=toolchain, seeds={"mul16_reset": self.value("seed", 7)},
            runs=[dict(task="mul16", trials=trials, selected=self.value("selected", 1), layout=layout)])))
        self.save("guard-1/results.json", pack(dict(
            started=f"start {n}", elapsed_s=n, trials=[dict(status="violation", source=self.value("source", "e" * 64), result=None)],
            arithmetic=dict(pairs=2 ** 32, log=sha(bytes([n])), seconds=n))))
        path = {"from": self.value("start", "a[3]"), "to": "_42_", "slack_ns": 3.2, "capture_clock_ns": self.value("clock", 0.6)}
        steps = [("guided", ["scripts/benchmark.py", "guided"], dict(
                      exports=[dict(series="mul16/layout", proof=layout["archive"])],
                      routed={"guided 1": dict(inputs={"sha256": {"nom.spef": layout["evidence"][f"{FINAL}/spef/nom/mul16.nom.spef"]}},
                                               corners={"nom_tt": {"setup": path, "hold": path}})},
                      earlier_inputs={"guided 1": {"corners": {"nom_tt": {"bounds": {"valid": self.value("bound", 0.4)}}}}})),
                 ("fault-1", ["examples/rtl/run.py", "rtl-1"], dict(exports=[], archive=self.frame(True))),
                 ("frame-1", ["examples/rtl/run.py", "rtl-1"], dict(exports=[], archive=self.frame(False))),
                 ("guard-1", ["scripts/compare-search.py", "guard-1"], dict(exports=[]))]
        self.report = dict(
            schema=1, state=self.value("state", "PASSED"), silico="1.0", image_id=self.value("image", IMAGE), started=f"start {n}",
            host=f"System {n}", python=f"3.1{n}.0", elapsed_s=100.5 * n, repeat=self.value("repeat", 1), search=False,
            inputs={"harness/cli.py": self.value("code", "c" * 64)}, evidence=self.listed,
            steps=[dict(label=label, command=command, exit=int(label == "fault-1"), seconds=n + 0.5,
                        resources=dict(jobs=self.value("jobs", 3), cpu_s=n, container_peak_bytes=None if n else 5), **rest)
                   for label, command, rest in steps])
        self.write()

    def write(self):
        (self.root / "report.json").write_bytes(pack(self.report))


class CompareReleaseTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.left = Fixture(self.home / "left", 0)

    def right(self, **change):
        self.made = getattr(self, "made", 0) + 1
        return Fixture(self.home / f"right-{self.made}", 1, **change)

    def refused(self, right, *expected):
        with self.assertRaises(ValueError) as caught:
            cr.compare_release(self.left.root, right.root if isinstance(right, Fixture) else right)
        for text in expected:
            self.assertIn(text, str(caught.exception))
        self.assertNotIn(str(self.home), str(caught.exception))
        return str(caught.exception)

    def test_dates_times_names_and_hosts_can_differ(self):
        counts = cr.compare_release(self.left.root, self.right().root)
        self.assertEqual(counts, dict(measurements=5, decisions=3, routed_checks=2, gds=3, spef=3, netlists=3))
        self.assertTrue(all(type(n) is int for n in counts.values()))

    def test_workspace_wheel_and_sdist_share_results_but_nested_engine_changes_matter(self):
        right = self.right()
        workspace = dict(mode="workspace")
        installed = dict(mode="installed", manifest_sha256="b" * 64, package_files=112)
        for a, b in ((workspace, installed), (installed, workspace), (installed, installed)):
            self.left.report["engine"], right.report["engine"] = a, b
            self.left.write()
            right.write()
            with self.subTest(left=a["mode"], right=b["mode"]):
                self.assertEqual(cr.compare_release(self.left.root, right.root)["measurements"], 5)
        right.report["steps"][0]["engine"] = "different simulator"
        right.write()
        self.refused(right, "steps[0].engine")

    def test_every_result_must_match_and_names_its_place(self):
        cases = {
            "trace": ("0!", "frame_guard-sky130A/runs/<run>/wave.vcd"),
            "adp": (52.5, "guided/report.json:runs[0].layout.metrics.adp 52.4 → 52.5"),
            "status": ("discard", 'guided/report.json:runs[0].trials[1].status "keep" → "discard"'),
            "selected": (0, "guided/report.json:runs[0].selected 1 → 0"),
            "seed": (8, "guided/report.json:seeds.mul16_reset 7 → 8"),
            "source": ("f" * 64, "guard-1/results.json:trials[0].source"),
            "fault": ("59 checks failed", "rtl-1/frame_guard-wrong-sky130A/summary.json:simulation[0]"),
            "finished": (False, "rtl-1/frame_guard-sky130A/summary.json:first_layout.finished true → false"),
            "start": ("a[4]", 'routed.guided 1.corners.nom_tt.setup.from "a[3]" → "a[4]"'),
            "clock": (0.7, "routed.guided 1.corners.nom_tt.hold.capture_clock_ns 0.6 → 0.7"),
            "bound": (0.5, "earlier_inputs.guided 1.corners.nom_tt.bounds.valid 0.4 → 0.5"),
            "jobs": (4, "report.json:steps[0].resources.jobs 3 → 4"),
            "routed_setup": (3.1, f"guided/run-1/mul16/layout/runs/mul16/<run>/{FINAL}/metrics.json:timing__setup__ws 3.2 → 3.1"),
            "coordinate": (11, f"guided/run-1/mul16/layout/runs/mul16/<run>/{FINAL}/gds/mul16.gds"),
            "spef": ("*C_UNIT 2 PF", "rtl-1/frame_guard-sky130A/runs/<run>/layout/runs/first/final/spef/nom/frame_guard.nom.spef"),
            "sdf": (" (VOLTAGE 1.7)", "rtl-1/frame_guard-sky130A/runs/<run>/layout/runs/full/final/sdf/nom/frame_guard.sdf"),
            "netlist": (b"module other; endmodule\n", f"{FINAL}/nl/mul16.nl.v"),
            "readme": (b"Changed", "guided/run-1/mul16/layout/verified.zip:README.txt"),
        }
        for key, (value, place) in cases.items():
            with self.subTest(key=key), patch.object(cr, "SHOWN", 1000):
                self.refused(self.right(**{key: value}), "The release runs differ", place)

    def test_different_type_missing_field_and_length_are_changes(self):
        same = ({}, {})
        for a, b in (({"passed": True}, {"passed": 1}), ({"clock": 20}, {"clock": 20.0}), ({"started": "x"}, {}),
                     ({"trials": [1]}, {"trials": [1, 2]}), ({"unknown_field": 1}, {"unknown_field": 2}),
                     ({"metrics": {"seconds": 1}}, {"metrics": {"seconds": 2}}), ({"log": "a"}, {"log": "b"})):
            with self.subTest(a=a, b=b):
                self.assertEqual(len(list(cr.differences(a, b, same, "file:"))), 1)

    def test_settings_and_sources_are_reported_before_their_effects(self):
        for key, value, place in (("image", "sha256:" + "b" * 64, "report.json:image_id"), ("repeat", 2, "report.json:repeat 1 → 2"),
                                  ("code", "d" * 64, "report.json:inputs.harness/cli.py")):
            with self.subTest(key=key):
                message = self.refused(self.right(**{key: value, "adp": 1}), place)
                self.assertEqual(len(message.splitlines()), 2)

    def test_a_long_list_of_changes_is_shortened(self):
        message = self.refused(self.right(adp=1, seed=1, status="x", source="x", clock=1, start="x", coordinate=1, spef="x", netlist=b"x"))
        self.assertEqual(len(message.splitlines()), cr.SHOWN + 2)
        self.assertRegex(message, r"and \d+ more$")

    def test_dates_must_be_real_and_in_the_header(self):
        for date in ('*DATE "15:07:33 Monday December 30, 2026"', '*DATE "25:07:33 Wednesday December 30, 2026"',
                     '*DATE "15:07:33 Tuesday February 29, 2027"', '*DATE "15:07:33 Wed Dec 30, 2026"',
                     '*DATE "15:07:33 Wednesday December 30, 2026" 7', "*DATE", "*VENDOR", SPEF_DATES[0] + "\n" + SPEF_DATES[0]):
            with self.subTest(date=date):
                self.refused(self.right(spef_date=date), "Cannot compare the right run", "date header", "mul16.nom.spef")
        good = b'(DELAYFILE\n (SDFVERSION "3.0")\n (DESIGN "x")\n (DATE "%s")\n)\n'
        first = cr.content("a.sdf", good % b"Wed Dec 30 16:08:48 2026")
        self.assertEqual(first, cr.content("a.sdf", good % b"Thu Jan  1 00:00:00 2099"))
        vcd = b"$date\n\t%s\n$end\n$version\nIcarus Verilog\n$end\n#1\n1!\n"
        self.assertEqual(cr.content("a/wave.vcd", vcd % b"Wed Dec 30 16:08:48 2026"),
                         cr.content("a/wave.vcd", vcd % b"Thu Jan  1 00:00:00 2099"))
        for date in (b"Thu Dec 30 16:08:48 2026", b"Wed Dec 32 16:08:48 2026", b"Wed Dec 30 2026", b"30/12/2026"):
            with self.subTest(date=date), self.assertRaisesRegex(ValueError, "Invalid date header in a.sdf"):
                cr.content("a.sdf", good % date)
            with self.subTest(date=date), self.assertRaisesRegex(ValueError, "Invalid date header in a/wave.vcd"):
                cr.content("a/wave.vcd", vcd % date)

    def test_the_same_or_a_copied_run_is_refused(self):
        self.refused(self.left, "two separate release run directories")
        self.refused(self.left.root / "guided", "two separate release run directories")
        alias = self.home / "alias"
        alias.symlink_to(self.left.root)
        self.refused(alias, "two separate release run directories")
        self.refused(Fixture(self.home / "copy", 0), "contain the same run")

    def test_incomplete_changed_or_linked_evidence_is_refused(self):
        self.refused(self.right(state="FAILED"), "Cannot compare the right run", "passed release-check.py --verify")
        (self.home / "empty").mkdir()
        self.refused(self.home / "empty", "Cannot compare the right run. Missing, linked or oversized file report.json")
        for kind in ("changed", "missing", "linked"):
            for name in ("guided/report.json", "guided/run-1/mul16/layout/verified.zip",
                         f"guided/run-1/mul16/layout/runs/mul16/*/{FINAL}/gds/mul16.gds"):
                with self.subTest(kind=kind, name=name):
                    right = self.right()
                    path, = right.root.glob(name)
                    data = path.read_bytes()
                    path.unlink()
                    if kind == "changed":
                        path.write_bytes(data + b" ")
                    elif kind == "linked":
                        elsewhere = self.home / f"target-{self.made}"
                        elsewhere.write_bytes(data)
                        path.symlink_to(elsewhere)
                    self.refused(right, "Changed file" if kind == "changed" else "Missing, linked", path.name)

    def test_a_report_cannot_name_files_outside_its_run(self):
        outside = self.home / "outside.json"
        outside.write_bytes(b"{}")
        for folder in ("../", str(self.home)):
            with self.subTest(folder=folder):
                right = self.right()
                right.report["steps"][3]["command"][-1] = folder
                right.listed[folder + "/results.json"] = sha(b"{}")
                (self.home / "results.json").write_bytes(b"{}")
                right.write()
                with self.assertRaisesRegex(ValueError, "Missing, linked or oversized file"):
                    cr.compare_release(self.left.root, right.root)

    def test_repeated_json_keys_and_an_empty_comparison_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Repeated JSON key in x.json"):
            cr.content("x.json", b'{"a": 1, "a": 2}')
        runs = [self.left, self.right()]
        for run in runs:
            run.report["steps"][0]["routed"] = {}
            run.write()
        self.refused(runs[1], "Nothing to compare for routed_checks")


if __name__ == "__main__":
    unittest.main()
