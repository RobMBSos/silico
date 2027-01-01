"""A stuck option next to the verified example of the same test."""

import hashlib
import io
import json
import zipfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, context, reference, studio, systems

MINE = """* option
.subckt lna rfin rfout vdd vss
XRB vdd vb vss rppd w=0.8u l=19u m=1 b=0
XMB vb vb vss vss sg13_lv_nmos w=6u l=0.13u ng=2 m=1
XRG vb g1 vss rhigh w=0.5u l=10u m=1 b=0
XLg gi g1 ind l=1.9n
.ends lna
"""
THEIRS = """* example
.subckt lna rfin rfout vdd vss
XRB1 vdd vr vss rppd w=0.5u l=12u m=1 b=0
XRB2 vr vb vss rppd w=0.5u l=12u m=1 b=0
XMB vb vb vss vss sg13_lv_nmos w=3u l=0.13u ng=1 m=1
XRG vb gi vss rhigh w=0.5u
+ l=10u m=1 b=0
XLg gi g1 ind l=1.9n
.ends lna
"""
GOOD = {
    "illegal_lines": 0,
    "s21_db": 16.9,
    "s11_db": -14,
    "s22_db": -14,
    "pdc_mw": 1.9,
    "mu": 1.1,
    "l_total_nh": 9,
    "nf_db": 2.3,
}


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.examples = Path(temp.name)
        self.task = cli.load_task("lna10")
        self.task["snapshot"] = context.inputs(self.task["dir"])
        self.enterContext(patch.object(cli, "image_for", return_value="tools"))

    def build(self, key, **record):
        base = self.examples / "builds" / key
        (base / "task" / "design").mkdir(parents=True)
        (base / "task" / "design" / "lna10.spice").write_text(THEIRS)
        full = {"id": key, "task": "lna10", "passed": True, "metrics": GOOD, **record}
        files = self.task["snapshot"] | {"design/lna10.spice": THEIRS}
        hashes = {
            "task/" + k: hashlib.sha256(v.encode()).hexdigest()
            for k, v in files.items()
        }
        full.update(
            image="tools", hashes=hashes, snapshot=context.digest(files), state="Passed"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for path, body in files.items():
                archive.writestr("task/" + path, body)
            archive.writestr("manifest.json", json.dumps(full))
        full["archive"] = hashlib.sha256(buf.getvalue()).hexdigest()
        (base / "verified.zip").write_bytes(buf.getvalue())
        (base / "build.json").write_text(json.dumps(full))
        return base

    def test_only_the_archived_design_and_measurements_are_verified(self):
        base = self.build("20260101-000000-aaaaaa")
        (base / "task/design/lna10.spice").write_text(MINE)
        path = base / "build.json"
        path.write_text(
            json.dumps(json.loads(path.read_text()) | {"metrics": GOOD | {"nf_db": 0}})
        )
        with patch.object(studio, "workspace", return_value=self.examples):
            found = reference.example(self.examples, self.task)
            self.assertEqual(found["source"], THEIRS)
            self.assertEqual(found["readings"], GOOD)
            self.assertEqual(next(iter(systems.library("").values()))["readings"], GOOD)
            (base / "verified.zip").unlink()
            self.assertIsNone(reference.example(self.examples, self.task))
            self.assertEqual(systems.library(""), {})

    def test_width_does_not_control_fingers_independently(self):
        mine = "XM2 d g s b sg13_lv_nmos w=80u l=0.13u ng=16\n"
        for count, reachable in ((10, False), (8, True)):
            other = mine.replace("80u", "40u").replace("ng=16", f"ng={count}")
            self.assertEqual(
                reference.differences(mine, other, assistant.SLOTS["lna"])[0]["reach"],
                reachable,
            )

    def test_a_control_of_two_parts_reaches_only_equal_parts(self):
        pair = "XM1 a b c 0 nfet w={}u l=1u\nXM2 d e c 0 nfet w={}u l=1u\n"
        for widths, reachable in (((8, 8), True), ((8, 9), False)):
            rows = reference.differences(pair.format(4, 4), pair.format(*widths), assistant.SLOTS["ota"])
            self.assertEqual({r["reach"] for r in rows}, {reachable})

    def test_controls_compare_lengths_and_not_their_spelling(self):
        mine = "XM1 a g b 0 nfet w=4u l=1u\nXM2 c g d 0 nfet w=4u l=1u\n"
        for widths, reachable in ((("8u", "8000n"), True), (("8u", "8n"), False)):
            other = mine.replace("w=4u", "w=" + widths[0], 1).replace("w=4u", "w=" + widths[1], 1)
            rows = reference.differences(mine, other, assistant.SLOTS["ota"])
            self.assertEqual({r["reach"] for r in rows}, {reachable}, widths)

    def test_a_missing_set_of_controls_cannot_be_applied(self):
        mine = "XM1 a g b 0 nfet w=4u l=1u\n"
        with patch.object(assistant, "PARAMS", {}):
            rows = reference.differences(mine, mine.replace("4u", "8u"), assistant.SLOTS["ota"])
        self.assertEqual([row["reach"] for row in rows], [False])

    def test_differences_by_part(self):
        rows = {
            r["part"]: r
            for r in reference.differences(MINE, THEIRS, assistant.SLOTS["lna"])
        }
        # The gate inductor is the same in both, so it is not a difference.
        self.assertEqual(set(rows), {"XRB", "XMB", "XRG"})
        self.assertEqual(rows["XRB"]["theirs"], "2 × 0.5 µm / 12 µm")
        self.assertFalse(rows["XRB"]["reach"])
        self.assertFalse(rows["XRB"]["moved"])
        self.assertFalse(rows["XMB"]["reach"])
        # Same size on another node still counts, also when the line is continued.
        self.assertEqual(rows["XRG"]["mine"], rows["XRG"]["theirs"])
        self.assertTrue(rows["XRG"]["moved"])
        self.assertEqual(reference.differences(MINE, MINE), [])

    def test_fingers_count_and_units_do_not(self):
        one = "XM1 d g s b sg13_lv_nmos w=80u l=0.13u ng=32\nXL1 d v ind l=2n\n"
        rows = reference.differences(one, one.replace("ng=32", "ng=16"))
        self.assertEqual(rows[0]["theirs"], "80 µm / 0.13 µm, 16 fingers")
        self.assertEqual(reference.differences(one, one.replace("l=0.13u", "l=130n")), [])  # fmt: skip
        self.assertEqual(reference.differences(one, one.replace("l=2n", "l=3n"))[0]["theirs"], "3 nH")  # fmt: skip
        self.assertTrue(reference.differences(one, one.replace("ng=32", "ng=32 m=2")))

    def test_only_an_example_that_meets_the_limits_is_used(self):
        self.assertIsNone(reference.example(self.examples, self.task))
        self.build("20260101-000000-aaaaaa")
        self.build("20260102-000000-aaaaaa", passed=False)
        self.build("20260103-000000-aaaaaa", metrics={**GOOD, "s21_db": 14})
        self.build("20260104-000000-aaaaaa", task="pa")
        found = reference.example(self.examples, self.task)
        self.assertEqual(found["id"], "20260101-000000-aaaaaa")
        self.task["constraints"].append({"metric": "nf_db", "max": 2})
        self.assertIsNone(reference.example(self.examples, self.task))

    def test_beside_a_failing_option(self):
        self.build("20260101-000000-aaaaaa")
        test = {
            "readings": {**GOOD, "s21_db": 13.7},
            "passed": False,
            "failed": ["s21_db=13.7 violates min 15"],
        }
        report = {"bench": "lna10", "options": [{"source": MINE, "test": test}]}
        report["options"][0]["evaluation"] = assistant.evaluation(
            "lna10", self.task, MINE
        )
        ask = lambda: reference.beside(
            self.examples, self.examples, {"id": "x", "index": 0}, self.task
        )
        with patch.object(assistant, "load", return_value=report):
            data = ask()
            self.assertEqual(
                data["limits"],
                [
                    {
                        "metric": "s21_db",
                        "bound": "min",
                        "limit": 15,
                        "mine": 13.7,
                        "theirs": 16.9,
                    }
                ],
            )
            self.assertEqual(data["goal"]["metric"], "nf_db")
            self.task["constraints"].append(dict(metric="nf_db", max=0.1))
            self.assertIn("stale", ask())
            test["passed"] = True
            self.assertIsNone(ask())


if __name__ == "__main__":
    unittest.main()
