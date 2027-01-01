"""The opt-in replay must accept only the recorded transcript, from the approved local image."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from harness import die, shuttle

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/replay_handoff.py"
spec = importlib.util.spec_from_file_location("replay_handoff", SCRIPT)
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)

IMAGE = "sha256:" + "a" * 64
TOP = "tt_um_silico_demo"
BENCH_ID = hashlib.sha256(b"example pin replay bench").hexdigest()[:16]
SAID = (f"VEC 00 01 02 03 04\nWRAPPER PASS key={BENCH_ID} checks=4000 known=4000 moved=1\n"
        "/out/tb.v:9: $finish called\n").encode()
PLATFORM = ("WARNING: The requested image's platform (linux/amd64) does not match the detected host platform"
            " (linux/arm64/v8) and no specific platform was requested\n")  # fmt: skip
SWAP = ("WARNING: Your kernel does not support swap limit capabilities or the cgroup is not mounted."
        " Memory limited without swap.\n")  # fmt: skip
RUN = ["context", "image", "run"]
FAILED = ("MISMATCH at 7: pads 01, design 02\n" * 5
          + "WRAPPER FAIL errors=9 checks=4000 known=4000 moved=1\n/out/tb.v:9: $finish called\n")  # fmt: skip
# Stands in for Docker: it records each call, and its run answers as the test asks.
DOCKER = """#!{python} -IBS
import json, os, sys, tarfile, time
args, folder = sys.argv[1:], {folder!r}
call = dict(args=args)
if args[0] == "run":
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as tar:
        call["files"] = {{m.name: [m.isreg(), m.mode, tar.extractfile(m).read().decode()] for m in tar}}
with open(folder + "/calls", "a") as log:
    log.write(json.dumps(call) + "\\n")
answer = json.load(open(folder + "/answer"))
if args[0] == "run":
    for stream in (sys.stderr, sys.stdout) if answer["err_first"] else (sys.stdout, sys.stderr):
        stream.write(answer["err" if stream is sys.stderr else "out"]); stream.flush()
    time.sleep(answer["sleep"])
    sys.exit(answer["status"])
print(answer["host"] if args[0] == "context" else answer["image"])
"""


@unittest.skipIf(os.name == "nt", "the stand-in for Docker needs a POSIX shebang")
class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "private-folder.zip"
        fake = self.folder / "bin/docker"
        fake.parent.mkdir()
        fake.write_text(DOCKER.format(python=sys.executable, folder=str(self.folder)))
        fake.chmod(0o755)
        self.enterContext(patch.dict(os.environ, {"PATH": str(fake.parent)}))
        self.facts = {"kind": "shuttle", "task": "demo", "top": TOP, "process": "sky130A", "image_id": IMAGE}

    def package(self, files=None, drop=()):
        """A small package. The static check has its own tests, so these replace its verdict."""
        die = self.facts["kind"] == "die"
        base = "reports/chip/final" if die else "reports/final"
        made = {
            "design/demo.v": b"module demo; endmodule\n", "design/sub/$(id).vh": b"// part\n",
            "reports/tb.v": b"module tb; endmodule\n", "reports/tb.txt": SAID, "reports/routed.txt": SAID,
            f"{base}/nl/{self.facts['top']}.nl.v": b"module routed; endmodule\n",
            "reports/log.txt": b"not staged\n",
        }  # fmt: skip
        made |= ({"reports/pads.v": b"module pads; endmodule\n"} if die else {}) | (files or {})
        with zipfile.ZipFile(self.path, "w") as archive:
            for name, data in made.items():
                if name not in drop:
                    archive.writestr(name, data)

    def run_main(self, static=True, image=IMAGE, **answer):
        """Run the command. Returns its status, its result and the calls to Docker."""
        answer = {"out": SAID.decode(), "err": "", "err_first": True, "sleep": 0, "status": 0, "image": image,
                  "host": "unix:///var/run/docker.sock"} | answer  # fmt: skip
        (self.folder / "answer").write_text(json.dumps(answer))
        (self.folder / "calls").write_text("")
        mark = hashlib.sha256(self.path.read_bytes()).hexdigest()

        def check(path, expected):
            self.assertNotEqual(Path(path), self.path)  # the private copy is checked, and then used
            self.assertEqual(hashlib.sha256(Path(path).read_bytes()).hexdigest(), expected)
            return self.facts | {"sha256": expected}

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with patch.object(replay.checker, "check", check) if static else contextlib.nullcontext():
                code = replay.main([str(self.path), "--sha256", mark, "--expect-image", image, "--json"])
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(str(self.folder), out.getvalue())
        calls = [json.loads(line) for line in (self.folder / "calls").read_text().splitlines()]
        return code, json.loads(out.getvalue()), calls

    def refused(self, message, commands, outcome="refused", **options):
        code, found, calls = self.run_main(**options)
        self.assertEqual((code, found["ok"], set(found)),
                         (1, False, {"ok", "status", "error", "expected_sha256", "expected_image_id"}), found)
        self.assertEqual(found["expected_sha256"], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(found["expected_image_id"], options.get("image", IMAGE))
        self.assertEqual(found["status"], outcome, found)
        self.assertIn(message, found["error"])
        self.assertEqual([call["args"][0] for call in calls], commands)
        return calls

    def test_the_report_distinguishes_compared_output_bits_from_scheduled_clocks(self):
        example = dict(clocks=100, compared_output_bits=dict(total=887), detected=["a", "b", "c", "d", "e", "f", "g"])
        found = dict(task="popcount32", top=TOP, process="sky130A", image_id=IMAGE, sha256="a" * 64,
                     routed_clocks=4000, example=example, docker_warnings=0, limits=[])
        text = replay.report(found)
        self.assertIn("887 output bit samples over 100 clocks", text)
        self.assertIn("7 deliberate faults", text)

    def test_same_transcript_passes(self):
        for kind, process, top in (("shuttle", "sky130A", TOP), ("shuttle", "ihp-sg13g2", TOP),
                                   ("shuttle", "gf180mcuD", TOP), ("die", "gf180mcuD", "chip_top")):  # fmt: skip
            with self.subTest(kind=kind, process=process):
                self.facts |= {"kind": kind, "process": process, "top": top}
                self.package()
                code, found, calls = self.run_main()
                self.assertEqual((code, found["ok"], found["routed_clocks"], found["function_checked"]), (0, True, 4000, False))
                self.assertEqual((found["status"], found["docker_warnings"]), ("pass", 0))
                self.assertEqual([call["args"][0] for call in calls], ["context", "image", "run"])
                args, files = calls[-1]["args"], calls[-1]["files"]
                netlist = f"/out/{'chip/' if kind == 'die' else ''}final/nl/{top}.nl.v"
                wanted = ["/tmp/switches.v", netlist, *shuttle.models(process)]
                if kind == "die":
                    wanted = ["/tmp/switches.v", "/out/pads.v", netlist, *die.MODELS]
                    self.assertIn("/out/tb.v /task/design/*.v " + " ".join(wanted[:1]), die.ROUTED)
                    self.assertIn(" ".join(wanted[1:]), die.ROUTED)
                self.assertEqual(args[args.index("replay") + 1:], wanted)
                staged = {"task/design/demo.v", "task/design/sub/$(id).vh", "out/tb.v", netlist[1:], "tmp/switches.v"}
                self.assertEqual(set(files), staged | ({"out/pads.v"} if kind == "die" else set()))
                self.assertTrue(all(plain and mode == 0o444 for plain, mode, _ in files.values()))
                build = die.ROUTED if kind == "die" else shuttle.ROUTED
                for line in files["tmp/switches.v"][2].splitlines():
                    self.assertIn(f"'{line}'", build)

    def test_container_is_closed(self):
        self.package()
        args = self.run_main()[2][-1]["args"]
        for part in ("--pull=never", "--read-only", "--memory=4g", "--cpus=2", "--rm"):
            self.assertIn(part, args)
        for option, value in (("--network", "none"), ("--workdir", "/tmp"), ("--cap-drop", "ALL")):
            self.assertEqual(args[args.index(option) + 1], value)
        self.assertFalse([a for a in args if a in ("-v", "-e", "-p", "--privileged") or a.startswith(("--volume", "--mount", "--env", "--publish"))])
        self.assertIn(IMAGE, args)
        self.assertEqual(args[args.index("-c") + 1], replay.SCRIPT)
        self.assertLess(replay.SCRIPT.index("source /etc/profile >"), replay.SCRIPT.index("tar -xf"))
        self.assertNotIn("$(id)", " ".join(args))

    def test_known_docker_warnings_do_not_change_the_result(self):
        self.package()
        for warning, count in ((PLATFORM, 1), (SWAP, 1), (PLATFORM + SWAP, 2), (PLATFORM.replace("\n", "\r\n"), 1)):
            for first in (True, False):
                with self.subTest(warning=warning, first=first):
                    code, found, _ = self.run_main(err=warning, err_first=first)
                    self.assertEqual((code, found["status"], found["docker_warnings"]), (0, "pass", count))
                    self.assertNotIn("platform (", json.dumps(found))
        # The warning explains nothing about the simulator, so every difference still counts.
        self.refused("differs", RUN, "mismatch", err=PLATFORM, out=SAID.decode()[:-1])
        self.refused("differs", RUN, "mismatch", err=PLATFORM, out=PLATFORM + SAID.decode())
        self.refused("bench reported a failure", RUN, "mismatch", err=PLATFORM, out=FAILED)

    def test_other_docker_messages_are_refused(self):
        self.package()
        dropped = "WARNING: Your kernel does not support memory limit capabilities or the cgroup is not mounted. Limitation discarded.\n"
        for text in ("warning\n", dropped, PLATFORM + "ERROR: simulator\n", PLATFORM[:-1] + " MISMATCH\n", " " + PLATFORM,
                     f"{self.folder}/secret\n"):  # fmt: skip
            with self.subTest(text=text):
                self.refused("unexpected message", RUN, "tool_error", err=text)
        self.refused("bench reported a failure", RUN, "mismatch", err="warning\n", out=FAILED)

    def test_other_output_is_a_mismatch(self):
        self.package()
        said = SAID.decode()
        for out in (said.replace("02 03", "02 07"), "", said[:-1], said + "\n", said.replace("\n", "\r\n"),
                    "ERROR: a diagnostic\n" + said, said + "x" * 1000):  # fmt: skip
            with self.subTest(out=out[:40]):
                self.refused("transcript differs", RUN, "mismatch", out=out)
        self.assertGreater(len(FAILED), len(said))  # this once read as "printed more"
        for out in (FAILED, said + FAILED, "WRAPPER FAIL errors=0 checks=4000 known=9 moved=1\n"):
            with self.subTest(out=out[:40]):
                self.refused("bench reported a failure", RUN, "mismatch", out=out)
        self.refused("bench reported a failure", [*RUN, "kill"], "mismatch", out=FAILED, status=23)

    def test_floods_are_cut_short(self):
        self.package()
        flood, killed = "x" * 3_000_000, [*RUN, "kill"]
        for first in (True, False):  # either stream alone would fill its pipe
            with self.subTest(first=first):
                self.refused("much more", killed, "mismatch", out=flood, err=PLATFORM * 200, err_first=first, sleep=60)
                self.refused("did not finish", killed, "tool_error", err=flood, err_first=first, sleep=60)
        self.refused("bench reported a failure", killed, "mismatch", out=FAILED + flood, sleep=60)
        code = "import sys; [s.write('x' * 3_000_000) for s in (sys.stderr, sys.stdout)]"
        _, out, err = replay.run([sys.executable, "-ISc", code], (1000, 2000), 30)
        self.assertLessEqual((len(out), len(err)), (1001, 2001))
        self.assertIn(True, (len(out) == 1001, len(err) == 2001))
        with patch.object(replay, "CLIENT_BYTES", 5):
            self.refused("not running on this computer", ["context"], "unavailable")

    def test_large_transcripts_pass(self):
        said = b"VEC 00\n" * 140_000 + SAID
        self.package({"reports/tb.txt": said, "reports/routed.txt": said})
        for first in (True, False):
            code, found, _ = self.run_main(out=said.decode(), err=PLATFORM * 300, err_first=first)
            self.assertEqual((code, found["status"], found["docker_warnings"]), (0, "pass", 300))

    def test_failed_runs_are_named(self):
        self.package()
        for status, name, message in (
            (19, "tool_error", "environment"), (20, "tool_error", "unpack"), (21, "compile_failed", "compile"),
            (22, "compile_failed", "warning"), (23, "simulator_error", "simulator stopped"),
            (125, "unavailable", "start the container"), (127, "unavailable", "start the container"),
            (1, "tool_error", "did not finish"), (137, "tool_error", "did not finish"),
        ):  # fmt: skip
            with self.subTest(status=status):
                # Even the right transcript does not count, and Docker's own words are not repeated.
                self.refused(message, [*RUN, "kill"], name, status=status, err=f"docker: {self.folder}\n")
        with patch.object(replay, "SECONDS", 2):
            calls = self.refused("timed out", [*RUN, "kill"], "timeout", sleep=60)
        run = calls[-2]["args"]
        self.assertEqual(calls[-1]["args"], ["kill", run[run.index("--name") + 1]])

    def test_an_output_read_error_cannot_approve_a_matching_prefix(self):
        class ShortRead(io.BytesIO):
            def read(self, size):
                if self.tell():
                    raise OSError("pipe")
                return super().read(size)

        with patch.object(replay.subprocess, "Popen") as start:
            process = start.return_value
            process.stdout, process.stderr = ShortRead(SAID), io.BytesIO()
            process.poll.return_value = process.returncode = 0
            with self.assertRaises(replay.Stop) as stopped:
                replay.run(["docker"], (len(SAID), 128), 5)
            self.assertEqual(stopped.exception.status, "tool_error")

    def test_a_timeout_does_not_hide_an_earlier_pin_mismatch(self):
        self.package()
        with patch.object(replay, "run", return_value=(None, b"MISMATCH at 1: pads differ\n", b"")):
            with self.assertRaises(replay.Stop) as stopped:
                replay.simulate(IMAGE, self.path, [], SAID)
        self.assertEqual(stopped.exception.status, "mismatch")

    def test_a_stream_left_open_does_not_hang(self):
        code = "import subprocess, sys; subprocess.Popen([sys.executable, '-ISc', 'import time; time.sleep(4)'])"
        with patch.object(replay, "GRACE", 0.5), self.assertRaises(replay.Stop) as caught:
            replay.run([sys.executable, "-ISc", code], (10, 10), 30)
        self.assertEqual(caught.exception.status, "tool_error")

    @unittest.skipUnless(Path("/bin/bash").exists(), "needs bash")
    def test_script_keeps_the_streams_apart(self):
        """The container's own script, with stand-ins for its tools and with its folders moved here."""
        root = self.folder / "root"
        for name in ("tmp", "etc", "bin"):
            (root / name).mkdir(parents=True)
        (root / "etc/profile").write_text("echo banner; echo banner >&2\n")
        script = replay.SCRIPT
        self.assertIn("vvp -i -N ", script)
        for name in ("/tmp", "/etc/profile", "/out/", "/task/"):
            script = script.replace(name, str(root) + name)

        def tool(name, text):
            (root / "bin" / name).write_text("#!/bin/sh\n" + text)
            (root / "bin" / name).chmod(0o755)

        def go():
            done = subprocess.run(["/bin/bash", "-c", script, "replay"], env={"PATH": str(root / "bin")},
                                  capture_output=True, timeout=30, check=False)  # fmt: skip
            return done.returncode, done.stdout, done.stderr

        tool("tar", "exit 0\n")
        tool("iverilog", "exit 0\n")
        tool("vvp", "echo said; echo diagnostic >&2\n")
        self.assertEqual(go(), (0, b"said\ndiagnostic\n", b""))
        tool("vvp", "echo said; exit 21\n")  # a design can choose the simulator's exit status
        self.assertEqual(go(), (23, b"said\n", b""))
        for text, status in (("echo warning >&2\n", 22), ("echo warning\n", 22), ("echo error >&2; exit 1\n", 21)):
            tool("iverilog", text)
            self.assertEqual(go(), (status, b"", b""))
        tool("tar", "echo broken >&2; exit 2\n")
        self.assertEqual(go(), (20, b"", b"broken\n"))

    def test_only_the_approved_local_image_runs(self):
        self.package()
        self.refused("another image", [], image="sha256:" + "b" * 64)
        with patch.object(replay.subprocess, "Popen", side_effect=FileNotFoundError):
            self.refused("Docker could not be started", [], "unavailable")
        with patch.object(replay, "run", return_value=(None, b"", b"")):
            self.refused("Docker did not answer", [], "unavailable")

    def test_absent_image_and_remote_docker(self):
        self.package()
        self.refused("not running on this computer", ["context"], "unavailable", host="tcp://10.0.0.1:2376")
        with patch.object(replay, "docker", side_effect=["unix:///s", "sha256:" + "c" * 64]):
            self.refused("image is not on this computer", [], "unavailable")

    def test_incomplete_packages_do_not_reach_docker(self):
        netlist = f"reports/final/nl/{TOP}.nl.v"
        for name in ("reports/routed.txt", "reports/tb.v", netlist):
            self.package(drop=(name,))
            self.refused("Missing from the package: " + name, [])
        self.package({"reports/routed.txt": SAID + b"\n"})
        self.refused("recorded transcripts differ", [])
        self.package()
        with patch.object(replay, "STAGED_BYTES", 10):
            self.refused("too large", [])
        self.facts |= {"kind": "die", "process": "gf180mcuD", "top": "chip_top"}
        self.package(drop=("reports/pads.v",))
        self.refused("Missing from the package: reports/pads.v", [])

    def test_static_check_comes_first(self):
        self.package()  # it has no manifest.json
        self.refused("Missing from the package: manifest.json", [], static=False)
        self.path.write_bytes(b"not a package")
        self.refused("not a ZIP file", [], static=False)

    def test_command_line(self):
        self.package()
        base = [sys.executable, "-I", "-B", "-S", str(SCRIPT), str(self.path)]
        mark = ["--sha256", "0" * 64]
        for extra in ([], mark, ["--expect-image", IMAGE], [*mark, "--expect-image", "tools:latest"],
                      ["--sha256", "0", "--expect-image", IMAGE]):  # fmt: skip
            done = subprocess.run([*base, *extra], capture_output=True, text=True, timeout=30)
            self.assertEqual((done.returncode, done.stdout), (2, ""))
            self.assertTrue(done.stderr.startswith("usage: replay_handoff.py"))
            self.assertNotIn(str(self.folder), done.stderr)
        done = subprocess.run([*base, *mark, "--expect-image", IMAGE], capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertEqual(done.stderr, "FAIL  The package does not have the expected SHA-256.\n")


if __name__ == "__main__":
    unittest.main()
