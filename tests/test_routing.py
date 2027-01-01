"""Studio design routing, review decisions and saved-report continuity."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, context, providers, studio


class RoutingTest(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(
            patch.multiple(studio, HOME=Path(home), PROCESS=None, ACTIVE_JOB=None)
        )
        self.enterContext(patch.object(context, "scan", side_effect=context.check_text))
        # Routing never measures. Keep it independent of Docker and the optional photonics image.
        self.enterContext(patch.object(cli, "image_for", return_value="sha256:test"))
        # Routing is local. Fail immediately if a request reaches an external tool.
        for module, name in (
            (providers, "statuses"),
            (providers, "model_catalog"),
            (providers, "invoke"),
            (assistant, "simulate"),
        ):
            self.enterContext(
                patch.object(module, name, side_effect=AssertionError(name))
            )
        studio.initialize()
        self.scope = studio.api({"op": "create", "name": "RX", "brief": "5.8 GHz VCO"})

    def call(self, op, **args):
        return studio.api({**self.scope, "op": op, **args})

    def review(self, prompt, **args):
        return self.call(
            "assistant-review", name="codex", prompt=prompt, files=[], **args
        )

    def assert_concept(self, prompt, **args):
        review = self.review(prompt, **args)
        self.assertEqual(review["bench"], "")
        self.assertFalse(review["analysis"])
        info = json.loads(review["prompt"].removeprefix(assistant.PLAN))
        self.assertEqual(info["experiment"], "concept only")
        self.assertNotIn("starter", info)

    def test_preview_is_local_and_does_not_bind_or_create_reports(self):
        prompt = "Design a 5.8 GHz VCO"
        before = self.call("state")["blocks"]
        route = self.call("design-route", prompt=prompt)
        self.assertEqual(route["state"], "ready")
        self.assertEqual(route["bench"], "vco")
        self.assertIn("vco", route["candidates"])
        self.assertTrue(route["group"])
        self.assertTrue(route["reason"])
        self.assertIsInstance(route["questions"], list)
        self.assertEqual(self.review(prompt)["bench"], route["bench"])
        self.assertEqual(self.call("state")["blocks"], before)
        self.assertEqual(self.call("assistant-history")["ids"], [])

    def test_clear_goals_match_only_their_own_experiment(self):
        for prompt, expected in (
            ("Sweep an NMOS transistor", "mos"),
            ("Check a 2.4 GHz PLL", "pll"),
            ("Test a SKY130 OTA", "ota"),
            ("Compare a 16 by 16 digital multiplier", "mul16"),
            ("Optimize a photonic Mach-Zehnder interferometer", "mzi"),
        ):
            with self.subTest(prompt=prompt):
                block = self.call("new-block", brief=prompt)
                route = self.call("design-route", block=block, prompt=prompt)
                self.assertEqual(route["bench"], expected)
                self.assertEqual(self.review(prompt, block=block)["bench"], expected)

    def test_uninstalled_experiment_cannot_be_selected(self):
        installed = studio.tasks()
        installed.pop("lna", None)
        with patch.object(studio, "tasks", return_value=installed):
            prompt = "Design a 5.8 GHz LNA"
            route = self.call("design-route", prompt=prompt)
            self.assertEqual(route["state"], "unsupported")
            self.assertNotIn("lna", route["candidates"])
            self.assert_concept(prompt)
            with self.assertRaises(ValueError):
                self.review(prompt, choice="lna")

    def test_imported_custom_template_is_not_offered_as_a_fixed_experiment(self):
        for prompt, bench, source in (
            ("Design a 16×16 multiplier", "mul16", assistant.trials.multiplier(7)),
            ("Design an MZI", "mzi", '{"imbalance_um": 20, "straight_um": 75}'),
        ):
            with self.subTest(bench=bench):
                block = self.call("new-block", brief=prompt)
                self.call("bind", key=block, bench=bench)
                self.call("import-design", block=block, task=bench, body=source)
                route = self.call("design-route", block=block, prompt=prompt)
                self.assertEqual(route["state"], "unsupported")
                self.assertEqual(route["bench"], "")
                self.assertNotIn(bench, route["candidates"])
                review = self.review(prompt, block=block)
                self.assertEqual(review["route"]["bench"], review["bench"])
                self.assertEqual(review["bench"], "")
                self.assertFalse(review["analysis"])

    def test_incompatible_requests_override_old_suggestion_and_bound_bench(self):
        for bound in (False, True):
            if bound:
                self.call("bind", key=self.scope["block"], bench="vco")
            for prompt in (
                "Switch to a 2.4 GHz VCO",
                "Design a SKY130 VCO",
                "Design a 24 GHz GaN LNA",
            ):
                with self.subTest(bound=bound, prompt=prompt):
                    route = self.call("design-route", prompt=prompt)
                    self.assertEqual(route["state"], "unsupported")
                    self.assertFalse(route["bench"])
                    self.assertTrue(route["reason"])
                    self.assert_concept(prompt, choice="auto")

    def test_invalid_manual_choice_is_explained_and_cannot_be_reviewed(self):
        for prompt, choice in (
            ("Design a 2.4 GHz VCO", "vco"),
            ("Design a PLL", "vco"),
            ("Design a 5.8 GHz VCO", "unknown"),
        ):
            with self.subTest(prompt=prompt, choice=choice):
                route = self.call("design-route", prompt=prompt, choice=choice)
                self.assertEqual(route["state"], "unsupported")
                self.assertFalse(route["bench"])
                self.assertTrue(route["reason"])
                with self.assertRaises(ValueError):
                    self.review(prompt, choice=choice)

    def test_multiple_candidates_are_not_resolved_by_first_keyword(self):
        prompt = "Design a PLL and a VCO"
        route = self.call("design-route", prompt=prompt)
        self.assertEqual(route["state"], "multiple")
        self.assertFalse(route["bench"])
        self.assertTrue({"pll", "vco"}.issubset(route["candidates"]))
        self.assertTrue(route["questions"])
        self.assert_concept(prompt)
        for choice in ("pll", "vco"):
            with self.subTest(choice=choice):
                self.assertEqual(self.review(prompt, choice=choice)["bench"], choice)

    def test_unclear_request_allows_explicit_experiment(self):
        prompt = "Improve this design"
        block = self.call("new-block", brief=prompt)
        route = self.call("design-route", block=block, prompt=prompt)
        self.assertEqual(route["state"], "unclear")
        self.assertFalse(route["bench"])
        self.assertTrue(route["questions"])
        self.assert_concept(prompt, block=block)
        manual = self.review(prompt, block=block, choice="vco")
        self.assertEqual(manual["bench"], "vco")
        self.assertFalse(self.call("state")["blocks"][-1]["bench"])

    def save_report(self, block):
        root = studio.workspace((self.scope["project"], block))
        key = "20261213-100000-aaaaaaaa"
        old = {
            "id": key,
            "stage": "Complete",
            "bench": "vco",
            "prompt": "Design a 5.8 GHz VCO",
            "options": [
                {
                    "name": name,
                    "blocks": ["LC tank", "Output"],
                    "reason": "Compare the bias current.",
                    "values": {"target": 5.8, "cap": 497, "tail": tail},
                }
                for name, tail in (("Reference", 1), ("Lower bias", 0.8))
            ],
        }
        context.save(assistant.report_path(root, key), json.dumps(old))
        return key

    def test_child_only_includes_parent_option_when_requested(self):
        key = self.save_report(self.scope["block"])
        (child,) = self.call("split-option", id=key, index=1, names=["LC tank"])
        request = {"block": child, "prompt": "Describe this component"}
        plain = self.review(**request)
        self.assertNotIn("parent_option", plain["prompt"])
        linked = self.review(**request, include_parent=True)
        self.assertNotEqual(linked["token"], plain["token"])
        info = json.loads(linked["prompt"].removeprefix(assistant.PLAN))
        parent = info["parent_option"]
        self.assertEqual(parent["selected"], "B")
        self.assertEqual(parent["request"], "Design a 5.8 GHz VCO")
        self.assertEqual(parent["design"]["values"]["tail"], 0.8)
        self.assertNotIn("Reference", json.dumps(parent))

    def test_previous_report_guides_follow_up_but_does_not_override_conflicts(self):
        block = self.call("new-block", brief="Improve this design")
        key = self.save_report(block)
        args = {"block": block, "previous": key}
        prompt = "Reduce the tail bias"
        self.assertEqual(
            self.call("design-route", prompt=prompt, **args)["bench"], "vco"
        )
        self.assertEqual(self.review(prompt, **args)["bench"], "vco")
        self.assert_concept("Switch to a 2.4 GHz VCO", **args)
        with self.assertRaises(ValueError):
            self.call("design-route", prompt=prompt, previous=key)

    def test_forced_concept_requires_new_approval(self):
        prompt = "Design a 5.8 GHz VCO"
        review = self.review(prompt)
        self.assertEqual(review["bench"], "vco")
        self.assert_concept(prompt, choice="concept")
        request = {
            "name": "codex",
            "prompt": prompt,
            "choice": "concept",
            "files": [],
            "accounts": {"codex": None},
        }
        with patch.object(assistant, "_start", return_value="queued") as start:
            with self.assertRaisesRegex(ValueError, "Review"):
                self.call("assistant-start", token=review["token"], **request)
            start.assert_not_called()
            revised = self.review(prompt, choice="concept")
            self.call("assistant-start", token=revised["token"], **request)
            self.assertEqual(start.call_args.args[1]["bench"], "")

    def test_new_project_preview_and_saved_choice(self):
        prompt = "Design a PLL and VCO"
        preview = studio.api({"op": "design-route", "prompt": prompt})
        self.assertEqual(preview["state"], "multiple")
        self.assertEqual(preview["group"], "Mixed-signal")
        with self.assertRaises(ValueError):
            studio.api(
                {"op": "create", "name": "Bad", "brief": prompt, "choice": "ota"}
            )
        self.assertNotIn("Bad", self.call("state")["projects"])
        scope = studio.api(
            {"op": "create", "name": "Synth", "brief": prompt, "choice": "pll"}
        )
        block = studio.api({"op": "state", **scope})["blocks"][0]
        self.assertEqual(block["choice"], "pll")
        self.assertEqual(block["suggested"], "pll")
        self.assertEqual(block["group"], "Mixed-signal")
        self.assertFalse(block["bench"])

    def test_generic_follow_up_on_an_unsupported_concept(self):
        block = self.call("new-block", brief="GPU scheduler")
        key = self.save_report(block)
        root = studio.workspace((self.scope["project"], block))
        old = assistant.load(root, key)
        old.update(bench="", prompt="GPU scheduler")
        context.save(assistant.report_path(root, key), json.dumps(old))
        args = {"block": block, "previous": key}
        route = self.call("design-route", prompt="Compare power", **args)
        self.assertEqual(route["group"], "Digital")
        self.assertEqual(route["state"], "concept")
        self.assertEqual(route["bench"], "")
        route = self.call("design-route", prompt="Design a PLL", **args)
        self.assertEqual(route["bench"], "pll")
