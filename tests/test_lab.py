import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import explorer, lab


class LabTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_sweep(self):
        p = self.root / "port.s1p"
        p.write_text("# Hz S RI R 50\n! test\n5800000000 0 0.5\n")
        f, l, r, q = lab.sweep(p)[0]
        self.assertAlmostEqual(f, 5.8)
        self.assertAlmostEqual(r, 30)
        self.assertAlmostEqual(l, 1.0976203, places=5)
        self.assertAlmostEqual(q, 4 / 3)
        for header in ["# Hz S MA R 50", "# GHz S RI R 50"]:
            p.write_text(header + "\n5800000000 0 0.5\n")
            with self.assertRaises(ValueError):
                lab.sweep(p)

    def test_artifacts(self):
        with patch.object(lab, "LAB", self.root):
            f = self.root / "digital/123456abcdef/mul16.gds"
            f.parent.mkdir(parents=True)
            f.write_bytes(b"GDS")
            self.assertEqual(explorer.artifact(str(f.relative_to(self.root))), f)
            for path in [
                "../.env",
                "digital/123456abcdef/log.txt",
                "digital/../../mul16.gds",
            ]:
                self.assertIsNone(explorer.artifact(path))
            with self.assertRaises(ValueError):
                lab.start("shell", "mul16")

    def test_netlist_is_prepared_for_drawing(self):
        text = """* comment
.include /etc/passwd
.subckt stage in out vdd vss
XMN out in vss vss sky130_fd_pr__nfet_01v8 w=1
+ l=0.15
XMP out in vdd vdd sky130_fd_pr__pfet_01v8 w=2 l=0.15
.ends stage
.subckt top out vdd vss
.param w5=1
XS1 a b vdd vss stage
XRZ a nz vss sky130_fd_pr__res_xhigh_po_0p35 l=4
XCC nz out sky130_fd_pr__cap_mim_m3_1 w=8 l=20
XLg gi g1 ind l=1.9n
XRB vdd vb vss rppd w=0.5u l=12u m=1 b=0
.model bad nmos
.lib other.lib tt
.ends top
"""
        groups = dict(lab.circuits(text))
        self.assertEqual(list(groups), ["top", "stage"])
        self.assertEqual(
            groups["stage"],
            [
                "XMN out in vss vss sky130_fd_pr__nfet_01v8 w=1 l=0.15",
                "XMP out in vdd vdd sky130_fd_pr__pfet_01v8 w=2 l=0.15",
            ],
        )
        # A p device must keep a name the tool reads as PMOS. Every net stays in place.
        self.assertEqual(
            [lab.display(line) for line in groups["stage"]],
            [
                "MN out in vss vss nfet_01v8 w=1 l=0.15",
                "MP out in vdd vdd pfet_01v8 w=2 l=0.15",
            ],
        )
        self.assertEqual(
            [lab.display(line) for line in groups["top"]],
            [
                ".param w5=1",
                "XS1 a b vdd vss stage",
                "RZ a nz res_xhigh_po_0p35 l=4",
                "CC nz out cap_mim_m3_1 w=8 l=20",
                "Lg gi g1 1.9n",
                "XRB vdd vb vss rppd w=0.5u l=12u m=1 b=0",
            ],
        )
        # Ground becomes the net 0, the only one the tool draws a ground symbol for. Then the
        # parts of the IHP kit are plain parts, and a body tied to ground is not drawn.
        lines, ground, hidden = lab.prepared(groups["top"])
        self.assertEqual(
            (lines, ground, hidden),
            (
                [
                    ".param w5=1",
                    "XS1 a b vdd 0 stage",
                    "RZ a nz res_xhigh_po_0p35 l=4",
                    "CC nz out cap_mim_m3_1 w=8 l=20",
                    "Lg gi g1 1.9n",
                    "RB vdd vb rppd w=0.5u l=12u",
                ],
                "vss",
                2,
            ),
        )
        radio = [
            "XQ1 c1 b1 e1 vss npn13G2 Nx=9",
            "XQ2 c2 b2 c1 sub npn13G2 Nx=10",
            "XR1 vdd b2 well rhigh w=0.5u l=2u m=1 b=0",
            "XC2 b2 vss cap_cmim w=35u l=35u m=1",
            "XM1 ant g1 tx vss sg13_lv_nmos w=48u l=0.13u ng=8 m=1",
            "XMP out g vdd vdd sg13_lv_pmos w={wp} l=0.13u m=10",
            ".param wp=4u",
        ]
        self.assertEqual(
            lab.prepared(radio),
            (
                [
                    "Q1 c1 b1 e1 npn13G2 Nx=9",
                    # A substrate or a body on another net stays, with its pin.
                    "XQ2 c2 b2 c1 sub npn13G2 Nx=10",
                    "XR1 vdd b2 well rhigh w=0.5u l=2u m=1 b=0",
                    "C2 b2 0 cap_cmim w=35u l=35u",
                    "M1 ant g1 tx 0 sg13_lv_nmos w=48u l=0.13u ng=8",
                    "MP out g vdd vdd sg13_lv_pmos w=4u l=0.13u m=10",
                    ".param wp=4u",
                ],
                "vss",
                1,
            ),
        )
        # A circuit that already has the net 0 keeps every name, and so does one with no ground.
        for same in (["R1 a 0 1k", "R2 a vss 1k"], ["R1 a b 1k", "V1 a b gnd=3"], [".param gnd=1"]):
            self.assertEqual(lab.grounded(same), (same, ""))
        self.assertEqual(lab.grounded(["R1 a GND 1k", "M1 d g gnd gnd nch w=1"])[0], ["R1 a 0 1k", "M1 d g 0 0 nch w=1"])
        self.assertEqual(lab.circuits("R1 a b 1k\n"), [("top level", ["R1 a b 1k"])])
        self.assertEqual(lab.circuits(".param x=1\n* nothing\n"), [])

    def test_drawing_runs_only_the_fixed_tool(self):
        with patch.object(lab, "DEPS", self.root):
            with self.assertRaisesRegex(ValueError, "Drawing and 3D viewers"):
                lab.draw("R1 a b 1k\n")
            tool = self.root / "bin/aispice"
            tool.parent.mkdir()
            # Stands in for aispice: one symbol and one text line per sheet.
            tool.write_text(
                "#!/bin/sh\n"
                'if [ "$1" = draw ]; then printf "SYMBOL res 0 0 R0\\nTEXT 0 0 Left 2 !XS1 a b stage\\nTEXT 0 0 Left 2 !.param x=1\\n" > "$4"; fi\n'
                'if [ "$1" = render ]; then grep -c . view.cir > /dev/null && printf "<svg>%s</svg>" "$(head -2 view.cir | tail -1)" > "$4"; fi\n'
            )
            tool.chmod(0o755)
            drawings = lab.draw(
                ".subckt a x y\nXR1 x y vss rppd l=2u\n.ends\nR2 p q 1k\n"
            )
            self.assertEqual([d["name"] for d in drawings], ["top level", "a"])
            self.assertEqual(drawings[1]["svg"], "<svg>R1 x y rppd l=2u</svg>")
            self.assertEqual((drawings[1]["ground"], drawings[1]["hidden"]), ("vss", 1))
            self.assertEqual((drawings[0]["ground"], drawings[0]["hidden"]), ("", 0))
            self.assertEqual((drawings[0]["symbols"], drawings[0]["text"]), (1, 1))
            # The sheet of an RF example reads the same lines as the drawing of any netlist.
            folder = self.root / "sheet"
            folder.mkdir()
            (folder / "input.spice").write_text(
                ".subckt lna rfin rfout vdd vss\nXLb bi b1 ind l=0.473n\nXQ1 c1 b1 e1 vss npn13G2 Nx=9\n.ends lna\n"
            )
            self.assertEqual(lab.schematic(folder), {"symbols": 1, "ground": "vss", "hidden": 1})
            self.assertEqual(
                (folder / "view.cir").read_text(),
                "* Display only\nLb bi b1 0.473n\nQ1 c1 b1 e1 npn13G2 Nx=9\n.end\n",
            )
            (folder / "input.spice").write_text("R1 a b 1k\n")
            with self.assertRaisesRegex(ValueError, "one subcircuit"):
                lab.schematic(folder)
            for bad in ("", "* only a comment\n", None, "R1 a b 1k\n" * 500):
                with self.assertRaises(ValueError):
                    lab.draw(bad)
            # A sheet with no symbol at all is not a circuit.
            tool.write_text('#!/bin/sh\nprintf "TEXT 0 0 Left 2 !hello\\n" > "$4"\n')
            with self.assertRaisesRegex(ValueError, "no SPICE circuit"):
                lab.draw("hello\n")
            tool.write_text("#!/bin/sh\nexit 3\n")
            with self.assertRaisesRegex(ValueError, "could not be drawn"):
                lab.draw("R1 a b 1k\n")

    def test_antenna_retry_is_specific(self):
        report = {
            "steps": [{"step": k, "status": "pass"} for k in ("lint", "synth", "pnr")]
        }
        pnr = report["steps"][-1]
        pnr.update(status="fail", error="antenna violations")
        self.assertFalse(lab.needs_antenna_retry(report))
        pnr["error"] = (
            "IHP's antenna deck did not finish (exit 1): Permission denied: '/foss/pdks/versions.txt'"
        )
        self.assertTrue(lab.needs_antenna_retry(report))
        report["steps"][0]["status"] = "skipped"
        self.assertFalse(lab.needs_antenna_retry(report))

    def test_digital_fails_closed(self):
        d = self.root
        for sub in ("build/verify", "contract", "antenna"):
            (d / sub).mkdir(parents=True)
        checks = [{"step": k, "status": "pass"} for k in ("lint", "synth", "pnr")]
        (d / "build/verify/verify.json").write_text(json.dumps({"steps": checks}))
        (d / "contract/status").write_text("FAIL")
        with self.assertRaisesRegex(ValueError, "proof"):
            lab.digital_result(d)
        (d / "contract/status").write_text("PASS")
        (d / "antenna/mul16_mul16_antenna.lyrdb").write_text(
            "<report><top-cell>mul16</top-cell><generator>antenna.drc</generator>"
            "<items><item/></items></report>"
        )
        with self.assertRaisesRegex(ValueError, "antenna"):
            lab.digital_result(d)
