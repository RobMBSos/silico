"""Accounting and fresh consent, without a model, credentials, Docker or a Git operation."""

import contextlib
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import allowance, campaign, cli, context, provider_guard, providers, studio


class LimitsTest(unittest.TestCase):
    def test_exiting_group_permission_error_preserves_the_tool_status(self):
        # macOS can return EPERM rather than ESRCH for a group of dying helpers.
        with (
            patch.object(provider_guard, "os") as system,
            patch.object(provider_guard.signal, "signal"),
            patch.object(provider_guard.subprocess, "Popen") as start,
        ):
            system.name = "posix"
            system.getpid.return_value = system.getsid.return_value = system.getpgrp.return_value = 10
            system.getppid.return_value = 5
            system.killpg.side_effect = PermissionError
            child = start.return_value
            child.pid = 20
            for status in (0, 7):
                child.wait.return_value = child.poll.return_value = status
                self.assertEqual(provider_guard.main(5, ["tool"]), status)
                system.killpg.assert_called_with(20, signal.SIGKILL)
            # A live tool losing its parent must still surface a cleanup failure.
            system.getppid.side_effect = [5, 5, 1]
            child.poll.return_value = None
            with self.assertRaises(PermissionError):
                provider_guard.main(5, ["tool"])

    @unittest.skipUnless(os.name == "posix", "process groups require POSIX")
    def test_reply_survives_helpers_exiting_on_pipe_close(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {"PATH": work}, clear=True):
            root = Path(work)
            tool = root / "codex"
            tool.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -IBS fake.py\n")
            tool.chmod(0o700)
            (root / "fake.py").write_text(
                "import os\n"
                "read, write = os.pipe()\n"
                "for i in range(3):\n"
                "    if os.fork() == 0:\n"
                "        os.close(write)\n"
                "        os.close(1)\n"
                "        os.close(2)\n"
                "        os.read(read, 1)\n"
                "        os._exit(0)\n"
                "print('done', flush=True)\n"
            )
            for i in range(8):
                with self.subTest(attempt=i):
                    self.assertEqual(providers.invoke("codex", "example", root, 5).strip(), "done")

    @unittest.skipUnless(os.name == "posix", "process groups require POSIX")
    def test_worker_exit_stops_a_running_tool_and_frees_both_locks(self):
        # A fake provider holds its own lock while alive. That lets us detect
        # orphaned tools without sending any signals to a saved process ID.
        source = Path(cli.__file__).resolve().parents[1]
        for interruption in (signal.SIGTERM, signal.SIGHUP, signal.SIGKILL, signal.SIGINT):
            with self.subTest(signal=interruption), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                tool = root / "codex"
                tool.write_text(f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -IBS fake.py\n")
                tool.chmod(0o700)
                (root / "fake.py").write_text(
                    "import fcntl, sys, time\n"
                    "from pathlib import Path\n"
                    "assert sys.stdin.read() == 'example'\n"
                    "Path('tool').mkdir()\n"
                    "lock = open('tool/worker.lock', 'w')\n"
                    "fcntl.flock(lock, fcntl.LOCK_EX)\n"
                    "Path('ready').touch()\n"
                    "time.sleep(10)\n"
                )
                # Assistant, paper and connection checks have no job lock.
                locked = interruption != signal.SIGINT
                worker = (
                    "import sys\n"
                    "from pathlib import Path\n"
                    "sys.path.insert(0, sys.argv[1])\n"
                    "from harness import allowance, providers\n"
                    "from contextlib import ExitStack\n"
                    "with ExitStack() as stack:\n"
                    "    for folder in sys.argv[2:]: stack.enter_context(allowance.worker(Path(folder)))\n"
                    "    providers.invoke('codex','example',Path.cwd(),15)\n"
                )
                locks = ["studio", "job"] if locked else []
                with subprocess.Popen(
                    [sys.executable, "-IBS", "-c", worker, str(source), *locks], cwd=root,
                    env={"HOME": work, "PATH": work}, start_new_session=True, stderr=subprocess.DEVNULL,
                ) as proc:
                    try:
                        deadline = time.monotonic() + 5
                        while not (root / "ready").exists() and proc.poll() is None and time.monotonic() < deadline:
                            time.sleep(0.02)
                        self.assertTrue((root / "ready").exists())
                        folders = [root / name for name in ("tool", *locks)]
                        self.assertTrue(all(map(allowance.busy, folders)))
                        proc.send_signal(interruption)
                        proc.wait(timeout=3)
                        deadline = time.monotonic() + 3
                        while any(map(allowance.busy, folders)) and time.monotonic() < deadline:
                            time.sleep(0.02)
                        self.assertFalse(any(map(allowance.busy, folders)))
                    finally:
                        if proc.poll() is None:
                            proc.kill()

    @unittest.skipUnless(os.name == "posix", "process groups require POSIX")
    def test_timeout_and_normal_exit_both_stop_provider_helpers(self):
        with tempfile.TemporaryDirectory() as work, patch.dict(os.environ, {"PATH": work}, clear=True):
            root = Path(work)
            tool = root / "codex"
            for timeout in (False, True):
                with self.subTest(timeout=timeout):
                    tool.write_text(
                        "#!/bin/sh\n"
                        "exec " + shlex.quote(sys.executable) + " -IBS fake.py\n"
                    )
                    (root / "fake.py").write_text(
                        "import fcntl, os, time\n"
                        "from pathlib import Path\n"
                        "if os.fork() == 0:\n"
                        "    lock = open('worker.lock','w')\n"
                        "    fcntl.flock(lock, fcntl.LOCK_EX)\n"
                        f"    Path('ready-{timeout}').touch()\n"
                        "    time.sleep(8)\n"
                        "else:\n"
                        f"    while not Path('ready-{timeout}').exists(): time.sleep(0.01)\n"
                        "    print('ok',flush=True)\n"
                        + ("    time.sleep(8)\n" if timeout else "")
                    )
                    tool.chmod(0o700)
                    if timeout:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            providers.invoke("codex", "sample", root, 1)
                    else:
                        self.assertEqual(providers.invoke("codex", "sample", root, 3).strip(), "ok")
                    self.assertTrue((root / f"ready-{timeout}").exists())
                    self.assertFalse(allowance.busy(root))

    def test_exact_usd_and_invalid_inputs(self):
        for value in (0, 0.1, 0.01, 0.000001, 99999.999999, "0.3000000"):
            self.assertEqual(allowance.dollars(value), float(value))
        for value in (True, -1, "NaN", "inf", 0.0000001, "0.00000100000000000001", "garbage"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                allowance.micros(value)
        self.assertEqual(allowance.money(1), "$0.000001")
        self.assertEqual(allowance.money(300000), "$0.30")

    def test_reviewers_must_differ_even_when_the_rotation_wraps(self):
        for selection in ("claude,claude,codex", "claude,codex,claude:other", "local,local"):
            with self.subTest(selection=selection), self.assertRaisesRegex(ValueError, "review"):
                campaign.settings(dict(agents=selection, research=dict(review=True)))


class LoopTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.runs = self.root / "runs"
        self.folder = self.runs / "mul16"
        self.task = self.root / "tasks/digital/mul16"
        self.checkpoint = self.folder / "checkpoint.json"
        context.materialize(context.inputs(cli.load_task("mul16")["dir"]), self.task)
        (self.root / "program.md").write_text("Apply one change.")
        self.calls, self.answers, self.head, self.dirty = [], [], "HEAD0", ""
        self.logins = {"codex": None, "claude": "test-account-marker", "local": None}
        self.start = "--agents codex --allow-remote --budget 1 --call-cost 0.40 --iters 5"
        self.resume = "--resume --allow-remote"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for obj, attr, value in ((cli, "ROOT", self.root), (cli, "RUNS", self.runs)):
            stack.enter_context(patch.object(obj, attr, value))
        self.output = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.dict(os.environ, {"SILICO_LANG": "en"}, clear=True))
        stack.enter_context(patch.object(cli.installation, "prepare", return_value=False))
        stack.enter_context(patch.object(context, "scan"))
        stack.enter_context(patch.object(cli, "image_for", return_value="offline"))
        stack.enter_context(patch.object(cli, "image_id", return_value="test-image"))
        stack.enter_context(patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)))
        self.git = stack.enter_context(patch.object(cli, "git", side_effect=self.fake_git))
        self.evaluate = stack.enter_context(patch.object(cli, "evaluate", side_effect=self.measure))
        self.status = stack.enter_context(patch.object(providers, "status", side_effect=self.identity))
        self.actual_invoke = providers.invoke
        stack.enter_context(patch.object(providers, "invoke", side_effect=self.provider))

    def identity(self, name):
        return dict(name=name, state="ready", identity=self.logins[name])

    def fake_git(self, *args):
        if args == ("rev-parse", "--show-toplevel"):
            return str(self.root)
        if args[0] == "status":
            return self.dirty
        if args[0] == "commit":
            self.head = "HEAD1"
        return self.head

    def measure(self, task):
        score = 2 if task["dir"] == self.task else 1
        return dict(rank=[1, -score], score=score, metrics={}, passed=True, failed=[], duration_s=1)

    def provider(self, agent, prompt, cwd, timeout, *, review, config, before_send):
        before_send()
        self.calls.append((agent, review))
        if allowance.hosted(agent):
            # A real call must see its reservation on disk before it starts.
            pending = self.saved()["pending"]
            self.assertGreaterEqual(pending["hosted_calls"], 1)
        if self.answers:
            action = self.answers.pop(0)
            if isinstance(action, BaseException):
                raise action
            if callable(action):
                return action(cwd)
            return action
        return "HYPOTHESIS: unchanged"

    def saved(self):
        return json.loads(self.checkpoint.read_text())

    def run_cli(self, args):
        with patch.object(sys, "argv", ["chip", "loop", "mul16", *args.split()]):
            cli.main()

    def rows(self):
        return [r for r in cli.history("mul16") if r["status"] != "baseline"]

    def review(self):
        with (self.task / "task.toml").open("a") as f:
            f.write("\n[research]\nreview = true\n")
        self.start = self.start.replace("codex", "codex,claude")

    @staticmethod
    def change(cwd):
        with (cwd / "design/mul16.v").open("a") as f:
            f.write("// trial\n")
        return "HYPOTHESIS: change"

    def test_decimal_boundary_and_no_extra_invocation_on_resume(self):
        self.run_cli("--allow-remote --agents codex --budget 0.30 --call-cost 0.10 --iters 6")
        self.run_cli(self.resume)
        self.assertEqual(self.calls, [("codex", False)] * 3)
        self.assertIn("Spending cap reached · about $0.30 of $0.30", self.output.getvalue())
        self.assertIn("$0.00 left", self.output.getvalue())

    def test_a_task_budget_cannot_override_the_saved_lower_cli_cap(self):
        with (self.task / "task.toml").open("a") as f:
            f.write("\n[research]\nbudget_usd = 5\ncall_usd = 0.4\n")
        self.run_cli(self.start)
        self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 2)
        with self.assertRaisesRegex(SystemExit, "already exists"):
            self.run_cli(self.start)

    def test_unavailable_timeout_and_quota_after_dispatch_are_counted(self):
        self.answers = [providers.ProviderError("quota"), subprocess.TimeoutExpired("codex", 1)]
        for args in (self.start, self.resume, self.resume):
            self.run_cli(args)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([(r["status"], r["estimate_usd"]) for r in self.rows()],
                         [("unavailable", 0.4), ("timeout", 0.4)])

    def test_interruption_materializes_once_on_resume(self):
        self.answers = ["unchanged", KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cli(self.start)
        self.assertEqual(self.saved()["pending"]["hosted_calls"], 1)
        self.run_cli(self.resume)
        self.run_cli(self.resume)
        self.assertIsNone(self.saved()["pending"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual([r["status"] for r in self.rows()], ["noop", "interrupted"])
        self.assertEqual(self.rows()[1]["estimate_usd"], 0.4)

    def test_workspace_mismatch_after_dispatch_does_not_restore_credit(self):
        def dirty(cwd):
            self.dirty = "dirty"
            return "unchanged"
        self.answers = ["unchanged", dirty]
        with self.assertRaisesRegex(SystemExit, "mismatch"):
            self.run_cli(self.start)
        self.dirty = ""
        self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 2)

    def test_interrupted_reviewer_reserves_both_calls(self):
        self.review()
        self.answers = [self.change, KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            self.run_cli(self.start)
        self.assertEqual(self.saved()["pending"]["hosted_calls"], 2)
        self.run_cli(self.resume)
        self.assertEqual(self.calls, [("codex", False), ("claude", True)])
        self.assertEqual(self.rows()[0]["estimate_usd"], 0.8)
        self.assertEqual(self.head, "HEAD0")

    def test_no_review_after_stop_or_if_both_calls_do_not_fit(self):
        self.review()
        def stop(cwd):
            (self.runs / "STOP").touch()
            return self.change(cwd)
        self.answers = [stop]
        self.run_cli(self.start)
        self.assertEqual(self.calls, [("codex", False)])
        self.assertEqual(self.rows()[0]["status"], "unreviewed")
        self.assertEqual(self.head, "HEAD0")
        with self.assertRaisesRegex(SystemExit, "runs/STOP"):
            self.run_cli(self.resume)
        # A later approval does not grant enough credit for a proposal and review.
        with patch.object(Path, "exists", autospec=True, side_effect=self.exists_without_stop):
            self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("Spending cap reached", self.output.getvalue())

    @staticmethod
    def exists_without_stop(path, *args, **kwargs):
        return path.name != "STOP" and os.path.exists(path)

    def test_review_failure_counts_both_and_cannot_accept_or_veto(self):
        self.review()
        self.answers = [self.change, providers.ProviderError("unavailable")]
        self.run_cli(self.start)
        self.assertEqual(self.rows()[0]["estimate_usd"], 0.8)
        self.assertEqual(self.rows()[0]["status"], "unreviewed")
        self.assertEqual(self.head, "HEAD0")

    def test_default_one_call_and_no_reuse_of_remote_or_database_permission(self):
        self.run_cli("--agents codex --allow-remote --calls-only")
        self.assertEqual(len(self.calls), 1)
        self.git.reset_mock()
        self.status.reset_mock()
        with self.assertRaisesRegex(SystemExit, "--allow-remote"):
            self.run_cli("--resume")
        self.git.assert_not_called()
        self.status.assert_not_called()
        self.run_cli(self.resume)
        self.assertEqual(self.calls, [("codex", False)] * 2)
        self.assertFalse({"allow_remote", "postgres", "accounts"} & self.saved()["policy"].keys())

    def test_preview_needs_no_remote_permission_and_makes_no_changes(self):
        self.run_cli(self.start.replace("--iters 5", "--iters 1"))
        before = {p: p.read_bytes() for p in self.runs.rglob("*") if p.is_file()}
        self.git.reset_mock()
        self.status.reset_mock()
        self.output.seek(0)
        self.output.truncate()
        self.run_cli("--resume --show-plan")
        self.assertIn("codex", self.output.getvalue())
        self.assertIn("$0.60 left", self.output.getvalue())
        self.assertEqual(len(self.calls), 1)
        self.status.assert_not_called()
        self.git.assert_not_called()
        self.assertEqual(before, {p: p.read_bytes() for p in self.runs.rglob("*") if p.is_file()})
        with self.assertRaisesRegex(SystemExit, "without --postgres"):
            self.run_cli("--resume --show-plan --postgres")
        for change in ("--iters 0", "--iters -1", "--budget 4 --call-cost 0.4", "--calls-only"):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                self.run_cli("--resume --show-plan " + change)
        self.status.assert_not_called()
        self.git.assert_not_called()

    def test_a_smaller_batch_and_explicit_selector_are_preserved(self):
        self.run_cli("--agents codex:test --allow-remote --calls-only --iters 3")
        self.run_cli(self.resume + " --iters 1")
        self.assertEqual(self.calls, [("codex:test", False)] * 4)
        self.assertEqual(self.saved()["policy"]["iters"], 3)
        with self.assertRaisesRegex(SystemExit, "agents changed"):
            self.run_cli(self.resume + " --agents codex:other")

    def test_named_model_cannot_be_overridden_by_environment(self):
        os.environ["SILICO_MODELS"] = '{"codex":{"model":"other"}}'
        with self.assertRaisesRegex(SystemExit, "conflicts with SILICO_MODELS"):
            self.run_cli(self.start.replace("codex", "codex:test"))
        self.assertEqual(self.calls, [])
        self.status.assert_not_called()

    def test_journal_preserves_the_original_gemini_model_after_an_interruption(self):
        self.logins["antigravity"] = None
        self.answers = [KeyboardInterrupt()]
        with patch.object(providers, "gemini_model", return_value="gemini-example-medium") as discover:
            with self.assertRaises(KeyboardInterrupt):
                self.run_cli(self.start.replace("codex", "antigravity"))
            discover.return_value = "new-default"
            self.run_cli(self.resume)
            discover.assert_called_once_with()
        self.assertEqual(self.saved()["policy"]["agents"], "antigravity")
        self.assertEqual(self.calls, [("antigravity:gemini-example-medium", False)] * 2)
        self.assertEqual([r["agent"] for r in self.rows()], ["antigravity:gemini-example-medium"] * 2)
        self.assertEqual([r["status"] for r in self.rows()], ["interrupted", "noop"])
        self.assertEqual([r["hosted_calls"] for r in self.rows()], [1, 1])

    def test_configured_gemini_reviewer_is_named_without_default_discovery(self):
        self.logins["antigravity"] = None
        self.review()
        self.answers = [self.change, "APPROVE"]
        os.environ["SILICO_MODELS"] = '{"antigravity":{"model":"gemini-chosen"}}'
        with (
            patch.object(providers, "model_catalog", return_value={"gemini-chosen": []}),
            patch.object(providers, "gemini_model", side_effect=AssertionError("unexpected lookup")),
        ):
            self.run_cli(self.start.replace("claude", "antigravity"))
        (row,) = self.rows()
        self.assertEqual(row["status"], "keep")
        self.assertEqual(row["reviewer"], "antigravity:gemini-chosen")
        self.assertEqual(row["hosted_calls"], 2)
        self.assertEqual(row["estimate_usd"], 0.8)

    def test_unjournaled_commit_requires_inspection(self):
        self.run_cli(self.start)
        self.head = "HEAD1"
        with self.assertRaisesRegex(SystemExit, "latest commit"):
            self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 2)

    def test_mixed_local_and_hosted_are_accounted_separately(self):
        self.run_cli(self.start.replace("codex", "local:example,codex"))
        self.assertEqual([row["hosted_calls"] for row in self.rows()], [0, 1, 0, 1, 0])
        self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 5)

    def studio_job(self, config=None):
        data = dict(task="mul16", agents="codex", iters=1, files=[], limits=[],
                    research=dict(budget_usd=1, call_usd=0.4))
        if config is not None:
            data["models"] = {"codex": config}
            os.environ["SILICO_MODELS"] = json.dumps(providers.run_models(data))
        (self.root / "selection.json").write_text(json.dumps(data))
        with (self.task / "task.toml").open("a") as f:
            f.write("\n[research]\nbudget_usd = 1\ncall_usd = 0.4\n")
        accounts = {"codex": None}
        os.environ["SILICO_ACCOUNTS"] = json.dumps(accounts)
        os.environ["SILICO_APPROVAL"] = allowance.approval(self.root, data, accounts)
        with patch.object(sys, "argv", ["chip", "loop", "mul16", "--agents", "codex", "--iters", "1"]):
            cli.main(studio=True)

    def test_studio_accepts_reset_model_fields_without_contacting_the_provider(self):
        with patch.object(providers, "model_catalog", return_value={"": ["high"]}):
            self.studio_job({"model": "", "effort": "high"})
        with (patch.object(providers, "model_catalog", side_effect=AssertionError("unexpected provider probe")),
              patch.object(studio, "job_git", side_effect=lambda job, *args: self.fake_git(*args))):
            review = studio.resume_review(self.root, for_resume=True)
            self.assertTrue(review["resumable"])
            self.assertEqual(review["allowance"]["left_usd"], 0.6)
            self.assertEqual(self.saved()["policy"]["models"], {"codex": {"effort": "high"}})
            for config in ({"model": "chosen", "effort": ""}, {"model": "", "effort": ""}):
                data = {"agents": "codex", "models": {"codex": config}}
                self.assertEqual(providers.run_models(data, check_available=False),
                                 {"codex": {k: v for k, v in config.items() if v}})

    def test_stop_during_model_discovery_prevents_dispatch_and_reservation(self):
        def discovery(name):
            (self.runs / "STOP").touch()
            return {"model": []}

        self.run_cli(self.start.replace("--iters 5", "--iters 1"))
        batch = allowance.Batch(self.folder, self.saved()["policy"], {"codex": None},
                                cli.history("mul16"), {}, 1)
        batch.begin(1)
        with (patch.object(providers, "model_catalog", side_effect=discovery),
              patch.object(subprocess, "Popen", side_effect=AssertionError("tool started")),
              self.assertRaisesRegex(providers.ProviderError, "Stopped by user")):
            self.actual_invoke("codex", "sample", self.root, 1, config={"model": "model"},
                               before_send=lambda: batch.reserve("codex"))
        self.assertEqual(batch.pending["hosted_calls"], 0)
        self.assertIsNone(self.saved()["pending"])

    def test_studio_resume_cannot_skip_manual_charges_or_review_via_cli(self):
        self.studio_job()
        (self.runs / "charges.json").write_text('{"1":0.95}')
        self.status.reset_mock()
        self.git.reset_mock()
        self.run_cli("--resume --show-plan")
        self.assertIn("$0.05 left", self.output.getvalue())
        self.assertIn("does not cover the next trial", self.output.getvalue())
        with self.assertRaisesRegex(SystemExit, "fresh review in Studio"):
            self.run_cli(self.resume)
        self.status.assert_not_called()
        self.git.assert_not_called()
        self.assertEqual(len(self.calls), 1)

    def test_a_completed_approval_cannot_be_replayed_or_expand_after_a_charge(self):
        self.studio_job()
        with patch.object(studio, "job_git", side_effect=lambda job, *args: self.fake_git(*args)):
            review = studio.resume_review(self.root, for_resume=True)
            self.assertEqual(review["allowance"]["left_usd"], 0.6)
            self.assertFalse(review["allowance"]["blocked"])
            (self.runs / "charges.json").write_text('{"1":0.9}')
            later = studio.resume_review(self.root, for_resume=True)
            self.assertTrue(later["allowance"]["blocked"])
            self.assertEqual(later["allowance"]["left_usd"], 0.1)
            self.assertNotEqual(review["token"], later["token"])
            os.environ["SILICO_ACCOUNTS"] = json.dumps(review["accounts"])
            os.environ["SILICO_APPROVAL"] = review["token"]
            with patch.object(sys, "argv", ["chip", "loop", "mul16", "--resume"]):
                with self.assertRaisesRegex(SystemExit, "approval missing or changed"):
                    cli.main(studio=True)
            self.assertEqual(len(self.calls), 1)

    def test_one_invocation_per_reviewed_role(self):
        self.run_cli(self.start.replace("--iters 5", "--iters 1"))
        policy = self.saved()["policy"]
        batch = allowance.Batch(self.folder, policy, {"codex": None}, cli.history("mul16"), {}, 1)
        batch.begin(1)
        with self.assertRaises(providers.ProviderError):
            batch.invoke("claude", "sample", self.root, 1)
        batch.invoke("codex", "sample", self.root, 1)
        with self.assertRaises(providers.ProviderError):
            batch.invoke("codex", "sample", self.root, 1)
        with self.assertRaises(providers.ProviderError):
            batch.invoke("codex", "sample", self.root, 1, review=True)
        with self.assertRaises(ValueError):
            batch.begin(2)
        self.assertEqual(len(self.calls), 2)

    def test_prompt_omits_repeated_baselines_and_bounds_the_log_tail(self):
        task = cli.load_task("mul16")
        rows = [dict(agent="-", status="baseline", hypothesis="redundant")] * 12
        rows.append(dict(agent="local", status="discard", hypothesis="useful",
                         log_tail="first byte" + ("x" * 10000) + "last byte"))
        text = cli.build_prompt(task, self.measure(task), rows)
        self.assertIn("useful", text)
        self.assertIn("last byte", text)
        self.assertNotIn("first byte", text)
        self.assertNotIn("redundant", text)

    def test_zero_incomplete_or_unspecified_pricing_does_not_disable_the_cap(self):
        for extra in ("", "--budget 0", "--budget 0 --call-cost 1", "--budget 1", "--call-cost 0.3",
                      "--budget 1 --call-cost 0 --calls-only", "--budget 1 --call-cost 0.00000001"):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                self.run_cli("--agents codex --allow-remote " + extra)
        self.assertFalse(self.calls)
        self.status.assert_not_called()
        self.assertFalse(any(c.args[0] == "switch" for c in self.git.call_args_list))

    def test_saved_settings_cannot_be_widened(self):
        self.run_cli(self.start)
        self.status.reset_mock()
        for change in ("--budget 0", "--calls-only", "--budget 5 --call-cost 0.4",
                       "--budget 1 --call-cost 0.1", "--call-cost 0.1", "--iters 6",
                       "--agents local", "--agents claude", "--branch other", "--agent-timeout 7000", "--tune 1"):
            with self.subTest(change=change), self.assertRaises(SystemExit):
                self.run_cli(self.resume + " " + change)
        self.status.assert_not_called()
        os.environ["SILICO_MODELS"] = '{"codex":{"model":"other"}}'
        with self.assertRaisesRegex(SystemExit, "Model or effort changed"):
            self.run_cli(self.resume)
        self.status.assert_not_called()
        self.assertEqual(len(self.calls), 2)

    def test_account_changes_stop_before_next_request_and_stay_out_of_reports(self):
        def switch(cwd):
            self.logins["claude"] = "different"
            return "unchanged"
        self.answers = [switch]
        self.run_cli(self.start.replace("codex", "claude"))
        self.assertEqual(len(self.calls), 1)
        self.assertIn("account changed", self.rows()[-1]["pause"])
        with self.assertRaisesRegex(SystemExit, "account changed"):
            self.run_cli(self.resume)
        for path in (self.checkpoint, self.folder / "REPORT.md", self.folder / "HANDOFF.md",
                     self.runs / "experiments.jsonl"):
            self.assertNotIn("test-account-marker", path.read_text())

    def test_the_saved_policy_and_reservation_are_checked(self):
        self.run_cli(self.start)
        original = self.saved()
        for field in ("policy", "pending"):
            changed = dict(original)
            changed.pop(field)
            self.checkpoint.write_text(json.dumps(changed))
            with self.assertRaisesRegex(SystemExit, "permissions|outstanding"):
                self.run_cli(self.resume)
        self.assertEqual(len(self.calls), 2)

    def test_a_real_lock_excludes_a_second_worker_and_releases_on_exit(self):
        with allowance.worker(self.runs):
            self.assertTrue(allowance.busy(self.runs))
            with self.assertRaisesRegex(SystemExit, "Another worker"):
                self.run_cli(self.start)
        self.assertFalse(allowance.busy(self.runs))
        self.assertFalse(self.calls)

    def test_existing_charge_precision_rounds_up_only_for_accounting(self):
        self.runs.mkdir()
        path = self.runs / "charges.json"
        path.write_text('{"1": 0.01234567}')
        self.assertEqual(allowance.charges(self.runs), {"1": 0.012346})
        self.assertEqual(path.read_text(), '{"1": 0.01234567}')

    def test_project_and_block_stay_busy_after_studio_restart(self):
        block = self.root / "blocks" / "example"
        runs = block / "jobs" / "in-progress" / "runs"
        runs.parent.mkdir(parents=True)
        with patch.multiple(studio, PROCESS=None, ACTIVE_JOB=None), allowance.worker(runs):
            self.assertTrue(studio.working(block))
            self.assertTrue(studio.working(self.root))
        self.assertFalse(studio.working(self.root))
