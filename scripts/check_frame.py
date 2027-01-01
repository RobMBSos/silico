#!/usr/bin/env python3
"""Rejudge frame_guard from port traces in Icarus and Verilator, independently of Studio."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import deque
from pathlib import Path

if sys.version_info < (3, 11):
    sys.exit("Use Python 3.11 or newer for the frame check.")

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "examples/rtl/frame_guard"
DESIGNS = {"fault": "frame_guard_wrong.v", "corrected": "frame_guard.v"}
ENGINES = {
    "icarus": "iverilog -g2012 -s frame_trace -o /tmp/frame frame_trace.v design.v && vvp -N /tmp/frame",
    "verilator": ("verilator --binary --timing -j 2 --top-module frame_trace --Mdir /tmp/frame "
                  "frame_trace.v design.v && /tmp/frame/Vframe_trace"),
}
VERSIONS = {
    "icarus": ("iverilog -V", r"Icarus Verilog version [^\n]+"),
    "verilator": ("verilator --version", r"Verilator [0-9][^\n]+"),
}
EXPECTED = dict(clocks=133377, frames=65848, delivered=281, rejected=65566, erased=1, stalls=21,
                output_stalls=25, input_blocked_by_output=10, idle_inside_frame=18)
RESET_N, VALID, READY, LAST = 0x800, 0x400, 0x200, 0x100
IDLE = RESET_N | READY


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(payload):
    """CRC-8 by the eight basis vectors for a byte. Check against '123456789' below."""
    basis = (0x07, 0x0E, 0x1C, 0x38, 0x70, 0xE0, 0xC7, 0x89)
    crc = 0
    for byte in payload:
        bits, crc = byte ^ crc, 0
        for i, mask in enumerate(basis):
            if bits & (1 << i):
                crc ^= mask
    return crc


def packet(data, check=None, ready=True):
    flags = RESET_N | VALID | (READY if ready else 0)
    return [*(flags | b for b in data), flags | LAST | (checksum(data) if check is None else check)]


def handshake_cases():
    """Keep these short cases separate so they can be run on deliberately broken designs."""
    data = list(b"123456789")
    # Neither a high last flag nor the byte is meaningful when valid is low.
    idle = [RESET_N | LAST | 0xA5, RESET_N | 0x5A]
    words = [0]
    for word in packet(data):
        words.extend([word, idle[0] | READY, idle[1] | READY])
    words.extend([IDLE] * 12)
    # Hold the first two frames in the queue. The third cannot fit until some bytes leave.
    words.extend(packet(data, ready=False) + idle * 2 + packet([0x42], ready=False) + idle)
    words.extend(packet(range(0x31, 0x3B), ready=False) + [IDLE] * 24)
    # A zero remainder inside a frame is not its end.
    words.extend(packet([0x55, checksum([0x55]), 0x66]) + [IDLE] * 5)
    # Reset during discard, then exercise all nonzero CRC syndromes of a multi-byte frame.
    words.extend(packet(range(20))[:-1] + [0] + packet([0x42]) + [IDLE] * 3)
    payload = [0xDE, 0xAD, 0x42]
    correct = checksum(payload)
    for error in range(1, 256):
        words.extend(packet(payload, correct ^ error))
    # Once saturated the counter must stay at 255, even across a good frame.
    words.extend(packet(payload, correct ^ 1) + packet(payload) + packet(payload, correct ^ 2) + [IDLE] * 5)
    return words


def stimulus(case):
    """Same first seven cycles in both runs. A bad frame must never leak into a good one."""
    require(checksum(b"123456789") == 0xF4, "CRC check value differs")
    bad = [0xDE, 0xAD]
    words = [0, IDLE, *packet(bad, checksum(bad) ^ 1), *packet([0x42]), IDLE, IDLE, IDLE]
    if case == "corrected":
        words.append(0)
        # Exhaust the one-byte payload and transmitted checksum independently.
        for byte in range(256):
            for check in range(256):
                words.extend(packet([byte], check))
            # A fresh drop count for every row of the sweep, after draining the last byte.
            words.extend([IDLE, 0])
        words.extend([IDLE] * 16)
        # Payload length boundaries, starvation, full buffer and backpressure.
        words.append(0)
        for size in range(22):
            data = [(size * 73 + i * 19) & 255 for i in range(size)]
            words.extend(packet(data, ready=False))
            words.extend(packet(data, checksum(data) ^ 0x80))
        words.extend([IDLE] * 20)
        # A reset with a partially delivered frame and one with an open frame.
        words.extend([*packet(list(range(16)), ready=False), IDLE, 0])
        words.extend([*packet([0xFE, 0xED])[:-1], 0, *packet(b"123456789"), *([IDLE] * 18)])
        words.extend(handshake_cases())
    return words


def stimulus_text(words):
    return "".join(f"{word:03x}\n" for word in words)


def audit(words, trace):
    """Reconstruct transfers and check all valid bytes *before* each active clock edge."""
    rows = iter(trace.splitlines())
    waiting, payload = deque(), []
    frames = delivered = erased = rejected = stalls = dropped = clocks = 0
    held = blocked = gaps = 0
    discarding = False
    for word in words:
        if not word & RESET_N:
            erased += sum(bool(b & LAST) for b in waiting)
            waiting.clear()
            payload.clear()
            dropped = 0
            discarding = False
        for retry in range(32):
            line = next(rows, "")
            clocks += 1
            require(re.fullmatch(r"[0-7][0-9a-f]{4}", line), f"Missing or unknown bits at clock {clocks}")
            state = int(line, 16)
            require(state >> 11 == dropped, f"Wrong drop count at clock {clocks}")
            if not word & RESET_N:
                require(state == 0x400, f"Reset outputs differ at clock {clocks}")
            require(bool(state & 0x200) == bool(waiting), f"Wrong valid flag at clock {clocks}")
            # All but the latest payload byte occupy buffer slots. The latest is held at the input.
            full = not discarding and bool(payload) and len(waiting) + len(payload) - 1 >= 16
            require(bool(state & 0x400) != full, f"Wrong input readiness at clock {clocks}")
            actual = state & 0x1FF
            expected = waiting[0] if waiting else 0
            require(actual == expected, f"Clock {clocks} expected {expected:03x}, observed {actual:03x}")
            if full and not waiting:
                discarding = True
            if full and waiting and word & VALID:
                blocked += 1
            if waiting and (word & READY or retry >= 4):
                delivered += bool(waiting.popleft() & LAST)
            elif waiting:
                held += 1
            if not word & VALID:
                gaps += bool(payload)
                break
            if not state & 0x400:
                stalls += 1
                continue
            if not word & LAST:
                payload.append(word & 255)
                break
            frames += 1
            if 1 <= len(payload) <= 16 and checksum(payload) == word & 255:
                waiting.extend(payload)
                waiting[-1] |= LAST
                require(len(waiting) <= 16, f"Accepted more than 16 bytes at clock {clocks}")
            else:
                rejected += 1
                dropped = min(255, dropped + 1)
            payload.clear()
            discarding = False
            break
        else:
            raise ValueError("Input never accepted")
    require(next(rows, None) is None and not waiting and not payload, "Incomplete or trailing trace")
    require(frames == delivered + rejected + erased, "Missing frame outcome")
    return dict(clocks=clocks, frames=frames, delivered=delivered, rejected=rejected, erased=erased, stalls=stalls,
                output_stalls=held, input_blocked_by_output=blocked, idle_inside_frame=gaps)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_control(words, trace):
    """Only the specific leaked byte demonstrates the shipped rollback fault."""
    require(len(trace.splitlines()) == len(words) and re.fullmatch(r"(?:[0-7][0-9a-f]{4}\n)+", trace),
            "Incomplete control trace")
    try:
        audit(words, trace)
    except ValueError as error:
        require(str(error) == "Clock 8 expected 142, observed 0de", f"Unexpected control failure. {error}")
        require(trace.splitlines()[7:] == ["00ede", "00f42", "00c00"], "Unexpected fault sequence")
        return dict(fault_detected=True, first_difference=str(error))
    raise ValueError("The faulty design escaped the port check")


def log_version(text, engine, case, image):
    """Keep process status and tool identity separate from the outcome of the port check."""
    finish = (r"^frame_trace\.v:\d+: \$finish called at \d+ \(1ps\)$" if engine == "icarus" else
              r"^- frame_trace\.v:\d+: Verilog \$finish$")
    require(text.startswith(f"Frame trace {case} {engine} {image}\n")
            and text.endswith("\nFrame trace exit=0\n")
            and text.count("Frame trace exit=") == 1
            and len(re.findall(finish, text, re.M)) == 1
            and not re.search(r"^\s*%?(?:error|fatal)\b", text, re.I | re.M),
            f"Missing or failed {case} {engine} run")
    versions = re.findall("^" + VERSIONS[engine][1] + "$", text, re.M)
    require(len(versions) == 1, f"Missing or repeated {engine} version")
    return versions[0]


def check(out, image):
    """Read the recorded pins again, without running a program from the evidence folder."""
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image), "Invalid image ID")
    files = [SOURCES / name for name in (*DESIGNS.values(), "frame_trace.v")] + [Path(__file__).resolve()]
    result = dict(image_id=image, versions={}, sources={p.name: sha(p) for p in files}, cases={})
    for case, name in DESIGNS.items():
        words = stimulus(case)
        hashes = {}
        for engine in ENGINES:
            folder = out / case / engine
            for filename in ("trace.hex", "stimulus.hex", "design.v", "frame_trace.v", "log.txt"):
                p = folder / filename
                require(p.resolve() == p and p.is_file() and 0 < p.stat().st_size <= 8_000_000,
                        f"Missing, linked or oversized {filename}")
            require(sha(folder / "design.v") == result["sources"][name]
                    and sha(folder / "frame_trace.v") == result["sources"]["frame_trace.v"]
                    and (folder / "stimulus.hex").read_bytes() == stimulus_text(words).encode(), "Changed trace inputs")
            version = log_version((folder / "log.txt").read_text(), engine, case, image)
            require(result["versions"].setdefault(engine, version) == version, f"Changed {engine} version")
            hashes[engine] = dict(trace=sha(folder / "trace.hex"), log=sha(folder / "log.txt"))
        require(hashes["icarus"]["trace"] == hashes["verilator"]["trace"], f"Different {case} port traces")
        trace = (out / case / "icarus/trace.hex").read_bytes().decode("ascii")
        if case == "fault":
            outcome = check_control(words, trace)
        else:
            outcome = audit(words, trace)
            require(outcome == EXPECTED and len(trace) == 6 * outcome["clocks"], "Different stimulus coverage")
        result["cases"][case] = dict(outcome=outcome, hashes=hashes)
    return result


def run(out, expected_image=None):
    sys.path.insert(0, str(ROOT))
    from harness import cli

    image = cli.image_id(cli.IMAGE)
    require(expected_image is None or expected_image == image, "Unexpected local image ID")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for case, name in DESIGNS.items():
        for engine, command in ENGINES.items():
            folder = out / case / engine
            folder.mkdir(mode=0o700, parents=True)
            (folder / "design.v").write_bytes((SOURCES / name).read_bytes())
            (folder / "frame_trace.v").write_bytes((SOURCES / "frame_trace.v").read_bytes())
            (folder / "stimulus.hex").write_text(stimulus_text(stimulus(case)), encoding="ascii")
            with (folder / "log.txt").open("xb") as log:
                log.write(f"Frame trace {case} {engine} {image}\n".encode())
                log.flush()
                code = subprocess.run(
                    ["docker", "run", "--rm", "--pull=never", "--network", "none", *cli.run_as(),
                     "--cpus=2", "--memory=4g", "-v", f"{folder}:/out", "-w", "/out", "--entrypoint", "/bin/bash",
                     image, "-lc", "set -eu\n" + VERSIONS[engine][0] + "\n" + command],
                    stdout=log, stderr=subprocess.STDOUT, timeout=300,
                ).returncode
                log.write(f"\nFrame trace exit={code}\n".encode())
            require(code == 0, f"{case} {engine} exited {code}. See {folder / 'log.txt'}")
    report = check(out, image)
    (out / "report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def verify(out, expected_image=None):
    path = out / "report.json"
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 100_000, "Missing or invalid frame report")
    saved = path.read_bytes()
    image = json.loads(saved)["image_id"]
    require(expected_image is None or expected_image == image, "Unexpected recorded image ID")
    report = check(out, image)
    require(saved == (json.dumps(report, indent=2, sort_keys=True) + "\n").encode(), "Changed frame report")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="new directory for both simulators and both designs")
    mode.add_argument("--verify", type=Path, help="read and rejudge existing traces without Docker")
    parser.add_argument("--expect-image", help="require this independently supplied sha256:… image ID")
    args = parser.parse_args()
    try:
        data = run(args.out.resolve(), args.expect_image) if args.out else verify(args.verify.resolve(), args.expect_image)
    except (OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError) as error:
        sys.exit(f"Frame check failed. {error}")
    print("Matching Icarus and Verilator port traces")
    for case, values in data["cases"].items():
        print(case, json.dumps(values["outcome"], sort_keys=True))


if __name__ == "__main__":
    main()
