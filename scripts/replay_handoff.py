#!/usr/bin/env python3
"""Simulate the routed cells of your own finished package again, in the local tool image.

    python3 -I -B -S scripts/replay_handoff.py handoff.zip --sha256 HASH --expect-image sha256:ID [--example] [--json]

This runs Verilog from the package, so use it only on a package that you trust. Take both
values from somewhere other than the package. check_handoff.py must accept the package first.
The simulation then runs in a container with no network and no host folder. Nothing from the
package runs on the host, and no image is downloaded. Exit status: 0 when the fresh transcript
is the recorded one, byte for byte, and any requested example check passes, 1 for any other
result, 2 for wrong arguments. With --example a second simulation drives the external pins
of a supported bundled design and checks its function against a separate Python model.

The "status" of the JSON result says which result it was:
    pass             the transcript matches and all requested checks passed
    mismatch         the simulator ran and printed something else
    refused          the package was not accepted, so nothing ran
    unavailable      Docker or the approved image cannot be used here
    compile_failed   the compiler stopped or printed a message
    simulator_error  the simulator stopped with an error and no verdict
    tool_error       another step failed, or Docker printed an unexpected message
    timeout          the replay took too long
"""

import argparse
import importlib.util
import io
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path


def sibling(name):
    """With -I the script's folder is not on the import path. Use only our own files."""
    spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = sibling("check_handoff")
Problem, need = checker.Problem, checker.need

IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
SECONDS = 1800
GRACE = 10  # for the last output of a command that has ended
TRANSCRIPT_BYTES = checker.TRANSCRIPT_BYTES
EXTRA_BYTES = 64 << 10  # read past the recorded length, to find the bench's own verdict
CLIENT_BYTES = 64 << 10  # of Docker's own messages, or of the answer to a short command
STAGED_BYTES = 256 << 20
# After the design, because a file can leave its time scale, net type or macros set.
SWITCHES = b"""\
`resetall
`timescale 1ns/1ps
`default_nettype wire
`undef USE_POWER_PINS
`define FUNCTIONAL
`define UNIT_DELAY #0.01
"""
# Load the pinned tools before unpacking anything. Keep the image's PATH
# banners separate from the compiler and simulator output.
# Only the simulator writes to standard output, with its errors. Docker's own warnings
# arrive on standard error, so they cannot be taken for the simulator's.
# Use the original build paths because Icarus prints the bench's path at $finish.
# The last files come as arguments, so no name from the package is ever part of this text.
SCRIPT = """\
export HOME=/tmp
source /etc/profile > /tmp/profile.log 2>&1 || exit 19
tar -xf - -C / --no-same-owner || exit 20
iverilog -g2012 -gno-specify -s tb -o /tmp/gates.vvp /out/tb.v /task/design/*.v "$@" \\
  > /tmp/compile.txt 2>&1 || exit 21
[ ! -s /tmp/compile.txt ] || exit 22
vvp -i -N /tmp/gates.vvp < /dev/null 2>&1 || exit 23
"""
STEPS = {
    19: ("tool_error", "The image could not load its tool environment."),
    20: ("tool_error", "The container could not unpack the simulation files."),
    21: ("compile_failed", "The routed netlist did not compile."),
    22: ("compile_failed", "The compiler printed a warning, so the replay was not run."),
    23: ("simulator_error", "The simulator stopped with an error."),
    # Docker's own: the daemon refused, or the image has no usable entry point.
    **dict.fromkeys((125, 126, 127), ("unavailable", "Docker could not start the container.")),
}
# The bench's own words for a failure, as harness/die.py reads them.
FAILED = re.compile(rb"^MISMATCH at |WRAPPER FAIL", re.M)
# The only messages of Docker that leave the replay as it was asked for. Others can mean a dropped limit.
HARMLESS = re.compile(
    rb"WARNING: The requested image's platform \([\w./-]+\) does not match the detected host platform \([\w./-]+\)"
    rb" and no specific platform was requested"
    rb"|WARNING: Your kernel does not support swap limit capabilities or the cgroup is not mounted\."
    rb" Memory limited without swap\."
)
LIMITS = (
    "The cells are functional models: no wire delay, cell delay or timing check.",
    "The bench compares with the package's own design, not with a specification.",
    "This is not sign-off or approval to manufacture.",
)


class Stop(Problem):
    """A replay that ended without a pass, for a reason other than the package itself."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def models(kind, process):
    """The kit's functional cell models, by their path in the tool image."""
    cells = checker.LIBRARIES[process]
    first = "sg13g2_udp" if process == "ihp-sg13g2" else "primitives"
    found = [f"/foss/pdks/{process}/libs.ref/{cells}/verilog/{name}.v" for name in (first, cells)]
    if kind == "die":
        found.append("/foss/pdks/gf180mcuD/libs.ref/gf180mcu_fd_io/verilog/gf180mcu_fd_io.v")
    return found


def retain(path, copy):
    """Copy the package to a private folder, so that the bytes checked are the bytes used."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with open(os.open(path, flags), "rb") as source, open(copy, "xb") as target:
        need(stat.S_ISREG(os.fstat(source.fileno()).st_mode), "The package is not a regular file.")
        size = 0
        while chunk := source.read(1 << 20):
            size += len(chunk)
            need(size <= checker.ARCHIVE_BYTES, "The package is too large.")
            target.write(chunk)


def add(tar, place, data):
    item = tarfile.TarInfo(place)
    item.size, item.mode = len(data), 0o444
    tar.addfile(item, io.BytesIO(data))


def stage(copy, target, kind, top):
    """Write the simulation's input as a tar of plain files. Returns the transcript and the files after the design."""
    base = "reports/chip/final" if kind == "die" else "reports/final"
    netlist = f"{base}/nl/{top}.nl.v"
    wanted = ["reports/tb.v", netlist] + (["reports/pads.v"] if kind == "die" else [])
    with open(copy, "rb") as handle, tarfile.open(target, "x", format=tarfile.GNU_FORMAT) as tar:
        package = checker.Package(handle, os.fstat(handle.fileno()).st_size)
        said = package.read("reports/routed.txt", TRANSCRIPT_BYTES)
        need(said and said == package.read("reports/tb.txt", TRANSCRIPT_BYTES), "The two recorded transcripts differ.")
        # The checker refused every name that is absolute, has "..", or is a link.
        places = {name: "task/" + name for name in package.entries if name.startswith("design/")}
        places |= {name: "out/" + name.removeprefix("reports/") for name in wanted}
        need(sum(package.entries[n].file_size for n in places if n in package.entries) <= STAGED_BYTES,
             "The simulation files are too large.")  # fmt: skip

        for name, place in places.items():
            add(tar, place, package.read(name))
        add(tar, "tmp/switches.v", SWITCHES)
    adapter = ["/out/pads.v"] if kind == "die" else []
    return said, ["/tmp/switches.v", *adapter, "/" + places[netlist]]


def stage_example(copy, target, found):
    """Stage a separate pin test without the package's design, bench, adapter or transcript."""
    examples = sibling("pin_examples")
    base = "reports/chip/final" if found["kind"] == "die" else "reports/final"
    with open(copy, "rb") as handle, tarfile.open(target, "x", format=tarfile.GNU_FORMAT) as tar:
        package = checker.Package(handle, os.fstat(handle.fileno()).st_size)
        record = checker.parse(package.read("reports/checks.json", checker.JSON_BYTES), "checks.json")
        try:
            examples.check_example(found, record)
            net = package.read(f"{base}/nl/{found['top']}.nl.v")
            trial = examples.Trial(found["kind"], found["task"], net)
        except ValueError as exc:
            raise Problem(str(exc)) from None
        trial.inputs["tmp/switches.v"] = SWITCHES
        for name, data in trial.inputs.items():
            add(tar, name, data)
    return trial


def run(command, keep, seconds, data=subprocess.DEVNULL):
    """Run a Docker command. Returns its status, or None when it was too slow, and its two streams.

    Both streams are read at once, so neither can block the command. Each is kept up to its
    limit and one byte more. That byte means too much was printed, and the command is ended.
    """
    try:
        process = subprocess.Popen(command, stdin=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    except OSError:
        raise Stop("unavailable", "Docker could not be started.") from None
    kept = [bytearray(), bytearray()]
    failed = threading.Event()

    def drain(stream, got, limit):
        try:
            with stream:
                while len(got) <= limit and (chunk := stream.read(min(1 << 16, limit + 1 - len(got)))):
                    got += chunk
        except (OSError, ValueError):
            # Even a complete-looking transcript needs a clean end of stream.
            failed.set()
        if failed.is_set() or len(got) > limit:
            process.kill()

    streams = (process.stdout, process.stderr)
    readers = [threading.Thread(target=drain, args=each, daemon=True) for each in zip(streams, kept, keep)]
    late = False
    try:
        for reader in readers:
            reader.start()
        process.wait(seconds)
    except subprocess.TimeoutExpired:
        late = True
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    for reader in readers:
        reader.join(GRACE)
    if not late and (failed.is_set() or any(reader.is_alive() for reader in readers)):
        raise Stop("tool_error", "Docker did not finish its output.")
    return None if late else process.returncode, *map(bytes, kept)


def docker(*args):
    """The one-line answer of a local Docker command."""
    status, said, _ = run(["docker", *args], (CLIENT_BYTES, CLIENT_BYTES), 30)
    if status is None:
        raise Stop("unavailable", "Docker did not answer.")
    return said.decode("utf-8", "replace").strip() if status == 0 else ""


def check_image(image):
    """The approved image is already here, on a Docker of this computer."""
    host = docker("context", "inspect", "--format", "{{.Endpoints.docker.Host}}")
    if not host.startswith(("unix://", "npipe://")):
        raise Stop("unavailable", "Docker is not running on this computer.")
    if docker("image", "inspect", "--format", "{{.Id}}", image) != image:
        raise Stop("unavailable", "The approved image is not on this computer.")


def isolated(image, data, files, script, limit):
    """Run the local replay script with bounded streams and no host mounts."""
    name = "silico-replay-" + secrets.token_hex(8)
    folders = [f"--tmpfs=/{n}:rw,nosuid,nodev,noexec,mode=1777,size={size}"
               for n, size in (("task", "300m"), ("out", "300m"), ("tmp", "1g"))]  # fmt: skip
    command = [
        "docker", "run", "--rm", "--interactive", "--pull=never", "--name", name, "--network", "none",
        "--read-only", *folders, "--workdir", "/tmp", "--user", "65534:65534", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--pids-limit", "256", "--memory=4g", "--cpus=2", "--log-driver", "none",
        # The inner limit ends the container even if this script is killed.
        "--entrypoint", "/usr/bin/timeout", image, "-s", "KILL", str(SECONDS + 60), "/bin/bash", "-c", script, "replay", *files,
    ]  # fmt: skip
    status = None
    try:
        status, said, notes = run(command, (limit, CLIENT_BYTES), SECONDS, data)
    finally:
        if status != 0:
            try:  # the container can outlive its client
                docker("kill", name)
            except Problem:
                pass
    return status, said, notes


def simulate(image, archive, files, recorded, *, trial=None):
    """Run one bounded simulation. Check the original transcript or the independent pin trace."""
    script = SCRIPT if trial is None else trial.script
    limit = len(recorded) + EXTRA_BYTES if trial is None else trial.limit
    with open(archive, "rb") as data:
        status, said, notes = isolated(image, data, files, script, limit)
    # A mismatch remains a failure even if the simulator then hangs.
    if trial is None and said != recorded and FAILED.search(said):
        raise Stop("mismatch", "The bench reported a failure in the routed cells.")
    if status is None:
        raise Stop("timeout", "The replay timed out.")
    if len(said) > limit:
        if trial is not None:
            raise Stop("mismatch", "The pin trace exceeded its expected size.")
        raise Stop("mismatch", "The replay printed much more than the recorded transcript.")
    if status != 0:
        raise Stop(*STEPS.get(status, ("tool_error", "The replay did not finish.")))
    lines = [line for line in notes.splitlines() if line.strip()]
    if len(notes) > CLIENT_BYTES or not all(HARMLESS.fullmatch(line) for line in lines):
        raise Stop("tool_error", "Docker printed an unexpected message, so the replay does not count.")
    if trial is not None:
        try:
            return len(lines), trial.validate(said)
        except ValueError as exc:
            raise Stop("mismatch", str(exc)) from None
    if said != recorded:
        raise Stop("mismatch", "The fresh transcript differs from the recorded one.")
    return len(lines)


def replay(path, expected, image, *, example=False):
    """Check the package and replay. A requested pin test is mandatory for a pass."""
    extra = {}
    limits = list(LIMITS)
    with tempfile.TemporaryDirectory(prefix="silico-replay-") as folder:
        copy, archive = Path(folder, "handoff.zip"), Path(folder, "input.tar")
        retain(path, copy)
        found = checker.check(copy, expected)
        need(found["image_id"] == image, "The package was built with another image.")
        said, files = stage(copy, archive, found["kind"], found["top"])
        if example:
            separate = Path(folder, "example.tar")
            trial = stage_example(copy, separate, found)
        check_image(image)
        cells = models(found["kind"], found["process"])
        warnings = simulate(image, archive, files + cells, said)
        if example:
            more, result = simulate(image, separate, [str(trial.clocks), *cells], None, trial=trial)
            warnings += more
            extra["example"] = result
            limits[1] = "The separate model checks only the scheduled inputs and the bundled design's pin plan."
    kept = ("sha256", "kind", "task", "top", "process", "image_id")
    return {
        "ok": True, "status": "pass", **{key: found[key] for key in kept}, "routed_clocks": checker.CLOCKS,
        "docker_warnings": warnings, "function_checked": bool(extra), "limits": limits, **extra,
    }  # fmt: skip


def report(found):
    example = found.get("example")
    checked = []
    if example:
        checked.append(f"The independent model matched {example['compared_output_bits']['total']} output bit samples "
                       f"over {example['clocks']} clocks. "
                       f"The test caught {len(example['detected'])} deliberate faults.")
    return "\n".join([
        f"PASS  routed cells of {found['task']}, {found['top']} on {found['process']} (functional replay only)",
        f"SHA-256 {found['sha256']}, as expected",
        f"Image {found['image_id']}, as expected",
        f"The fresh transcript of {found['routed_clocks']} clocks is the recorded one, byte for byte.",
        *checked,
        *(["Docker printed a known warning, which is not part of the transcript."] if found["docker_warnings"] else []),
        "Limits:", *("  " + line for line in found["limits"]),
    ])  # fmt: skip


class Arguments(argparse.ArgumentParser):
    def error(self, message):  # argparse would repeat the arguments, which can hold a path
        self.exit(2, "usage: replay_handoff.py handoff.zip --sha256 HASH --expect-image sha256:ID [--example] [--json]\n")


def main(argv=None):
    parser = Arguments(prog="replay_handoff.py", description="Simulate the routed cells of your own package again.")
    parser.add_argument("package", metavar="handoff.zip")
    parser.add_argument("--sha256", metavar="HASH", required=True, help="the SHA-256 of the package, received some other way")
    parser.add_argument("--expect-image", metavar="sha256:ID", required=True, help="the ID of the local tool image that you approve")
    parser.add_argument("--example", action="store_true", help="also check a supported bundled design against a separate pin model")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    expected, image = args.sha256.lower(), args.expect_image.lower()
    if not checker.SHA.fullmatch(expected) or not IMAGE.fullmatch(image):
        parser.error("")
    try:
        found = replay(args.package, expected, image, example=args.example)
    except Problem as error:
        found = {"ok": False, "status": getattr(error, "status", "refused"), "error": str(error)}
    except OSError:
        found = {"ok": False, "status": "refused", "error": "The package could not be read or copied."}
    except Exception:  # A traceback could show private paths. Do not assign blame without evidence.
        found = {"ok": False, "status": "refused",
                 "error": "Replay could not read or check this package. Check the ZIP and use Python 3.11 or later."}
    if not found["ok"]:
        # A refusal can occur before either identity has been confirmed.
        found.update(expected_sha256=expected, expected_image_id=image)
    if args.json:
        print(json.dumps(found, indent=2))
    elif found["ok"]:
        print(report(found))
    else:
        print("FAIL  " + found["error"], file=sys.stderr)
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
