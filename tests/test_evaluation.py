import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli


class EvaluationTest(unittest.TestCase):
    def setUp(self):
        self.task = cli.load_task("mul16")
        self.metrics = {"tests_passed": 1, "latency_cycles": 1, "adp": 62.4}

    def test_bad_values_cannot_beat_a_measured_failure(self):
        failure = cli.judge(self.task, dict(self.metrics, latency_cycles=100))
        self.assertFalse(failure["passed"])
        for key in self.metrics:
            for value in (
                float("nan"),
                float("inf"),
                -float("inf"),
                True,
                False,
                "1",
                None,
            ):
                with self.subTest(key=key, value=value):
                    result = cli.judge(self.task, {**self.metrics, key: value})
                    self.assertFalse(result["passed"])
                    self.assertLess(result["rank"], failure["rank"])
                    json.dumps(result, allow_nan=False)

    def simulate(self, content, status=0):
        def run(command, **kwargs):
            if command[:3] == ["docker", "image", "inspect"]:
                return subprocess.CompletedProcess(command, 0, stdout="sha256:" + "1" * 64 + "\n")
            if command[:2] == ["docker", "run"]:
                self.assertIn("--pull=never", command)
                self.assertIn("sha256:" + "1" * 64, command)
                Path(kwargs["stdout"].name).with_name("metrics.json").write_text(
                    content
                )
                if status is None:
                    raise subprocess.TimeoutExpired(command, 1)
            return subprocess.CompletedProcess(command, status)

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(cli, "RUNS", Path(folder)),
            patch.object(cli, "image_for", return_value="example/tools:local"),
        ):
            with patch.object(subprocess, "run", side_effect=run):
                return cli.evaluate(self.task)

    def test_pinned_ids_do_not_depend_on_the_local_tag(self):
        digest = "sha256:" + "2" * 64
        with patch.object(subprocess, "run", side_effect=AssertionError("unexpected image lookup")):
            self.assertEqual(cli.image_id(digest), digest)

    def test_partial_output_is_ignored(self):
        for status in (1, 137, None):
            with self.subTest(status=status):
                result = self.simulate(json.dumps(self.metrics), status)
                self.assertFalse(result["passed"])
                self.assertEqual(result["metrics"], {})
                self.assertLess(result["rank"], [0, -100])

    def test_malformed_and_nonfinite_output(self):
        for content in (
            "[1]",
            "{",
            "null",
            json.dumps(dict(self.metrics, corners={"tt": float("inf")})),
        ):
            with self.subTest(content=content):
                result = self.simulate(content)
                self.assertFalse(result["passed"])
                self.assertEqual(result["metrics"], {})
                json.dumps(result, allow_nan=False)

    def test_valid_results_keep_their_order(self):
        result = self.simulate(json.dumps(self.metrics))
        self.assertTrue(result["passed"])
        self.assertEqual(result["image_id"], "sha256:" + "1" * 64)
        self.assertEqual(result["rank"], [1, -62.4])
        self.assertEqual(result["metrics"], self.metrics)
