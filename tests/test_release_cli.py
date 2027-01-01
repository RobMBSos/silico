"""The CLI must not make a provider or database connection just because one is configured."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness import cli


class ReleaseCliTest(unittest.TestCase):
    def test_source_entry_point_needs_only_the_standard_library(self):
        root = Path(__file__).resolve().parents[1]
        for args, expected in ((["--version"], cli.VERSION), (["tasks"], "mul16"), (["ui", "--help"], "--port")):
            p = subprocess.run(
                [sys.executable, "-B", "-S", "-m", "harness", *args], cwd=root,
                capture_output=True, timeout=30, text=True,
            )
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(expected, p.stdout)

    def call(self, words, expected):
        with (
            patch.object(sys, "argv", ["chip", "loop", "mul16", *words]),
            patch.dict(os.environ, {"SILICO_LANG": "en"}),
            patch.object(cli.providers, "require_ready") as ready,
            patch.object(cli.providers, "invoke") as invoke,
            patch.object(cli, "git", side_effect=subprocess.CalledProcessError(128, ["git"])),
            self.assertRaisesRegex(SystemExit, expected),
        ):
            try:
                cli.main()
            finally:
                ready.assert_not_called()
                invoke.assert_not_called()

    def test_a_hosted_model_needs_explicit_consent(self):
        for words in ([], ["--agents", "local,claude"], ["--agents", "codex:model"]):
            with self.subTest(words=words):
                self.call(words, "--allow-remote")

    def test_a_source_archive_can_use_studio_instead_of_a_parent_checkout(self):
        self.call(["--agents", "local:example"], "needs its own Git checkout")
        self.call(["--allow-remote"], "--agents")
        self.call(["--allow-remote", "--agents", "codex", "--calls-only"], "needs its own Git checkout")

    def test_no_database_from_the_parent_environment(self):
        driver = Mock()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(cli, "RUNS", Path(folder)),
            patch.object(cli, "git", return_value="abc"),
            patch.dict(os.environ, DATABASE_URL="example"),
            patch.dict(sys.modules, psycopg=driver),
        ):
            cli.record(cli.load_task("mul16"), "local", "baseline", {})
            driver.connect.assert_not_called()
            self.assertTrue((Path(folder) / "experiments.jsonl").is_file())

    def test_image_identity_is_resolved_locally(self):
        key = "sha256:" + "a" * 64
        with patch.object(cli.subprocess, "run") as docker:
            self.assertEqual(cli.image_id(key), key)
            docker.assert_not_called()
            docker.return_value = subprocess.CompletedProcess([], 0, stdout=key + "\n")
            self.assertEqual(cli.image_id("image:1"), key)
            self.assertEqual(docker.call_args.args[0][:3], ["docker", "image", "inspect"])
            for output in ("", "image:1", "sha256:incorrect"):
                docker.return_value = subprocess.CompletedProcess([], 0, stdout=output)
                with self.assertRaisesRegex(ValueError, "chip doctor"):
                    cli.image_id("image:1")
