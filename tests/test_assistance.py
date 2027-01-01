"""Regression cases for reviewed literature, provider readiness and safe stops."""

import base64
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import campaign, providers, research, studio
from harness.version import VERSION


class AssistanceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        studio.initialize()
        self.data = dict(studio.DEMO, agents="codex", iters=3)

    @patch("harness.providers.shutil.which", return_value="/test/claude")
    @patch("harness.providers.subprocess.run")
    def test_account_privacy_and_change(self, run, _):
        for invalid in ("[]", "{}", "bad", '{"loggedIn":1}'):
            run.return_value = subprocess.CompletedProcess([], 0, invalid, "")
            self.assertEqual(providers.status("claude")["state"], "check failed")

        def status(email):
            run.return_value = subprocess.CompletedProcess(
                [],
                0,
                json.dumps(dict(loggedIn=True, email=email, orgId="org-1234567")),
                "",
            )
            return providers.status("claude")

        run.return_value = subprocess.CompletedProcess([], 1, '{"loggedIn":false}', "")
        self.assertEqual(providers.status("claude")["state"], "sign in")
        entry = status("sample@example.com")
        self.assertNotIn("sample", json.dumps(entry))
        self.assertNotIn("org-1234567", json.dumps(entry))
        self.assertEqual(entry["account"], "s•••@example.com")
        before = providers.identities([entry])
        status("second@example.com")
        with self.assertRaisesRegex(ValueError, "account changed"):
            providers.require_ready(["claude"], before)

    @patch("harness.providers.sys.platform", "darwin")
    @patch("harness.providers.shutil.which", return_value="/test/tool")
    @patch("harness.providers.subprocess.run")
    def test_switch_account_runs_only_the_fixed_commands(self, run, _):
        run.return_value = subprocess.CompletedProcess([], 0, "{}", "")
        for name, command in providers.LOGOUT.items():
            self.assertEqual(providers.status(name)["logout"], command)
            run.reset_mock()
            providers.open_login(name, switch=True)
            script = run.call_args.args[0][-1]
            login = providers.SPECS[name][1]
            self.assertEqual(
                script, f'tell application "Terminal" to do script "{command}; {login}"'
            )
        run.reset_mock()
        providers.open_login("antigravity")
        self.assertNotIn("logout", run.call_args.args[0][-1])
        with self.assertRaisesRegex(ValueError, "no account to switch"):
            providers.open_login(providers.LOCAL, switch=True)

    def test_switch_account_waits_for_a_running_job(self):
        with (
            patch.object(studio.fab, "busy", return_value=True),
            patch.object(studio.providers, "open_login") as opened,
        ):
            with self.assertRaisesRegex(ValueError, "fabrication step is still running"):
                studio.api(dict(op="login", name="antigravity", switch=True))
            opened.assert_not_called()
            studio.api(dict(op="login", name="antigravity"))
            opened.assert_called_once_with("antigravity", False)

    def test_sanitized_errors_and_unavailable_review(self):
        for message, reason in [
            ("quota exhausted", "usage limit"),
            ("HTTP 429", "rate limited"),
            ("expired token", "sign-in"),
            ("unexpected response", "no usable result"),
        ]:
            error = providers.failure("codex", message + " PRIVATE")
            self.assertIn(reason, str(error))
            self.assertNotIn("PRIVATE", str(error))
        with patch.object(providers, "invoke", side_effect=error):
            approved, note = campaign.review(
                "codex",
                "review",
                {"spec.md": "spec", "task.toml": ""},
                {"metrics": {}},
                "",
                3,
            )
        self.assertIsNone(approved)
        self.assertNotIn("PRIVATE", note)

    @patch("harness.research.HTTPSConnection")
    def test_search_only_sends_query(self, conn):
        response = conn.return_value.getresponse.return_value
        response.status = 200
        item = {
            "title": ["A circuit"],
            "DOI": "10.1234/abc",
            "issued": {"date-parts": [[2024]]},
            "abstract": "<jats:p>Test &amp; measure</jats:p>",
            "author": [{"family": "Example"}],
        }
        response.read.return_value = json.dumps(
            {"message": {"items": [item, item, None, dict(item, DOI="file:bad")]}}
        ).encode()
        found = studio.api(
            dict(
                op="search",
                query="CMOS PA",
                project="private-name",
                prompt="private prompt",
            )
        )
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["url"], "https://doi.org/10.1234/abc")
        self.assertEqual(found[0]["abstract"], "Test & measure")
        request = str(conn.return_value.request.call_args)
        self.assertIn("CMOS+PA", request)
        self.assertNotIn("private", request)
        # Every paper had an abstract, so nothing was asked of the second index.
        self.assertEqual(conn.call_count, 1)
        self.assertEqual(found[0]["source"], "Crossref")
        conn.reset_mock()
        with self.assertRaises(ValueError):
            research.search("password=" + "X" * 20)
        conn.assert_not_called()

    @patch("harness.research.HTTPSConnection")
    def test_a_saved_citation_can_ask_for_its_abstract(self, conn):
        index = {"results": [{"doi": "https://doi.org/10.1234/abc"}]}
        index["results"][0]["abstract_inverted_index"] = {"Low": [0], "noise": [1]}
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(index).encode()
        self.assertEqual(research.abstract("10.1234/ABC"), "Low noise")
        self.assertEqual(conn.call_args.args[0], "api.openalex.org")
        # Nothing found, or the index is down: no abstract, no error.
        response.read.return_value = json.dumps({"results": []}).encode()
        self.assertIsNone(research.abstract("10.1234/abc"))
        response.status = 503
        self.assertIsNone(research.abstract("10.1234/abc"))
        # Anything that is not one DOI is refused before a request is made.
        calls = conn.call_count
        for bad in ("", "10.1234/a|10.9999/b", "https://doi.org/10.1234/abc", None):
            with self.assertRaisesRegex(ValueError, "no DOI"):
                research.abstract(bad)
        self.assertEqual(conn.call_count, calls)

    @patch("harness.research.HTTPSConnection")
    def test_missing_abstracts_are_looked_up_by_doi_only(self, conn):
        bare = {"title": ["A circuit"], "DOI": "10.1234/ABC", "author": []}
        index = {"results": [{"doi": "https://doi.org/10.1234/abc"}, {"doi": "other"}]}
        index["results"][0]["abstract_inverted_index"] = {
            "gain": [2],
            "A": [0],
            "<b>high</b>": [1],
            "amplifier": [3, 5],
            "an": [4],
        }
        crossref = json.dumps({"message": {"items": [bare]}}).encode()
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.side_effect = [crossref, json.dumps(index).encode()]
        found = research.search("private topic words")
        self.assertEqual(found[0]["abstract"], "A high gain amplifier an amplifier")
        self.assertEqual(found[0]["source"], "OpenAlex")
        self.assertEqual(
            [c.args[0] for c in conn.call_args_list],
            ["api.crossref.org", "api.openalex.org"],
        )
        second = str(conn.return_value.request.call_args_list[1])
        self.assertIn("10.1234%2Fabc", second)
        self.assertNotIn("private", second)
        # A failure of the second index leaves the citation as it was.
        response.read.side_effect = [crossref, b"not json"]
        again = research.search("topic")
        self.assertEqual((again[0]["abstract"], again[0]["source"]), ("", ""))
        response.read.side_effect = [crossref]
        response.status = 200
        conn.return_value.getresponse.side_effect = [response, OSError("down")]
        self.assertEqual(research.search("topic")[0]["abstract"], "")

    @patch.dict(os.environ, SILICO_RESEARCH="1")
    def test_research_mode_without_design_tools(self):
        with patch("subprocess.run", side_effect=AssertionError):
            self.assertTrue(studio.api(dict(op="state"))["study"])
            with self.assertRaisesRegex(ValueError, "full Studio"):
                studio.api(dict(op="demo"))

    def test_suggestion_is_separate(self):
        with (
            patch.object(providers, "require_ready"),
            patch.object(providers, "invoke", return_value="power amplifier") as invoke,
            patch.object(research, "HTTPSConnection") as conn,
        ):
            self.assertEqual(
                research.suggest("PA design", "codex", {"codex": None}),
                "power amplifier",
            )
            self.assertTrue(invoke.call_args.kwargs["test"])
            self.assertIn("PA design", invoke.call_args.args[1])
            conn.assert_not_called()

    @patch("harness.research.assist")
    def test_shortlist_must_refer_to_real_results(self, assist):
        args = ("CMOS PA", ["PA design", "CMOS circuits"], "codex", {"codex": None})
        assist.return_value = "[2,1]"
        self.assertEqual(research.shortlist(*args), [2, 1])
        for bad in ("[3]", "[0]", "[1,1]", "[true]", '["invented"]', "not JSON"):
            assist.return_value = bad
            with self.assertRaises(ValueError):
                research.shortlist(*args)

    def test_reviewed_reference_is_isolated(self):
        self.assertEqual(studio.api({"op": "state"})["version"], VERSION)
        name = "References/paper.md"
        source = "Only the selected excerpt."
        item = dict(name=name, data=base64.b64encode(source.encode()).decode())
        self.assertEqual(studio.api(dict(item, op="extract")), source)
        self.assertNotIn(name, studio.api({"op": "state"})["files"])
        self.assertEqual(studio.add_file(item), name)
        with self.assertRaises(ValueError):
            studio.add_file(item)
        self.assertNotIn(source, studio.prepare(self.data)[2])
        data = dict(self.data, files=[name])
        _, _, program, _, token = studio.prepare(data)
        self.assertIn("Reference [R1]", program)
        self.assertIn(source, program)
        studio.api(dict(op="create", name="separate"))
        self.assertNotIn(
            name, studio.api(dict(op="state", project="separate"))["files"]
        )
        studio.library_path(name).write_text("New content")
        with self.assertRaisesRegex(ValueError, "Context changed"):
            studio.launch(data, token)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_paused_after_first_quota_failure_then_resume(self):
        stub = studio.HOME / "codex"
        stub.write_text("""#!/bin/sh
if [ "$1" = login ]; then exit 0; fi
cat >/dev/null
echo 'quota exhausted PRIVATE' >&2
exit 1
""")
        stub.chmod(0o700)
        with patch.dict(
            os.environ, PATH=str(studio.HOME) + os.pathsep + os.environ["PATH"]
        ):
            job_id = studio.launch(self.data, studio.prepare(self.data)[-1])
            self.assertEqual(studio.PROCESS.wait(timeout=90), 0)
            job = studio.api(dict(op="runs", task="mul16"))["jobs"][0]
            self.assertEqual(job["checkpoint"], "Verified")
            self.assertEqual(
                [r["status"] for r in job["records"]], ["baseline", "unavailable"]
            )
            self.assertIn("usage limit", job["records"][-1]["pause"])
            self.assertNotIn("PRIVATE", json.dumps(job))
            self.assertIn("Paused", job["report"])
            review = studio.api(dict(op="resume-review", id=job_id))
            self.assertEqual(review["accounts"], {"codex": None})
            stub.write_text(
                "#!/bin/sh\nif [ \"$1\" = login ]; then exit 0; fi\ncat >/dev/null\necho 'HYPOTHESIS: unchanged'\n"
            )
            studio.api(
                dict(
                    op="resume",
                    id=job_id,
                    token=review["token"],
                    accounts=review["accounts"],
                )
            )
            self.assertEqual(studio.PROCESS.wait(timeout=90), 0)
            result = studio.api(dict(op="runs", task="mul16"))["jobs"][0]
            self.assertEqual(
                [r["status"] for r in result["records"][-4:]],
                ["baseline", "noop", "noop", "noop"],
            )
            self.assertIn("Iteration limit reached", result["report"])

    def test_model_refresh_replaces_the_cache_without_calling_a_model(self):
        def listing(slug):
            return json.dumps({"models": [{
                "visibility": "list", "slug": slug,
                "supported_reasoning_levels": [{"effort": "high"}],
            }]})

        request = {"op": "model-catalog", "name": "codex"}
        with (
            patch.object(providers, "_catalogs", {}),
            patch.object(providers, "_output", side_effect=[listing("first"), listing("second"), OSError()]) as read,
            patch.object(providers, "invoke") as invoke,
        ):
            self.assertIn("first", studio.api(dict(request)))
            self.assertIn("first", studio.api(dict(request)))
            self.assertEqual(read.call_count, 1)
            self.assertIn("second", studio.api(dict(request, refresh=True)))
            self.assertNotIn("first", studio.api(dict(request)))
            with self.assertRaisesRegex(ValueError, "unavailable"):
                providers.model_config("codex", {"model": "first"})
            with self.assertRaisesRegex(ValueError, "Cannot list models"):
                studio.api(dict(request, refresh=True))
            self.assertNotIn("codex", providers._catalogs)
            self.assertEqual(read.call_count, 3)
            invoke.assert_not_called()

    def test_claude_offers_new_examples_only_from_the_model_option(self):
        sample = (
            "  --effort <level>  Reasoning effort (low, high)\n"
            "  -m, --model <model>   An alias like 'opus', \"new-alias\" or\n"
            "                    a full name like 'claude-example-1', '--help'\n"
            "  --other <name>    Another option, e.g. 'private'\n"
        )
        with patch.object(providers, "_catalogs", {}), patch.object(providers, "_output", return_value=sample) as read:
            choices = providers.model_catalog("claude")
            self.assertEqual(set(choices), {"", "opus", "new-alias", "claude-example-1"})
            self.assertEqual(choices["new-alias"], ["low", "high"])
            read.assert_called_once_with(["claude", "--help"])

    def test_model_choices_and_invocations(self):
        catalogs = {
            "codex": {"gpt-demo": ["high", "xhigh"]},
            "claude": {"opus": ["high"]},
            "antigravity": {"gemini-demo-xhigh": []},
        }
        with (
            patch.object(providers, "model_catalog", side_effect=catalogs.get),
            patch.object(subprocess, "Popen") as popen,
        ):
            process = popen.return_value.__enter__.return_value
            process.communicate.return_value = ("answer", None)
            process.returncode = 0
            for name, model, effort in (
                ("codex", "gpt-demo", "xhigh"),
                ("claude", "opus", "high"),
                ("antigravity", "gemini-demo-xhigh", ""),
            ):
                config = {"model": model, "effort": effort}
                providers.invoke(
                    name, "private example", studio.HOME, 300, test=True, config=config
                )
                cmd = popen.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--model") + 1], model)
                self.assertNotIn("private example", cmd)
                if name == "codex":
                    self.assertIn('model_reasoning_effort="xhigh"', cmd)
                elif name == "claude":
                    self.assertEqual(cmd[cmd.index("--effort") + 1], "high")
                else:
                    self.assertNotIn("--effort", cmd)
            for config in (
                {"model": "--help"},
                {"model": "gpt-demo", "effort": "max"},
                {"model": "gpt-demo", "flags": []},
            ):
                with self.assertRaises(ValueError):
                    providers.model_config("codex", config)
            with self.assertRaises(ValueError):
                providers.run_models({"agents": "claude", "models": {"codex": {}}})
