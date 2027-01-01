import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, coils, context, rf

# Check the two optional amplifiers when they are installed.
PRIVATE = [name for name in ("lna", "pa") if (cli.ROOT / "tasks/rf" / name).is_dir()]
AMPLIFIERS = ("lna10", "lna24", "pa10", *PRIVATE)


def files_of(name):
    files = context.inputs(cli.load_task(name)["dir"])
    return files, assistant.design_file(files)


class CoilsTest(unittest.TestCase):
    def test_reads_the_coils_of_every_amplifier(self):
        files, path = files_of("lna24")
        rows = coils.find(files[path])
        self.assertEqual([r["part"] for r in rows], ["XLb", "XLe", "XLc"])
        self.assertEqual([r["line"] for r in rows], [False, True, False])
        self.assertAlmostEqual(rows[2]["wanted_nh"], 0.68)
        for name in AMPLIFIERS:
            files, path = files_of(name)
            self.assertEqual(len(coils.find(files[path])), files[path].count(" ind l="), name)
            # The search may size the other parts only when it knows the circuit.
            self.assertEqual(set(coils.inputs(name, files[path])), {r[0] for r in assistant.PARAMS[name]})
            self.assertIsNone(coils.inputs(name, files[path].replace("XCo ", "XCother ")))
        # Which input sets each coil.
        rows = [{"part": "XLb"}, {"part": "XLc"}]
        self.assertEqual(coils.slots_of("lna24", rows), {"xlb": "base", "xlc": "load"})

    def test_the_search_aims_inside_the_limits(self):
        task = {"constraints": [{"metric": "s21_db", "min": 20}, {"metric": "s11_db", "max": -10}, {"metric": "l_total_nh", "max": 2}]}
        aim = {r["metric"]: r for r in coils.guarded(task)["constraints"]}
        self.assertAlmostEqual(aim["s21_db"]["min"], 20 + coils.GUARD)
        self.assertAlmostEqual(aim["s11_db"]["max"], -10 - coils.GUARD)
        self.assertEqual(aim["l_total_nh"]["max"], 2)
        # The real limits stay as they are.
        self.assertEqual(task["constraints"][0]["min"], 20)

    def test_two_coils_keep_their_own_name_in_a_layout(self):
        cell = lambda kind, name: struct.pack(">HH", len(name) + 4, kind) + name  # noqa: E731
        gds = cell(0x0206, b"coillib\0") + cell(0x0606, b"coil") + cell(0x1206, b"coil") + cell(0x0606, b"coiled") + b"\0\4\4\0"
        found = coils.renamed(gds, "coil", "coil_XLb")
        self.assertEqual(found.count(b"coil_XLb"), 2)
        self.assertIn(cell(0x0606, b"coiled"), found)
        self.assertTrue(found.endswith(b"\0\4\4\0"))
        self.assertIn(cell(0x0606, b"coil_XL1\0"[:8]), coils.renamed(gds, "coil", "coil_XL1"))

    def test_the_readme_says_whether_it_passed(self):
        text = coils.readme("lna24", "lna24.spice", "image:1", ["XLb"], [], {"passed": False, "failed": ["s21_db=19.9 violates min 20"]})
        self.assertIn("did NOT pass", text)
        self.assertIn("19.9", text)
        self.assertIn("image:1 -lc", text)
        self.assertNotIn("—", text)

    def test_shapes(self):
        # Solved with openEMS on 2026-12-17: inner diameter, turns, GHz and nH.
        done = ((55, 2, 24, 0.4285), (65, 2, 24, 0.5342), (75, 2, 24, 0.6540), (80, 2, 24, 0.7216), (90, 2, 24, 0.8638),
                (95, 3, 10, 1.816), (98, 4, 10, 4.470), (108, 4, 5.8, 3.706))  # fmt: skip
        for hole, turns, ghz, solved in done:
            self.assertLess(abs(coils.seen(hole, turns, ghz) / solved - 1), 0.07)
        for ghz, sizes in ((24, (0.15, 0.3, 0.473, 0.68)), (10, (1.4, 1.76, 2.57, 3.105, 3.72)), (5.8, (2, 2.5, 3.5, 4.7))):
            for l_nh in sizes:
                shape = coils.pick(l_nh, ghz)
                self.assertGreaterEqual(shape["hole_um"], coils.smallest(shape["turns"]))
                self.assertLess(abs(coils.seen(shape["hole_um"], shape["turns"], ghz) / l_nh - 1), 0.02)
        # A coil this large would resonate near the carrier.
        self.assertIsNone(coils.pick(6, 24))
        # A solved coil nearby moves the next guess towards the right size.
        known = {2: [(75.0, 0.654 / coils.seen(75, 2, 24)), (80.0, 0.7216 / coils.seen(80, 2, 24))]}
        shape = coils.guess(0.68, known, 24)
        self.assertTrue(75 < shape["hole_um"] < 80, shape)

    def test_only_the_coil_model_changes(self):
        for name in AMPLIFIERS:
            files, path = files_of(name)
            used = {r["part"].lower(): r["part"].lower() for r in coils.find(files[path]) if not r["line"]}
            with tempfile.TemporaryDirectory() as work:
                folder = Path(work).resolve() / "task"
                coils.folder_with(files, path, files[path], used, ".subckt coil_x a b\n.ends\n", folder)
                made = context.inputs(folder)
            self.assertEqual(made[path], files[path])
            self.assertEqual(made["eval/run.py"], files["eval/run.py"])
            swapped = made["eval/with_coils.spice"]
            self.assertEqual(swapped.count(" coil_"), len(used))
            self.assertEqual(swapped.count(" ind l="), files[path].count(" ind l=") - len(used))
            for bench in (k for k in files if k.startswith("eval/tb")):
                back = made[bench].replace(
                    ".include /task/eval/coils.spice\n.include /task/eval/with_coils.spice",
                    f".include /task/design/{Path(path).name}",
                )
                self.assertEqual(back, files[bench])
            with self.assertRaises(ValueError):
                broken = {k: v.replace(".include /task/design/", ".inc /task/design/") for k, v in files.items()}
                coils.folder_with(broken, path, files[path], used, "", Path(work) / "no")

    def test_progress(self):
        with tempfile.TemporaryDirectory() as work:
            log = Path(work) / "log.txt"
            self.assertEqual(coils.progress(log), 0)
            log.write_text("[@ 5s] Timestep: 9 || Energy: ~3e-23 (-30.00dB)\n")
            self.assertAlmostEqual(coils.progress(log), 0.25)
            log.write_text(log.read_text() + "RunFDTD: end-criteria of -60dB reached (-60.45dB)\n")
            self.assertGreaterEqual(coils.progress(log), 0.5)
            log.write_text(log.read_text() + "[@ 5s] Timestep: 9 || Energy: ~3e-23 (- 0.00dB)\n")
            self.assertAlmostEqual(coils.progress(log), 0.5)
        rows = [{"line": False, "share": 0.5, "turn": 1}, {"line": True}, {"line": False, "done": True}]
        state = {"state": "Running", "stage": "coils", "coils": [dict(r, part="XL") for r in rows]}
        self.assertAlmostEqual(coils.share(state), 0.357, 2)
        self.assertEqual([s["finished"] for s in coils.steps(state)], [False, True, False, False, False])
        # The share only grows from one stage to the next.
        again = [{"line": False, "part": "XL", "share": 0}]
        order = [dict(state, stage=stage, again=again, tested=0, round=n) for n in (1, 2) for stage in ("resize", "solve", "last", "keep")]
        shares = [coils.share(s) for s in order]
        self.assertEqual(shares, sorted(shares))
        self.assertEqual([len(coils.steps(s)) for s in order], [7, 7, 7, 7, 8, 8, 8, 8])

    def test_a_stretched_coil(self):
        spice = ".subckt @NAME@ a b\nL0 a 1 0.5n\nR0 1 2 2 tc1=0.0035\nC0 a b 10f\nRsa sa 0 100\n.ends @NAME@\n"
        wide = coils.stretch(spice, 1.1)
        for line in ("L0 a 1 0.55n", "R0 1 2 2.2 tc1=0.0035", "C0 a b 11f", "Rsa sa 0 90.9091"):
            self.assertIn(line + "\n", wide)
        self.assertEqual(coils.stretch(spice, 1), spice)
        self.assertIn(".subckt coil_xlb a b", coils.circuits([{"part": "XLb", "coil": {"spice": spice}}]))

    def test_a_coil_that_no_input_sets_keeps_its_size(self):
        source = (cli.ROOT / "tasks/rf/pa10/design/pa10.spice").read_text()
        rows = [r for r in coils.find(source) if not r["line"]]
        slots = coils.slots_of("pa10", rows)
        self.assertIn("xl2", {r["part"].lower() for r in rows} - set(slots))
        moved = {slot: 9.5 for slot in slots.values()}
        sizes = {r["part"]: r["wanted_nh"] for r in coils.resized(rows, slots, moved)}
        kept = next(r["wanted_nh"] for r in rows if r["part"] == "XL2")
        self.assertEqual(sizes, {r["part"]: kept if r["part"] == "XL2" else 9.5 for r in rows})

    def test_a_kept_coil_is_not_solved_twice(self):
        shape = {"turns": 2, "hole_um": 60.0}
        with tempfile.TemporaryDirectory() as work, patch.object(cli, "RUNS", Path(work).resolve()):
            folder = coils.shelf() / coils.key(shape, "lna24", "image")
            folder.mkdir(parents=True)
            kept = {"l_nh": 0.485, "q": 12.4, "shape": shape, "carrier": rf.centre("lna24"), "image": "image"}
            (folder / "coil.json").write_text(json.dumps(kept))
            with patch.object(coils.subprocess, "Popen", side_effect=AssertionError):
                self.assertEqual(coils.solve(shape, "lna24", "image")["q"], 12.4)
            self.assertEqual(list(coils.gains(coils.solved("lna24", "image"))), [2])
            # Another carrier or tool image is another simulation.
            self.assertFalse(coils.solved("lna10", "image") or coils.solved("lna24", "other"))
            self.assertNotEqual(coils.key(shape, "lna10", "image"), folder.name)

    def test_an_interrupted_run_says_so(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work).resolve()
            self.assertIsNone(coils.read(folder))
            (folder / "coils.json").write_text(json.dumps({"state": "Running", "coils": []}))
            self.assertEqual(coils.read(folder)["state"], "Failed")
            with self.assertRaises(ValueError):
                coils.halt(folder)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "set TEST_EDA=1")
    def test_the_test_runs_with_a_coil_circuit(self):
        task = cli.load_task("lna24")
        files, path = files_of("lna24")
        rows = [r for r in coils.find(files[path]) if not r["line"]]
        # An ideal coil of the same inductance with a small loss: the test must run and give every number.
        models = "".join(
            f".subckt coil_{r['part'].lower()} a b\nL0 a x {r['wanted_nh']}n\nR0 x b 5\n.ends\n" for r in rows
        )
        used = {r["part"].lower(): r["part"].lower() for r in rows}
        rules = dict(task, image_id=cli.image_for("lna24"))
        found = coils.test(rules, files, path, files[path], used, models)
        self.assertGreater(found["readings"]["s21_db"], 15)
        self.assertEqual(found["readings"]["illegal_lines"], 0)


if __name__ == "__main__":
    unittest.main()
