"""The offline timing reader must detect one changed arc, pin or report."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import check_rtl_timing as timing
from tests.test_exports import IMAGE, hashes, rtl_files


class TimingReplayTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.archive = self.home / "design.zip"
        self.out = self.home / "record"
        self.image = self.enterContext(patch.object(timing.replay, "check_image"))
        self.tool = self.enterContext(patch.object(timing.replay, "isolated", side_effect=self.sta))
        self.write()

    def write(self, clock="clk"):
        files = rtl_files(clock)
        with zipfile.ZipFile(self.archive, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
            z.writestr("SHA256SUMS", "".join(f"{h}  {name}\n" for name, h in hashes(files).items()))
        self.sha = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.clocked = bool(clock)
        self.files = files

    def sta(self, image, stream, names, script, limit):
        self.assertEqual((image, names, script, limit), (IMAGE, (), timing.SCRIPT, timing.LIMIT))
        with tarfile.open(fileobj=stream) as tar:
            paths = tar.getnames()
            self.assertEqual(len(paths), 14)  # netlist, SDC, three SPEF and nine Tcl files
            self.assertFalse(any(name.endswith((".py", ".sdf")) for name in paths))
            self.assertNotIn("design.v", paths)
            self.assertIn(b"set_load -pin_load 0.033442 [all_outputs]", tar.extractfile("clock.sdc").read())
            if not self.clocked:
                self.assertIn(b"set_input_delay 4", tar.extractfile("clock.sdc").read())
        log = b"3.2.0\n"
        for name in sorted(p for p in paths if p.endswith(".tcl")):
            corner = name[:-4]
            key = (name + "\n").encode()
            log += b"BEGIN-STA " + key + (
                b"OpenSTA 3.2.0 4e6ff54479 Copyright (c) 2026, Parallax Software, Inc.\n"
                b"License GPLv3: GNU GPL version 3 <license>\n"
                b"This is free software, see license\nunder certain conditions; see license\n"
                b"This program comes with ABSOLUTELY NO WARRANTY; see license\n"
                b"Found 0 unannotated drivers.\nFound 0 partially unannotated drivers.\n"
                b"worst slack max 1.500000000\nworst slack min 0.100000000\n")
            if self.clocked:
                log += b"START_R2R\n"
                for mode, sense, slack, arrival in (("setup", "max", 1.5, 0.5), ("hold", "min", 0.1, 2.1)):
                    log += (f"ENDPOINTS {sense} {slack}\nGROUPS {sense} 1\nREGISTERS {sense} u/D {slack}\n"
                            f"{sense}_delay/{mode} group clk\nRequired Actual\nEndpoint Delay Delay Slack\n"
                            f"-----\nu/D (sky130_fd_sc_hd__dfxtp_1) 2.0 {arrival} {slack} (MET)\n").encode()
                log += b"END_R2R\n"
            log += b"END-STA " + key + b"BEGIN-SDF " + key
            log += self.files[f"layout/sdf/{corner}/shift__{corner}.sdf"]
            log += b"END-SDF " + key
        return 0, log, b""

    def run_live(self):
        return timing.check(self.archive, self.sha, IMAGE, self.out, launch=True)

    def verify(self):
        return timing.check(self.archive, self.sha, None, self.out, launch=False)

    def test_regeneration_and_strict_offline_readback(self):
        record = self.run_live()
        self.assertEqual(len(record["corners"]), 9)
        self.assertEqual(self.verify(), record)
        self.assertEqual(self.tool.call_count, 1)
        self.image.assert_called_once_with(IMAGE)
        with self.assertRaisesRegex(ValueError, "new directory"):
            self.run_live()
        self.tool.assert_called_once()
        data = self.out / "timing.json"
        data.write_text(json.dumps({**record, "top": "changed"}))
        with self.assertRaisesRegex(ValueError, "record changed"):
            self.verify()

    def test_virtual_clock_does_not_claim_register_timing(self):
        self.write("")
        record = self.run_live()
        self.assertEqual(record, self.verify())
        self.assertTrue(all("register_paths_ns" not in row for row in record["corners"].values()))

    def test_original_digest_and_approved_image_are_required_before_docker(self):
        for digest, image in (("9" * 64, IMAGE), (self.sha, None), (self.sha, "sha256:" + "3" * 64)):
            with self.subTest(digest=digest, image=image), self.assertRaises(ValueError):
                timing.check(self.archive, digest, image, self.out, launch=True)
        self.image.assert_not_called()
        self.tool.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_a_measurement_is_rechecked_even_if_someone_rewrites_the_log_hash(self):
        record = self.run_live()
        path = self.out / "opensta.log"
        log = path.read_bytes()
        for old, new in ((b"max 1.500", b"max 1.501"), (b"min 0.100", b"min -0.010"),
                         (b"CLK Q (0.2", b"CLK Q (0.3"), (b"IOPATH CLK", b"IOPATH DDD"),
                         (b"posedge D", b"negedge D"), (b"END-SDF", b"BAD-SDF"),
                         (b"1.5 (MET)", b"1.5 malformed"), (b"Found 0 partially", b"Found 1 partially"),
                         (b"Found 0 unannotated drivers.", b"Found 1 unannotated drivers.\n u/Q"),
                         (b"START_R2R", b"Pin X (VIOLATED)\nSTART_R2R"), (b"0.1 (MET)", b"-0.1 (MET)"),
                         (b"ENDPOINTS max 1.5", b"ENDPOINTS max 19.5"),
                         (b"REGISTERS max u/D 1.5", b"REGISTERS max u/D 99.9"),
                         (b"REGISTERS min u/D 0.1", b"REGISTERS min u/D 0.0"),
                         (b"GROUPS max 1", b"GROUPS max 2"), (b"group clk", b"group ghost"),
                         (b"u/D (sky130_fd_sc_hd__dfxtp_1)", b"u/D (sky130_fd_sc_hd__inv_2)"),
                         (b"min_delay/hold", b"max_delay/setup"),
                         (b"2.0 2.1 0.1", b"2.0 2.2 0.1"),
                         (b"OpenSTA 3.2.0", b"OpenSTA 3.4.0"),
                         (b"START_R2R", b"Error 123: bad clock\nSTART_R2R"),
                         (b"START_R2R", b"  Warning 239: unknown\nSTART_R2R"),
                         (b"START_R2R", b"X 16 8 -8\nSTART_R2R"),
                         (b"START_R2R", b"Warning 1: clock missing\nSTART_R2R")):
            changed = log.replace(old, new, 1)
            self.assertNotEqual(log, changed)
            path.write_bytes(changed)
            record["log_sha256"] = timing.sha(changed)
            (self.out / "timing.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
            with self.subTest(edit=new), self.assertRaises(ValueError):
                self.verify()
        self.tool.assert_called_once()

    def test_register_path_and_endpoint_selection_can_differ(self):
        self.run_live()
        line = (self.out / "opensta.log").read_text().split(".tcl\n", 1)[1].split("END-STA", 1)[0]
        _, _, metrics, views, _ = timing.prepare(self.archive, self.sha, IMAGE)
        corner = min(views)
        key = f"timing__setup_r2r__ws__corner:{corner}"

        def replay(block):
            return timing.report(block, corner, metrics, set(), "3.2.0", "clk", timing.timing_pins(views[corner]))

        metrics[key] = 2.5
        different = line.replace("ENDPOINTS max 1.5", "ENDPOINTS max 2.5")
        self.assertEqual(replay(different)["register_paths_ns"]["setup"], 1.5)
        with self.assertRaisesRegex(ValueError, "Register setup differs"):
            replay(line)
        metrics[key] = 1.500012
        self.assertAlmostEqual(replay(line)["endpoint_register_delta_ns"]["setup"], -0.000012)
        metrics[key] = 1.500021
        with self.assertRaisesRegex(ValueError, "Register setup differs"):
            replay(line)
        absent = line.replace("ENDPOINTS max 1.5", "ENDPOINTS max none")
        with self.assertRaisesRegex(ValueError, "Register setup differs"):
            replay(absent)
        metrics[key] = None
        self.assertIsNone(replay(absent)["endpoint_register_ns"]["setup"])
        missing = absent.split("GROUPS max")[0] + "GROUPS max 0\nNo paths found.\nENDPOINTS min" \
            + absent.split("ENDPOINTS min")[1]
        with self.assertRaisesRegex(ValueError, "Missing register setup group"):
            replay(missing)
        # A design without register-to-register paths has neither group.
        metrics[f"timing__hold_r2r__ws__corner:{corner}"] = None
        empty = missing.split("ENDPOINTS min")[0] + "ENDPOINTS min none\nGROUPS min 0\nNo paths found.\nEND_R2R\n"
        self.assertEqual(replay(empty)["register_paths_ns"], {"setup": None, "hold": None})
        metrics[key] = 1.5
        with self.assertRaisesRegex(ValueError, "Missing register"):
            replay(missing.replace("ENDPOINTS max none", "ENDPOINTS max 1.5"))
        with self.assertRaises(ValueError):
            replay(line.split("START_R2R")[0] + "START_R2R\nNo paths found.\nNo paths found.\nEND_R2R\n")

    def test_slow_clocks_and_separate_recovery_paths_keep_the_worst_group(self):
        self.run_live()
        line = (self.out / "opensta.log").read_text().split(".tcl\n", 1)[1].split("END-STA", 1)[0]
        _, _, metrics, views, _ = timing.prepare(self.archive, self.sha, IMAGE)
        corner = min(views)
        pins = timing.timing_pins(views[corner])
        pins["f/RESET_B", "RECOVERY"] = "reset_cell"
        # A 10 MHz layout has more precision than report_worst_slack prints.
        metrics[f"timing__setup__ws__corner:{corner}"] = 79.20024327207604
        metrics[f"timing__setup_r2r__ws__corner:{corner}"] = 98.898109
        line = line.replace("max 1.500000000", "max 79.20024327207604")
        line = line.split("ENDPOINTS max")[0] + (
            "ENDPOINTS max 98.898109\nGROUPS max 2\n"
            "REGISTERS max f/RESET_B 98.898109\nREGISTERS max u/D 99.066185\n"
            "max_delay/setup group clk\nRequired Actual\nEndpoint Delay Delay Slack\n---\n"
            "u/D (sky130_fd_sc_hd__dfxtp_1) 99.869377136 0.803190947 99.066184998 (MET)\n"
            "max_delay/setup group asynchronous\nRequired Actual\nEndpoint Delay Delay Slack\n---\n"
            "f/RESET_B (reset_cell) 100.078247070 1.180141926 98.898109436 (MET)\nENDPOINTS min"
        ) + line.split("ENDPOINTS min")[1]

        def replay(block):
            return timing.report(block, corner, metrics, set(), "3.2.0", "clk", pins)

        result = replay(line)
        self.assertEqual(result["register_paths_ns"]["setup"], 98.898109436)
        self.assertEqual(result["register_groups"]["setup"]["asynchronous"]["pin"], "f/RESET_B")
        for old, new in (("asynchronous", "clk"), ("f/RESET_B", "f/OTHER"), ("98.8981094", "99.8981094"),
                         ("79.20024327207604", "79.200241089")):
            with self.subTest(edit=new), self.assertRaises(ValueError):
                replay(line.replace(old, new))

    def test_pair_only_checks_present_on_edge_triggered_registers(self):
        groups = {"setup": {"asynchronous": {"pin": "u/RESET_B"}}, "hold": {}}
        pins = {("u/RESET_B", "RECOVERY"): "sky130_fd_sc_hd__dfrtp_1"}
        timing.paired_groups(groups, "clk", pins, "slow")
        pins["u/RESET_B", "REMOVAL"] = "sky130_fd_sc_hd__dfrtp_1"
        with self.assertRaisesRegex(ValueError, "Missing register hold group asynchronous"):
            timing.paired_groups(groups, "clk", pins, "slow")
        pins["v/D", "SETUP"] = "sky130_fd_sc_hd__dlxtp_1"
        timing.paired_groups(groups, "clk", pins, "slow")
        groups = {"setup": {}, "hold": {"clk": {"pin": "u/D"}}}
        pins = {("u/D", check): "sg13g2_dfrbpq_1" for check in ("HOLD", "SETUP")}
        with self.assertRaisesRegex(ValueError, "Missing register setup group clk"):
            timing.paired_groups(groups, "clk", pins, "slow")
        groups["setup"]["clk"] = {"pin": "w/D"}
        timing.paired_groups(groups, "clk", pins, "slow")

    def test_only_disconnected_constant_outputs_can_be_unannotated(self):
        cells = {"u": "sky130_fd_sc_hd__conb_1", "v": "sky130_fd_sc_hd__buf_1"}
        candidates = timing.unused_ties(cells, {"u": {"HI": "net"}, "v": {"X": "q"}})
        self.assertEqual(candidates, {"u/LO"})
        self.assertEqual(timing.unloaded_pins(b"(INTERCONNECT u.LO v.A (1:1:1))", candidates), set())

    def test_unloaded_driver_exception_keeps_loaded_pins_in_scope(self):
        sdf = (b"\n (CELL\n  (INSTANCE)\n    (INTERCONNECT clk u.CLK (0.2:0.2:0.2))\n"
               b"    (INTERCONNECT u.Q z (0.2:0.2:0.2))\n (CELL\n  (INSTANCE u)\n"
               b"    (IOPATH CLK Q (0.2:0.2:0.2))\n    (IOPATH CLK Q_N (0.2:0.2:0.2))\n")
        self.assertEqual(timing.unloaded_pins(sdf, {"clk", "spare"}), {"u/Q_N", "spare"})

    def test_tool_error_cannot_be_a_timing_match(self):
        for status, err in ((None, b""), (1, b""), (0, b"diagnostic")):
            self.tool.side_effect = None
            self.tool.return_value = (status, b"", err)
            message = io.StringIO()
            args = [str(self.archive), "--sha256", self.sha, "--expect-image", IMAGE, "--out", str(self.out)]
            with contextlib.redirect_stderr(message):
                self.assertEqual(timing.main(args), 1)
            self.assertIn("Timing replay failed", message.getvalue())
            self.assertFalse(self.out.exists())
