import os
import re
import shutil
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from harness import cli, structures, studio


def wires(source):
    """The wires and assignments of a generated module, as Python expressions."""
    rows = re.findall(r"(?:wire|assign)(?: \[[^\]]+\])? +(\w+(?:\[\d+\])?) = (.*);", source)
    return [(name, text.replace("1'b1", "1")) for name, text in rows]


class StructureTest(unittest.TestCase):
    def test_the_adder_trees_count_the_ones(self):
        words = [0, 0xFFFFFFFF, 1, 0x80000000, 0xDEADBEEF, 0x12345678, 0x0F0F0F0F, 0xAAAAAAAA, 7]
        for earliest in (False, True):
            source = structures.adders(earliest)
            total = re.search(r"count <= \{(.*)\};", source)[1].split(", ")
            self.assertEqual(len(total), 6)
            for word in words:
                seen = {"a": [word >> i & 1 for i in range(32)]}
                for name, text in wires(source):
                    seen[name] = eval(text, {}, seen)
                count = sum(seen[name] << (5 - i) for i, name in enumerate(total))
                self.assertEqual(count, word.bit_count(), (earliest, hex(word)))

    def test_the_equations_are_the_crc_of_zlib(self):
        message = b"Silico checks its own equations."
        for shared, downwards in ((False, False), (True, False), (True, True)):
            source = structures.equations(shared, downwards)
            rows = wires(source)
            # The shared version holds the inverted register, so it starts at zero and reads out as it is.
            q = [0] * 32 if shared else [1] * 32
            for byte in message:
                seen = {"q": q, "data": [byte >> i & 1 for i in range(8)], "n": [0] * 32}
                if shared:
                    seen["x"] = [q[i] ^ seen["data"][i] for i in range(8)]
                for name, text in rows:
                    if name.startswith("n["):
                        seen["n"][int(name[2:-1])] = eval(text, {}, seen)
                q = seen["n"]
            value = sum(bit << i for i, bit in enumerate(q))
            self.assertEqual(value if shared else value ^ 0xFFFFFFFF, zlib.crc32(message), (shared, downwards))

    def test_a_trial_writes_the_design_and_says_what_it_tests(self):
        for name, trials in structures.TRIALS.items():
            self.assertEqual(len(trials), 4)
            with tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                (folder / "design").mkdir()
                path = folder / "design" / f"{name}.v"
                path.write_text("")
                sources = set()
                for index in range(len(trials)):
                    note = structures.write(folder, index)
                    self.assertTrue(note.endswith("."))
                    self.assertIn(f"module {name} (", path.read_text())
                    sources.add(path.read_text())
                self.assertEqual(len(sources), len(trials))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                structures.write(Path(tmp), 0)

    def test_studio_offers_them_only_where_they_exist(self):
        # A Studio folder of its own: the test must not read the projects of whoever runs it.
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        home = patch.multiple(studio, HOME=Path(work.name), PROCESS=None, ACTIVE_JOB=None)
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        state = studio.api(dict(op="state"))
        self.assertEqual(state["known"], {"popcount32": 4, "crc32": 4})
        self.assertIn("local-known", studio.LOCAL)
        data = dict(task="mul16", files=[], limits=[], agents="local-known", iters=4)
        with self.assertRaisesRegex(ValueError, "no known structures"):
            studio.launch(data, studio.prepare(data)[-1])
        wrong = dict(data, task="crc32", iters=3)
        with self.assertRaisesRegex(ValueError, "no known structures"):
            studio.launch(wrong, studio.prepare(wrong)[-1])
        with self.assertRaises(ValueError):
            studio.prepare(dict(data, task="crc32", prompt="Try a tree."))

    def test_nothing_running_holds_no_button(self):
        self.assertEqual(studio.api(dict(op="busy")), "")

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_every_structure_passes_the_fixed_test(self):
        for name in structures.TRIALS:
            task = cli.load_task(name)
            with tempfile.TemporaryDirectory(prefix="chip-") as tmp:
                work = Path(tmp).resolve()
                start = best = cli.evaluate(task, runs=work / "runs")
                for index in range(len(structures.TRIALS[name])):
                    folder = work / f"task{index}"
                    shutil.copytree(task["dir"], folder)
                    structures.write(folder, index)
                    result = cli.evaluate(dict(task, dir=folder), runs=work / "runs")
                    self.assertTrue(result["passed"], (name, index, result["failed"]))
                    best = max(best, result, key=lambda r: r["rank"])
            self.assertGreater(best["rank"], start["rank"], name)


if __name__ == "__main__":
    unittest.main()
