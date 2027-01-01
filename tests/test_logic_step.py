"""Checks for the fixed, one-edge equivalence exercises. No EDA tools needed."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark, check_logic, logic_step


def example():
    state = list(range(10, 16))
    data = list(range(3, 9))
    ports = dict(clk=dict(direction="input", bits=[2]), a=dict(direction="input", bits=data),
                 count=dict(direction="output", bits=state))
    names = {name: dict(bits=list(port["bits"]), attributes={}) for name, port in ports.items()}
    ff = dict(type="$dff", connections=dict(CLK=[2], D=data[:], Q=state[:]), parameters=dict(CLK_POLARITY="1"))
    return {"modules": {"popcount32": dict(ports=ports, netnames=names, cells={"counter": ff})}}


class StateTest(unittest.TestCase):
    def test_explicit_register_map(self):
        net = example()
        cut, labels = logic_step.expose(net, "popcount32")
        self.assertEqual(net, example())
        module = cut["modules"]["popcount32"]
        self.assertEqual(module["cells"], {})
        self.assertEqual(labels, [f"count[{n}]" for n in range(6)])
        self.assertEqual(module["ports"]["step_current"]["bits"], list(range(10, 16)))
        self.assertEqual(module["ports"]["step_following"]["bits"], list(range(3, 9)))
        self.assertEqual(logic_step.interface(cut, "popcount32")["step_current"], ("input", 6))
        altered = logic_step.invert(cut, "popcount32", "count", 0)["modules"]["popcount32"]
        altered_bit = altered["ports"]["count"]["bits"][0]
        self.assertGreater(altered_bit, 15)
        self.assertEqual(altered["cells"]["probe"]["connections"], dict(A=[10], Y=[altered_bit]))
        self.assertEqual(module["ports"]["count"]["bits"][0], 10)
        self.assertEqual(altered["ports"]["step_current"]["bits"][0], 10)
        with self.assertRaises(ValueError):
            logic_step.invert(cut, "popcount32", "a", 0)
        with self.assertRaises(ValueError):
            logic_step.expose(net, "popcount32", {"count": 6})

    def test_no_hidden_register_latch_or_clock(self):
        for fault in ("empty", "wrong_edge", "clock", "constant_clock", "unknown", "unknown_d", "latch",
                      "blackbox", "duplicate", "short", "missing", "extra", "offset", "upto", "init",
                      "memory", "reserved", "other_module"):
            circuit = example()
            data = circuit["modules"]["popcount32"]
            names, cells = data["netnames"], data["cells"]
            ff = cells["counter"]
            pins = ff["connections"]
            with self.subTest(fault=fault):
                if fault == "empty":
                    cells.clear()
                elif fault == "wrong_edge":
                    ff["parameters"]["CLK_POLARITY"] = "0"
                elif fault == "clock":
                    pins["CLK"] = [5]
                elif fault == "constant_clock":
                    pins["CLK"] = data["ports"]["clk"]["bits"] = ["0"]
                elif fault == "unknown":
                    pins["Q"][1] = "x"
                elif fault == "unknown_d":
                    pins["D"][1] = "x"
                elif fault == "latch":
                    ff["type"] = "$dlatch"
                elif fault == "blackbox":
                    cells["vendor"] = {"type": "BOX"}
                elif fault == "duplicate":
                    cells["other"] = copy.deepcopy(ff)
                elif fault == "short":
                    pins["D"].pop()
                elif fault == "missing":
                    pins["Q"][2] = 77
                elif fault == "extra":
                    pins["Q"].append(81)
                    pins["D"].append(3)
                elif fault in ("offset", "upto"):
                    names["count"][fault] = 1
                elif fault == "init":
                    names["count"]["attributes"]["init"] = "000000"
                elif fault == "memory":
                    data["memories"] = {"storage": dict(size=4)}
                elif fault == "reserved":
                    names["step_current"] = names["a"]
                elif fault == "other_module":
                    circuit["modules"]["aux"] = {}
                with self.assertRaises(ValueError):
                    logic_step.expose(circuit, "popcount32")

    def test_asynchronous_clear_polarity_and_value(self):
        clock, reset = [2], [3]
        ff = dict(type="$adff", connections=dict(CLK=clock, ARST=reset, Q=[4, 5]),
                  parameters=dict(CLK_POLARITY="1", ARST_POLARITY="0", ARST_VALUE="00"))
        self.assertTrue(logic_step.register({}, ff, clock, reset))
        for key, value in (("CLK_POLARITY", "0"), ("ARST_POLARITY", "1"), ("ARST_VALUE", "01")):
            wrong = copy.deepcopy(ff)
            wrong["parameters"][key] = value
            with self.assertRaises(ValueError):
                logic_step.register({}, wrong, clock, reset)
        inv = dict(type="$_NOT_", connections=dict(A=reset, Y=[8]))
        gate = dict(type="$_DFF_PP0_", connections=dict(C=clock, R=[8]), parameters={})
        self.assertTrue(logic_step.register({"inv": inv}, gate, clock, reset))
        for cells in ({}, {"a": inv, "b": inv}, {"a": dict(inv, type="$_BUF_")}):
            with self.assertRaises(ValueError):
                logic_step.register(cells, gate, clock, reset)
        with self.assertRaises(ValueError):
            logic_step.register({"inv": inv}, gate, clock, [7])

    def test_port_order_and_width_cannot_drift(self):
        ports = example()
        ports["modules"]["popcount32"]["ports"]["a"]["upto"] = 1
        with self.assertRaises(ValueError):
            logic_step.interface(ports, "popcount32")
        with tempfile.TemporaryDirectory() as home:
            folder = Path(home)
            benchmark.write(folder / "rtl.json", example())
            changed = example()
            changed["modules"]["popcount32"]["ports"]["count"]["bits"].pop()
            benchmark.write(folder / "gates.json", changed)
            with self.assertRaisesRegex(ValueError, "Port mismatch"):
                check_logic.circuits(folder, "popcount32")


class SolverTest(unittest.TestCase):
    def test_every_aig_bit_is_named(self):
        ports = {"clk": ("input", 1), "data": ("input", 2), "p": ("output", 1)}
        binary = b"aig 3 3 0 1 0\n2\ni0 clk\ni1 data[0]\ni2 data[1]\no0 p\nc\n"
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / "probe.aig"
            path.write_bytes(binary)
            self.assertEqual(logic_step.aiger_ports(path, ports)["i1"], "data[0]")
            for before, after in ((b"3 0 1", b"3 1 1"), (b"[0]", b"[1]"), (b"o0 p", b"o0 q"), (b"i1", b"i2")):
                path.write_bytes(binary.replace(before, after))
                with self.assertRaises(ValueError):
                    logic_step.aiger_ports(path, ports)

    def test_concrete_abc_witness_specific_to_one_bit(self):
        yes = "Networks are equivalent.  Time = 0.1 sec"
        no = "Networks are NOT EQUIVALENT\nOutput p[0]: Value in Network1 = 0. Value in Network2 = 1.\n"
        logic_step.abc_verdict(yes, None)
        logic_step.abc_verdict(no, ("p", 0))
        for log in ("timeout", no, yes + no, yes + yes):
            with self.assertRaises(ValueError):
                logic_step.abc_verdict(log, None)
        for log in (yes, no + yes, no.replace("[0]", "[1]"), no.replace("= 1", "= 0")):
            with self.assertRaises(ValueError):
                logic_step.abc_verdict(log, ("p", 0))

    def test_yosys_witness_must_exercise_target(self):
        trace = {"signal": [dict(name="trigger", wave="1"), dict(name="gate_p", data=["101"]),
                            dict(name="gold_p", data=["001"])]}
        logic_step.witness(trace, "p", 2)
        with self.assertRaises(ValueError):
            logic_step.witness(trace, "p", 1)
        trace["signal"][1]["data"] = ["x01"]
        with self.assertRaises(ValueError):
            logic_step.witness(trace, "p", 2)

    def test_saved_verification_never_starts_tools(self):
        with tempfile.TemporaryDirectory() as home:
            root = Path(home)
            report = root / "report.json"
            report.write_text(json.dumps(dict(state="passed", designs={})))
            (root / "SHA256SUMS").write_text(benchmark.sha(report) + "  report.json\n")
            with patch.object(benchmark, "toolchain") as tools, patch.object(check_logic, "container") as runner:
                with self.assertRaisesRegex(ValueError, "Incomplete"):
                    check_logic.verify(root, {})
                report.write_text("{}")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    check_logic.verify(root, {})
                tools.assert_not_called()
                runner.assert_not_called()
