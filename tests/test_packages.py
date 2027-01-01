import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, packages

PULL = """2026.11: Pulling from hpretl/iic-osic-tools
aaaaaaaaaaa1: Already exists
aaaaaaaaaaa2: Pulling fs layer
aaaaaaaaaaa3: Pulling fs layer
aaaaaaaaaaa4: Pulling fs layer
aaaaaaaaaaa2: Verifying Checksum
aaaaaaaaaaa2: Download complete
aaaaaaaaaaa3: Download complete
aaaaaaaaaaa2: Pull complete
"""


def package(install, folder="never", **more):
    return {
        "name": "Test",
        "use": "Test.",
        "folders": (folder,),
        "gigabytes": 0.001,
        "install": install,
        **more,
    }


class PackagesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.deps = root / "deps"
        self.deps.mkdir()
        made = f"echo working; mkdir {self.deps}/made; touch {self.deps}/made-1.gz"
        fake = {
            "tool": package(["sh", "-c", made], "made", extra=("made-*.gz",)),
            "slow": package(["sleep", "30"]),
            "bad": package(["sh", "-c", "echo no network; exit 3"]),
        }
        for target, value in (
            ("DEPS", self.deps),
            ("KEPT", root / "packages"),
            ("PACKAGES", fake),
            ("ACTIVE", {}),
        ):
            patcher = patch.object(packages, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def settle(self, key):
        for _ in range(100):
            found = packages.job(key)
            if found["state"] not in ("running", "interrupted"):
                return found
            time.sleep(0.05)
        self.fail("The install did not end")

    def row(self, key):
        return next(p for p in packages.listing()["packages"] if p["key"] == key)

    def test_install_and_remove(self):
        self.assertFalse(self.row("tool")["installed"])
        packages.install("tool")
        self.assertEqual(self.settle("tool")["state"], "done")
        row = self.row("tool")
        self.assertTrue(row["installed"])
        self.assertIn("working", row["job"]["log"])
        (self.deps / "other").mkdir()
        packages.remove("tool")
        # Only what the package made is gone.
        self.assertEqual([p.name for p in self.deps.iterdir()], ["other"])
        self.assertIsNone(self.row("tool")["job"])

    def test_one_at_a_time_and_stop(self):
        packages.install("slow")
        with self.assertRaises(ValueError):
            packages.install("tool")
        with self.assertRaises(ValueError):
            packages.remove("slow")
        packages.stop("slow")
        self.assertEqual(self.settle("slow")["state"], "stopped")
        with self.assertRaises(ValueError):
            packages.stop("slow")

    def test_a_failed_install_says_so(self):
        packages.install("bad")
        found = self.settle("bad")
        self.assertEqual((found["state"], found["log"]), ("failed", "no network"))
        with self.assertRaises(ValueError):
            packages.install("unknown")

    def test_own_changes_are_not_deleted(self):
        made = self.deps / "made"
        made.mkdir()
        subprocess.run(["git", "init", "-q", str(made)], check=True)
        (made / "mine.txt").write_text("work")
        with self.assertRaises(ValueError):
            packages.remove("tool")
        self.assertTrue((made / "mine.txt").is_file())

    def test_progress(self):
        found = packages.progress(PULL)
        self.assertEqual((found["done"], found["total"]), (2, 4))
        self.assertAlmostEqual(found["share"], 5 / 8)
        self.assertEqual(packages.progress("#7 [3/6] RUN pip install")["done"], 2)
        self.assertIsNone(packages.progress("cloning"))

    def test_installers_get_no_secrets(self):
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x", "GH_TOKEN": "y"}):
            names = set(packages.environment())
        self.assertFalse({"ANTHROPIC_API_KEY", "GH_TOKEN"} & names)


class SmallImageTest(unittest.TestCase):
    def only(self, *images):
        patcher = patch.object(cli, "has_image", side_effect=lambda i: i in images)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_small_image_serves_circuits_only_when_it_is_alone(self):
        self.only(cli.IMAGE, cli.ANALOG_IMAGE)
        self.assertEqual(cli.image_for("lna"), cli.IMAGE)
        self.assertEqual(cli.image_for("ota", layout=True), cli.IMAGE)

    def test_the_small_image_refuses_what_it_cannot_do(self):
        self.only(cli.ANALOG_IMAGE)
        for name in cli.CIRCUIT_TASKS:
            self.assertEqual(cli.image_for(name), cli.ANALOG_IMAGE)
        for name, layout in (("mul16", False), ("crc32", False), ("ota", True)):
            with self.assertRaisesRegex(ValueError, "chip tools package"):
                cli.image_for(name, layout)

    def test_nothing_changes_without_images(self):
        self.only()
        self.assertEqual(cli.image_for("lna"), cli.IMAGE)
        self.assertEqual(cli.image_for("mul16"), cli.IMAGE)

    def test_every_circuit_task_exists(self):
        found = {
            p.parent.name
            for kind in ("analog", "rf")
            for p in (cli.ROOT / "tasks" / kind).glob("*/task.toml")
        }
        self.assertLessEqual(found, set(cli.CIRCUIT_TASKS))
        # These three optional RF examples are installed together.
        self.assertIn(set(cli.CIRCUIT_TASKS) - found, (set(), {"lna", "pa", "spdt"}))

    def test_progress_follows_the_longest_stage_of_a_recipe(self):
        log = "#5 [base 2/2] RUN x\n#9 [build  3/12] RUN y\n#12 [build 10/12] RUN z\n#13 [stage-2 2/4] COPY\n"
        self.assertEqual(packages.progress(log)["done"], 9)
        self.assertEqual(packages.progress(log)["total"], 12)


if __name__ == "__main__":
    unittest.main()
