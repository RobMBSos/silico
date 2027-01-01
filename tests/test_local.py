"""The local model provider, the estimated spending cap and the bundled recorded run."""

import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from harness import campaign, cli, context, providers, studio, trials


class FakeServer:
    """An OpenAI-compatible model server on a loopback port. It replies with canned text."""

    def __init__(self, models=("qwen-coder:7b", "small:1b"), reply="", delay=0):
        self.models, self.reply, self.delay = list(models), reply, delay
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, body, status=200):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path != "/v1/models":
                    return self.send({}, 404)
                self.send(dict(data=[dict(id=m) for m in outer.models]))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                time.sleep(outer.delay)
                reply = outer.reply(body) if callable(outer.reply) else outer.reply
                self.send(
                    dict(choices=[dict(message=dict(role="assistant", content=reply))])
                )

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class LocalCase(unittest.TestCase):
    def serve(self, **options):
        server = FakeServer(**options)
        self.addCleanup(server.close)
        env = patch.dict(os.environ, CHIP_LOCAL_URL=server.url)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CHIP_LOCAL_MODEL", None)
        return server


class LocalProviderTest(LocalCase):
    def test_cloud_selectors_never_receive_a_design_in_local_mode(self):
        tagged = ("example:120b-cloud", "vendor/model:cloud", "cloud/large", "a-CLOUD:latest")
        server = self.serve(models=(*tagged, "small:1b"), reply="ok")
        self.assertEqual(providers.status("local")["model"], "small:1b")
        self.assertEqual(providers.local_models(), ["small:1b"])
        with tempfile.TemporaryDirectory() as work:
            for name in tagged:
                with self.subTest(model=name):
                    with self.assertRaisesRegex(providers.ProviderError, "cloud tag"):
                        providers.invoke("local:" + name, "example", Path(work), 2)
                    with patch.dict(os.environ, CHIP_LOCAL_MODEL=name):
                        self.assertEqual(providers.status("local")["state"], "no model")
                        with self.assertRaisesRegex(providers.ProviderError, "cloud tag"):
                            providers.invoke("local", "example", Path(work), 2)
                    with self.assertRaisesRegex(ValueError, "cloud tag"):
                        providers.model_config("local", {"model": name})
            server.models[:] = tagged
            self.assertEqual(providers.status("local")["state"], "no model")
            with self.assertRaises(providers.ProviderError):
                providers.invoke("local", "example", Path(work), 2)
        self.assertEqual(server.requests, [])

    def test_only_a_server_on_this_computer_is_accepted(self):
        for url in (
            "http://example.com/v1",
            "https://127.0.0.1:11434/v1",
            "http://127.0.0.1:11434/v1?key=1",
            "http://user@localhost:11434/v1",
            "http://127.0.0.1:99999/v1",
            "http://192.168.1.20:11434/v1",
            "file:///etc/hosts",
        ):
            with self.subTest(url=url), patch.dict(os.environ, CHIP_LOCAL_URL=url):
                with self.assertRaisesRegex(ValueError, "on this computer"):
                    providers.local_url()
                self.assertEqual(providers.status("local")["state"], "missing")
        with patch.dict(os.environ, CHIP_LOCAL_URL="http://localhost:1234/v1/"):
            self.assertEqual(providers.local_url(), "http://localhost:1234/v1")

    def test_status_tells_a_missing_server_from_one_without_models(self):
        server = self.serve()
        entry = providers.status("local")
        self.assertEqual(
            (entry["state"], entry["model"], entry["account"]),
            ("ready", "qwen-coder:7b", "This computer"),
        )
        self.assertNotIn("identity", entry)
        self.assertEqual(providers.require_ready(["local"]), {"local": None})
        self.assertEqual(
            providers.model_catalog("local", refresh=True),
            {"": [], "qwen-coder:7b": [], "small:1b": []},
        )
        server.models[:] = ["bad name with spaces"]
        self.assertEqual(providers.status("local")["state"], "no model")
        with self.assertRaisesRegex(ValueError, "local · no model"):
            providers.require_ready(["local"])
        server.close()
        self.assertEqual(providers.status("local")["state"], "missing")

    def test_a_reply_edits_only_files_under_design(self):
        reply = (
            "<think>scratch work that is not the answer</think>\n"
            "I widened the input pair.\n"
            "=== FILE: design/amp.spice ===\n```spice\n* wider\n.subckt amp in out\n.ends\n```\n=== END FILE ===\n"
            "=== FILE: design/sub/bias.spice ===\n* bias\n=== END FILE ===\n"
            "=== FILE: design/../eval/tb.spice ===\n* rigged\n=== END FILE ===\n"
            "=== FILE: eval/run.py ===\nprint('rigged')\n=== END FILE ===\n"
            "=== FILE: /etc/passwd ===\nx\n=== END FILE ===\n"
            "HYPOTHESIS: wider input devices raise gain"
        )
        server = self.serve(reply=reply)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for name, text in (
                ("design/amp.spice", "* start\n"),
                ("eval/tb.spice", "* fixed bench\n"),
                ("eval/run.py", "print('fixed')\n"),
            ):
                (work / name).parent.mkdir(exist_ok=True)
                (work / name).write_text(text)
            answer = providers.invoke(
                "local:small:1b", "Improve the amplifier.", work, 10
            )
            self.assertEqual(
                (work / "design/amp.spice").read_text(),
                "* wider\n.subckt amp in out\n.ends\n",
            )
            self.assertEqual((work / "design/sub/bias.spice").read_text(), "* bias\n")
            self.assertEqual((work / "eval/tb.spice").read_text(), "* fixed bench\n")
            self.assertEqual((work / "eval/run.py").read_text(), "print('fixed')\n")
            self.assertNotIn("scratch work", answer)
            self.assertEqual(
                cli.hypothesis_of(answer), "wider input devices raise gain"
            )
        sent = server.requests[0]
        self.assertEqual((sent["model"], sent["stream"]), ("small:1b", False))
        text = sent["messages"][0]["content"]
        self.assertTrue(text.startswith("Improve the amplifier."))
        for part in (
            "=== FILE: design/<file name> ===",
            "--- design/amp.spice ---\n* start",
            "* fixed bench",
        ):
            self.assertIn(part, text)

    def test_a_review_sees_the_brief_alone_and_changes_nothing(self):
        server = self.serve(
            reply="=== FILE: design/amp.spice ===\n* changed\n=== END FILE ===\nAPPROVE"
        )
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "design").mkdir()
            (work / "design/amp.spice").write_text("* start\n")
            with patch.dict(os.environ, CHIP_LOCAL_MODEL="small:1b"):
                providers.invoke("local", "Review this change.", work, 10, review=True)
            self.assertEqual((work / "design/amp.spice").read_text(), "* start\n")
        sent = server.requests[0]
        self.assertEqual(sent["model"], "small:1b")
        self.assertEqual(sent["messages"][0]["content"], "Review this change.")

    def test_failures_become_fixed_messages(self):
        server = self.serve(reply="   ")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            with self.assertRaisesRegex(providers.ProviderError, "empty reply"):
                providers.invoke("local", "x", work, 10, review=True)
            with patch.dict(os.environ, CHIP_LOCAL_MODEL="not-pulled"):
                with self.assertRaisesRegex(
                    providers.ProviderError, "no usable result"
                ):
                    providers.invoke("local", "x", work, 10, review=True)
            server.delay = 1.5
            with self.assertRaises(subprocess.TimeoutExpired):
                providers.invoke("local", "x", work, 0.3, review=True)
            server.close()
            with self.assertRaisesRegex(providers.ProviderError, "no usable result"):
                providers.invoke("local:small:1b", "x", work, 5, review=True)

    def test_a_local_proposal_goes_through_the_same_checks(self):
        task = cli.load_task("mul16")
        files = context.inputs(task["dir"])
        better = (
            "=== FILE: design/mul16.v ===\n"
            + trials.multiplier(7)
            + "\n=== END FILE ===\nHYPOTHESIS: seven bit slices"
        )
        self.serve(reply=better)
        measured = dict(
            run_id="x", duration_s=0, metrics={}, **cli.invalid_result("stub")
        )
        with patch.object(cli, "evaluate", return_value=measured) as evaluate:
            status, _, note, diff, changes = cli.attempt(
                task, files, "sample", "local", 10
            )
        self.assertEqual((status, note), ("evaluated", "seven bit slices"))
        self.assertEqual(list(changes), ["design/mul16.v"])
        self.assertIn("+++ design/mul16.v", diff)
        evaluate.assert_called_once()
        self.serve(reply="No change is needed.\nHYPOTHESIS: keep it")
        with patch.object(cli, "evaluate") as evaluate:
            self.assertEqual(cli.attempt(task, files, "sample", "local", 10)[0], "noop")
            evaluate.assert_not_called()


class SpendingCapTest(unittest.TestCase):
    def setUp(self):
        # A private Studio home, so the test does not depend on files of the person running it.
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.multiple(studio, HOME=Path(home), PROCESS=None, ACTIVE_JOB=None)
        )
        studio.initialize()

    def settings(self, **research):
        return campaign.settings(dict(agents="codex", research=research))

    def test_a_cap_needs_the_cost_of_one_call(self):
        self.assertNotIn("budget_usd", self.settings())
        with self.assertRaisesRegex(ValueError, "positive spending cap"):
            self.settings(budget_usd=0, call_usd=0.4)
        on = self.settings(budget_usd=5, call_usd=0.4)
        self.assertEqual((on["budget_usd"], on["call_usd"]), (5, 0.4))
        with self.assertRaisesRegex(ValueError, "cost of one model call"):
            self.settings(budget_usd=5)
        for bad in (
            dict(budget_usd=-1),
            dict(budget_usd="5"),
            dict(call_usd=1001),
            dict(budget_usd=True),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.settings(**bad)

    def test_studio_writes_the_cap_into_the_reviewed_task(self):
        data = dict(task="mul16", files=[], limits=[], agents="codex", iters=3)
        plain = studio.prepare(dict(data, research={}))[1]
        capped = studio.prepare(dict(data, research=dict(budget_usd=2, call_usd=0.5)))[
            1
        ]
        self.assertNotIn("budget_usd", plain)
        self.assertIn("budget_usd=2\ncall_usd=0.5\n", capped)
        with self.assertRaisesRegex(ValueError, "cost of one model call"):
            studio.prepare(dict(data, research=dict(budget_usd=2)))


class RecordedRunTest(unittest.TestCase):
    def test_the_recorded_changes_and_report_match_the_current_recipes(self):
        sample = studio.api(dict(op="sample"))
        task = cli.load_task("mul16")
        files = context.inputs(task["dir"])
        with tempfile.TemporaryDirectory() as work:
            for i, row in enumerate(sample["records"][1:]):
                path = Path(work) / str(i)
                context.materialize(files, path)
                self.assertEqual(row["hypothesis"], trials.propose(path, i))
                proposal = context.inputs(path)
                self.assertEqual(row["diff"], cli.diff_of(files, proposal, ["design/mul16.v"]))
                if row["status"] == "keep":
                    files = proposal
            # A bundled measurement must retain the version that actually ran it.
            with patch.object(campaign, "VERSION", "0.3.0rc1"):
                campaign.report(Path(work), sample["records"], task, "Iteration limit reached")
            self.assertEqual(sample["report"], Path(work, "REPORT.md").read_text())

    def test_the_bundled_run_is_complete_and_holds_no_local_paths(self):
        job = studio.api(dict(op="sample"))
        self.assertTrue(job["recorded"])
        self.assertEqual((job["checkpoint"], job["running"]), ("Recorded", False))
        self.assertEqual(job["selection"], studio.DEMO)
        statuses = [r["status"] for r in job["records"]]
        self.assertEqual(statuses, ["baseline", "keep", "discard", "keep", "keep"])
        task = cli.load_task("mul16")
        for record in job["records"]:
            judged = cli.judge(task, record["metrics"])
            self.assertEqual(
                (judged["passed"], judged["score"]), (record["passed"], record["score"])
            )
        text = json.dumps(job)
        for private in ("/Users/", "/private/", "/tmp/", "/home/"):
            self.assertNotIn(private, text)


class PageTest(unittest.TestCase):
    def test_every_element_id_in_the_page_is_unique(self):
        page = (Path(studio.__file__).parent / "studio.html").read_text()
        ids = re.findall(r'\bid="([^"]+)"', page)
        self.assertEqual(sorted(set(ids)), sorted(ids))
        self.assertIn("spendCap", ids)


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
class RunTest(LocalCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        for key, value in (
            ("HOME", Path(work.name)),
            ("PROCESS", None),
            ("ACTIVE_JOB", None),
        ):
            patcher = patch.object(studio, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        studio.initialize()

    def finish(self, data, accounts):
        studio.launch(data, studio.prepare(data)[-1], accounts=accounts)
        self.assertEqual(studio.PROCESS.wait(timeout=300), 0)
        return studio.api(dict(op="runs", task="mul16"))["jobs"][0]

    def test_a_local_model_improves_the_multiplier_at_no_cost(self):
        self.serve(
            reply="=== FILE: design/mul16.v ===\n"
            + trials.multiplier(7)
            + "\n=== END FILE ===\nHYPOTHESIS: seven bit slices"
        )
        data = dict(studio.DEMO, agents="local", iters=1, research={})
        job = self.finish(data, providers.require_ready(["local"]))
        record = job["records"][-1]
        self.assertEqual((record["agent"], record["status"]), ("local", "keep"))
        self.assertEqual(record["cost_usd"], 0)
        self.assertEqual(job["checkpoint"], "Verified")

    def test_the_cap_stops_the_run_before_the_call_that_would_pass_it(self):
        tool = studio.HOME / "codex"
        tool.write_text(
            '#!/bin/sh\ncase "$1" in login) exit 0 ;; esac\ncat >/dev/null\necho "HYPOTHESIS: no change this time"\n'
        )
        tool.chmod(0o700)
        data = dict(
            studio.DEMO,
            agents="codex",
            iters=5,
            research=dict(budget_usd=1, call_usd=0.4),
        )
        with patch.dict(
            os.environ, PATH=str(studio.HOME) + os.pathsep + os.environ["PATH"]
        ):
            job = self.finish(data, providers.require_ready(["codex"]))
        trials_run = [r for r in job["records"] if r["status"] != "baseline"]
        self.assertEqual(len(trials_run), 2)
        self.assertEqual([r["estimate_usd"] for r in trials_run], [0.4, 0.4])
        self.assertIn("Spending cap reached · about $0.80 of $1.00", job["report"])


if __name__ == "__main__":
    unittest.main()
