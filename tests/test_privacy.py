import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli, context, providers


class PrivacyTest(unittest.TestCase):
    def test_provider_environment_and_arguments(self):
        for name in providers.SPECS:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as work:
                with (
                    patch.dict(os.environ, {"DATABASE_URL": "fake", "EXTRA_PRIVATE": "fake"}),
                    patch.object(providers, "gemini_model", return_value="gemini-example"),
                    patch("subprocess.Popen") as popen,
                ):
                    process = popen.return_value.__enter__.return_value
                    process.communicate.return_value = ("answer", None)
                    process.returncode = 0
                    providers.invoke(name, "private example", Path(work), 10)
                    args = popen.call_args
                    self.assertNotIn("DATABASE_URL", args.kwargs["env"])
                    self.assertNotIn("EXTRA_PRIVATE", args.kwargs["env"])
                    self.assertNotIn("private example", " ".join(args.args[0]))
                    if name == "antigravity":
                        self.assertEqual((Path(work) / "BRIEF.md").read_text(), "private example")
                        self.assertIn("gemini-example", args.args[0])
                    else:
                        self.assertEqual(process.communicate.call_args.args[0], "private example")
                    process.returncode = 1
                    with self.assertRaises(ValueError):
                        providers.invoke(name, "private example", Path(work), 10)

    def test_reject_unsafe_inputs(self):
        with self.assertRaises(ValueError):
            context.check_text("api_" + "key = " + "X" * 22)
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "design"
            d.mkdir()
            (d / "a.spice").symlink_to(__file__)
            with self.assertRaises(ValueError):
                context.inputs(Path(tmp))
            (d / "a.spice").unlink()
            (d / ".env").touch()
            with self.assertRaises(ValueError):
                context.inputs(Path(tmp))

    def test_outside_change_not_evaluated(self):
        task = cli.load_task("lna10")
        original = context.inputs(task["dir"])

        def fake(agent, prompt, cwd, timeout):
            self.assertFalse((cwd / ".git").exists())
            (cwd / "spec.md").write_text("edited")
            return "invalid"

        with (
            patch.object(providers, "invoke", side_effect=fake),
            patch.object(cli, "evaluate") as evaluator,
        ):
            result = cli.attempt(task, original, "sample", "codex", 10)
            self.assertEqual(result[0], "violation")
            evaluator.assert_not_called()
        self.assertEqual(original, context.inputs(task["dir"]))

    def test_old_discards_stay_in_context(self):
        rows = [
            {"status": "discard", "agent": "example", "hypothesis": f"change {n:03}"}
            for n in range(20)
        ]
        task = cli.load_task("pa10")
        text = cli.build_prompt(
            task, {"metrics": {}, "passed": False, "score": 0, "failed": []}, rows
        )
        self.assertIn("change 000", text)
        self.assertIn("change 019", text)

    def test_checkpoint_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            task = cli.load_task("lna10")
            program = "simulation rules"
            files = context.inputs(task["dir"])
            identity = context.identity(files, program, "image")
            records = [{"context": identity, "status": "baseline", "hypothesis": "start"}]
            context.checkpoint(
                folder, task, {"metrics": {}, **cli.judge(task, {})}, records, "head", "image"
            )
            for key, other in (
                ("image", "other"),
                ("revision", "other"),
                ("program", "new"),
                ("records", []),
            ):
                args = {
                    "image": "image",
                    "revision": "head",
                    "program": program,
                    "records": records,
                }
                self.assertEqual(context.verify(folder, task, **args)["task"], "lna10")
                args[key] = other
                with self.assertRaises(ValueError):
                    context.verify(folder, task, **args)
