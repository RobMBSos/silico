"""The mapped population counter must count the sampled word, even outside the simulation vectors."""

import copy
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import cli

BASE = cli.ROOT / "tasks/digital/popcount32"
spec = importlib.util.spec_from_file_location("counter_proof", BASE / "eval/proof.py")
proof = importlib.util.module_from_spec(spec)
# A bytecode cache in eval/ would invalidate the task for every subsequent run.
with patch.object(sys, "dont_write_bytecode", True):
    spec.loader.exec_module(proof)


def netlist():
    ports = dict(a=dict(direction="input", bits=list(range(2, 34))),
                 clk=dict(direction="input", bits=[34]),
                 count=dict(direction="output", bits=list(range(35, 41))))
    cells = {str(i): dict(type="$_DFF_P_", connections=dict(C=[34], D=[i + 2], Q=[i + 35])) for i in range(6)}
    return dict(modules=dict(popcount32=dict(ports=ports, cells=cells, netnames={})))


class ProofTest(unittest.TestCase):
    def test_one_register_per_state_input(self):
        net = netlist()
        self.assertEqual(proof.cut(net), 6)
        body = net["modules"]["popcount32"]
        self.assertNotIn("clk", body["ports"])
        self.assertEqual(body["ports"]["prior"]["bits"], list(range(35, 41)))
        self.assertEqual(body["ports"]["following"]["bits"], list(range(2, 8)))
        self.assertEqual(body["cells"], {})

    def test_unknown_clocks_and_initial_conditions_do_not_get_a_proof(self):
        for fault in ("falling", "other_clock", "data", "latch", "duplicate", "float", "init", "memory",
                      "blackbox", "width", "reverse", "combinational"):
            with self.subTest(fault=fault):
                net = netlist()
                module = net["modules"]["popcount32"]
                first = module["cells"]["0"]
                if fault == "falling":
                    first["type"] = "$_DFF_N_"
                elif fault == "other_clock":
                    first["connections"]["C"] = [5]
                elif fault == "data":
                    first["connections"]["D"] = [34]
                elif fault == "latch":
                    first["type"] = "$_DLATCH_P_"
                elif fault == "duplicate":
                    module["cells"]["6"] = copy.deepcopy(first)
                elif fault == "float":
                    first["connections"]["D"] = ["x"]
                elif fault == "init":
                    module["netnames"]["first"] = dict(attributes=dict(init="0"))
                elif fault == "memory":
                    module["memories"] = dict(mem={})
                elif fault == "blackbox":
                    module["cells"]["6"] = dict(type="opaque")
                elif fault == "width":
                    module["ports"]["a"]["bits"].pop()
                elif fault == "reverse":
                    module["ports"]["a"]["upto"] = 1
                else:
                    module["cells"].clear()
                with self.assertRaises(ValueError):
                    proof.cut(net)

    def test_no_pass_without_a_constant_zero_mismatch_and_solver_result(self):
        solved, wrong = "UNSATISFIABLE  Time = 0.01 sec\n", "SATISFIABLE  Time = 0.01 sec\n"
        zero = b"aig 70 70 0 1 0\n0\nc\n"
        self.assertTrue(proof.verdict(solved, zero, 6))
        self.assertFalse(proof.verdict(wrong, b"", 6))
        for log in ("", "TIMEOUT!", "Error: no circuit\n" + solved, solved + solved, solved + wrong):
            with self.assertRaises(ValueError):
                proof.verdict(log, zero, 6)
        for data in (b"", zero.replace(b"\n0\n", b"\n1\n"), zero.replace(b"70", b"69")):
            with self.assertRaises(ValueError):
                proof.verdict(solved, data, 6)

    def test_recalculate_the_answer_from_the_word(self):
        signals = [dict(name=k, data=[bin(n)[2:]]) for k, n in
                   dict(a=0x13579BDF, count=21, expected=20, state=0, next_word=0).items()]
        result = dict(signal=[*signals, dict(name="diff", wave="14")])
        self.assertIn("returned 21, expected 20", proof.witness(result))
        signals[2]["data"][0] = "0"
        with self.assertRaises(ValueError):
            proof.witness(result)


@unittest.skipUnless(os.getenv("TEST_EDA") == "1", "requires the local SKY130 tools")
class MappedCountTest(unittest.TestCase):
    def test_all_input_check_catches_what_both_simulations_miss(self):
        task = cli.load_task("popcount32")
        good = (BASE / "design/popcount32.v").read_text()
        with tempfile.TemporaryDirectory() as home:
            work = Path(home).resolve()
            for case, changed in (
                ("one word", "sum ^ (a == 32'h13579bdf)"),
                ("one earlier state", "sum ^ ((a == 32'h23456fed) && count[0])"),
                ("unmodified", "sum"),
            ):
                with self.subTest(case=case):
                    folder = work / case
                    shutil.copytree(BASE, folder)
                    (folder / "design/popcount32.v").write_text(good.replace("count <= sum;", f"count <= {changed};"))
                    result = cli.evaluate(dict(task, dir=folder), runs=work / "runs")
                    path = work / "runs/popcount32" / result["run_id"]
                    log = (path / "log.txt").read_text()
                    self.assertEqual(log.splitlines().count("TB PASS"), 2, log[-500:])
                    self.assertTrue((path / "reduced.aig").is_file())
                    self.assertEqual(result["passed"], case == "unmodified")
                    if case == "unmodified":
                        self.assertIn("All 2^32 words checked", log)
                    else:
                        self.assertTrue((path / "witness.json").is_file())
                        self.assertIn("Wrong population count.", log)
                        self.assertEqual(cli.diagnosis(log)["kind"], "answer")
                        self.assertNotIn("adp", result["metrics"])
