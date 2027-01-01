"""Profiles must cover all the containers used by each release experiment."""

import json
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import usage
from scripts import check_usage as check


class UsageTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.runs = self.home / "raw"
        self.profiles = self.home / "time"
        self.profiles.mkdir()
        self.sample = dict(exit=0, wall_s=21.5, cpu_s=36.4, largest_process_bytes=1048576, container_peak_bytes=3145728)

    def test_normal_execution_is_unchanged_and_metering_only_exposes_one_new_file(self):
        shell = "printf '%s' '1 + 2'"
        with patch.dict(os.environ, {usage.VARIABLE: ""}):
            self.assertEqual(usage.wrap("one", shell), ([], shell))
        with patch.dict(os.environ, {usage.VARIABLE: str(self.profiles)}):
            mount, command = usage.wrap("one", shell)
            self.assertEqual(mount, ["-v", f"{self.profiles}/one.json:{usage.DESTINATION}"])
            self.assertEqual(shlex.split(command), ["exec", "python3", "-c", usage.METER, shell])
            with self.assertRaises(FileExistsError):
                usage.wrap("one", shell)
            with self.assertRaises(ValueError):
                usage.wrap("../other", shell)

    def test_meter_passes_through_logs_and_failure(self):
        path = self.home / "test.json"
        # Run only the measurement wrapper on the host. RSS units in the release report are Linux-only.
        meter = usage.METER.replace(usage.DESTINATION, path.as_posix())
        run = subprocess.run(["python3", "-B", "-c", meter, "echo sample; echo problem >&2; exit 9"],
                             capture_output=True, text=True, timeout=10)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (9, "sample\n", "problem\n"))
        self.assertEqual(json.loads(path.read_text())["exit"], 9)
        with self.assertRaises(ValueError):
            check.read(path)

    def test_full_accounting_and_missing_cgroup_metrics(self):
        identifier = "20010101-000000-333333"
        raw = self.runs / "runs" / "mul16" / identifier
        raw.mkdir(parents=True)
        for file in ("metrics.json", "log.txt"):
            (raw / file).touch()
        (self.runs / "arithmetic").mkdir()
        (self.runs / "arithmetic/check.cpp").touch()
        for key in ("eval-" + identifier, "arithmetic", "interface-0"):
            (self.profiles / (key + ".json")).write_text(json.dumps(self.sample))
        def stage():
            return check.stage("controls", self.runs, self.profiles, {"test": {}})
        self.assertEqual(stage(), dict(jobs=3, cpu_s=109.2, largest_process_bytes=1048576,
                                       container_peaks=3, container_peak_bytes=3145728))
        file = self.profiles / "arithmetic.json"
        file.write_text(json.dumps({**self.sample, "container_peak_bytes": None}))
        self.assertIn("2 / 3", check.table([{"label": "probe", "resources": stage()}])[-2])
        for bad in (dict(cpu_s=-1), dict(exit=False), dict(wall_s=float("nan")), dict(container_peak_bytes=0)):
            file.write_text(json.dumps(self.sample | bad))
            with self.assertRaises(ValueError):
                stage()
        other = self.home / "moved.json"
        file.rename(other)
        with self.assertRaises(ValueError):
            stage()
        other.write_text(json.dumps(self.sample))
        file.symlink_to(other)
        with self.assertRaises(ValueError):
            stage()

    def test_the_fault_and_frame_steps_share_a_folder_but_not_measurements(self):
        for label, name, key in [("fault-1", "frame_guard-wrong-sky130A", "20010101-000000-aaaaaa"),
                                 ("frame-1", "frame_guard-sky130A", "20010101-000000-bbbbbb")]:
            raw = self.runs / name / "runs" / key
            (raw / "task").mkdir(parents=True)
            (raw / "task/job.json").touch()
            (raw / "info.json").touch()
            jobs = ["rtl-" + key]
            if label == "frame-1":
                (raw / "layout").mkdir()
                (raw / "layout/result.json").touch()
                jobs.append("layout-" + key)
            self.assertEqual(list(check.expected(label, self.runs, [])), jobs)


if __name__ == "__main__":
    unittest.main()
