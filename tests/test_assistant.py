"""Reviewed design briefs, bounded proposals and actual local measurements."""

import base64
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from harness import assistant, cli, context, mixer, providers, studio


def proposal(first, second):
    return {
        "design": "Compare two options.",
        "evidence": "Check the operating conditions in [R1].",
        "next": "Check a second operating point.",
        "research": ["oscillator bias"],
        "options": [
            {
                "name": name,
                "reason": "Compare sensitivity.",
                "blocks": ["A", "B"],
                "values": val,
            }
            for name, val in zip(("A", "B"), (first, second), strict=True)
        ],
    }


class ConditionsTest(unittest.TestCase):
    TEST = {
        "readings": {"pm_deg": 53.0, "iq_ua": 30.4, "process_pct": 19.0},
        "passed": True,
        "failed": [],
        "corners": {"tt_27": {"pm_deg": 55.0, "iq_ua": 29.8}, "fs_27": {"pm_deg": 53.0, "iq_ua": 30.2}, "tt_125": {"pm_deg": 53.3, "iq_ua": 30.4}},
    }

    def test_only_tables_of_numbers_are_kept(self):
        rows = assistant.conditions_of({"pm_deg": 53.0, "corners": {"tt_27": {"pm_deg": 55.0, "note": "x"}, "bad": 3, "empty": {}}})
        self.assertEqual(rows, {"tt_27": {"pm_deg": 55.0}})
        self.assertEqual(assistant.conditions_of({"pm_deg": 53.0}), {})
        self.assertEqual(assistant.conditions_of({"corners": [1, 2]}), {})

    def test_a_model_reads_where_each_number_happens(self):
        self.assertEqual(assistant.worst_at(self.TEST), {"pm_deg": "fs_27", "iq_ua": "tt_125"})
        told = assistant.quoted(self.TEST)
        self.assertNotIn("corners", told)
        self.assertEqual(told["worst_condition"], {"pm_deg": "fs_27", "iq_ua": "tt_125"})
        self.assertEqual(told["readings"], self.TEST["readings"])
        self.assertEqual(assistant.quoted("Not simulated"), "Not simulated")
        plain = {"readings": {"a": 1.0}, "passed": True, "failed": []}
        self.assertEqual(assistant.quoted(plain), plain)


class AssistantTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.multiple(
            studio, HOME=Path(temp.name), PROCESS=None, ACTIVE_JOB=None
        )
        home.start()
        self.addCleanup(home.stop)
        scan = patch.object(context, "scan", side_effect=context.check_text)
        scan.start()
        self.addCleanup(scan.stop)
        studio.initialize()
        self.scope = studio.api({"op": "create", "name": "RX", "brief": "5.8 GHz VCO"})
        self.req = {"name": "codex", "prompt": "Design a 5.8 GHz VCO", "files": []}

    def call(self, op, **kw):
        return studio.api({**self.scope, "op": op, **kw})

    def test_carrier_in_the_request(self):
        for bench in ("vco", "mixer"):
            req = dict(self.req, prompt=f"Design a 10 GHz {bench}")
            review = assistant.prepare(studio.workspace("RX"), self.scope, bench, req, None)
            self.assertEqual(review["carrier"], 10)
            inputs = {k: v for k, _, v, *_ in assistant.PARAMS[bench]}
            with self.assertRaisesRegex(ValueError, "target"):
                assistant.plan(proposal(inputs, dict(inputs, cap=inputs["cap"] * 1.01)), bench, 10)

    def test_transistors_kept_in_the_explorer_reach_the_model(self):
        rows = [
            {"kit": "sky130A", "device": "sky130_fd_pr__pfet_01v8", "gm_S": 0.00123456789},
            {"kit": "ihp-sg13g2", "device": "sg13_lv_nmos", "gm_S": 0.002},
        ]
        # A design with a test reads the transistors of its own kit, a concept reads all.
        self.assertEqual(
            assistant.explored_note(rows, "ldo", {"pdk": "sky130A"}),
            [{"kit": "sky130A", "device": "sky130_fd_pr__pfet_01v8", "gm_S": 0.00123457}],
        )
        self.assertEqual(assistant.explored_note(rows, "vco", None), [rows[1]])
        self.assertEqual(len(assistant.explored_note(rows, "", None)), 2)
        self.assertEqual(assistant.explored_note([], "", None), [])
        root = studio.workspace("RX")
        review = assistant.prepare(root, self.scope, "vco", self.req, None, explored=rows)
        self.assertIn('"explored_transistors"', review["prompt"])
        self.assertIn("sg13_lv_nmos", review["prompt"])
        self.assertEqual(review["explored"], ["sg13_lv_nmos None µm"])
        self.assertNotIn("pfet_01v8", review["prompt"])
        plain = assistant.prepare(root, self.scope, "vco", self.req, None)
        self.assertNotIn('"explored_transistors"', plain["prompt"])
        self.assertEqual(plain["explored"], [])
        # Studio keeps them in its own folder and hands them to every review.
        (studio.HOME / "devices.json").write_text(json.dumps(rows))
        self.assertEqual(studio.api({"op": "device-kept"}), rows)
        self.assertEqual(studio.api({"op": "device-forget", "index": 0}), rows[1:])

    def test_limits_and_goal_stay_with_the_design(self):
        brief = "A 16-bit multiplier at 200 MHz\nWhat matters most: area"
        made = studio.api({"op": "create", "name": "MUL", "brief": brief, "choice": "mul16"})
        call = lambda op, **kw: studio.api({**made, "op": op, **kw})  # noqa: E731
        if not call("state")["blocks"][0]["bench"]:
            call("bind", key=made["block"], bench="mul16")
        state = call("state")
        # The words of the request choose the goal until the person picks another one.
        self.assertEqual(state["wanted"], "area_um2")
        data = {"task": "mul16", "files": [], "limits": [], "agents": "local-check", "iters": 0}
        project = (made["project"], made["block"])
        self.assertEqual(studio.prepare(dict(data), project)[0]["objective"]["metric"], "area_um2")
        self.assertEqual(studio.prepare(dict(data, priority=""), project)[0]["objective"]["metric"], "adp")
        rule = {"metric": "area_um2", "bound": "max", "value": 9000}
        call("select-limits", limits=[rule], priority="tmin_ns")
        self.assertEqual(
            call("state")["blocks"][0]["chosen"], {"bench": "mul16", "limits": [rule], "priority": "tmin_ns"}
        )
        with self.assertRaisesRegex(ValueError, "does not measure gain"):
            call("select-limits", limits=[{"metric": "gain_db", "bound": "min", "value": 1}], priority="")
        self.assertEqual(call("state")["blocks"][0]["chosen"]["limits"], [rule])
        # A layout starts from a saved run: the clock of the request is in it, and the request is not.
        saved = dict(data, limits=[{"metric": "tmin_ns", "bound": "max", "value": 5.0}])
        self.assertIn({"metric": "tmin_ns", "max": 5.0}, studio.prepare(saved)[0]["constraints"])

    def test_selected_only_and_review_digest(self):
        for name in ("notes.md", "private.md"):
            self.call("add", name=name, data=base64.b64encode(name.encode()))
        self.req["files"] = ["notes.md"]
        self.call("select-files", files=["notes.md"])
        self.assertEqual(
            self.call("state")["blocks"][0]["selected_files"], ["notes.md"]
        )
        review = self.call("assistant-review", **self.req)
        self.assertIn("notes.md", review["prompt"])
        self.assertNotIn("private.md", review["prompt"])
        self.assertEqual(review["bench"], "vco")
        studio.library_path("notes.md", "RX").write_text("changed")
        with self.assertRaisesRegex(ValueError, "Review"):
            self.call(
                "assistant-start",
                **self.req,
                accounts={"codex": None},
                token=review["token"],
            )
        self.req["files"] = ["../private.md"]
        with self.assertRaises(ValueError):
            self.call("assistant-review", **self.req)
        with self.assertRaises(ValueError):
            self.call("assistant-history", id="../../report")

    def test_review_binds_model_and_time(self):
        req = {**self.req, "timeout": 300, "config": {"effort": "xhigh"}}
        with patch.object(
            providers, "model_catalog", return_value={"": ["high", "xhigh"]}
        ):
            review = self.call("assistant-review", **req)
            self.assertEqual(review["config"], req["config"])
            self.assertEqual(review["timeout"], 300)
            for change in ({"config": {"effort": "high"}}, {"timeout": 600}):
                with self.assertRaisesRegex(ValueError, "Review"):
                    self.call(
                        "assistant-start",
                        **(req | change),
                        accounts={"codex": None},
                        token=review["token"],
                    )
            for timeout in (True, 1, 1200):
                with self.assertRaises(ValueError):
                    self.call("assistant-review", **self.req, timeout=timeout)

    def test_continue_with_selected_concept(self):
        key = "20261213-100000-aaaaaaaa"
        old = proposal({}, {})
        old.update(prompt="Design a 5.8 GHz VCO", bench="vco")
        old["options"][0]["reason"] = "Unselected idea"
        old["options"][1]["reason"] = "Chosen idea"
        with patch.object(assistant, "load", return_value=old):
            req = {**self.req, "previous": key, "previous_option": 1}
            review = self.call("assistant-review", **req)
            self.assertIn("Chosen idea", review["prompt"])
            self.assertNotIn("Unselected idea", review["prompt"])
            self.assertIn("Not simulated", review["prompt"])
            with self.assertRaisesRegex(ValueError, "Review"):
                self.call(
                    "assistant-start",
                    **(req | {"previous_option": 0}),
                    token=review["token"],
                    accounts={"codex": None},
                )
            for bad in (True, -1, 2, "B"):
                with self.assertRaises(ValueError):
                    self.call("assistant-review", **(req | {"previous_option": bad}))

    def test_untrusted_parameters(self):
        a = {"target": 5.8, "cap": 497, "tail": 1}
        for change in (
            {"tail": True},
            {"cap": "500f\n.end"},
            {"cap": float("inf")},
            {"target": 5.9},
            {"code": "noop"},
            {},
        ):
            with self.assertRaises(ValueError):
                assistant.plan(proposal(a, a | change), "vco")

    def test_local_vco_comparison_from_option_b(self):
        root = studio.workspace(("RX", self.scope["block"]))
        key = "20261213-100000-aaaaaaaa"
        a = {"target": 5.8, "cap": 497, "tail": 1}
        b = a | {"tail": 0.85}
        edited = b | {"cap": 485}
        old = proposal(a, b)
        old.update(id=key, prompt=self.req["prompt"], bench="vco", stage="Complete")
        context.save(assistant.report_path(root, key), json.dumps(old))

        with (
            patch.object(assistant, "ask") as ask,
            patch(
                "harness.studies.vco",
                side_effect=[
                    {"model": "Test sweep", "readings": {"span": span}}
                    for span in (200, 210, 220, 230)
                ],
            ) as sweep,
        ):
            with self.assertRaises(ValueError):
                self.call("assistant-compare", id=key, index=1, values=edited | {"target": 99})
            self.assertEqual(self.call("assistant-history")["ids"], [key])
            new = self.call("assistant-compare", id=key, index=1, values=edited)
            deadline = time.monotonic() + 5
            while assistant.busy() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(assistant.busy())
            ask.assert_not_called()
            self.assertEqual([c.kwargs for c in sweep.call_args_list], [b, edited])
            # A newer target is used for both versions, or they could not be compared.
            moved = self.call("assistant-compare", id=key, index=1, values=edited | {"target": 5.9})
            while assistant.busy() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual([c.kwargs["target"] for c in sweep.call_args_list[2:]], [5.9, 5.9])
            assistant.report_path(root, moved).unlink()

        self.assertEqual(assistant.load(root, key), old)
        report = self.call("assistant-history", id=new)["report"]
        self.assertEqual(report["stage"], "Complete", report.get("error"))
        self.assertEqual(report["name"], "local-check")
        self.assertEqual((report["previous"], report["previous_option"]), (key, 1))
        self.assertEqual([o["values"] for o in report["options"]], [b, edited])
        self.assertEqual(
            [o["test"]["readings"]["span"] for o in report["options"]], [200, 210]
        )

    def test_a_failed_test_can_run_again_with_the_same_numbers(self):
        root = studio.workspace(("RX", self.scope["block"]))
        key = "20261213-100000-aaaaaaaa"
        a = {"target": 5.8, "cap": 497, "tail": 1}
        old = proposal(a, a | {"tail": 0.85})
        old.update(id=key, prompt=self.req["prompt"], bench="vco", stage="Incomplete")
        for option in old["options"]:
            option["test"] = {"error": "Sweep timed out."}
        context.save(assistant.report_path(root, key), json.dumps(old))
        result = {"model": "Test sweep", "readings": {"span": 200}}
        with patch("harness.studies.vco", return_value=result) as sweep:
            new = self.call("assistant-retry", id=key)
            deadline = time.monotonic() + 5
            while assistant.busy() and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual([c.kwargs for c in sweep.call_args_list], [a, a | {"tail": 0.85}])
        report = assistant.load(root, new)
        self.assertEqual((report["stage"], report["previous"]), ("Complete", key))
        self.assertEqual([o["test"]["readings"] for o in report["options"]], [{"span": 200}] * 2)
        with self.assertRaises(ValueError):
            concept = old | {"id": key[:-1] + "b", "options": [dict(o, values={}) for o in old["options"]]}
            context.save(assistant.report_path(root, concept["id"]), json.dumps(concept))
            self.call("assistant-retry", id=concept["id"])

    def test_an_evaluator_that_stops_is_a_failure_and_not_a_miss(self):
        task = self.lna_task()
        values = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        stopped = {"metrics": {}, "passed": False, "failed": ["evaluator exited with status 1"]}
        same = patch.object(assistant, "candidate", return_value="x")
        with same, patch.object(assistant.cli, "evaluate", return_value=stopped):
            with self.assertRaisesRegex(ValueError, "exited with status 1"):
                assistant.simulate("lna", values, task)

    def test_the_rounds_stop_at_a_mixer_within_both_limits(self):
        def report(loss, corner):
            readings = {mixer.LOSS: loss, mixer.CORNER: corner}
            return {"bench": "mixer", "options": [{"test": {"readings": readings}}, {"test": {"error": "x"}}]}

        self.assertTrue(assistant.reached(report(2.9, 0.7)))
        self.assertFalse(assistant.reached(report(8.9, 0.7)))

    def test_a_stopped_search_tells_the_model_nothing(self):
        root = studio.workspace(("RX", self.scope["block"]))
        search = {"setup": "k", "verdict": {"state": "never", "points": 1, "limits": []}, "stopped": True}
        key = "20261213-100000-aaaaaaaa"
        saved = {"id": key, "bench": "lna", "options": [], "stage": "Stopped", "search": search}
        context.save(assistant.report_path(root, key), json.dumps(saved))
        self.assertIsNone(assistant.searched(root, "lna", "k"))

    def test_a_request_that_names_wafer_space_carries_what_is_known(self):
        note = {"service": "wafer.space", "process": "GF180MCU", "slots": {"1x1": {"die_um": [3932, 5122]}}}
        req = {**self.req, "prompt": "A RISC-V chip for a wafer.space 1x1 slot"}
        with patch.object(assistant.die, "named", return_value=note) as named:
            review = assistant.prepare(studio.workspace("RX"), self.scope, "", req, None)
        named.assert_called_once_with(req["prompt"])
        self.assertIn('"shuttle"', review["prompt"])
        self.assertIn("3932", review["prompt"])
        with patch.object(assistant.die, "named", return_value=None):
            self.assertNotIn('"shuttle"', assistant.prepare(studio.workspace("RX"), self.scope, "", self.req, None)["prompt"])

    def test_concept_is_not_simulated(self):
        req = {**self.req, "prompt": "Design a bandgap reference"}
        key = self.call("new-block", brief=req["prompt"])
        review = self.call("assistant-review", **req, block=key)
        self.assertFalse(review["bench"])
        report = {**req, "bench": ""}
        with (
            patch.object(assistant, "ask", return_value=proposal({}, {})) as ask,
            patch.object(assistant, "simulate") as simulate,
        ):
            assistant.run(report, review, None, {}, lambda: None, threading.Event())
        simulate.assert_not_called()
        ask.assert_called_once()
        self.assertEqual(len(report["options"]), 2)

    def test_a_model_out_of_time_is_marked_so_the_page_offers_more(self):
        import subprocess

        req = {**self.req, "prompt": "Design a bandgap reference"}
        key = self.call("new-block", brief=req["prompt"])
        review = self.call("assistant-review", **req, block=key)
        with (
            patch.object(providers, "require_ready"),
            patch.object(providers, "invoke", side_effect=subprocess.TimeoutExpired("codex", 150)),
        ):
            made = self.call("assistant-start", **req, block=key, accounts={"codex": None}, token=review["token"])
            deadline = time.monotonic() + 30
            while self.call("assistant-history", block=key)["active"] and time.monotonic() < deadline:
                time.sleep(0.05)
        report = self.call("assistant-history", block=key, id=made)["report"]
        self.assertEqual((report["stage"], report["error"], report["late"], report["timeout"]), ("Incomplete", "The model did not answer in time.", True, 150))

    def test_account_checked_for_both_calls(self):
        first = {k: v for k, _, v, *_ in assistant.PARAMS["pll"]}
        report = {**self.req, "bench": "pll"}
        with (
            patch.object(
                providers, "require_ready", side_effect=[{}, ValueError("changed")]
            ) as ready,
            patch.object(
                providers,
                "invoke",
                return_value=json.dumps(proposal(first, first | {"natural": 150})),
            ) as invoke,
            self.assertRaisesRegex(ValueError, "changed"),
        ):
            assistant.run(
                report,
                {"prompt": "test"},
                None,
                {"codex": None},
                lambda: None,
                threading.Event(),
            )
        self.assertEqual(ready.call_count, 2)
        invoke.assert_called_once()
        self.assertIn("2% settling (µs)", report["options"][0]["test"]["readings"])

    def test_stop_during_sign_in_prevents_dispatch(self):
        stop = threading.Event()
        with (
            patch.object(providers, "require_ready", side_effect=lambda *args: stop.set()),
            patch.object(providers.subprocess, "Popen", side_effect=AssertionError("Sent after Stop")) as send,
            self.assertRaises(InterruptedError),
        ):
            assistant.run(
                {**self.req, "bench": ""},
                {"prompt": "test"},
                None,
                {"codex": None},
                lambda: None,
                stop,
            )
        send.assert_not_called()

    def test_stop_during_local_model_selection_prevents_dispatch(self):
        stop = threading.Event()

        def select():
            stop.set()
            return "example"

        with (
            patch.object(providers, "require_ready"),
            patch.object(providers, "local_model", side_effect=select),
            patch.object(providers, "local_call", side_effect=AssertionError("Sent after Stop")) as send,
            self.assertRaises(InterruptedError),
        ):
            assistant.run(
                {**self.req, "name": "local", "bench": ""},
                {"prompt": "test"},
                None,
                {"local": None},
                lambda: None,
                stop,
            )
        send.assert_not_called()

    def test_stop_before_feedback(self):
        stop = threading.Event()
        a = {"width": 2, "length": 0.13, "vds": 0.6}

        def sim(*args):
            stop.set()
            return {"test": {"error": "No result"}}

        with (
            patch.object(
                assistant, "ask", return_value=proposal(a, a | {"width": 4})
            ) as ask,
            patch.object(assistant, "simulate", side_effect=sim) as simulate,
            self.assertRaises(InterruptedError),
        ):
            assistant.run(
                {**self.req, "bench": "mos"},
                {"prompt": "test"},
                None,
                {},
                lambda: None,
                stop,
            )
        ask.assert_called_once()
        simulate.assert_called_once()

    def test_bundled_templates(self):
        for bench, task in studio.tasks().items():
            if bench not in assistant.PARAMS:
                continue  # a task without assistant parameters is run from Limits and Runs
            values = {k: v for k, _, v, *_ in assistant.PARAMS[bench]}
            source = next(p for p in (task["dir"] / "design").glob("*") if p.name != "tune.json").read_text()
            self.assertTrue(assistant.candidate(bench, source, values))

    def test_lna_inputs_reach_widths_bias_and_output(self):
        tasks = studio.tasks()
        # Check the optional amplifier's starting values when installed.
        for bench in ("lna", "lna10"):
            if bench == "lna10" or bench in tasks:
                source = (tasks[bench]["dir"] / "design" / f"{bench}.spice").read_text()
                start = {k: v for k, _, v, *_ in assistant.PARAMS[bench]}
                self.assertEqual(assistant.candidate(bench, source, start), source)
        made = assistant.candidate(
            "lna10",
            source,
            start | {"input_w": 240, "cascode_w": 85, "bias_l": 24.5, "out_c": 9},
        )
        for expected in (
            "XM1 d1 g1 s1 vss sg13_lv_nmos w=240u l=0.13u ng=60 m=1",
            "XM2 d2 vdd d1 vss sg13_lv_nmos w=85u l=0.13u ng=21 m=1",
            "XRB vdd vb vss rppd w=0.5u l=24.5u m=1 b=0",
            "XCo d2 rfout cap_cmim w=9u l=9u m=1",
            "XMB vb vb vss vss sg13_lv_nmos w=2.06u l=0.13u ng=1 m=1",
        ):
            self.assertIn(expected, made)
        # A report saved with the three inductors alone still names the same netlist.
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        old = {"gate": 3.27, "source": 0.3, "drain": 2.2}
        self.assertEqual(assistant.complete("lna", old), start | old)
        self.assertEqual(assistant.complete("lna", {}), {})
        self.assertEqual(assistant.complete("lna", {"other": 1}), {"other": 1})

    def test_pa_and_switch_inputs(self):
        # Invented circuits with the part names of the two templates.
        source = """.subckt pa in out vdd vss
XRB vdd bias vss rppd w=0.5u l=9u m=1 b=0
XRG bias gate vss rhigh w=0.5u l=7u m=1 b=0
XCin in a cap_cmim w=14u l=14u m=2
XLg a gate ind l=1n
XM1 drain gate vss vss sg13_lv_nmos w=50u l=0.13u ng=10 m=1
XLd vdd drain ind l=1n
XCo drain out cap_cmim w=16u l=16u m=1
.ends pa
"""
        start = {k: v for k, _, v, *_ in assistant.PARAMS["pa"]}
        made = assistant.candidate(
            "pa", source, start | {"width": 120, "bias_l": 22, "in_c": 20, "out_c": 12}
        )
        for expected in (
            "XM1 drain gate vss vss sg13_lv_nmos w=120u l=0.13u ng=24 m=1",
            "XRB vdd bias vss rppd w=0.5u l=22u m=1 b=0",
            "XCin in a cap_cmim w=20u l=20u m=2",
            "XCo drain out cap_cmim w=12u l=12u m=1",
            "XRG bias gate vss rhigh w=0.5u l=7u m=1 b=0",
        ):
            self.assertIn(expected, made)
        self.assertEqual(
            assistant.complete("pa", {"gate": 3, "drain": 1}), start | {"gate": 3, "drain": 1}
        )
        source = "".join(
            f"XM{i} a{i} g{i} b{i} vss sg13_lv_nmos w=30u l=0.13u ng=6 m=1\n"
            f"XR{i} c{i} g{i} vss rhigh w=0.5u l=6u m=1 b=0\n"
            for i in range(1, 5)
        )
        made = assistant.candidate("spdt", source, {"series": 70, "shunt": 31, "gate_r": 12})
        self.assertEqual(made.count("rhigh w=0.5u l=12u m=1 b=0"), 4)
        self.assertEqual(made.count("w=70u l=0.13u"), 2)

    def test_long_decimals_are_shortened_for_models_and_readers(self):
        # Synthetic readings, with extra digits for the rounding checks.
        text = "NF ≤ 3.141592653589793 dB, μ ≥ 1.123456789012345, S22 -7.65432101234567 dB at 10 GHz, run 20000101-123456"
        self.assertEqual(
            assistant.trim(text),
            "NF ≤ 3.14159 dB, μ ≥ 1.12346, S22 -7.65432 dB at 10 GHz, run 20000101-123456",
        )
        self.assertEqual(assistant.line("gain 12.3456789012345 dB"), "gain 12.3457 dB")
        report = {
            "options": [
                {
                    "name": "A",
                    "values": {"gate": 1.23},
                    "test": {
                        "readings": {"nf_db": 2.718281828459045, "illegal_lines": 0},
                        "failed": ["s22_db=-7.654321 violates max -10"],
                    },
                }
            ]
        }
        sent = assistant.summary(report)[0]["test"]
        self.assertEqual(sent["readings"], {"nf_db": 2.71828, "illegal_lines": 0})
        # The saved measurement is not rounded.
        self.assertEqual(
            report["options"][0]["test"]["readings"]["nf_db"], 2.718281828459045
        )
        points = [{"values": {"gate": 1.23}, "test": report["options"][0]["test"]}]
        self.assertEqual(
            assistant.evidence(points, None)["points"][0]["readings"]["nf_db"], 2.71828
        )

    def test_drawing_a_netlist_needs_no_task(self):
        with patch.object(studio.lab, "draw", return_value=[{"name": "x"}]) as draw:
            self.assertEqual(self.call("draw", text="R1 a b 1k"), [{"name": "x"}])
            draw.assert_called_once_with("R1 a b 1k")
            self.assertEqual(studio.api({"op": "draw", "task": "lna10"}), [{"name": "x"}])
            self.assertIn("XLg gi g1 ind l=2.57n", draw.call_args.args[0])
            with self.assertRaises(ValueError):
                studio.api({"op": "draw", "task": "lna10", "id": "missing"})

    def test_frequency_response_runs_once_per_option(self):
        root = studio.workspace(("RX", self.scope["block"]))
        task = {
            "name": "lna",
            "snapshot": {"spec.md": "LNA", "task.toml": "", "design/lna.spice": "x"},
        }
        key = "20261215-100000-aaaaaaaa"
        report = proposal({"gate": 3.5}, {"gate": 3.0})
        report.update(id=key, name="local-check", bench="lna", stage="Complete")
        report["options"][0]["source"] = "* edited netlist"
        report["options"][1].pop("source", None)
        context.save(assistant.report_path(root, key), json.dumps(report))
        seen = []

        def sweep(bench, task_dir, out, image):
            seen.append((bench, (task_dir / "design" / "lna.spice").read_text(), image))
            return {"ghz": [0.5], "curves": {}, "band_ghz": [5.725, 5.875]}

        with (
            patch.object(assistant.rf, "response", side_effect=sweep),
            patch.object(assistant.cli, "image_for", return_value="image:1"),
        ):
            first = assistant.response(root, {"id": key, "index": 0}, task)
            # The second read comes from the saved sweep.
            self.assertEqual(
                assistant.response(root, {"id": key, "index": 0}, task), first
            )
            self.assertEqual(seen, [("lna", "* edited netlist", "image:1")])
            with self.assertRaisesRegex(ValueError, "not simulated"):
                assistant.response(root, {"id": key, "index": 1}, task)
            for bad in ({"id": key, "index": 2}, {"id": key, "index": True}):
                with self.assertRaisesRegex(ValueError, "no frequency sweep"):
                    assistant.response(root, bad, task)
            with self.assertRaisesRegex(ValueError, "no frequency sweep"):
                assistant.response(root, {"id": key, "index": 0}, task | {"name": "pa"})

    def test_measured_points_are_reused_and_stuck_limits_reported(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = {
            "snapshot": {"spec.md": "LNA", "task.toml": "", "design/lna.spice": "x"},
            "objective": {"metric": "nf_db", "direction": "minimize"},
            "constraints": [
                {"metric": "pdc_mw", "max": 2.0},
                {"metric": "s21_db", "min": 15},
            ],
        }
        tested = []

        def simulate(bench, values, task):
            tested.append(values)
            readings = {"pdc_mw": 2.3 + len(tested) / 1000, "s21_db": 11 + len(tested)}
            test = {"readings": readings, "passed": False, "failed": ["pdc_mw"]}
            return {"test": test, "source": "netlist", "filename": "lna.spice"}

        def run(number, first, second, task=task, review=None, **kw):
            report = proposal(first, second)
            key = f"20261214-10000{number}-aaaaaaaa"
            report.update(id=key, name="local-check", bench="lna", prompt="Refine")
            path = assistant.report_path(root, key)
            assistant.run(
                report,
                review or {"local": True},
                task,
                {},
                lambda: context.save(path, json.dumps(report)),
                threading.Event(),
                root,
                **kw,
            )
            context.save(path, json.dumps(report | {"stage": "Complete"}))
            return report

        with patch.object(assistant, "simulate", side_effect=simulate):
            first = run(1, start, start | {"gate": 3.0})
            self.assertEqual(len(tested), 2)
            self.assertEqual(
                first["options"][0]["evaluation"]["limits"]["pdc_mw"], {"max": 2}
            )
            self.assertNotIn("progress", first)
            again = run(2, start, start | {"gate": 2.5})
            self.assertEqual(len(tested), 3)
            self.assertEqual(again["options"][0]["reused"], first["id"])
            self.assertEqual(again["options"][0]["test"], first["options"][0]["test"])
            self.assertNotIn("reused", again["options"][1])
            # Five points, none under the power limit, gain reached once.
            third = run(3, start | {"gate": 2.0}, start | {"gate": 1.5})
            state = third["progress"]
            self.assertEqual(state["points"], 5)
            self.assertEqual([r["metric"] for r in state["limits"]], ["pdc_mw"])
            self.assertFalse(state["limits"][0]["moved"])
            self.assertAlmostEqual(state["limits"][0]["best"], 2.301)
            self.assertIn("XRB length (µm)", state["untried"])
            self.assertNotIn("XLg (nH)", state["untried"])

            req = {"name": "codex", "prompt": "Refine the LNA", "files": []}
            review = assistant.prepare(root, "scope", "lna", req, str, task)
            self.assertEqual(review["progress"], state)
            self.assertIn("limits_never_met", review["prompt"])
            self.assertIn("parameters_never_varied", review["prompt"])
            replies = [
                proposal(start, start | {"bias_l": 30}),
                {"recommendation": "r", "next": "n", "research": ["q"]},
            ]
            with patch.object(assistant, "ask", side_effect=replies) as ask:
                run(4, start, start, review={"prompt": review["prompt"]})
            self.assertEqual(len(tested), 6)
            self.assertIn('"measured"', ask.call_args.args[2])
            self.assertIn('"bias_l": 30', ask.call_args.args[2])

            # Another limit is another test setup: nothing is reused or counted.
            other = task | {"snapshot": task["snapshot"] | {"task.toml": "max=3"}}
            fresh = run(5, start, start | {"gate": 3.0}, task=other)
            self.assertEqual(len(tested), 8)
            self.assertNotIn("reused", fresh["options"][0])
            self.assertFalse(
                assistant.prepare(root, "s", "lna", req, str, other)["progress"]
            )

    def lna_task(self):
        return {
            "name": "lna",
            "snapshot": {"spec.md": "LNA", "task.toml": "", "design/lna.spice": "x"},
            "objective": {"metric": "nf_db", "direction": "minimize"},
            "constraints": [
                {"metric": "pdc_mw", "max": 2.0},
                {"metric": "s21_db", "min": 15},
            ],
        }

    def test_one_call_sends_no_measurement_back(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        report = {"name": "codex", "config": {}, "timeout": 150, "files": [], "prompt": "Refine the LNA", "bench": "lna"}
        report.update(choice="auto", include_parent=False, stage="Starting", advice=False)
        test = {"test": {"readings": {"s21_db": 16}, "passed": True, "failed": []}, "source": "netlist", "filename": "lna.spice"}
        answer = proposal(start | {"gate": 3}, start | {"gate": 2.9})
        with (
            patch.object(assistant, "ask", return_value=answer) as ask,
            patch.object(assistant, "simulate", side_effect=lambda *_: dict(test)),
        ):
            key = assistant._start(root, report, {"prompt": "first"}, self.lna_task(), {})
            for _ in range(200):
                if not assistant.busy():
                    break
                time.sleep(0.02)
        done = assistant.load(root, key)
        self.assertEqual((ask.call_count, done["stage"], "recommendation" in done), (1, "Complete", False))
        self.assertTrue(all(o["test"]["passed"] for o in done["options"]))

    def test_rounds_follow_the_suggestion_and_stop_when_a_point_passes(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = self.lna_task()
        tested = []

        def simulate(bench, values, task, step=2):
            tested.append(values)
            readings = {"s21_db": 10 + step * len(tested), "pdc_mw": 1.5, "nf_db": 2}
            judged = cli.judge(task, readings)
            test = {
                "readings": readings,
                "passed": judged["passed"],
                "failed": judged["failed"],
            }
            return {"test": test, "source": "netlist", "filename": "lna.spice"}

        def launch(rounds, step):
            tested.clear()
            report = {"name": "codex", "config": {}, "timeout": 150, "files": []}
            report.update(prompt="Refine the LNA", bench="lna", choice="auto")
            report.update(
                include_parent=False, stage="Starting", rounds=rounds, round=1
            )
            answers = []
            for n in range(rounds):
                gate = 3 - n / 10
                answers.append(
                    proposal(start | {"gate": gate}, start | {"gate": gate - 0.05})
                )
                answers.append(
                    {
                        "recommendation": "r",
                        "next": f"Round {n + 2} idea",
                        "research": ["q"],
                    }
                )
            sim = patch.object(
                assistant,
                "simulate",
                side_effect=lambda b, v, t: simulate(b, v, t, step),
            )
            with patch.object(assistant, "ask", side_effect=answers) as ask, sim:
                key = assistant._start(
                    root, report, {"prompt": "first"}, task, {}, ("scope", str, None)
                )
                for _ in range(200):
                    if not assistant.busy():
                        break
                    time.sleep(0.02)
            self.assertFalse(assistant.busy())
            chain = [assistant.load(root, key)]
            while chain[-1].get("continued"):
                chain.append(assistant.load(root, chain[-1]["continued"]))
            return chain, ask

        # Gains 12 and 14 miss 15 dB in round one. Round two reaches 16 and stops: no third round.
        chain, ask = launch(3, 2)
        self.assertEqual([r["round"] for r in chain], [1, 2])
        self.assertEqual(ask.call_count, 4)
        self.assertEqual(chain[1]["prompt"], "Round 2 idea")
        self.assertEqual(chain[1]["previous"], chain[0]["id"])
        self.assertIsNone(chain[1]["previous_option"])
        self.assertEqual([r["stage"] for r in chain], ["Complete", "Complete"])
        self.assertTrue(assistant.reached(chain[1]))
        self.assertFalse(assistant.reached(chain[0]))
        # The second request carried the first round's results and measured points.
        second = ask.call_args_list[2].args[2]
        self.assertIn('"previous"', second)
        self.assertIn('"measured"', second)

        # With no passing point the rounds run out: two rounds, four calls, four tests.
        other = task | {"snapshot": task["snapshot"] | {"task.toml": "max=3"}}
        task = other
        chain, ask = launch(2, 0.1)
        self.assertEqual([r["round"] for r in chain], [1, 2])
        self.assertEqual(ask.call_count, 4)
        self.assertEqual(len(tested), 4)
        self.assertNotIn("continued", chain[-1])

    def test_a_request_can_search_locally_before_the_model_compares(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = self.lna_task()
        tested = []

        def simulate(bench, values, task):
            tested.append(values)
            width = values["input_w"]
            readings = {
                "s21_db": 16 * width / (width + 60),
                "pdc_mw": width / 150,
                "nf_db": 1 + 40 / width,
            }
            judged = cli.judge(task, readings)
            test = {
                "readings": readings,
                "passed": judged["passed"],
                "failed": judged["failed"],
            }
            return {"test": test, "source": "netlist", "filename": "lna.spice"}

        key = "20261215-110001-aaaaaaaa"
        report = {"id": key, "name": "codex", "bench": "lna", "prompt": "Refine"}
        report.update(stage="Starting", search_after=24)
        path = assistant.report_path(root, key)
        answers = [
            proposal(start | {"input_w": 100}, start | {"input_w": 200}),
            {"recommendation": "r", "next": "n", "research": ["q"]},
        ]
        with (
            patch.object(assistant, "simulate", side_effect=simulate),
            patch.object(assistant, "ask", side_effect=answers) as ask,
        ):
            assistant.run(
                report,
                {"prompt": "first"},
                task,
                {},
                lambda: context.save(path, json.dumps(report)),
                threading.Event(),
                root,
            )
        found = report["search"]
        self.assertEqual(len(tested), 26)
        self.assertEqual(found["tested"], 24)
        self.assertIn(found["from"], (0, 1))
        self.assertEqual(found["verdict"]["state"], "never")
        self.assertEqual(len(report["options"]), 2)
        # The comparison the model is asked for includes what the search found.
        self.assertIn("local_search", ask.call_args_list[1].args[2])
        # A request whose option already passes is not searched.
        easy = task | {
            "constraints": [{"metric": "pdc_mw", "max": 5.0}],
            "snapshot": task["snapshot"] | {"task.toml": "max=5"},
        }
        again = {"id": "20261215-110002-aaaaaaaa", "name": "codex", "bench": "lna"}
        again.update(prompt="Refine", stage="Starting", search_after=24)
        answers = [
            proposal(start | {"input_w": 100}, start | {"input_w": 210}),
            {"recommendation": "r", "next": "n", "research": ["q"]},
        ]
        with (
            patch.object(assistant, "simulate", side_effect=simulate),
            patch.object(assistant, "ask", side_effect=answers),
        ):
            assistant.run(
                again, {"prompt": "x"}, easy, {}, lambda: None, threading.Event(), root
            )
        self.assertNotIn("search", again)
        self.assertEqual(len(tested), 28)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_real_lna_chips_are_scored_again_without_a_second_sweep(self):
        root = studio.workspace(("RX", self.scope["block"]))
        task = cli.load_task("lna10")
        task["snapshot"] = context.inputs(task["dir"])
        ask = {"id": "20261214-120000-aaaaaaaa", "index": 0}
        opt = {"source": task["snapshot"]["design/lna10.spice"]}
        context.save(
            assistant.report_path(root, ask["id"]),
            json.dumps({"bench": "lna10", "options": [opt]}),
        )
        with patch.multiple(assistant.spread, CHIPS=8, PARTS=3):
            first = assistant.chips(root, ask, task)
            task["constraints"].append(dict(metric="nf_db", max=0.1))
            second = assistant.chips(root, dict(ask, peek=True), task)
        nf = lambda result: next(m for m in result["metrics"] if m["metric"] == "nf_db")
        self.assertEqual(nf(first)["values"], nf(second)["values"])
        self.assertEqual(nf(second)["failed"], second["simulated"])
        self.assertNotIn("samples", second)

    def test_chips_rescore_limits_and_invalidate_changed_testbench(self):
        root = studio.workspace(("RX", self.scope["block"]))
        task = self.lna_task()
        ask = {"id": "20261214-120000-aaaaaaaa", "index": 0}
        opt = {"source": "x"}
        path = assistant.report_path(root, ask["id"])
        context.save(path, json.dumps({"bench": "lna", "options": [opt]}))
        rows = [
            dict(nf_db=v, pdc_mw=1, s21_db=16, corners={"tt": True}) for v in (2, 3)
        ]
        raw = dict(all=rows, corners=[{}], transistors=[], resistors=[], capacitors=[])
        found = assistant.spread.summarize(raw, task)
        with patch.object(
            assistant.spread, "check", return_value={**found, "samples": raw}
        ) as check:
            self.assertEqual(assistant.chips(root, ask, task)["passed"], 2)
            task["constraints"].extend(
                [{"metric": "nf_db", "max": 0.1}, {"metric": "nf_db", "max": 4}]
            )
            task["snapshot"]["task.toml"] += '[[constraints]]\nmetric="nf_db"\nmax=0.1'
            result = assistant.chips(root, ask, task)
            self.assertEqual(result["passed"], 0)
            nf = next(m for m in result["metrics"] if m["metric"] == "nf_db")
            self.assertEqual((nf["max"], nf["failed"]), (0.1, 2))
            check.assert_called_once()
            # A result from another setup is shown apart and never as the current one.
            peek = lambda: assistant.chips(root, ask | {"peek": True}, task)
            with patch.object(assistant, "model_image", return_value="new-models"):
                self.assertEqual(list(peek()), ["earlier"])
            context.save(
                path, json.dumps({"bench": "lna", "options": [{"source": "other"}]})
            )
            self.assertEqual(list(peek()), ["earlier"])
            context.save(path, json.dumps({"bench": "lna", "options": [opt]}))
            task["snapshot"]["eval/tb.spice"] = "Vdd vdd 0 1.1"
            self.assertEqual(list(peek()), ["earlier"])
            # A new simulation keeps what was there before beside it.
            assistant.chips(root, ask, task)
            self.assertEqual(len(list((root / "assistant" / "chips").glob("*.old"))), 1)
            self.assertNotIn("earlier", peek())

    def test_chips_and_pace(self):
        root = studio.workspace(("RX", self.scope["block"]))
        task = self.lna_task()
        (source,) = [v for k, v in task["snapshot"].items() if k.startswith("design/")]
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        keys = [f"2026121{n}-120000-aaaaaaaa" for n in range(1, 4)]
        for key, seconds in zip(keys, (60, 100, 80)):
            report = proposal(start, start | {"gate": 3.0})
            report.update(id=key, name="codex", bench="lna", prompt="x", stage="Complete")  # fmt: skip
            report["options"][0]["source"] = source
            path = assistant.report_path(root, key)
            context.save(path, json.dumps(report))
            began = datetime.strptime(key[:15], "%Y%m%d-%H%M%S").timestamp()
            os.utime(path, (began + seconds, began + seconds))
        running = {"id": "20261214-120000-aaaaaaaa", "name": "codex", "bench": "lna"}
        self.assertEqual(assistant.pace(root, running)["typical"], 80)
        self.assertIsNone(assistant.pace(root, {**running, "bench": "pa"})["typical"])

        ask = {"id": keys[0], "index": 0}
        found = {"chips": 200, "passed": 150, "metrics": []}
        with patch.object(assistant.spread, "check", return_value=found) as check:
            self.assertIsNone(assistant.chips(root, {**ask, "peek": True}, task))
            check.assert_not_called()
            result = assistant.chips(root, ask, task)
            self.assertEqual(result["evaluation"]["limits"]["pdc_mw"], {"max": 2})
            self.assertEqual(assistant.chips(root, ask, task), result)
            check.assert_called_once()
            for bad in ({"index": 1}, {"index": 2}, {"index": True}):
                with self.assertRaises(ValueError):
                    assistant.chips(root, {**ask, **bad}, task)
        told = assistant.chips_note(root, keys[0], 0, task)
        self.assertEqual(told["chips_that_meet_every_limit"], 150)
        self.assertIsNone(assistant.chips_note(root, keys[1], 0, task))

    def test_the_input_transistor_is_characterized_once_and_told_to_the_model(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = self.lna_task()
        start["input_w"] = 100
        report = proposal(start, start | {"gate": 3.0})
        key = "20261215-120001-aaaaaaaa"
        report.update(
            id=key, name="codex", bench="lna", prompt="Refine", stage="Complete"
        )
        report["options"][0]["test"] = {"readings": {"pdc_mw": 1.8}, "passed": False}
        context.save(assistant.report_path(root, key), json.dumps(report))
        swept = []

        def device(width, length, fingers, vds):
            swept.append((width, length, fingers, vds))
            # A made-up transistor: current doubles every 0.1 V, fT falls as it gets wider.
            rows = [
                [
                    0.2 + i / 20,
                    0.1 * 2 ** (i / 2),
                    10 + i,
                    12 - i / 4,
                    5,
                    100,
                    3000 / width + i,
                ]
                for i in range(17)
            ]
            labels = [
                "Gate voltage (V)",
                "Drain current (mA)",
                "gm (mS)",
                "gm/Id (1/V)",
            ]
            labels += ["Current density (µA/µm)", "Gate capacitance (fF)", "fT (GHz)"]
            return {"rows": rows, "labels": labels, "model": "made up"}

        asked = []

        def two_port(width, length, fingers, vds, ghz, gates):
            asked.append((width, ghz, len(gates)))
            # Noise falls and gain rises with gate voltage in this made-up device.
            return [[1 - i / 40, 50, 10 + i / 2, 0.5, 0.6, 0.4] for i in range(17)]

        with (
            patch.object(assistant.studies, "device", side_effect=device),
            patch.object(assistant.studies, "two_port", side_effect=two_port),
        ):
            data = assistant.transistor(root, {"id": key, "index": 0}, task)
            self.assertEqual([s[0] for s in swept], [50, 75, 100, 150, 200])
            self.assertEqual(asked[2], (100, 5.8, 17))
            self.assertEqual(data["ghz"], 5.8)
            self.assertEqual(data["labels"][7], "NFmin (dB)")
            self.assertEqual(len(data["curve"][0]), 13)
            self.assertEqual(len(data["own"]), 13)
            # A sweep kept before noise and gain existed is run again.
            old = {k: v for k, v in data.items() if k != "ghz"}
            context.save(assistant.device_path(root, key, 0), json.dumps(old))
            self.assertEqual(
                assistant.transistor(root, {"id": key, "index": 0}, task), data
            )
            self.assertEqual(len(swept), 10)
            del swept[5:]
            self.assertEqual(swept[2], (100, 0.13, 20, 0.6))
            self.assertAlmostEqual(data["drawn_ma"], 1.5)
            self.assertAlmostEqual(data["limit_ma"], 2.0 / 1.2)
            self.assertAlmostEqual(data["own"][1], 1.5)
            self.assertEqual(
                [r["width"] for r in data["table"]], [50, 75, 100, 150, 200]
            )
            self.assertTrue(
                all(abs(r["row"][1] - 2.0 / 1.2) < 1e-9 for r in data["table"])
            )
            # Asked again, the saved result is returned and nothing is simulated.
            self.assertEqual(
                assistant.transistor(root, {"id": key, "index": 0}, task), data
            )
            self.assertEqual(len(swept), 5)
            tight = task | {
                "constraints": task["constraints"] + [{"metric": "pdc_mw", "max": 1}]
            }
            limited = assistant.transistor(root, {"id": key, "index": 0}, tight)
            self.assertAlmostEqual(limited["limit_ma"], 1 / 1.2)
            report["options"][0]["evaluation"] = assistant.evaluation(
                "lna", task, ""
            ) | {"supply": 1.1}
            context.save(assistant.report_path(root, key), json.dumps(report))
            limited = assistant.transistor(root, {"id": key, "index": 0}, tight)
            self.assertAlmostEqual(limited["limit_ma"], 1 / 1.1)
            del report["options"][0]["evaluation"]
            context.save(assistant.report_path(root, key), json.dumps(report))
            self.assertEqual(
                assistant.transistor(root, {"id": key, "index": 0}, task), data
            )
            with self.assertRaisesRegex(ValueError, "no transistor"):
                assistant.transistor(root, {"id": key, "index": 2}, task)
        req = {"name": "codex", "prompt": "Refine the LNA", "files": []}
        review = assistant.prepare(
            root, "s", "lna", req | {"previous": key, "previous_option": 0}, str, task
        )
        self.assertIn('"transistor"', review["prompt"])
        self.assertIn("at_the_power_limit_by_width_um", review["prompt"])
        self.assertIn("NFmin (dB)", review["prompt"])
        self.assertIn(
            '"noise_and_gain_frequency_GHz":5.8', review["prompt"].replace(" ", "")
        )
        other = assistant.prepare(
            root, "s", "lna", req | {"previous": key, "previous_option": 1}, str, task
        )
        self.assertNotIn('"transistor"', other["prompt"])

    def test_most_gain_of_a_two_port(self):
        # Unconditionally stable: K above 1 gives the maximum available gain.
        gain, k = assistant.studies.max_gain(0.5, 0.05, 4, 0.5)
        # By hand: delta 0.05, K = 0.5025 / 0.4, gain = 80 (K - sqrt(K² - 1)) = 39.67.
        self.assertAlmostEqual(k, 1.25625, places=6)
        self.assertAlmostEqual(gain, 15.985, places=3)
        # Potentially unstable: the maximum stable gain, |S21| over |S12|.
        gain, k = assistant.studies.max_gain(0.9, 0.1, 5, 0.8)
        self.assertLess(k, 1)
        self.assertAlmostEqual(gain, 16.9897, places=4)

    def test_current_between_two_sweep_points(self):
        rows = [[0.2, 1.0, 10, 10, 5, 100, 20], [0.3, 3.0, 30, 10, 15, 120, 40]]
        self.assertEqual(
            assistant.studies.at_current(rows, 2.0), [0.25, 2.0, 20, 10, 10, 110, 30]
        )
        self.assertIsNone(assistant.studies.at_current(rows, 5.0))

    def test_local_search_saves_two_options_and_tells_the_model(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = {
            "name": "lna",
            "snapshot": {"spec.md": "LNA", "task.toml": "", "design/lna.spice": "x"},
            "objective": {"metric": "nf_db", "direction": "minimize"},
            "constraints": [
                {"metric": "pdc_mw", "max": 2.0},
                {"metric": "s21_db", "min": 15},
            ],
        }
        tested = []

        def simulate(bench, values, task):
            tested.append(values)
            width = values["input_w"]
            # Gain saturates below 14 dB however wide the transistor gets.
            readings = {
                "s21_db": 16 * width / (width + 60),
                "pdc_mw": width / 150,
                "nf_db": 1 + 40 / width,
            }
            judged = cli.judge(task, readings)
            test = {
                "readings": readings,
                "passed": judged["passed"],
                "failed": judged["failed"],
            }
            return {"test": test, "source": "netlist", "filename": "lna.spice"}

        shown = []

        def search(number, budget=24, stop=None):
            key = f"20261215-10000{number}-aaaaaaaa"
            report = {
                "id": key,
                "name": "local-search",
                "bench": "lna",
                "prompt": "Refine",
                "files": [],
                "stage": "Starting",
                "search": {"budget": budget, "start": start, "blocks": ["in", "out"]},
            }
            path = assistant.report_path(root, key)
            try:
                assistant.run(
                    report,
                    {"local": True, "search": True},
                    task,
                    {},
                    lambda: (shown.append(report.get("so_far")), context.save(path, json.dumps(report))),
                    stop or threading.Event(),
                    root,
                )
            finally:
                context.save(path, json.dumps(report | {"stage": "Complete"}))
            return report

        render = patch.object(
            assistant, "candidate", side_effect=lambda b, s, v: json.dumps(v)
        )
        with patch.object(assistant, "simulate", side_effect=simulate), render:
            report = search(1)
            found = report["search"]
            # While it runs, the report carries the best point so far. A finished report does not need it.
            self.assertNotIn("so_far", report)
            leads = [s for s in shown if s]
            self.assertEqual((leads[0]["point"], leads[-1]["passed"]), (1, 0))
            self.assertIn("s21_db", [r["metric"] for r in leads[-1]["limits"]])
            self.assertFalse(all(r["met"] for r in leads[-1]["limits"]))
            self.assertEqual(len(tested), 24)
            self.assertEqual(found["tested"], 23)
            self.assertEqual(
                [o["name"] for o in report["options"]],
                ["Starting point", "Best point found"],
            )
            self.assertEqual(report["options"][0]["values"], start)
            self.assertEqual(report["options"][1]["values"], found["best"]["values"])
            self.assertEqual(found["verdict"]["state"], "never")
            gain = next(
                r for r in found["verdict"]["limits"] if r["metric"] == "s21_db"
            )
            self.assertEqual(gain["met"], 0)
            self.assertLess(gain["best"], 14)
            self.assertEqual({m["key"] for m in found["moves"]}, set(start))
            self.assertIn("23 new points", report["design"])
            self.assertIn("Change the circuit", report["next"])
            self.assertEqual(report["progress"]["points"], 24)

            # Every point of the search now counts as measured and is never tested again.
            key = assistant.setup("lna", task)
            self.assertEqual(len(assistant.measured(root, "lna", key)), 24)
            # The start is already measured, so all 24 tests of a second search are new points.
            again = search(2)
            self.assertEqual(len(tested), 48)
            self.assertEqual(again["search"]["verdict"]["points"], 48)
            self.assertEqual(len({assistant.point(v) for v in tested}), 48)

            # The model is told what the search found, and a model run reuses its points.
            req = {"name": "codex", "prompt": "Refine the LNA", "files": []}
            review = assistant.prepare(root, "scope", "lna", req, str, task)
            self.assertIn("local_search", review["prompt"])
            self.assertIn("moves", review["prompt"])
            best = again["search"]["best"]["values"]
            reply = proposal(start, best)
            answers = [reply, {"recommendation": "r", "next": "n", "research": ["q"]}]
            model = {"id": "20261215-100009-aaaaaaaa", "name": "codex", "bench": "lna"}
            model.update(prompt="Refine", stage="Starting")
            with patch.object(assistant, "ask", side_effect=answers):
                assistant.run(
                    model,
                    {"prompt": review["prompt"]},
                    task,
                    {},
                    lambda: None,
                    threading.Event(),
                    root,
                )
            self.assertEqual(len(tested), 48)
            self.assertEqual(model["options"][1]["source"], json.dumps(best))

            # Stopping before the first new point keeps nothing and raises.
            halt = threading.Event()
            halt.set()
            other = task | {"snapshot": task["snapshot"] | {"task.toml": "max=3"}}
            task = other
            with self.assertRaises(InterruptedError):
                search(3, stop=halt)
            self.assertEqual(len(tested), 48)

        with self.assertRaisesRegex(ValueError, "matching test"):
            assistant.search(root, {"id": report["id"], "index": 0, "budget": 7}, task)

    def test_a_search_with_room_aims_inside_the_limits_that_chips_miss(self):
        root = studio.workspace(("RX", self.scope["block"]))
        start = {k: v for k, _, v, *_ in assistant.PARAMS["lna"]}
        task = self.lna_task()

        def simulate(bench, values, task):
            width = values["input_w"]
            # A wider transistor gives more gain and more noise: the goal pulls towards the gain limit.
            readings = {"s21_db": 10 + width / 20, "pdc_mw": 1.0, "nf_db": 1 + width / 100}
            judged = cli.judge(task, readings)
            test = {"readings": readings, "passed": judged["passed"], "failed": judged["failed"]}
            return {"test": test, "source": "netlist", "filename": "lna.spice"}

        def search(number, room=None):
            key = f"20261215-10000{number}-aaaaaaaa"
            found = {"budget": 24, "start": start, "blocks": ["in", "out"], **({"room": room} if room else {})}
            report = {"id": key, "name": "local-search", "bench": "lna", "prompt": "Refine", "files": [], "stage": "Starting", "search": found}
            path = assistant.report_path(root, key)
            assistant.run(report, {"local": True, "search": True}, task, {}, lambda: (shown.append(report.get("so_far")), context.save(path, json.dumps(report))), threading.Event(), root)
            context.save(path, json.dumps(report | {"stage": "Complete"}))
            return report

        shown = []

        render = patch.object(assistant, "candidate", side_effect=lambda b, s, v: json.dumps(v))
        with patch.object(assistant, "simulate", side_effect=simulate), render:
            plain = search(1)
            # Chips miss the gain limit of 15 dB, so this search aims at 17 dB.
            roomy = search(2, [{"metric": "s21_db", "bound": "min", "limit": 15, "aim": 17}])
        # While it runs, the best point so far says where the search aims.
        rows = [r for now in shown if now and now.get("room") for r in now["limits"]]
        self.assertEqual({json.dumps(r.get("aim")) for r in rows if r["metric"] == "s21_db"}, {'{"min": 17}'})
        self.assertTrue(all("aim" not in r for r in rows if r["metric"] == "pdc_mw"))
        gain = lambda report: report["options"][1]["test"]["readings"]["s21_db"]
        self.assertTrue(15 <= gain(plain) < 16)
        self.assertTrue(plain["options"][1]["test"]["passed"])
        self.assertNotIn("roomy", plain["search"])
        self.assertTrue(17 <= gain(roomy) < 18)
        self.assertIs(roomy["search"]["roomy"], True)
        self.assertEqual(roomy["search"]["closed"], 1.0)
        self.assertIn("most room", roomy["options"][1]["reason"])
        self.assertIn("aiming inside", roomy["design"])
        # The verdict is still about the real limits.
        gain_row = next(r for r in roomy["search"]["verdict"]["limits"] if r["metric"] == "s21_db")
        self.assertEqual((roomy["search"]["verdict"]["state"], gain_row["limit"]), ("pass", 15))

        # The request takes its aims from the chips kept for the option, and refuses without them.
        report = proposal(start, start | {"gate": 3.0})
        key = "20261216-120000-aaaaaaaa"
        report.update(id=key, name="codex", bench="lna", prompt="x", stage="Complete")
        report["options"][0]["source"] = "x"
        context.save(assistant.report_path(root, key), json.dumps(report))
        ask = {"id": key, "index": 0, "budget": 24, "room": True}
        with self.assertRaisesRegex(ValueError, "Simulate the chips"):
            assistant.search(root, ask, task)
        rows = [dict(nf_db=2, pdc_mw=1, s21_db=v, corners={"tt": True}) for v in (14, 15, 16, 17)]
        raw = dict(all=rows, corners=[{"s21_db": 15.5}], transistors=[], resistors=[], capacitors=[])
        kept = assistant.spread.summarize(raw, task)
        with patch.object(assistant.spread, "check", return_value={**kept, "samples": raw}):
            told = assistant.chips(root, {"id": key, "index": 0}, task)
        self.assertEqual([(r["metric"], r["limit"]) for r in told["room"]], [("s21_db", 15)])
        with patch.object(assistant, "_start", side_effect=lambda root, report, *rest: report) as begin:
            started = assistant.search(root, ask, task)
            self.assertEqual(started["search"]["room"], told["room"])
            self.assertNotIn("room", assistant.search(root, ask | {"room": False}, task)["search"])
        self.assertEqual(begin.call_count, 2)

    @unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires local EDA image")
    def test_vco_end_to_end(self):
        a = {"target": 5.8, "cap": 497, "tail": 1}
        replies = [
            proposal(a, a | {"tail": 0.85}),
            {
                "recommendation": "Compare measured values.",
                "next": "Inspect phase noise.",
                "research": ["LC phase noise"],
            },
        ]
        self.req.update(timeout=300, config={"effort": "high"})
        catalog = patch.object(providers, "model_catalog", return_value={"": ["high"]})
        catalog.start()
        self.addCleanup(catalog.stop)
        review = self.call("assistant-review", **self.req)
        with (
            patch.object(providers, "require_ready"),
            patch.object(
                providers, "invoke", side_effect=[json.dumps(r) for r in replies]
            ) as invoke,
        ):
            key = self.call(
                "assistant-start",
                **self.req,
                accounts={"codex": None},
                token=review["token"],
            )
            # Two real oscillator sweeps run serially behind the stub provider.
            # Give them the requested time even on a busy local EDA host.
            deadline = time.monotonic() + self.req["timeout"]
            while (
                self.call("assistant-history")["active"] and time.monotonic() < deadline
            ):
                time.sleep(0.1)
            report = self.call("assistant-history", id=key)["report"]
            self.assertEqual(report["stage"], "Complete", report.get("error") or
                             f"Oscillator test did not finish in {self.req['timeout']} seconds")
            self.assertEqual(invoke.call_count, 2)
            for call in invoke.call_args_list:
                self.assertEqual(call.args[3], 300)
                self.assertEqual(call.kwargs["config"], self.req["config"])
            self.assertIn("interpolated_control_V", invoke.call_args.args[1])
            self.assertNotIn("netlist", invoke.call_args.args[1])
            self.assertEqual(len(report["options"][0]["result"]["rows"]), 9)
            follow = self.call("assistant-review", **self.req, previous=key)
            self.assertIn("interpolated_control_V", follow["prompt"])
            self.assertNotIn("waves", follow["prompt"])

    def test_part_question_requires_review_with_exact_context(self):
        diagram = {
            "part": "Tail current source",
            "values": {"tail": 1.15},
            "design": "Option B",
            "measurements": {"control_V": 0.6081},
        }
        req = {
            "name": "codex",
            "question": "What does this do?",
            "diagram": diagram,
            "timeout": 300,
        }
        with patch.object(
            assistant,
            "ask",
            return_value={"answer": "Bias.", "check": "Inspect swing."},
        ) as ask:
            review = self.call("part-review", **req)
            self.assertIn("1.15", review["prompt"])
            self.assertNotIn("netlist", review["prompt"])
            accounts = {"codex": None}
            for change in (
                {"diagram": diagram | {"part": "Other"}},
                {"question": "Changed"},
                {"timeout": 600},
                {"name": "claude"},
            ):
                with self.assertRaisesRegex(ValueError, "Review"):
                    self.call(
                        "part-ask",
                        **(req | change),
                        accounts=accounts,
                        token=review["token"],
                    )
            ask.assert_not_called()
            result = self.call(
                "part-ask", **req, accounts=accounts, token=review["token"]
            )
            ask.assert_called_once_with("codex", accounts, review["prompt"], {}, 300)
            self.assertEqual(result["check"], "Inspect swing.")
            self.assertFalse(self.call("assistant-history")["ids"])

    def test_part_inputs_and_explanations(self):
        for question, diagram in (
            ("", {"part": "x"}),
            ("Test", {"part": "x", "files": ["paper"]}),
            ("Test", {"part": "bad\x00"}),
        ):
            with self.assertRaises(ValueError):
                self.call(
                    "part-review", name="codex", question=question, diagram=diagram
                )
        payload = proposal({}, {})
        payload["options"][0]["explanations"] = ["Receives data.", "Outputs data."]
        result = assistant.plan(payload, "")
        self.assertEqual(result["options"][0]["explanations"][1], "Outputs data.")
        self.assertNotIn("explanations", result["options"][1])
