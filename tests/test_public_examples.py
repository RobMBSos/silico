"""The standard examples work with and without the optional RF data."""

import importlib.util
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from harness import assistant, cli, radar, trials

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ("lna", "pa", "spdt")
FILE = trials.ARCHIVE / "private-5g8.json"
# Run in a copy without the private files. Prints what the inputs start from and what the trials do.
PROBE = """
import json, tempfile
from pathlib import Path
from harness import assistant, trials
rows, made = {k: assistant.PARAMS[k] for k in assistant.RANGES}, {}
assert "spdt" not in assistant.PARAMS
assert all("scope" not in assistant.rf_facts(name) for name in ("lna", "pa", "spdt"))
for name in ("lna", "pa", "spdt", "lna10", "pa10", "lna24"):
    path = Path(tempfile.mkdtemp(dir=".")) / (name + ".spice")
    try:
        made[name] = [trials.rf_trial(path, i) for i in range(4)]
    except ValueError as exc:
        made[name] = str(exc)
print(json.dumps([rows, made, assistant.PARAMS["lna10"], assistant.PARAMS["pa10"]]))
"""


class PublicCopyTest(unittest.TestCase):
    def test_a_copy_without_the_private_files(self):
        with tempfile.TemporaryDirectory() as work:
            copy = Path(work).resolve()
            hidden = shutil.ignore_patterns("__pycache__", FILE.name, *(f"{n}-[0-9].spice" for n in PRIVATE))
            shutil.copytree(ROOT / "harness", copy / "harness", ignore=hidden)
            shutil.copy(ROOT / "pyproject.toml", copy)
            done = subprocess.run([sys.executable, "-c", PROBE], cwd=copy, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        rows, made, *public = json.loads(done.stdout)
        for name in PRIVATE:
            with self.subTest(name=name):
                self.assertEqual(made[name], "Unexpected RF candidate")
                if name == "spdt":
                    self.assertNotIn(name, rows)
                    continue
                for (key, label, start, low, high), limits in zip(rows[name], assistant.RANGES[name], strict=True):
                    self.assertEqual((key, label, low, high), limits)
                    self.assertEqual(start, (low + high) / 2)
        for name in ("lna10", "pa10", "lna24"):
            self.assertEqual(len(set(made[name])), 4)
        # The public amplifiers take the limits of the family and keep their own published start.
        self.assertEqual(public, [[list(r) for r in assistant.PARAMS[k]] for k in ("lna10", "pa10")])

    @unittest.skipUnless(FILE.is_file(), "the optional RF data is not installed")
    def test_a_full_checkout_starts_from_its_own_circuits(self):
        for name in PRIVATE:
            with self.subTest(name=name):
                source = (cli.load_task(name)["dir"] / "design" / f"{name}.spice").read_text()
                start = {k: v for k, _, v, *_ in assistant.PARAMS[name]}
                self.assertEqual(assistant.candidate(name, source, start), source)
                labels = assistant.rf_facts(name)
                self.assertEqual(set(labels) - set(assistant.rf.facts(name)), {"note", "scope"})
                self.assertTrue(labels["note"] and labels["scope"])
                for _, _, value, low, high in assistant.PARAMS[name]:
                    self.assertTrue(low <= value <= high)

    @unittest.skipUnless(FILE.is_file(), "the optional RF data is not installed")
    def test_the_program_does_not_repeat_the_private_data(self):
        data = json.loads(FILE.read_text())
        self.assertEqual(set(data["starts"]), set(PRIVATE))
        self.assertEqual(set(data["trials"]), set(PRIVATE))
        code = {p.name: p.read_text() for p in (ROOT / "harness").glob("*.py")}
        for name, found in data["trials"].items():
            words = found["notes"] + [text for old, new, _ in found["changes"] for text in (old, new)]
            for text in words:
                self.assertFalse([k for k, v in code.items() if f'"{text}"' in v], text)
        for name, starts in data["starts"].items():
            for (key, label, *_), value in zip(assistant.RANGES[name], starts, strict=True):
                self.assertNotIn(f'("{key}", "{label}", {value},', code["assistant.py"])

    def test_the_archive_list_never_ships_the_private_data(self):
        spec = importlib.util.spec_from_file_location("package_source", ROOT / "scripts/package-source.py")
        source = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(source)
        ship, _ = source.decisions(ROOT)
        self.assertNotIn(FILE.relative_to(ROOT).as_posix(), ship)


class CentreTest(unittest.TestCase):
    def test_a_channel_that_never_moves_has_no_centre(self):
        moving = [0.3 if k % 3 else 0.1 for k in range(radar.POINTS)]
        for k in range(40):
            flat = [0.1 + k / 7] * radar.POINTS
            for i, q in ((flat, flat), (moving, flat), (flat, moving)):
                with self.subTest(k=k), self.assertRaisesRegex(ValueError, "could not be read"):
                    radar.centre(i, q)

    def test_a_short_arc_gives_its_centre_on_every_python(self):
        turns = [0.7 + 0.02 * math.sin(k / 9) for k in range(radar.POINTS)]
        x, y = radar.centre([30 + math.cos(t) for t in turns], [math.sin(t) - 17 for t in turns])
        self.assertAlmostEqual(x, 30, 3)
        self.assertAlmostEqual(y, -17, 3)


if __name__ == "__main__":
    unittest.main()
