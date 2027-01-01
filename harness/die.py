"""Whole-die build: a digital design inside a pad ring, a seal ring and metal fill.

A task's layout is a block. A foundry takes a die: pads with protection, power
and ground pads, a core power ring, a seal ring around the edge and fill on every
layer. This module wraps the current design of a digital task for one wafer.space
GF180MCU slot and runs the LibreLane Chip flow on it in the tool container. The routed
die is then simulated from its pads, on the same testbench as the wrapper.

The slot definitions, the pad ring and the identification cells come from the
wafer.space project template, fetched by scripts/setup-die.sh at a pinned
revision into the ignored runs/deps folder. Nothing of it is bundled here.

The result is a checked die on GF180MCU. It is not a submission: the shuttle's own
precheck, the pad map of your package and the choice of clock are still yours.
"""

import hashlib
import json
import math
import mmap
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

from harness import cli, i18n
from harness.version import VERSION

REPO = "wafer-space/gf180mcu-project-template"
REV = "64d27127cdd64d12468e866a831aa6714f2be50a"
TEMPLATE = cli.RUNS / "deps" / "gf180mcu-project-template"
SETUP = "chip packages install ring"
PDK = "gf180mcuD"
CELLS = "gf180mcu_fd_sc_mcu7t5v0"
PADS = "gf180mcu_fd_io"
DEFAULT_SLOT = "0p5x0p5"
CLOCKS = ("clk", "clock", "clk_i", "i_clk")
# Left alone, the fan-out repair picks delay cells as its buffers: 698 of them in popcount32,
# about 2 ns each at the slow corner, which no clock period makes up for. Hold repair then
# uses ordinary buffers.
LOGO = "gf180mcu_ws_ip__logo"
SLOW_BUFFERS = """

# Written by Silicø: keep delay cells out of the fan-out repair
EXTRA_EXCLUDED_CELLS:
- gf180mcu_fd_sc_mcu7t5v0__dly*
"""
RESETS = {
    "rst": False, "reset": False, "rst_i": False, "i_rst": False,
    "rst_n": True, "rstn": True, "resetn": True, "reset_n": True, "nrst": True,
    "rst_ni": True, "reset_ni": True, "i_rst_n": True, "rst_n_i": True,
}  # fmt: skip
RESERVED = ("chip_top", "chip_core")
CYCLES = 4000  # clocks the wrapper is compared on
PIN_TRANSCRIPT_BYTES = 1 << 20
# Clocks after reset that do not count as activity. A register without a reset can still
# hand on what a design did during the reset.
SETTLE = 8
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# name, metric in LibreLane's metrics.json, what it means
CHECKS = (
    ("Design rules, Magic", "magic__drc_error__count"),
    ("Design rules, KLayout", "klayout__drc_error__count"),
    ("Metal density", "klayout__density_error__count"),
    ("Antenna, routed nets", "route__antenna_violation__count"),
    ("Antenna, KLayout", "klayout__antenna_error__count"),
    ("Layout against schematic", "design__lvs_error__count"),
    ("Illegal overlaps", "magic__illegal_overlap__count"),
    ("Magic and KLayout layouts differ", "design__xor_difference__count"),
    ("Setup violations", "timing__setup_vio__count"),
    ("Hold violations", "timing__hold_vio__count"),
)
NOTES = (
    ("Maximum load warnings", "design__max_cap_violation__count"),
    ("Maximum slew warnings", "design__max_slew_violation__count"),
    ("Maximum fanout warnings", "design__max_fanout_violation__count"),
)
ADVICE = (
    "This GF180MCU layout is for review. Resolve electrical warnings, check external"
    " timing against your board and run the shuttle's own precheck before submission."
)
CLOCK_ERROR = "The die clock must start at the external clk_PAD port. Rebuild the die to include the clock pad delay."
TIMING_ERROR = "A setup or hold report is missing. Check the retained timing steps before rebuilding the die."
CLOCK_NOTE = (
    "Timing includes the clock pad delay at clk_PAD. Input and output delays and loads"
    " come from the template. Check them against the external interface."
)
# Every result carries this. The wrapper simulation compares the design with itself.
SCOPE = (
    "Function: not checked. These results cover the pin wrapper and the physical checks,"
    " not what the design does."
)


def _contents(folder, kind):
    """The Git object name of every file below a folder, except Finder's own .DS_Store files.

    A link, or anything else that is not a regular file, gets an empty name that no file has.
    """
    found = {}
    for at, folders, files in os.walk(folder):
        if at == str(folder):
            for names in (folders, files):
                names[:] = [name for name in names if name != ".git"]
        for name in folders + files:
            path = Path(at, name)
            inside = path.relative_to(folder).as_posix()
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                found[inside] = ""
            elif path.is_file() and name != ".DS_Store":
                data = path.read_bytes()
                found[inside] = hashlib.new(kind, b"blob %d\0" % len(data) + data).hexdigest()
    return found


def pinned(folder, probe, rev, setup, what="chip template"):
    """A fetched third-party folder, checked file by file against its pinned revision.

    `git status` can be told to leave files out: by an ignore rule, by a setting or by a
    flag in the index. A build would still read them. So Git only names the files of the
    revision here, and the folder must hold those bytes and nothing else.
    """
    if not (folder / probe).is_file():
        raise ValueError(f"Not installed: {what}. Run: {setup}")
    found = []
    for words in (("rev-parse", "HEAD"), ("ls-tree", "-r", "-z", "--full-tree", "HEAD")):
        try:
            # The folder's own .git, or Git would answer for a repository around the folder.
            done = subprocess.run(
                ["git", "--no-replace-objects", f"--git-dir={folder / '.git'}", *words],
                capture_output=True, check=False,
            )  # fmt: skip
        except OSError:
            done = None
        if not done or done.returncode:
            raise ValueError(
                f"Git cannot confirm the revision of the {what} in {folder}."
                f" Move it away and run: {setup}"
            )
        found.append(os.fsdecode(done.stdout))
    if found[0].strip() != rev:
        raise ValueError(
            f"The {what} in {folder} is not the pinned revision or has local changes."
            f" Move it away and run: {setup}"
        )
    rows = [row.split("\t", 1) for row in found[1].split("\0") if row]
    wanted = {name: head.split()[2] for head, name in rows}
    there = _contents(folder, "sha256" if len(rev) == 64 else "sha1")
    differ = sorted(n for n in wanted.keys() | there.keys() if n not in there or wanted.get(n) != there[n])
    if differ:
        raise ValueError(
            f"The {what} in {folder} has local changes, first in {differ[0]}."
            f" Move it away and run: {setup}"
        )
    return folder


def template(folder=None):
    """The fetched wafer.space template folder."""
    return pinned(folder or TEMPLATE, "src/slot_defines.svh", REV, SETUP)


def slots(folder):
    """Pad counts and die size of every slot the template defines."""
    text = (folder / "src" / "slot_defines.svh").read_text()
    found = {}
    for block in re.finditer(r"`ifdef SLOT_(\w+)(.*?)`endif", text, re.S):
        name = block[1].lower()
        counts = dict(re.findall(r"`define NUM_(\w+)_PADS (\d+)", block[2]))
        path = folder / "librelane" / "slots" / f"slot_{name}.yaml"
        if not path.is_file():
            continue
        area = re.search(r"^DIE_AREA: \[0, 0, (\d+), (\d+)\]", path.read_text(), re.M)
        core = re.search(r"^CORE_AREA: \[(\d+), (\d+), (\d+), (\d+)\]", path.read_text(), re.M)
        if not area or not {"INPUT", "BIDIR", "ANALOG"} <= set(counts):
            raise ValueError(f"The chip template changed: slot {name} is not readable.")
        found[name] = {
            "name": name,
            "define": f"SLOT_{block[1]}",
            "input": int(counts["INPUT"]),
            "bidir": int(counts["BIDIR"]),
            "analog": int(counts["ANALOG"]),
            "power": sum(int(counts.get(k, 0)) for k in ("DVDD", "DVSS", "VDD", "VSS")),
            "die_um": [int(area[1]), int(area[2])],
            # The room inside the pad ring, when the slot file gives it.
            **({"core_um": [int(core[3]) - int(core[1]), int(core[4]) - int(core[2])]} if core else {}),
        }
    if not found:
        raise ValueError("The chip template changed: no slots found.")
    return found


SERVICE = re.compile(r"wafer\s*\.?\s*space|gf\s*-?\s*180", re.I)


def named(text, folder=None):
    """What Silicø knows about wafer.space when a request names it: a model must not guess the process or the slot."""
    if not SERVICE.search(text):
        return None
    note = {
        "service": "wafer.space",
        "process": f"GF180MCU ({PDK}), standard cells {CELLS} at 5 V, pads {PADS}",
        "note": "Silicø wraps a digital design in the pad ring of one slot and checks the whole die. Sizes in micrometers.",
    }
    try:
        found = slots(template(folder))
    except (ValueError, OSError):
        note["slots"] = "The slot sizes come with the ring package, which is not installed on this computer."
        return note
    note["slots"] = {
        name: {
            "die_um": s["die_um"],
            **({"room_inside_the_pad_ring_um": s["core_um"]} if "core_um" in s else {}),
            "pads": {"input": s["input"], "bidirectional": s["bidir"], "analog": s["analog"], "power_and_ground": s["power"]},
        }
        for name, s in found.items()
    }
    return note


def interface(top, ports):
    """Split a module's ports into clock, reset, inputs and outputs.

    `ports` is what Yosys writes: name -> {direction, bits}. Ports keep their order.
    """
    if not NAME.fullmatch(top) or top in RESERVED:
        raise ValueError(f"The top module cannot be named {top!r} for a die build.")
    clock = reset = None
    inputs, outputs = [], []
    for name, port in ports.items():
        width = len(port["bits"])
        if port.get("offset") or port.get("upto"):
            raise ValueError(f"Port {name} must be declared [N-1:0] for a die build.")
        if port["direction"] == "input":
            if width == 1 and name in CLOCKS and clock is None:
                clock = name
            elif width == 1 and name in RESETS:
                if reset is not None:
                    raise ValueError(f"Both {reset} and {name} look like resets. This build drives one reset.")
                reset = name
            else:
                inputs.append((name, width))
        elif port["direction"] == "output":
            outputs.append((name, width))
        else:
            raise ValueError(
                f"Port {name} is two-way. A die build needs inputs and outputs."
            )
    if not outputs:
        raise ValueError(
            "The design has no outputs, so there is nothing to bring to a pad."
        )
    return {
        "top": top,
        "clock": clock,
        "reset": reset,
        "reset_active_low": RESETS.get(reset, False),
        "inputs": inputs,
        "outputs": outputs,
    }


SEQUENTIAL = re.compile(r"\$_(S?DFF|ALDFF|DLATCH|SR_|FF_)")
# What Yosys leaves when it could not turn a memory or a register into single bits.
WHOLE = re.compile(r"\$(ff|s?dff|adff|aldff|a?dlatch|sr$|mem)")


def clock_sources(module):
    """What clocks each register bit of a flat Yosys netlist: a Counter of (kind, name).

    The kinds are input (a port bit, straight or inverted), gated (logic between a port and
    the register), divided (made by other registers), none (a constant or nothing) and
    opaque (a cell whose inside is not known). A latch is counted as latch, with the
    source of its enable.
    """
    pins, drivers, found = [], {}, Counter()
    for cell in module["cells"].values():
        kind, wires = cell["type"], cell["connections"]
        ways = cell.get("port_directions", {})
        if not kind.startswith("$") or WHOLE.match(kind):
            found["opaque", kind] += 1
            continue
        clocked = SEQUENTIAL.match(kind)
        if clocked:
            latch = clocked[1] in ("DLATCH", "SR_")
            pins.append((latch, (wires.get("E" if latch else "C") or [None])[0]))
        feeds = [bit for port, bits in wires.items() if ways.get(port) == "input" for bit in bits]
        for port, bits in wires.items():
            if ways.get(port) == "output":
                drivers.update((bit, (bool(clocked), kind, feeds)) for bit in bits)
    ports = {
        bit: name if len(port["bits"]) == 1 else f"{name}[{i}]"
        for name, port in module["ports"].items() if port["direction"] == "input"
        for i, bit in enumerate(port["bits"])
    }  # fmt: skip
    known = {}
    for latch, pin in pins:
        if pin not in known:
            todo, seen, names, registers, logic = [pin], set(), set(), False, False
            while todo:
                bit = todo.pop()
                if bit in seen:
                    continue
                seen.add(bit)
                if bit in ports:
                    names.add(ports[bit])
                elif bit in drivers:
                    register, kind, feeds = drivers[bit]
                    if register:
                        registers = True
                        continue
                    logic = logic or kind not in ("$_NOT_", "$_BUF_")
                    todo += feeds
            known[pin] = (
                ("gated", "") if names and (logic or registers)
                else ("input", names.pop()) if names
                else ("divided", "") if registers
                else ("none", "")
            )  # fmt: skip
        source = known[pin]
        found[("latch", source[1]) if latch else source] += 1
    return found


def clocked(face, sources):
    """The number of registers of a design whose registers all run on its one clock port.

    The wrapper drives one clock, and the layout tools time that one. A register on anything
    else would pass every check without being timed. A design without registers passes.
    """
    top, clock = face["top"], face["clock"]
    names = {kind: name for (kind, name) in sources if (kind, name) != ("input", clock)}
    if "opaque" in names:
        raise ValueError(
            f"The clocks of {top} cannot be checked: it contains {names['opaque']}, which"
            " Yosys could not turn into registers."
        )
    if "input" in names and not clock:
        raise ValueError(
            f"Registers in {top} run on the input {names['input']}, which is not a known clock name."
            f" It would become a data pin that nothing times. Name the clock one of: {', '.join(CLOCKS)}"
        )
    if "input" in names:
        raise ValueError(
            f"Registers in {top} run on the input {names['input']}, not on the clock {clock}."
            " This build has one clock."
        )
    if "gated" in names:
        raise ValueError(
            f"Registers in {top} get their clock through logic. This build times registers that"
            " run straight on the clock port. Use an enable in place of a gated clock."
        )
    if "divided" in names:
        raise ValueError(
            f"Registers in {top} are clocked by other registers. This build times registers that"
            " run straight on the clock port. Use an enable in place of a divided clock."
        )
    if "none" in names:
        raise ValueError(f"Registers in {top} have no clock.")
    if any(kind == "latch" and (not clock or name != clock) for kind, name in sources):
        raise ValueError(
            f"{top} contains latches that the clock does not open, and nothing times them."
            " An if without an else, or a case without a default, often makes one."
        )
    return sum(sources.values())


def direct_resets(face, module):
    """The register cells that the reset port resets directly, each with whether 0 resets it.

    Sense is known for the dedicated R pins of single-bit DFF families, through
    buffers and inverters. A mux in a data path says nothing certain about reset.
    """
    name = face["reset"]
    if not name:
        return []
    found = []
    source, = module["ports"][name]["bits"]
    links = {}
    resets = []
    for cell in module["cells"].values():
        kind, pins = cell["type"], cell["connections"]
        if kind in ("$_NOT_", "$_BUF_"):
            links[pins["Y"][0]] = (pins["A"][0], kind == "$_NOT_")
        # Clock edge, reset level, reset value, then optional enable level.
        match = re.fullmatch(r"\$_S?DFF(?:C?E)?_[PN]([PN])[01][PN]?_", kind)
        if match:
            resets.append((cell, pins["R"][0], match[1] == "N"))
    for cell, bit, low in resets:
        seen = set()
        while bit in links and bit not in seen:
            seen.add(bit)
            bit, invert = links[bit]
            low ^= invert
        if bit == source:
            found.append((cell, low))
    return found


def check_reset(face, module):
    """Compare the assumed polarity with each directly connected Yosys reset pin.

    Returns how many registers confirm it. With none, bench() compares both levels.

    An unreset datapath can keep changing while its valid bit is held in reset.
    """
    name, resets = face["reset"], direct_resets(face, module)
    for _, low in resets:
        if low != face["reset_active_low"]:
            level = int(not low)
            raise ValueError(
                f"A register resets when {name} is {level}. The wrapper assumes {1 - level} from the name."
                " Check the reset logic or use rst for active high and rst_n for active low."
            )
    return len(resets)


def initial_values(module):
    """The bits of a flat Yosys netlist that the design gives an initial value, with a name for each.

    Yosys keeps the value as the `init` attribute of a net: one character for each bit,
    the highest first, and x for a bit without a value.
    """
    found = {}
    # Names from the design first, then those that Yosys made up.
    for name, net in sorted(module["netnames"].items(), key=lambda item: item[1].get("hide_name", 0)):
        value = net.get("attributes", {}).get("init", "")
        if not re.fullmatch("[01xz]*", value):
            raise ValueError(name)  # read_clocks() reports a damaged netlist
        for bit, level in zip(net["bits"], reversed(value)):
            if level in "01":
                found.setdefault(bit, name)
    return found


def check_initial(face, module, initial):
    """Refuse a register that relies on an initial value. A register of a chip has none.

    The simulation starts from the value, so it cannot show the difference. A register that
    the reset port resets directly gets its value there, whatever it held before. With a
    clock enable that also holds off the reset (SDFFCE) that is not certain. A memory that is
    never written is logic by now, and an initial value on logic changes nothing in the chip.
    """
    sound = {id(cell) for cell, _ in direct_resets(face, module) if "SDFFCE" not in cell["type"]}
    for cell in module["cells"].values():
        if not SEQUENTIAL.match(cell["type"]) or id(cell) in sound:
            continue
        for port, bits in cell["connections"].items():
            named = [initial[bit] for bit in bits if bit in initial]
            if named and cell["port_directions"][port] == "output":
                raise ValueError(
                    f"Register {named[0]} in {face['top']} relies on an initial value."
                    " The simulation starts from it, but a register in a chip powers up with an unknown value."
                    " Remove the initial value and set the register with the reset."
                )


# Names that one tool of a build defines and another does not. Yosys sets SYNTHESIS and
# YOSYS, Icarus sets __ICARUS__, and LibreLane adds its own, the process and the slot.
TOOL_NAMES = (
    r"SYNTHESIS|YOSYS|VERILATOR|__ICARUS__|COCOTB_SIM|USE_POWER_PINS|__(?:openlane|librelane|pnr)__"
    r"|(?:PDK|SCL|PAD|SRAM)_(?:sky130|gf180|ihp|sg13)\w*|SLOT_(?:1|0P5)X(?:1|0P5)"
)
BRANCH = re.compile(rf"`(?:ifdef|ifndef|elsif)\s+(?:{TOOL_NAMES})\b")
# Yosys acts on these comments and Icarus does not. It skips what follows translate_off. After
# full_case or parallel_case it takes a case as complete or without overlap, so where that is
# not true the layout gets other logic than the simulation, and no latch is reported.
SKIPPED = re.compile(
    r"/[/*]\s*(?:synopsys|synthesis)\s+(?:translate_off|[^\n]*?\b(?:full|parallel)_case)\b"
)
# The same two written as attributes, (* full_case *). A sensitivity list, @(*), is not one.
CASE_ATTRIBUTE = re.compile(
    r"\(\*(?!\s*\))(?:(?:(?!\*\)).)*?,)??\s*\\?(?:full|parallel)_case\b", re.S
)
STRING_OR_COMMENT = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
SOURCE_SUFFIXES = (".v", ".vh", ".sv", ".svh", ".inc")
DEFINE = re.compile(r"`define[ \t]+(\w+)(?:\(([^()]*)\))?((?:\\\r?\n|[^\n])*)")
# A file name in an include, or in a macro that an include can use.
INCLUDED = re.compile(r'`(?:include\s*["<]|define\b[^\n"]*")([^">\n]+)[">]')


def _sources_read(design):
    """The text of every Verilog file in a design, and of files with other endings that one includes."""
    files = [path for path in sorted(design.rglob("*")) if path.is_file()]
    waiting = [path for path in files if path.suffix.lower() in SOURCE_SUFFIXES]
    texts = {}
    while waiting:
        path = waiting.pop(0)
        if path in texts:
            continue
        texts[path] = path.read_text(errors="replace")
        plain = STRING_OR_COMMENT.sub(lambda m: m[0] if m[0][0] == '"' else " ", texts[path])
        names = {name.replace("\\", "/").rsplit("/", 1)[-1] for name in INCLUDED.findall(plain)}
        waiting += [other for other in files if other.name in names]
    return texts


def _expanded(code, macros):
    """Code with its macros filled in, enough to see an attribute that they spell.

    A macro defined more than once gives all of its texts, since which one holds
    depends on the order of the files. This is a search aid and not a preprocessor.
    """

    def fill(match):
        texts = []
        for formals, body in macros[match[1]]:
            if formals is None:
                texts.append(body + match[0][len(match[1]) + 1 :])
                continue
            for formal in formals.split(","):
                name = formal.split("=")[0].strip()
                if name:
                    body = re.sub(rf"\b{re.escape(name)}\b", lambda _: match[2] or "", body)
            texts.append(body)
        return " , ".join(texts)

    if not macros:
        return code
    # Only names that the design defines. `endif (* a *) is not a macro with an argument.
    used = re.compile(rf"`({'|'.join(sorted(macros))})\b(?:\s*\(([^()]*)\))?")
    code, limit = DEFINE.sub(" ", code), 4 * len(code) + (1 << 20)
    for _ in range(16):
        filled = used.sub(fill, code)
        if filled == code or len(filled) > limit:
            break
        code = filled
    return code


def check_branches(task):
    """Refuse a design that can hand the simulation other code than the layout tools."""
    design = Path(task["dir"]) / "design"
    texts = _sources_read(design)
    codes = {path: STRING_OR_COMMENT.sub(" ", text) for path, text in texts.items()}
    macros = {}
    for code in codes.values():
        for name, formals, body in (match.groups() for match in DEFINE.finditer(code)):
            entry = (formals, re.sub(r"\\\r?\n", " ", body).strip())
            if entry not in macros.setdefault(name, []):
                macros[name].append(entry)
    for path, code in codes.items():
        skipped = [SKIPPED.match(part[0]) for part in STRING_OR_COMMENT.finditer(texts[path])]
        found = (
            next(filter(None, skipped), None) or BRANCH.search(code) or CASE_ATTRIBUTE.search(code)
            or CASE_ATTRIBUTE.search(_expanded(code, macros))
        )  # fmt: skip
        if found:
            raise ValueError(
                f"{path.relative_to(design).as_posix()} selects code with {' '.join(found[0].split())}."
                " The simulation and the layout tools read that differently, so the layout could"
                " hold code that was never compared. Remove it, or choose with a parameter."
            )


def survey(task, out, run_id):
    """The ports of a design as interface() gives them, with its registers counted and their clock checked."""
    check_branches(task)
    face = interface(task["name"], read_ports(task, out, run_id))
    registers = clocked(face, read_clocks(task, out, face))
    return {**face, "registers": registers}


def _bits(ports):
    return [
        name if width == 1 else f"{name}[{bit}]"
        for name, width in ports
        for bit in range(width)
    ]


def kinds(slot):
    """The pad groups of a slot: name, what the pads can do (in, out or io) and how many."""
    return slot.get("kinds") or (
        ("input", "in", slot["input"]),
        ("bidir", "io", slot["bidir"]),
    )


def plan(face, slot):
    """Decide which pad carries which signal.

    Direct when every port bit gets its own pad. Otherwise a byte bus: eight data-in
    pads, eight data-out pads, a write strobe, a commit strobe and an address.
    Pads that can only go one way are used first, two-way pads after them.
    """
    ins, outs = _bits(face["inputs"]), _bits(face["outputs"])
    pads = [
        {"pad": f"{name}[{i}]", "can": can, "use": "unused", "signal": ""}
        for name, can, count in kinds(slot)
        for i in range(count)
    ]
    result = {**face, "slot": slot["name"], "pads": pads}

    def free(can):
        return [p for p in pads if p["can"] == can and p["use"] == "unused"]

    def take(signals, use):
        room = free(use) + free("io")
        if len(signals) > len(room):
            return False
        for pad, signal in zip(room, signals):
            pad.update(use=use, signal=signal)
        return True

    def byte(name, use):
        # A byte stays inside one pad group, so its eight bits sit side by side.
        for can in (use, "io"):
            if len(free(can)) >= 8:
                return take_from(free(can), [f"{name}[{i}]" for i in range(8)], use)
        return False

    def take_from(room, signals, use):
        for pad, signal in zip(room, signals):
            pad.update(use=use, signal=signal)
        return True

    if take(ins, "in") and take(outs, "out"):
        return {
            **result,
            "mode": "direct",
            "in_bytes": 0,
            "out_bytes": 0,
            "address_bits": 0,
        }
    for pad in pads:
        pad.update(use="unused", signal="")
    in_bytes, out_bytes = -(-len(ins) // 8), -(-len(outs) // 8)
    address_bits = max(1, (max(in_bytes, out_bytes) - 1).bit_length())
    control = ["we", "go"] + [f"addr[{i}]" for i in range(address_bits)]
    if not (byte("din", "in") and byte("dout", "out") and take(control, "in")):
        raise ValueError(
            f"The design needs {len(control) + 16} signal pads for a byte bus and slot"
            f" {slot['name']} has {len(pads)}."
        )
    return {
        **result,
        "mode": "bus",
        "in_bytes": in_bytes,
        "out_bytes": out_bytes,
        "address_bits": address_bits,
    }


def _expr(pad, suffix):
    kind, index = pad["pad"].rstrip("]").split("[")
    return f"{kind}_{suffix}[{index}]"


def _group(pads, name):
    return [p for p in pads if p["pad"].split("[")[0] == name]


def _source(layout):
    return {p["signal"]: _expr(p, "in") for p in layout["pads"] if p["use"] == "in"}


def _concat(items):
    """A Verilog concatenation with the first item in bit 0."""
    return "{" + ", ".join(reversed(items)) + "}" if items else "1'b0"


def _padded(name, zeros):
    return f"{{{zeros}'b0, {name}}}" if zeros else name


def _mask(pads, name, test):
    chosen = _group(pads, name)
    return f"{len(chosen)}'b" + "".join(
        "1" if test(p) else "0" for p in reversed(chosen)
    )


def _driven(pads, name, drive):
    return _concat([drive.get(p["pad"], "1'b0") for p in _group(pads, name)])


def _instance(layout, name, inputs, outputs):
    lines = []
    if layout["clock"]:
        lines.append(f"        .{layout['clock']}(clk)")
    if layout["reset"]:
        level = "rst_n" if layout["reset_active_low"] else "~rst_n"
        lines.append(f"        .{layout['reset']}({level})")
    for bus, ports in ((inputs, layout["inputs"]), (outputs, layout["outputs"])):
        low = 0
        for port, width in ports:
            lines.append(f"        .{port}({bus}[{low + width - 1}:{low}])")
            low += width
    return f"    {layout['top']} {name} (\n" + ",\n".join(lines) + "\n    );\n"


def logic(layout):
    """The Verilog between the pads and the design, and what drives each output pad.

    It expects the wires clk and rst_n and the pad inputs named <group>_in.
    """
    wi = sum(w for _, w in layout["inputs"])
    wo = sum(w for _, w in layout["outputs"])
    source = _source(layout)
    text = (
        f"    wire [{max(wi, 1) - 1}:0] design_in;\n    wire [{wo - 1}:0] design_out;\n"
    )
    if layout["mode"] == "bus":
        nbi, nbo, abits = (
            layout["in_bytes"],
            layout["out_bytes"],
            layout["address_bits"],
        )
        text += f"""
    // Byte bus. A write puts din into one byte of a staging register. A commit moves
    // the whole staging register to the design in one clock, so it never sees a
    // half-written input. dout is the addressed output byte, one clock later.
    wire we = {source["we"]};
    wire go = {source["go"]};
    wire [{abits - 1}:0] addr = {_concat([source[f"addr[{i}]"] for i in range(abits)])};
    wire [7:0] din = {_concat([source[f"din[{i}]"] for i in range(8)])};
    reg  [7:0] dout;
    wire [{8 * nbo - 1}:0] out_bytes = {_padded("design_out", 8 * nbo - wo)};
"""
        if nbi:
            text += f"""    reg  [{8 * nbi - 1}:0] stage;
    reg  [{8 * nbi - 1}:0] live;
    assign design_in = live[{max(wi, 1) - 1}:0];

    always @(posedge clk) begin
        if (!rst_n) begin
            stage <= {8 * nbi}'b0;
            live <= {8 * nbi}'b0;
        end else begin
"""
            for k in range(nbi):
                text += f"            if (we && addr == {abits}'d{k}) stage[{8 * k + 7}:{8 * k}] <= din;\n"
            text += "            if (go) live <= stage;\n        end\n    end\n"
        else:
            text += "    assign design_in = 1'b0;\n"
        text += "\n    always @(posedge clk) begin\n        case (addr)\n"
        for k in range(nbo):
            text += (
                f"            {abits}'d{k}: dout <= out_bytes[{8 * k + 7}:{8 * k}];\n"
            )
        text += "            default: dout <= 8'b0;\n        endcase\n    end\n"
        out_of = {f"dout[{i}]": f"dout[{i}]" for i in range(8)}
    else:
        ins = _bits(layout["inputs"])
        text += f"    assign design_in = {_concat([source[s] for s in ins])};\n"
        out_of = {s: f"design_out[{i}]" for i, s in enumerate(_bits(layout["outputs"]))}
    text += "\n" + _instance(layout, "u_design", "design_in", "design_out")
    drive = {p["pad"]: out_of[p["signal"]] for p in layout["pads"] if p["use"] == "out"}
    return text, drive


def wrapper(layout):
    """The chip_core module that connects the design to the pads of its slot."""
    pads = layout["pads"]
    n_in, n_bidir = len(_group(pads, "input")), len(_group(pads, "bidir"))
    body, drive = logic(layout)
    bus = layout["mode"] == "bus"
    return f"""\
// Generated by Silicø for slot {layout["slot"]}. Do not edit: `chip die` writes it again.
// Pads to {layout["top"]}: {"byte bus" if bus else "one pad for each port bit"}.
`default_nettype none

module chip_core #(
    parameter NUM_INPUT_PADS = {n_in},
    parameter NUM_BIDIR_PADS = {n_bidir},
    parameter NUM_ANALOG_PADS = 1
    )(
    `ifdef USE_POWER_PINS
    inout  wire VDD,
    inout  wire VSS,
    `endif

    input  wire clk,
    input  wire rst_n,

    input  wire [NUM_INPUT_PADS-1:0] input_in,
    output wire [NUM_INPUT_PADS-1:0] input_pu,
    output wire [NUM_INPUT_PADS-1:0] input_pd,

    input  wire [NUM_BIDIR_PADS-1:0] bidir_in,
    output wire [NUM_BIDIR_PADS-1:0] bidir_out,
    output wire [NUM_BIDIR_PADS-1:0] bidir_oe,
    output wire [NUM_BIDIR_PADS-1:0] bidir_cs,
    output wire [NUM_BIDIR_PADS-1:0] bidir_sl,
    output wire [NUM_BIDIR_PADS-1:0] bidir_ie,
    output wire [NUM_BIDIR_PADS-1:0] bidir_pu,
    output wire [NUM_BIDIR_PADS-1:0] bidir_pd,

    inout  wire [NUM_ANALOG_PADS-1:0] analog
);

    // Every pad that is not an output gets a weak pull-down, so an open pin reads 0.
    assign input_pu = {n_in}'b0;
    assign input_pd = {{{n_in}{{1'b1}}}};
    assign bidir_oe = {_mask(pads, "bidir", lambda p: p["use"] == "out")};
    assign bidir_ie = {_mask(pads, "bidir", lambda p: p["use"] == "in")};
    assign bidir_pd = {_mask(pads, "bidir", lambda p: p["use"] != "out")};
    assign bidir_pu = {n_bidir}'b0;
    assign bidir_cs = {n_bidir}'b0;
    assign bidir_sl = {n_bidir}'b0;

{body}
    assign bidir_out = {_driven(pads, "bidir", drive)};

endmodule

`default_nettype wire
"""


def _unset(name, width):
    return f"    reg  [{width - 1}:0] {name};"


def _start(names):
    """Set the inputs to 0 before the first clock edge.

    An input that holds 0 from the start never wakes an always @* block, which leaves a
    design without a reset with an unknown output. The replay of a shuttle project
    starts the same way: unknown, then 0.
    """
    return "".join(
        ["    initial begin\n        #1;\n", *(f"        {n} = 0;\n" for n in names), "    end"]
    )


def _pads(layout):
    """The pad plan as the bench reads it: group -> pad number -> pad.

    The bench is the check on the wrapper, so it shares none of the wrapper's own
    helpers. A fault in one of those would otherwise sit on both sides and cancel out.
    """
    groups = {}
    for pad in layout["pads"]:
        group, number = re.fullmatch(r"(\w+)\[(\d+)\]", pad["pad"]).groups()
        groups.setdefault(group, {})[int(number)] = pad
    return groups


def _levels(group, test):
    """The constant a pad group must show, highest pad first."""
    return f"{len(group)}'b" + "".join(
        "1" if test(group[i]) else "0" for i in sorted(group, reverse=True)
    )


def _signals(ports):
    names = []
    for port, width in ports:
        names += [port] if width == 1 else [f"{port}[{i}]" for i in range(width)]
    return names


def _planned(layout):
    """Where the plan puts each signal: name -> (group, number). It must carry every one once."""
    groups = _pads(layout)
    found = {"in": {}, "out": {}}
    total = 0
    for group, members in groups.items():
        for number, pad in members.items():
            if pad["use"] != "unused":
                total += pad["can"] in (pad["use"], "io")
                found[pad["use"]][pad["signal"]] = (group, number)
    ins, outs = _signals(layout["inputs"]), _signals(layout["outputs"])
    fits = True
    if layout["mode"] == "bus":
        nbi, nbo, abits = layout["in_bytes"], layout["out_bytes"], layout["address_bits"]
        fits = (
            0 <= 8 * nbi - len(ins) < 8
            and 0 <= 8 * nbo - len(outs) < 8
            and 1 << abits >= max(nbi, nbo)
        )
        ins = _signals([("we", 1), ("go", 1), ("din", 8)])
        ins += [f"addr[{i}]" for i in range(abits)]
        outs = _signals([("dout", 8)])
    whole = all(sorted(group) == list(range(len(group))) for group in groups.values())
    used = sum(pad["use"] != "unused" for pad in layout["pads"])
    if not (
        fits and whole
        and sum(map(len, groups.values())) == len(layout["pads"])
        and used == total == len(ins) + len(outs)
        and set(found["in"]) == set(ins)
        and set(found["out"]) == set(outs)
    ):  # fmt: skip
        raise ValueError("The pad plan does not carry every signal of the design once.")
    return found["in"], found["out"]


def _die_harness(layout):
    groups = _pads(layout)
    n_in, n_bidir = len(groups["input"]), len(groups["bidir"])
    return f"""\
    wire [{n_in - 1}:0] input_pu, input_pd;
    wire [{n_bidir - 1}:0] bidir_out, bidir_oe, bidir_cs, bidir_sl, bidir_ie, bidir_pu, bidir_pd;
    wire [0:0] analog;
    chip_core #(.NUM_INPUT_PADS({n_in}), .NUM_BIDIR_PADS({n_bidir}), .NUM_ANALOG_PADS(1)) dut (
        .clk(pin_clk), .rst_n(pin_rst_n), .input_in(pin_input_in), .input_pu(input_pu), .input_pd(input_pd),
        .bidir_in(pin_bidir_in), .bidir_out(bidir_out), .bidir_oe(bidir_oe), .bidir_cs(bidir_cs),
        .bidir_sl(bidir_sl), .bidir_ie(bidir_ie), .bidir_pu(bidir_pu), .bidir_pd(bidir_pd),
        .analog(analog)
    );
"""


def _die_controls(layout):
    """What every control of the pads must show for this plan, on every clock."""
    groups = _pads(layout)
    ways, ins = groups["bidir"], groups["input"]
    return {
        "bidir_oe": _levels(ways, lambda p: p["use"] == "out"),
        "bidir_ie": _levels(ways, lambda p: p["use"] == "in"),
        "bidir_pd": _levels(ways, lambda p: p["use"] != "out"),
        "bidir_pu": _levels(ways, lambda p: False),
        "bidir_cs": _levels(ways, lambda p: False),
        "bidir_sl": _levels(ways, lambda p: False),
        "input_pu": _levels(ins, lambda p: False),
        "input_pd": _levels(ins, lambda p: True),
        "analog": "1'bz",  # nothing drives the analog pads
    }


def _reference(layout, name="golden", net="port", out="ref_out", flip=False):
    """The bare design, wired port by port from its names. Returns the text and its input nets.

    Each input has a net of its own beside the value it was given, so a design that
    drives one of its inputs, or its clock, shows as a difference between the two.
    With `flip` the reset has the opposite level.
    """
    text, links, nets = "", [], []
    for port in (layout["clock"], layout["reset"]):
        if port:
            # Infer polarity independently of the wrapper, including rst_ni and rst_n_i.
            low = port.startswith("n") or port.endswith(("n", "_ni", "_n_i"))
            value = "clk" if port == layout["clock"] else "rst_n" if low != flip else "!rst_n"
            text += f"    wire {net}_{port} = {value};\n"
            links.append(f"        .{port}({net}_{port})")
            nets.append((f"{net}_{port}", value))
    for ports, bus, given in (
        (layout["inputs"], "ref_in", True), (layout["outputs"], out, False),
    ):  # fmt: skip
        for at, (port, width) in enumerate(ports):
            low = sum(w for _, w in ports[:at])
            part = f"{bus}[{low + width - 1}:{low}]"
            if given:
                text += f"    wire [{width - 1}:0] {net}_{port} = {part};\n"
                nets.append((f"{net}_{port}", part))
            else:
                text += f"    wire [{width - 1}:0] {net}_{port};\n    assign {part} = {net}_{port};\n"
            links.append(f"        .{port}({net}_{port})")
    text += f"    {layout['top']} {name} (\n" + ",\n".join(links) + "\n    );\n"
    return text, nets


def resettable(layout):
    """Whether a design has registers and a reset that is known by its name."""
    return bool(layout["reset"]) and layout.get("registers") != 0


def bench(layout, cycles=CYCLES, harness=None, key="none", controls=None):
    """Compare the pads with the bare design on directed and pseudorandom inputs.

    Both copies of the design get the same inputs on the same clock, so every output
    pad must match on every clock. Every pad control must hold the constant that the
    pad plan gives it, and nothing else may drive an input. Halfway there is a second
    reset, so a reset that is not connected shows even when the registers start at 0.
    It checks the pad plan and the wrapper, not the design: a wrong design matches itself.

    A quiet design can match a wrapper tied to a constant. At least one output bit must
    change at the pins after the first clocks and before the second reset. On a byte
    bus a change only counts when the byte that contains the bit is actually read.

    One moving bit can hide a design that is otherwise held in reset. So unless a register
    confirmed the level, see check_reset(), a third copy runs beside the bare design with the
    opposite reset. The result is refused when that copy moves every bit the bare design moves
    and others too. A bit that only the bare design moves is taken as proof of the level.

    `harness` declares the outputs of the wrapper under test, named dut, whose inputs are
    pin_clk, pin_rst_n and pin_<group>_in. `controls` maps its control nets to constants.
    `key` marks the passing line as this bench's own, see seal().
    """
    if harness is None:
        harness, controls = _die_harness(layout), _die_controls(layout)
    groups = _pads(layout)
    into, out_of = _planned(layout)
    wi = max(sum(w for _, w in layout["inputs"]), 1)
    wo = sum(w for _, w in layout["outputs"])
    bus = layout["mode"] == "bus"
    order = _signals([("dout", 8)] if bus else layout["outputs"])
    drives = {name: "{}_in[{}]".format(*pad) for name, pad in into.items()}
    shows = ["{}_out[{}]".format(*out_of[name]) for name in reversed(order)]
    # An output path that carries no signal stays at 0.
    quiet = [
        f"{group}_out[{i}]"
        for group, members in groups.items()
        for i, pad in members.items()
        if pad["can"] != "in" and pad["use"] != "out"
    ]
    fixed = {**(controls or {}), **dict.fromkeys(quiet, "1'b0")}
    held = {f"{g}_in": len(m) for g, m in groups.items() if m[0]["can"] != "out"}
    # Behind the bus ref_in follows the reset, like the wrapper's own register.
    starts = [*held] + ([] if bus else ["ref_in"])
    declared = "\n".join(_unset(name, width) for name, width in held.items())
    pins = "".join(
        f"    wire [{width - 1}:0] pin_{name} = {name};\n" for name, width in held.items()
    )
    reference, nets = _reference(layout)
    synthesized = comparison = ""
    if layout.get("gate_reference"):
        # Leave the source and pad wrapper intact. This third copy comes
        # from synthesis, without declaration or simulator start values.
        mapped = dict(layout, top="__silico_power_on")
        synthesized = f"    wire [{wo - 1}:0] gate_out;\n" + _reference(mapped, "gates", "mapped_port", "gate_out")[0]
        comparison = """
            if (gate_out !== ref_out) begin
                errors = errors + 1;
                if (errors < 5) $display("MISMATCH at %0t: synthesized %h, source %h", $time, gate_out, ref_out);
            end"""
    alive = " && moved != 0"
    watched = [("first", "moved", "seen[i % 8]" if bus else "seen[i]")]
    opposite = said = shown = ""
    if resettable(layout) and not layout.get("reset_confirmed"):
        watched.append(("other_first", "other_moved", "other_sample[i]" if bus else "other_out[i]"))
        opposite = f"""\
    // The bare design once more with the opposite reset, on the same clock and inputs.
    wire [{wo - 1}:0] other_out;
    reg [{wo - 1}:0] other_first, other_moved = 0;
{_reference(layout, "opposite", "other", "other_out", flip=True)[0]}"""
        if bus:
            # The wrapper captures its selected byte at the rising edge.
            opposite += f"    reg [{wo - 1}:0] other_sample;\n    always @(posedge clk) other_sample <= other_out;\n"
        alive += " && ((moved & ~other_moved) != 0 || (other_moved & ~moved) == 0)"
        said, shown = " opposite=%b", ", other_moved"
    selected = " if (addr == i / 8)" if bus else ""
    moving = "".join(
        f"""
                    if ({start}[i] === 1'bx) {start}[i] = {now};
                    else if (({start}[i] ^ {now}) === 1'b1) {bits}[i] = 1;"""
        for start, bits, now in watched
    )
    nets = [("pin_clk", "clk"), ("pin_rst_n", "rst_n")] + [(f"pin_{n}", n) for n in held] + nets
    text = f"""\
`timescale 1ns/1ps
`default_nettype none
module tb;
    reg clk = 0;
    reg rst_n = 0;
    always #5 clk = ~clk;
{declared}
    wire pin_clk = clk;
    wire pin_rst_n = rst_n;
{pins}{harness}
{_unset("ref_in", wi)}
{_start(starts)}
    wire [{wo - 1}:0] ref_out;
{reference}{synthesized}
    wire [{len(shows) - 1}:0] seen = {{{", ".join(shows)}}};
    // Continuous, because an output that is 0 from the start never wakes an always @* block.
    wire [{len(shows) - 1}:0] expected;
    // The controls of the pads against the plan, and every input net against what was put on it.
    wire controls_ok = {{{", ".join(fixed) or "1'b0"}}}
        === {{{", ".join(fixed.values()) or "1'b0"}}};
    wire inputs_ok = {{{", ".join(n for n, _ in nets)}}}
        === {{{", ".join(v for _, v in nets)}}};
    integer i, checks = 0, known = 0, errors = 0;
    // Record a transition only on the physical output carrying that bit.
    reg [{wo - 1}:0] first, moved = 0;
{opposite}    task pads_hold;
        if (controls_ok !== 1'b1 || inputs_ok !== 1'b1) begin
            errors = errors + 1;
            if (errors < 5) $display("MISMATCH at %0t: pad controls %b, inputs %b", $time, controls_ok, inputs_ok);
        end
    endtask
    // After both edges, reset included, once every net has settled.
    always @(clk) #2 pads_hold;
"""
    if bus:
        nbi, nbo, abits = (
            layout["in_bytes"],
            layout["out_bytes"],
            layout["address_bits"],
        )
        # The bus model runs on the same net as the bare design, as in the wrapper. Otherwise
        # an output that follows the clock is read one event apart.
        ref_clk = f"port_{layout['clock']}" if layout["clock"] else "clk"
        # ref_in starts unknown like the wrapper's own register, so a design without
        # a reset sees its inputs change at the same moment in both copies.
        text += f"""    reg we = 0, go = 0;
    reg [{abits - 1}:0] addr = 0;
    reg [7:0] din = 0;
    integer transfer;
    integer probe;
    integer wanted;
    reg [{wo - 1}:0] probed = 0;
    reg [{max(8 * nbi, 1) - 1}:0] stage = 0;
    reg [7:0] model = 0;
    wire [{8 * nbo - 1}:0] ref_bytes = ref_out;
    always @(posedge {ref_clk}) begin
        if (!rst_n) begin
            stage <= 0;
            ref_in <= 0;
        end else begin
            for (i = 0; i < {nbi}; i = i + 1)
                if (we && addr == i) stage[8*i +: 8] <= din;
            if (go) ref_in <= stage[{wi - 1}:0];
        end
        model <= 8'b0;
        for (i = 0; i < {nbo}; i = i + 1)
            if (addr == i) model <= ref_bytes[8*i +: 8];
    end
    assign expected = model;
    task drive;
        begin
            we = ($random & 3) != 0;
            go = ($random & 7) == 0;
            addr = $random;
            din = $random;
            // Write and commit two complete words. Random input is unlikely
            // to set the top bit of a population count, which needs all ones.
            if (checks >= 64 && checks < {64 + 2 * (nbi + nbo + 2)}) begin
                transfer = (checks - 64) % {nbi + nbo + 2};
                we = transfer < {nbi};
                go = transfer == {nbi};
                din = checks < {64 + nbi + nbo + 2} ? 8'hff : 8'h00;
                if (we) addr = transfer;
                else if (transfer < {nbi + 2}) addr = 0;
                else addr = transfer - {nbi + 2};
            end else if (checks >= 200 && checks < {cycles // 2}) begin
                // Try one read per bit after the replay vectors. A forwarded
                // clock can look different here on every falling edge but be
                // constant at every sample. It must not monopolize the bus.
                wanted = -1;
                for (probe = 0; probe < {wo}; probe = probe + 1)
                    if (!probed[probe] && !moved[probe] && (ref_out[probe] ^ first[probe]) === 1'b1)
                        wanted = probe;
                if (wanted >= 0) begin
                    probed[wanted] = 1;
                    addr = wanted / 8;
                    we = 0;
                end
            end
            {drives["we"]} = we;
            {drives["go"]} = go;
"""
        for name in [f"addr[{i}]" for i in range(abits)] + [f"din[{i}]" for i in range(8)]:
            text += f"            {drives[name]} = {name};\n"
        text += "        end\n    endtask\n"
    else:
        text += "    assign expected = ref_out;\n    task drive;\n        begin\n"
        text += f"            ref_in = {{{', '.join(['$random'] * -(-wi // 32))}}};\n"
        text += "            if (checks == 64) ref_in = '1;\n            if (checks == 65) ref_in = '0;\n"
        for i, signal in enumerate(_signals(layout["inputs"])):
            text += f"            {drives[signal]} = ref_in[{i}];\n"
        text += "        end\n    endtask\n"
    text += f"""    initial begin
        repeat (4) @(negedge clk);
        rst_n = 1;
        repeat ({cycles}) begin
            // Before the falling edge every output has settled, one that follows the clock too.
            @(posedge clk) #4;
            checks = checks + 1;{comparison}
            if (^expected !== 1'bx) known = known + 1;
            if (seen !== expected) begin
                errors = errors + 1;
                if (errors < 5) $display("MISMATCH at %0t: pads %h, design %h", $time, seen, expected);
            end
            if (checks >= {SETTLE} && checks <= {cycles // 2})
                for (i = 0; i < {wo}; i = i + 1){selected} begin{moving}
                end
            @(negedge clk);
            #1 drive;
            if (checks == {cycles // 2}) rst_n = 0;
            if (checks == {cycles // 2 + 4}) rst_n = 1;
        end
        if (errors == 0 && checks == {cycles} && known == checks{alive}) $display("WRAPPER PASS key={key} checks=%0d known=%0d moved=%b", checks, known, moved);
        else $display("WRAPPER FAIL errors=%0d checks=%0d known=%0d moved=%b{said}", errors, checks, known, moved{shown});
        $finish;
    end
endmodule
`default_nettype wire
"""
    return text + layout.get("gate_reference", "")


def sources(task):
    files = sorted((Path(task["dir"]) / "design").glob("*.v"))
    if not files:
        raise ValueError(
            f"Task {task['name']!r} has no Verilog in design/. A die build needs a digital design."
        )
    return files


def freeze(task, out):
    """Copy the design once, so that every step of a build reads the same files.

    Returns the task with its folder set to the copy, and the SHA-256 of each file. A
    link is refused, since what it points at can lie outside the design.
    """
    design, copy = Path(task["dir"]) / "design", out / "source" / "design"
    copy.mkdir(parents=True)
    hashes = {}
    for path in [design, *sorted(design.rglob("*"))]:
        name = path.relative_to(design.parent).as_posix()
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError(f"A die or shuttle build needs regular files, not links: {name}")
        if path.is_dir() or path.name == ".DS_Store":
            continue
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as handle:
            data = handle.read()
        name = path.relative_to(design).as_posix()
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        (copy / name).write_bytes(data)
        hashes[name] = hashlib.sha256(data).hexdigest()
    return {**task, "dir": out / "source"}, hashes


def fingerprint(hashes):
    """One SHA-256 for the whole design: that of its `shasum -a 256` listing, sorted by name."""
    listing = "".join(f"{hashes[name]}  {name}\n" for name in sorted(hashes))
    return hashlib.sha256(listing.encode()).hexdigest()


CHANGED = "the design files changed during the build"


def intact(task, hashes, *built):
    """Whether the frozen design still has its hashes, and so do the copies that were built.

    `built` holds pairs of a file and the hash it must have.
    """
    folder = task["dir"] / "design"
    files = [(folder / name, mark) for name, mark in hashes.items()] + list(built)
    try:
        return {path.name for path in sources(task)} <= set(hashes) and all(
            digest(path) == mark for path, mark in files
        )
    except (OSError, ValueError):
        return False


def pin(task):
    """The task with the tool image it runs on fixed by content, and what a result says of the tools.

    A tag can move while a build runs. Every step of one build uses this one image.
    """
    image = task.get("image_id") or cli.image_for(task["name"])
    task = {**task, "image_id": cli.image_id(image)}
    return task, {"silico": VERSION, "image": image, "image_id": task["image_id"]}


def marks(out, *paths):
    """The SHA-256 of files that Silicø wrote in a run folder, by their path in it."""
    return {path.relative_to(out).as_posix(): digest(path) for path in paths}


def pdk_stamp(pdk):
    """Record the installed kit's revision inside the container that builds the layout."""
    if pdk not in ("sky130A", "ihp-sg13g2", "gf180mcuD"):
        raise ValueError("Unknown process.")
    source = "COMMIT" if pdk == "ihp-sg13g2" else "SOURCES"
    key = "NF == 1 {print $1; exit}" if source == "COMMIT" else '$1 == "open_pdks" {print $2; exit}'
    return (
        f"rev=$(awk '{key}' /foss/pdks/{pdk}/{source} 2>/dev/null || true)\n"
        f"printf '%s %s\\n' {pdk} \"${{rev:-unavailable}}\" > /out/pdk.txt || exit 1\n"
    )


def container(task, out, name, command, timeout, *, mounts=(), cpus=4, memory="8g"):
    """Run a command in the tool container with networking off. Returns an error or None."""
    cmd = [
        "docker", "run", "--rm", "--pull=never", "--name", name, "--network", "none", *cli.run_as(),
        "-v", f"{task['dir']}:/task:ro", "-v", f"{out}:/out",
        *(part for host, inside in mounts for part in ("-v", f"{host}:{inside}")),
        "-w", "/out", f"--cpus={cpus}", f"--memory={memory}",
        "--entrypoint", "/bin/bash", task.get("image_id") or cli.image_for(task["name"]), "-lc", command,
    ]  # fmt: skip
    with open(out / "log.txt", "a") as log:
        try:
            process = subprocess.run(
                cmd, stdout=log, stderr=subprocess.STDOUT, timeout=timeout, check=False
            )
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True, check=False)
            log.write(f"\nTIMEOUT after {timeout:.0f}s\n")
            return "timed out"
    return f"exited with status {process.returncode}" if process.returncode else None


def read_ports(task, out, run_id):
    """Ask Yosys for the ports of the design's top module, which is named after the task.

    The same call writes the design as one flat netlist of single-bit cells, for read_clocks().
    """
    top = task["name"]
    script = (
        f"yosys -q -p 'read_verilog -sv /task/design/*.v; hierarchy -top {top};"
        " proc; write_json /out/ports.json;"
        " setattr -mod -unset keep_hierarchy; setattr -unset keep_hierarchy;"
        f" synth -top {top} -flatten; write_json /out/registers.json;"
        " setattr -unset init w:*; rename -top __silico_power_on; write_verilog -noattr /out/power_on.v'"
    )
    error = container(task, out, f"chip-die-ports-{run_id}", script, 900)
    try:
        modules = json.loads((out / "ports.json").read_text())["modules"]
        return modules[top]["ports"]
    except (OSError, ValueError, KeyError):
        raise ValueError(
            f"Could not read the ports of module {top} ({error or 'no module of that name'})."
            f" See {out / 'log.txt'}"
        ) from None


def gate_reference(out):
    """Keep the exact generic circuit in the replayable bench, independent of the RTL compiler."""
    path = out / "power_on.v"
    if path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1:
        text = path.read_text()
        if re.search(r"^module __silico_power_on\s*\(", text, re.M):
            return text
    raise ValueError("The synthesized reference is missing. Check the synthesis log.")


def read_clocks(task, out, face=None):
    """What clocks the registers of the design, from the netlist that read_ports() left.

    With `face`, the reset is checked too, and the face says whether a register confirmed it.
    A register that relies on an initial value is then refused.
    """
    try:
        modules = json.loads((out / "registers.json").read_text())["modules"]
        module = modules[task["name"]]
        sources = clock_sources(module)
        initial = initial_values(module)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ValueError(
            f"Could not synthesize {task['name']} to check what clocks its registers."
            f" See {out / 'log.txt'}"
        ) from None
    if face is not None:
        face["reset_confirmed"] = check_reset(face, module) > 0
        check_initial(face, module, initial)
    return sources


def seal(task, *texts):
    """A key for the passing line, made from every file in the simulation.

    The design under test can print too, and can end the simulation. It cannot print
    this key by accident, because the key depends on the design's own text.
    """
    block = hashlib.sha256()
    for part in [t.encode() for t in texts] + [p.read_bytes() for p in sources(task)]:
        block.update(len(part).to_bytes(8, "big") + part)
    return block.hexdigest()[:16]


def transcript(path):
    return path.read_text(errors="replace") if path.is_file() else ""


def snapshot(path):
    """A transcript and the SHA-256 of the same bytes, read once and never through a link.

    A verdict and a hash from two reads could be of two files. A missing one gives "" and None.
    """
    try:
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return "", None
            if path.name in ("tb.txt", "routed.txt"):
                data = handle.read(PIN_TRANSCRIPT_BYTES + 1)
                if len(data) > PIN_TRANSCRIPT_BYTES:
                    return "", None
            else:
                data = handle.read()
    except OSError:
        return "", None
    text = data.decode(errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return text, hashlib.sha256(data).hexdigest()


def refusal(text, key, cycles=CYCLES, *, vectors=False):
    """Why a transcript does not prove that the wrapper matches, or None when it does.

    Only one result may be there: this bench's own, with every clock compared and every
    output known. Only the bench, its shuttle vectors and Icarus's finish line
    may write to the transcript. A source banner can disappear after routing.
    A pass covers the pins and the wrapper. It says nothing about the design's function.
    """
    lines = text.split("\n")
    results = [line for line in lines if re.search(r"WRAPPER (PASS|FAIL)", line)]
    differs = any(line.startswith("MISMATCH at ") for line in lines)
    if len(results) > 1:
        return "conflicting"
    result = "".join(results)
    passed = re.fullmatch(r"WRAPPER PASS key=(\w+) checks=(\d+) known=(\d+) moved=([01]+)", result)
    if passed and passed.groups()[:3] == (key, str(cycles), str(cycles)):
        if differs:
            return "conflicting"
        rows = text.removesuffix("\n").split("\n")
        if re.fullmatch(r"(?:.*[/\\])?tb\.v:\d+: \$finish called at \d+ \(\d+\w+\)", rows[-1]):
            rows.pop()
        for index, line in enumerate(rows, 1):
            if line == result and index == len(rows):
                continue
            if vectors and re.fullmatch(r"VEC(?: [0-9a-f]{2}){5}", line):
                continue
            return f"extra output at line {index}"
        return None if "1" in passed[4] else STUCK
    if result.partition("WRAPPER PASS key=")[0].strip() and "WRAPPER PASS key=" in result:
        return f"extra output at line {lines.index(result) + 1}"
    failed = re.fullmatch(
        r"WRAPPER FAIL errors=(\d+) checks=(\d+) known=(\d+) moved=([01]+)(?: opposite=([01]+))?", result
    )
    if any(re.match(r"^MISMATCH at [0-9]+: synthesized ", line) for line in lines):
        return "synthesized"
    if not failed:
        return "mismatch" if differs else "incomplete"
    errors, checks, known = map(int, failed.groups()[:3])
    if errors or differs:
        return "mismatch"
    moved, opposite = int(failed[4], 2), int(failed[5] or "0", 2)
    # First, because registers that never saw their reset also start unknown.
    if checks == cycles and moved and opposite & ~moved and not moved & ~opposite:
        return REVERSED
    if known < checks:
        return f"unknown: {checks - known}/{checks}"
    return STUCK if checks == cycles and not moved else "incomplete"


STUCK = "stuck"
REVERSED = "reversed"


def pin_result(path, key, error, *, vectors=False):
    """Keep a reported failure even if the simulator stopped before its final verdict."""
    text, mark = snapshot(path)
    if not mark and not error:
        try:
            if path.lstat().st_size > PIN_TRANSCRIPT_BYTES:
                error = "pin transcript over 1 MiB"
        except OSError:
            pass
    if not error or re.search(r"^(MISMATCH at |WRAPPER FAIL )", text, re.M):
        error = refusal(text, key, vectors=vectors) or error
    return text, mark, error


def mismatch(error, layout, out, what):
    """The message for a comparison that did not pass."""
    log = out / "log.txt"
    if error.startswith("extra output at line "):
        line = error.split()[-1]
        return (f"Unexpected simulator output at line {line} of tb.txt. Remove design messages such as $display"
                " and resolve simulator warnings before layout. Only the pin testbench should print.")
    if error in ("exited with status 21", "exited with status 22"):
        return f"The pin test did not compile cleanly. Fix compiler errors and warnings before layout. See {log}"
    if error == "pin transcript over 1 MiB":
        return "The pin transcript exceeds 1 MiB. Remove simulation messages from the design and run the test again."
    if error == "incomplete":
        return f"The pin test ended without a complete result (incomplete). Check tb.txt and {log}"
    if error == STUCK and not resettable(layout):
        return (f"No output of {layout['top']} changed during the activity check (stuck)."
                " The pin test cannot distinguish this design from constant wiring."
                " Use a testbench that exercises the outputs.")
    if error.startswith("unknown") and not resettable(layout):
        return (f"The pin test saw unknown output bits ({error}). All outputs must be known from the first comparison."
                " Check the reset and any pipeline stages without a reset.")
    level, released = ("0", "1") if layout["reset_active_low"] else ("1", "0")
    if error == "synthesized":
        return ("The source and synthesized circuit gave different outputs. Check reset and initialization."
                " Simulation can start a two-state register at zero even when its hardware state is unknown.")
    if error == REVERSED:
        return (
            f"The reset of {layout['top']} looks reversed ({error}). From its name, {layout['reset']} is taken"
            f" to reset the design at {level}. In simulation some output bits changed only with it at {level},"
            f" and none changed only with it at {released}. Check that the design uses that level, or rename"
            " the port: rst resets at 1 and rst_n at 0. A design that passes data only during its reset can"
            " look the same. It is accepted when the port resets a register directly."
        )
    if error != STUCK:
        text = f"The {what} wrapper does not match the bare design in simulation ({error}). See {log}"
        if error.startswith("unknown") and resettable(layout):
            text += f" From its name, {layout['reset']} is taken to reset the design at {level}. Check that too."
        return text
    return (
        f"No output of {layout['top']} changed in simulation while its reset was released"
        f" ({error}). From its name, {layout['reset']} is taken to reset the design at {level}."
        " Check that the design uses that level. A design that needs a special input sequence,"
        f" or more than {CYCLES // 2} clocks, to change an output cannot be told apart from one"
        " held in reset, so it is refused too."
    )


def motion(layout, text):
    """Which output bits changed at their selected pins with the reset released."""
    seen = re.search(r"^WRAPPER PASS .* moved=([01]+)$", text, re.M)[1][::-1]
    names = _signals(layout["outputs"])
    return {
        "outputs_moved": seen.count("1"),
        "outputs_still": [name for name, bit in zip(names, seen, strict=True) if bit == "0"],
    }


def pin_command(wrapper, show):
    """Apply the routed replay's compiler and simulator rules before layout."""
    return (
        f"iverilog -g2012 -s tb -o /out/tb.vvp /out/tb.v /out/{wrapper} /task/design/*.v"
        " > /out/pin-compile.txt 2>&1 || { cat /out/pin-compile.txt >&2; exit 21; }\n"
        "if [ -s /out/pin-compile.txt ]; then cat /out/pin-compile.txt >&2; exit 22; fi\n"
        f"vvp -i -N /out/tb.vvp > /out/tb.txt 2>&1 || exit 23\n{show} /out/tb.txt"
    )


def routed_message(error):
    if error == "exited with status 21":
        return "The routed circuit could not be compiled. Check the build log."
    if error == "exited with status 22":
        return "The compiler reported warnings for the routed circuit. Check the build log."
    if error == "exited with status 23":
        return "The routed simulator stopped with an error. Check routed.txt."
    return error


def simulate(task, layout, out, run_id):
    """Simulate the wrapper against the bare design. Returns the number of checks.

    The transcript that passed and its hash are left in the layout, for the result.
    """
    core = wrapper(layout)
    key = seal(task, core, bench(layout))
    (out / "chip_core.sv").write_text(core)
    (out / "tb.v").write_text(bench(layout, key=key))
    script = pin_command("chip_core.sv", "cat")
    error = container(task, out, f"chip-die-sim-{run_id}", script, 600)
    text, mark, error = pin_result(out / "tb.txt", key, error)
    if error:
        raise ValueError(mismatch(error, layout, out, "pad"))
    layout["transcript"] = {"text": text, "sha256": mark, "key": key}
    return CYCLES


# The routed netlist is one flat module: its ports, its nets and cells of the kit.
_NET = r"(?:\\\S+\s|\w+)(?:\s*\[\d+\])?"
ROUTED_CELL = re.compile(
    r"^[ \t]*(gf180\w+)\s+(\\\S+\s|\w+)\s*\(((?:\s*\.\w+\s*\((?:\\\S+\s|[^()\\])*\),?)*)\s*\);", re.M
)
ROUTED_PIN = re.compile(r"\.(\w+)\s*\(((?:\\\S+\s|[^()\\])*)\)")
ROUTED_HEAD = re.compile(r"\A\s*module\s+chip_top\s*\(([\w\s,]*)\);")
ROUTED_LINE = re.compile(rf"wire\s+(?:\[\d+:\d+\]\s*)?{_NET}\s*;|assign\s+{_NET}\s*=\s*(?:{_NET}|1'b[01])\s*;")
ROUTED_PORT = re.compile(r"inout\s+(?:\[(\d+):0\]\s*)?(\w+)\s*;")
NETLIST_BYTES = 256 << 20  # 3 MB on the smallest slot
# Drawings that the template places. They have no pins at all, and the kit has no model of them.
# These are the only stubs. Any other cell without a model stops the simulation.
DRAWINGS = tuple(f"gf180mcu_ws_ip__{name}" for name in ("marker", "project_id", "qrcode_id", "shuttle_id"))
# Every cell type that carries a signal pad, with its pin on the outside.
BOND = {f"{PADS}__in_s": "PAD", f"{PADS}__in_c": "PAD", f"{PADS}__bi_24t": "PAD", f"{PADS}__asig_5p0": "ASIG5V"}
MODELS = tuple(
    f"/foss/pdks/{PDK}/libs.ref/{library}/verilog/{name}.v"
    for library, name in ((CELLS, "primitives"), (CELLS, CELLS), (PADS, PADS))
)


def routed_command(files, show):
    """Run the same pin bench on the die and tile netlists with their respective cell models."""
    # Reset switches after the design, which can leave its time scale, net type or macros set.
    # Keep the bench path so the simulator closing line names the same file as in tb.txt.
    return f"""\
printf '%s\\n' '`resetall' '`timescale 1ns/1ps' '`default_nettype wire' '`undef USE_POWER_PINS' \\
    '`define FUNCTIONAL' '`define UNIT_DELAY #0.01' > /tmp/switches.v || exit 21
if ! iverilog -g2012 -gno-specify -s tb -o /tmp/gates.vvp /out/tb.v /task/design/*.v /tmp/switches.v \\
    {files} > /tmp/compile.txt 2>&1; then cat /tmp/compile.txt >&2; exit 21; fi
if [ -s /tmp/compile.txt ]; then cat /tmp/compile.txt >&2; exit 22; fi
set -C && vvp -i -N /tmp/gates.vvp > /out/routed.txt 2>&1 || exit 23
{show} /out/routed.txt
"""


ROUTED = routed_command("/out/pads.v /out/chip/final/nl/chip_top.nl.v " + " ".join(MODELS), "cat")


def check_routed(text, layout, analog):
    """Refuse a routed netlist that is not one flat chip_top with every pad of the slot in place.

    The bare design is compiled beside it. A netlist that still held a module of the design
    would be compared with itself, so only cells of the kit may be in it.
    """
    head = ROUTED_HEAD.match(text)
    if not head:
        raise ValueError("the routed netlist does not start with chip_top")
    groups, cells, ports, ends = _pads(layout), {}, {}, 0
    for kind, name, pins in ROUTED_CELL.findall(text, head.end()):
        name = name.strip()
        if name in cells:
            raise ValueError(f"the routed netlist has two cells named {name}")
        if kind in DRAWINGS and pins.strip():
            raise ValueError(f"{kind} has pins in the routed netlist")
        if kind not in DRAWINGS and not kind.startswith((f"{CELLS}__", f"{PADS}__")):
            raise ValueError(f"the routed netlist has an unknown cell {kind}")
        cells[name] = kind, pins
    for line in ROUTED_CELL.sub("", text[head.end() :]).splitlines():
        line = line.strip()
        port = ROUTED_PORT.fullmatch(line)
        if port and port[2] not in ports:
            ports[port[2]] = int(port[1]) + 1 if port[1] else None
        elif line == "endmodule":
            ends += 1
        elif line and (ends or not ROUTED_LINE.fullmatch(line)):
            raise ValueError(f"the routed netlist has a line that is not a net or a cell: {line[:80]}")
    wanted = {"clk_PAD": None, "rst_n_PAD": None, "analog_PAD": analog}
    wanted |= {f"{name}_PAD": len(groups[name]) for name in ("input", "bidir")}
    if ends != 1 or ports != wanted or sorted(head[1].replace(",", " ").split()) != sorted(wanted):
        raise ValueError("the ports of the routed netlist are not those of the slot")
    pads = {"clk_pad": (f"{PADS}__in_s", "clk_PAD"), "rst_n_pad": (f"{PADS}__in_c", "rst_n_PAD")}
    for group, folder, kind, size in (
        ("input", "inputs", "in_c", len(groups["input"])), ("bidir", "bidir", "bi_24t", len(groups["bidir"])),
        ("analog", "analog", "asig_5p0", analog),
    ):  # fmt: skip
        pads |= {f"\\{folder}[{i}].pad": (f"{PADS}__{kind}", f"{group}_PAD[{i}]") for i in range(size)}
    found = {}
    for name, (kind, pins) in cells.items():
        if kind in BOND:
            nets = [net for pin, net in ROUTED_PIN.findall(pins) if pin == BOND[kind]]
            found[name] = kind, "".join(nets[0].split()) if len(nets) == 1 else None
    if found != pads:
        first = min(name for name in found.keys() | pads.keys() if found.get(name) != pads.get(name))
        raise ValueError(f"pad {first} of the routed netlist is not the one of the slot")


def pad_adapter(layout, analog):
    """A chip_core for the unchanged bench that holds the routed chip_top, pads included.

    It drives and reads the die at its bond pads. An output is read behind its pad driver.
    The controls, and the data of a pad that is not an output, are read at the pins of the pad cell.
    """
    groups = _pads(layout)
    n_in, n_bidir = len(groups["input"]), len(groups["bidir"])
    outs = {i for i, pad in groups["bidir"].items() if pad["use"] == "out"}

    def pins(folder, size, pin):
        return [f"die.\\{folder}[{i}].pad .{pin}" for i in range(size)]

    def assign(name, items):
        return f"    assign {name} = {{\n        " + ",\n        ".join(reversed(items)) + "\n    };\n"

    drives = "".join(f"    assign bidir_pad[{i}] = bidir_in[{i}];\n" for i in range(n_bidir) if i not in outs)
    shown = [f"bidir_pad[{i}]" if i in outs else pin for i, pin in enumerate(pins("bidir", n_bidir, "A"))]
    seen = "".join(assign(f"input_{pin.lower()}", pins("inputs", n_in, pin)) for pin in ("PU", "PD"))
    seen += "".join(
        assign(f"bidir_{pin.lower()}", pins("bidir", n_bidir, pin)) for pin in ("OE", "CS", "SL", "IE", "PU", "PD")
    )
    stubs = "".join(f"module {name} ();\nendmodule\n" for name in DRAWINGS)
    return f"""\
// Generated by Silicø for slot {layout["slot"]}. It stands in for chip_core.sv in tb.v and
// holds the routed chip_top with its pads. Do not compile it beside chip_core.sv.
`timescale 1ns/1ps
`default_nettype none
module chip_core #(
    parameter NUM_INPUT_PADS = {n_in},
    parameter NUM_BIDIR_PADS = {n_bidir},
    parameter NUM_ANALOG_PADS = 1
    )(
    input  wire clk,
    input  wire rst_n,
    input  wire [{n_in - 1}:0] input_in,
    output wire [{n_in - 1}:0] input_pu, input_pd,
    input  wire [{n_bidir - 1}:0] bidir_in,
    output wire [{n_bidir - 1}:0] bidir_out, bidir_oe, bidir_cs, bidir_sl, bidir_ie, bidir_pu, bidir_pd,
    inout  wire [0:0] analog
);
    wire clk_pad, rst_n_pad;
    wire [{n_in - 1}:0] input_pad;
    wire [{n_bidir - 1}:0] bidir_pad;
    wire [{analog - 1}:0] analog_pad;
    assign clk_pad = clk;
    assign rst_n_pad = rst_n;
    assign input_pad = input_in;
    // The die alone drives its output pads. Every other pad gets the value of the bench.
{drives}
    chip_top die (
        .clk_PAD(clk_pad), .rst_n_PAD(rst_n_pad), .input_PAD(input_pad),
        .bidir_PAD(bidir_pad), .analog_PAD(analog_pad)
    );

    // The bench has one analog pad for the {analog} of the slot. Nothing may drive any of them.
    assign analog = (analog_pad === {analog}'b{"z" * analog}) ? 1'bz : 1'bx;
{seen}{assign("bidir_out", shown)}endmodule

// Drawings on the die without a single pin.
{stubs}`default_nettype wire
"""


def routed(task, layout, analog, out, run_id):
    """Run the pad comparison again on the routed die. Returns why it failed, or None, and the files read.

    The testbench is the file that the wrapper passed on, so a good run prints the same bytes.
    The cells and the pads are the kit's functional models: no wire delay, cell delay or timing check.
    `analog` is the number of analog pads of the slot.
    """
    work = out / "chip"
    netlist, pads, said = work / "final" / "nl" / "chip_top.nl.v", out / "pads.v", out / "routed.txt"
    if any(os.path.lexists(path) for path in (pads, said)):
        return "pads.v or routed.txt was already there", []
    try:
        data = _report(netlist, work, NETLIST_BYTES)
        files = [(netlist, hashlib.sha256(data).hexdigest())]
        check_routed(data.decode("ascii"), layout, analog)
        text = pad_adapter(layout, analog).encode()
        with open(pads, "xb") as handle:
            handle.write(text)
        files.append((pads, hashlib.sha256(text).hexdigest()))
    except FileNotFoundError:
        return "no routed netlist", []
    except UnicodeDecodeError:
        return "the routed netlist is not plain text", files
    except OSError:
        return "the routed files cannot be read", []
    except ValueError as error:
        return str(error), files
    error = container(task, out, f"chip-die-routed-{run_id}", ROUTED, 1800)
    _, mark, error = pin_result(said, layout["transcript"]["key"], error)
    if mark:
        files.append((said, mark))
    if not error and mark != layout["transcript"]["sha256"]:
        error = "the transcript differs from tb.txt"
    return error, files


def _cut(text, marker, what):
    if text.count(marker) != 1:
        raise ValueError(f"The chip template changed: {what} is not where it was.")
    return text[: text.index(marker)]


def _drop(text, line):
    if text.count(line) != 1:
        raise ValueError("The chip template changed: the logo is not where it was.")
    return text.replace(line, "")


# The files of the copied template that prepare() writes or edits, and the folders that the build reads.
WRITTEN = (
    "src/chip_core.sv", "src/chip_top.sv", "src/generated_defines.svh", "librelane/config.yaml",
    "librelane/macros/macros_5v.yaml", "librelane/pdn/pdn_cfg.tcl",
)  # fmt: skip
READ = ("src", "librelane", "ip")


def prepare(folder, work, task, layout, clock_ns):
    """Copy the template and put the design and its wrapper inside."""
    shutil.copytree(
        folder, work,
        ignore=shutil.ignore_patterns(".git", ".github", "cocotb", "flake.*", "*.nix", "runs", "final", ".DS_Store"),
    )  # fmt: skip
    # The memory macros are packaged differently in the tool image and no design here uses them.
    macros = work / "librelane" / "macros" / "macros_5v.yaml"
    kept = _cut(macros.read_text(), "  # 5V SRAM", "the memory macro")
    # The template marks its logo as removable. The QR code, the IDs and the marker are
    # required for a wafer.space run and stay.
    head = _cut(kept, f"  {LOGO}:", "the logo")
    if sum(1 for row in kept[len(head) :].splitlines() if re.match(r"  \S", row)) != 1:
        raise ValueError("The chip template changed: the logo is not where it was.")
    macros.write_text(head.rstrip("\n") + "\n")
    top = work / "src" / "chip_top.sv"
    top.write_text(
        _drop(top.read_text(), f"    (* keep *) {LOGO} wafer_space_logo ();\n")
    )
    grid = work / "librelane" / "pdn" / "pdn_cfg.tcl"
    grid.write_text(
        _cut(
            grid.read_text(),
            "define_pdn_grid \\\n    -macro \\\n    -default",
            "the macro power grid",
        )
    )
    files = sources(task)
    (work / "src" / "design").mkdir()
    for path in files:
        shutil.copy(path, work / "src" / "design" / path.name)
    (work / "src" / "chip_core.sv").write_text(wrapper(layout))
    slot_define = f"SLOT_{layout['slot'].upper()}"
    (work / "src" / "generated_defines.svh").write_text(
        f"// Written by Silicø\n`define {slot_define}\n`define SRAM_gf180mcu_fd_ip_sram\n"
    )
    config = work / "librelane" / "config.yaml"
    text = _drop(config.read_text(), f"- {LOGO}\n")
    core, period = "- dir::../src/chip_core.sv\n", "CLOCK_PERIOD: 40 "
    if text.count(core) != 1 or text.count(period) != 1:
        raise ValueError(
            "The chip template changed: the flow configuration is not readable."
        )
    text = text.replace(
        core, core + "".join(f"- dir::../src/design/{p.name}\n" for p in files)
    )
    if "EXTRA_EXCLUDED_CELLS" in text:
        raise ValueError(
            "The chip template changed: the flow configuration is not readable."
        )
    text = text.replace(period, f"CLOCK_PERIOD: {clock_ns:g} # was 40 ")
    # Keep data and clock on the same side of the GF180 pad receivers.
    # The template selects get_ports only when CLOCK_NET equals CLOCK_PORT.
    clock = "CLOCK_PORT: clk_PAD\nCLOCK_NET: clk_pad/Y\n"
    if text.count(clock) != 1:
        raise ValueError("The chip template changed: check where the die clock starts.")
    text = text.replace(clock, "CLOCK_PORT: clk_PAD\nCLOCK_NET: clk_PAD\n")
    config.write_text(text.rstrip("\n") + SLOW_BUFFERS)


def external_clock(path, period):
    """Check the saved clock origin, even for direct CLI builds without a ZIP."""
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 1_000_000:
            return False
        sdc = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError, RuntimeError):
        return False
    # Only the flat commands emitted by write_sdc are expected. In particular
    # an unset_propagated_clock, a second command or a continued comment must
    # not turn a nominal propagated clock back into an ideal one.
    commands = [s.strip() for s in sdc.splitlines() if s.strip() and not s.lstrip().startswith("#")]
    allowed = {"current_design", "create_clock", "set_propagated_clock",
               "set_clock_transition", "set_clock_uncertainty", "set_input_delay",
               "set_output_delay", "set_load", "set_timing_derate", "set_max_transition",
               "set_max_capacitance", "set_max_fanout"}
    if "\\" in sdc or any(s.split()[0] not in allowed or re.search(r"[;$]", s) for s in commands):
        return False
    for line in commands:
        # A nested Tcl command could undo propagation after the clock line.
        other = re.sub(r"\[(?:get_(?:ports|clocks) \{\w+(?:\[\d+\])?\}|current_design)\]", "", line)
        if "[" in other or "]" in other:
            return False
        if line.startswith("set_clock_uncertainty") and line != "set_clock_uncertainty 0.2500 clk_PAD":
            return False
        if line.startswith(("set_input_delay", "set_output_delay")):
            data = line.split()
            wanted = 0 if "-min" in data else float(f"{period:g}") * 0.2
            if (len(data) < 3 or not re.fullmatch(r"\d+(?:\.\d+)?", data[1])
                    or abs(float(data[1]) - wanted) > 0.000051 + wanted * 2**-23):
                return False
    clocks = [s for s in commands if s.startswith("create_clock")]
    propagated = [s for s in commands if s.startswith("set_propagated_clock")]
    spec = re.fullmatch(r"create_clock -name clk_PAD -period (\d+(?:\.\d+)?) \[get_ports \{clk_PAD\}\]",
                        clocks[0]) if len(clocks) == 1 else None
    expected = float(f"{period:g}")
    return bool(spec and abs(float(spec[1]) - expected) <= 0.000051 + expected * 2**-23
                and propagated == ["set_propagated_clock [get_clocks {clk_PAD}]"])


def read_metrics(path):
    """The final metrics of a build. Anything but a JSON object is refused."""
    metrics = json.loads(path.read_text())
    if not isinstance(metrics, dict):
        raise ValueError("no final metrics")
    return metrics


def count(metrics, key):
    """A count of violations, or None: JSON false, 0.0, "0" and -1 are not counts."""
    value = metrics.get(key)
    return value if type(value) is int and value >= 0 else None


def reading(metrics, key):
    """A finite number, or None."""
    value = metrics.get(key)
    return value if type(value) in (int, float) and math.isfinite(value) else None


def unfinished(path, top):
    """Why a file is not a finished GDSII layout of a top cell, or None when it is.

    It must start with a HEADER record, define the cell and end with ENDLIB, so an
    empty, cut or foreign file is not taken for a layout. Shapes are not looked at.
    """
    name = top.encode() + b"\0" * (len(top) % 2)
    cell = (len(name) + 4).to_bytes(2, "big") + b"\x06\x06" + name
    try:
        with open(path, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            end = len(data)
            while end and data[end - 1] == 0:  # some tools fill the last block with zeros
                end -= 1
            whole = (
                data[:4] == b"\0\x06\0\x02"
                and data[max(end - 3, 0) : end + 1] == b"\0\x04\x04\0"
                and data.find(cell) > 0
            )
    except OSError:
        return "no final layout"
    except ValueError:  # an empty file cannot be mapped
        whole = False
    return None if whole else "the final layout is not a complete GDS file"


def judge(metrics):
    """Whole-die checks from LibreLane's metrics. A missing or invalid count fails its check."""
    checks = [
        {
            "label": label,
            "metric": key,
            "value": count(metrics, key),
            "ok": count(metrics, key) == 0,
        }
        for label, key in CHECKS
    ]
    notes = [
        {"label": label, "metric": key, "value": count(metrics, key)}
        for label, key in NOTES
    ]
    return checks, notes


def digest(path):
    block = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            block.update(chunk)
    return block.hexdigest()


# The step of a build, the report it leaves, and the name that report is kept under. Step
# folders start with a number that depends on the flow. Of a step that ran twice the last counts.
REPORTS = (
    ("misc-reportmanufacturability", "manufacturability.rpt", "manufacturability.rpt"),
    ("magic-drc", "reports/drc.magic.rpt", "drc.magic.rpt"),
    ("klayout-drc", "reports/drc.klayout.json", "drc.klayout.json"),
    ("klayout-density", "reports/density.klayout.json", "density.klayout.json"),
    ("klayout-antenna", "reports/antenna.klayout.json", "antenna.klayout.json"),
    ("openroad-checkantennas", "reports/antenna_summary.rpt", "antenna.rpt"),
    ("klayout-xor", "xor.xml", "xor.klayout.xml"),
    ("magic-spiceextraction", "feedback.txt", "overlap.magic.rpt"),
    ("netgen-lvs", "reports/lvs.netgen.rpt", "lvs.netgen.rpt"),
    ("openroad-stapostpnr", "summary.rpt", "timing-summary.rpt"),
)
REPORT_BYTES = 16 << 20  # each. The largest of the bundled designs is under 1 MB.


def _last_step(run, name):
    """The folder of the last step of that name in a LibreLane run, or None."""
    found = []
    for path in run.iterdir():
        match = re.fullmatch(rf"(\d+)-{re.escape(name)}(?:-\d+)?", path.name)
        if match and path.is_dir() and not path.is_symlink():
            found.append((int(match[1]), path))
    return max(found)[1] if found else None


def _report(path, work, limit=None):
    """The bytes of a report that a build left. A link, an odd file or a huge one raises OSError."""
    if path.resolve() != work.resolve() / path.relative_to(work):
        raise OSError("it is a link")
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("it is not a plain file")
        limit = limit or REPORT_BYTES
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise OSError(f"it is larger than {limit} bytes")
    return data


def keep_reports(work, out, run=None):
    """Copy the sign-off reports and the timing checks of every corner out of the step folders.

    `run` is the LibreLane run folder, by default the last one of a die build. Returns the
    folder of the reports, or None without a run. The build log names a report that was
    there and could not be kept.
    """
    whole_die = run is None
    if run is None:
        runs = work / "librelane" / "runs"
        run = max((p for p in runs.glob("*") if p.is_dir()), default=None)
    if run is None or not run.is_dir() or run.resolve() != work.resolve() / run.relative_to(work):
        return None
    found = [(run / "resolved.json", "resolved.json")]
    for step, name, kept in REPORTS:
        folder = _last_step(run, step)
        if folder:
            found.append((folder / name, kept))
    timing = _last_step(run, "openroad-stapostpnr")
    if timing:
        found += [(p, f"timing-{p.parent.name}.rpt") for p in sorted(timing.glob("*/checks.rpt"))]
        # checks.rpt has setup paths only. Keep the actual hold paths so that
        # the handoff checker can locate the receiver on the capture clock.
        if whole_die:
            found += [(p, f"timing-hold-{p.parent.name}.rpt") for p in sorted(timing.glob("*/min.rpt"))]
    reports, lost = out / "reports", []
    try:
        reports.mkdir()  # a folder or link already there is not ours
    except FileExistsError:
        found, reports, lost = [], None, ["reports: the folder was already there"]
    for path, kept in found:
        try:
            data = _report(path, work)
            with open(reports / kept, "xb") as handle:
                handle.write(data)
        except FileNotFoundError:
            continue  # this flow does not write it
        except OSError as error:
            lost.append(f"{path.relative_to(work)}: {error}")
    if lost:
        with open(out / "log.txt", "a") as log:
            log.writelines(f"\nReport not kept, {line}\n" for line in lost)
    return str(reports) if reports else None


def timing_saved(reports, metrics):
    """Only retire the working directory when both sets of timing reports survived."""
    setup = {key.split(":", 1)[1] for key in metrics if key.startswith("timing__setup__ws__corner:")}
    hold = {key.split(":", 1)[1] for key in metrics if key.startswith("timing__hold__ws__corner:")}
    if not reports or not setup or setup != hold:
        return False
    try:
        return all(re.fullmatch(r"[a-zA-Z0-9_.-]+", corner)
                   and _report(Path(reports) / f"timing-{prefix}{corner}.rpt", Path(reports)).strip()
                   for corner in setup for prefix in ("", "hold-"))
    except OSError:
        return False


def run(
    task,
    *,
    slot=DEFAULT_SLOT,
    clock_ns=40.0,
    only_plan=False,
    timeout=7200,
    started=None,
):
    """Build and check a die for a task's current design.

    `started` is called with the run folder as soon as it exists, so a caller can
    follow the log while the build runs.
    """
    if isinstance(task, str):
        task = cli.load_task(task)
    if not 1 <= clock_ns <= 10000:
        raise ValueError("The clock period must be between 1 and 10000 ns.")
    sources(task)
    folder = template()
    choices = slots(folder)
    if slot not in choices:
        raise ValueError(
            f"Unknown slot {slot!r}. Choose one of: {', '.join(sorted(choices))}"
        )
    task, tools = pin(task)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out = cli.RUNS / task["name"] / f"die-{run_id}"
    out.mkdir(parents=True)
    if started:
        started(out)
    start = time.monotonic()
    task, hashes = freeze(task, out)
    layout = plan(survey(task, out, run_id), choices[slot])
    layout["gate_reference"] = gate_reference(out)
    simulated = simulate(task, layout, out, run_id)
    generated = marks(out, *(out / name for name in ("chip_core.sv", "tb.v")))
    generated["tb.txt"] = layout["transcript"]["sha256"]
    result = {
        "task": task["name"],
        "run_id": run_id,
        "process": PDK,
        "slot": slot,
        "die_um": choices[slot]["die_um"],
        "power_pads": choices[slot]["power"],
        "clock_ns": clock_ns,
        "mode": layout["mode"],
        "clock": layout["clock"],
        "reset": layout["reset"],
        "reset_active_low": layout["reset_active_low"] if layout["reset"] else None,
        "registers": layout["registers"],
        **motion(layout, layout["transcript"]["text"]),
        "in_bytes": layout["in_bytes"],
        "out_bytes": layout["out_bytes"],
        "pads": layout["pads"],
        "wrapper_checks": simulated,
        "generic_checks": simulated,
        "function_checked": False,
        "scope": SCOPE,
        "sources": hashes,
        "source_sha256": fingerprint(hashes),
        "generated": generated,
        "template": f"{REPO}@{REV}",
        **tools,
        "folder": str(out),
        "log": str(out / "log.txt"),
    }
    if only_plan:
        result["duration_s"] = round(time.monotonic() - start, 1)
        if not intact(task, hashes, *((out / name, mark) for name, mark in generated.items())):
            result |= {"error": CHANGED, "passed": False}
        (out / "die.json").write_text(json.dumps(result, indent=1))
        return result
    work = out / "chip"
    prepare(folder, work, task, layout, clock_ns)
    built = [(work / "src" / "design" / p.name, hashes.get(p.name)) for p in sources(task)]
    generated |= marks(out, *(work / name for name in WRITTEN))
    generated["chip/src/chip_core.sv"] = generated["chip_core.sv"]
    built += [(out / name, mark) for name, mark in generated.items()]
    # The rest of the template too. The build only adds files beside these.
    built += [(p, digest(p)) for name in READ for p in sorted((work / name).rglob("*")) if p.is_file()]
    command = (
        f"librelane librelane/slots/slot_{slot}.yaml librelane/macros/macros_5v.yaml"
        f" librelane/config.yaml --pdk {PDK} --pdk-root /foss/pdks --manual-pdk"
        f" --scl {CELLS} --pad {PADS} --save-views-to /work/final"
    )
    error = container(
        task, out, f"chip-die-{run_id}", pdk_stamp(PDK) + f"cd /work && {command}", timeout,
        mounts=((work, "/work"),), cpus=6, memory="12g",
    )  # fmt: skip
    metrics = {}
    try:
        metrics = read_metrics(work / "final" / "metrics.json")
    except (OSError, ValueError):
        error = error or "no final metrics"
    checks, notes = judge(metrics)
    gds = work / "final" / "gds" / "chip_top.gds"
    render = work / "final" / "render" / "chip_top.png"
    error = error or unfinished(gds, "chip_top")
    if not error:
        if external_clock(work / "final/sdc/chip_top.sdc", clock_ns):
            result["clock_reference"] = "clk_PAD"
        else:
            error = CLOCK_ERROR
    if not error and not intact(task, hashes, *built):
        error = CHANGED
    result |= {
        "duration_s": round(time.monotonic() - start, 1),
        "checks": checks,
        "notes": notes,
        "passed": error is None and all(check["ok"] for check in checks),
        "cells": reading(metrics, "design__instance__count__stdcell"),
        "pad_cells": reading(metrics, "design__instance__count__padcells"),
        "core_utilization": reading(metrics, "design__instance__utilization__stdcell"),
        "setup_slack_ns": reading(metrics, "timing__setup__ws"),
        "hold_slack_ns": reading(metrics, "timing__hold__ws"),
    }
    if error:
        result["error"] = error
    if gds.is_file():
        result["gds"] = str(gds)
        result["gds_sha256"] = digest(gds)
    if render.is_file():
        result["render"] = str(render)
    if result["passed"]:
        refused, read = routed(task, layout, choices[slot]["analog"], out, run_id)
        if refused:
            result["routed_error"] = routed_message(refused)
        else:
            result["routed_checks"] = CYCLES
        if not intact(task, hashes, *built, *read, (gds, result["gds_sha256"])):
            result["error"] = CHANGED
            result.pop("routed_checks", None)  # it was of files that are no longer there
        result["passed"] = result.get("routed_checks") == CYCLES
        result["duration_s"] = round(time.monotonic() - start, 1)
    if result["passed"]:
        # The step folders take several hundred megabytes. Keep the reports and the final views.
        result["reports"] = keep_reports(work, out)
        if timing_saved(result["reports"], metrics):
            shutil.rmtree(work / "librelane" / "runs", ignore_errors=True)
        else:
            result.update(passed=False, error=TIMING_ERROR)
            with open(out / "log.txt", "a") as log:
                log.write(f"\n{TIMING_ERROR}\n")
    (out / "die.json").write_text(json.dumps(result, indent=1))
    return result


def pad_table(result):
    rows = [("PAD", "USE", "SIGNAL")]
    rows += [
        (p["pad"], p["use"], p["signal"] or "-")
        for p in result["pads"]
        if p["use"] != "unused"
    ]
    spare = sum(p["use"] == "unused" for p in result["pads"])
    rows = i18n.cells(rows)
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = [
        "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows
    ]
    return lines + [f"{spare} signal pads spare, held low by a weak pull-down"]


def assumptions(result):
    """What the build took from the port names, and what the simulation saw of it, as lines of text."""
    if "registers" not in result:
        return []
    if not result["registers"]:
        return ["Clock: the design has no registers of its own"]
    lines = [f"Clock: {result['clock']}, for all {result['registers']} registers"]
    if not result["reset"]:
        return lines + ["Reset: no input has a known reset name. A reset under another name is an ordinary data pin."]
    lines.append(
        f"Reset: {result['reset']}, taken as active low from its name"
        if result["reset_active_low"]
        else f"Reset: {result['reset']}, taken as active high from its name"
    )
    still = result["outputs_still"]
    lines.append(f"Output bits that changed with reset released: {result['outputs_moved']} of {result['outputs_moved'] + len(still)}")
    if still:
        names = ", ".join(still[:8]) + (", ..." if len(still) > 8 else "")
        lines.append(f"Routing is unconfirmed for these bits: {names}. Check the reset and drive both levels if possible.")
    return lines


def origin(result):
    """The version and the tool image behind a result, as lines of text."""
    return [f"Silicø {result['silico']}, tool image {result['image_id']}"] if result.get("image_id") else []


def routed_lines(result):
    """What the simulation of the routed die showed. Empty when it did not run."""
    if "routed_error" in result:
        return [f"Routed netlist simulation: FAILS ({result['routed_error']})"]
    if not result.get("routed_checks"):
        return []
    return [
        f"Routed netlist simulation: {result['routed_checks']} clocks match the bare design",
        "It uses the kit's functional cell models. It does not include wire or cell delays.",
    ]


def report(result):
    """The result as lines of text."""
    width, height = result["die_um"]
    lines = [
        f"{result['task']} on {result['process']}, slot {result['slot']}:"
        f" {width / 1000:g} mm by {height / 1000:g} mm",
        "Pads: one for each port bit"
        if result["mode"] == "direct"
        else f"Pads: byte bus, {result['in_bytes']} input bytes and {result['out_bytes']} output bytes",
        f"Wrapper simulation: {result['wrapper_checks']} clocks match the bare design",
        *routed_lines(result),
        *assumptions(result),
        SCOPE,
        *origin(result),
        "",
        *pad_table(result),
    ]
    if all(check["value"] is None for check in result.get("checks", [])):
        return lines
    rows = [("CHECK", "COUNT", "RESULT")]
    for check in result["checks"]:
        value = "-" if check["value"] is None else f"{check['value']:g}"
        rows.append((check["label"], value, "pass" if check["ok"] else "FAIL"))
    for note in result["notes"]:
        if note["value"]:
            rows.append((note["label"], f"{note['value']:g}", "note"))
    rows = i18n.cells(rows)
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines += [""] + [
        "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows
    ]
    if None not in (result.get("setup_slack_ns"), result.get("hold_slack_ns")):
        if result.get("clock_reference") == "clk_PAD":
            lines.append(
                f"\nSetup slack {result['setup_slack_ns']:.2f} ns and hold slack"
                f" {result['hold_slack_ns']:.2f} ns at a {result['clock_ns']:g} ns clock"
            )
            lines.append(CLOCK_NOTE)
        else:
            lines.append(CLOCK_ERROR)
    return lines


def cmd_die(args):
    result = run(args.task, slot=args.slot, clock_ns=args.clock, only_plan=args.plan)
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        if "error" in result:
            print(f"The die build did not finish: {result['error']}.")
        print("\n".join(report(result)))
        if "checks" in result:
            good = sum(check["ok"] for check in result["checks"])
            print(
                f"\n{good} of {len(result['checks'])} checks pass [{result['duration_s']}s]"
            )
            if "routed_error" in result:
                print("The routed netlist simulation did not pass. See routed.txt and the log.")
            if "gds" in result:
                print(f"gds: {result['gds']}")
            if result["passed"]:
                print(ADVICE)
        print(f"log: {result['log']}")
    sys.exit(0 if result.get("passed", True) else 1)
