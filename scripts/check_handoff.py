#!/usr/bin/env python3
"""Check a finished Studio die or shuttle package without Silicø, the kits or the network.

    python3 -I -B -S scripts/check_handoff.py handoff.zip [--sha256 EXPECTED] [--json]

It reads the ZIP in memory. Nothing is extracted or run. Exit status: 0 when every check
holds, 1 when one fails, 2 for wrong arguments.

A pass means that the package is complete and agrees with itself. The simulations and the
physical tools are not run again, and anyone can write a package that agrees with itself.
Only --sha256, with a value received some other way, ties the file to its sender.
"""

import argparse
import hashlib
import json
import math
import os
import re
import stat
import struct
import sys
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

ARCHIVE_BYTES = 1 << 30
INDEX_BYTES = 4 << 20
ENTRIES = 4096
TOTAL_BYTES = 2 << 30
LAYOUT_BYTES = 1 << 30
FILE_BYTES = 256 << 20
TRANSCRIPT_BYTES = 1 << 20
JSON_BYTES = 16 << 20
FOLDERS = ("layout", "design", "project", "reports")
HIDDEN = "The package has data outside its entries."

CLOCKS = 4000
REPLAYED = 200
SETTLE = 8
SHA = re.compile(r"[0-9a-f]{64}")
CHECKS = {
    "die": (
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
    ),
    "shuttle": (
        ("Design rules, Magic", "magic__drc_error__count"),
        ("Antenna, routed nets", "route__antenna_violation__count"),
        ("Layout against schematic", "design__lvs_error__count"),
        ("Illegal overlaps", "magic__illegal_overlap__count"),
        ("Setup violations", "timing__setup_vio__count"),
        ("Hold violations", "timing__hold_vio__count"),
    ),
}
# More counts in the raw metrics that must be zero, although Studio does not list them.
CLEAN = (
    "design__lvs_device_difference__count", "design__lvs_net_difference__count",
    "design__lvs_property_fail__count", "design__lvs_unmatched_device__count",
    "design__lvs_unmatched_net__count", "design__lvs_unmatched_pin__count",
    "route__drc_errors", "antenna__violating__nets", "antenna__violating__pins",
    "design__critical_disconnected_pin__count", "design__power_grid_violation__count", "flow__errors__count",
    "timing__unannotated_net_filtered__count",
)  # fmt: skip
# The columns of timing-summary.rpt after the corner.
COLUMNS = (
    *(f"timing__{path}{key}" for path in ("hold", "setup")
      for key in ("__ws", "_r2r__ws", "__tns", "_vio__count", "_r2r_vio__count")),
    "design__max_cap_violation__count", "design__max_slew_violation__count",
)  # fmt: skip
NOTES = (
    ("Maximum load warnings", "design__max_cap_violation__count"),
    ("Maximum slew warnings", "design__max_slew_violation__count"),
    ("Maximum fanout warnings", "design__max_fanout_violation__count"),
)
READINGS = {
    "die": {
        "cells": "design__instance__count__stdcell",
        "pad_cells": "design__instance__count__padcells",
        "core_utilization": "design__instance__utilization__stdcell",
        "setup_slack_ns": "timing__setup__ws",
        "hold_slack_ns": "timing__hold__ws",
    },
    "shuttle": {
        "cells": "design__instance__count__stdcell",
        "utilization": "design__instance__utilization",
        "setup_slack_ns": "timing__setup__ws",
        "hold_slack_ns": "timing__hold__ws",
    },
}
PROCESSES = {"die": ("gf180mcuD",), "shuttle": ("sky130A", "ihp-sg13g2", "gf180mcuD")}
LIBRARIES = {"sky130A": "sky130_fd_sc_hd", "ihp-sg13g2": "sg13g2_stdcell", "gf180mcuD": "gf180mcu_fd_sc_mcu7t5v0"}


def extractions(process):
    return ("nom",) if process == "ihp-sg13g2" else ("min", "nom", "max")
# The generated files, by their path in the run folder.
WRITTEN = {
    "die": {
        "chip_core.sv", "tb.v", "tb.txt", "chip/src/chip_core.sv", "chip/src/chip_top.sv",
        "chip/src/generated_defines.svh", "chip/librelane/config.yaml",
        "chip/librelane/macros/macros_5v.yaml", "chip/librelane/pdn/pdn_cfg.tcl",
    },
    "shuttle": {
        "project.v", "tb.v", "tb.txt", "test.txt", "build.json", "project/src/project.v",
        "project/src/config.json", "project/info.yaml", "project/docs/info.md",
        "project/test/Makefile", "project/test/tb.v", "project/test/test.py",
    },
}  # fmt: skip
WRAPPER = {"die": "chip_core.sv", "shuttle": "project.v"}
REPORTS = {"manufacturability.rpt", "drc.magic.rpt", "lvs.netgen.rpt", "overlap.magic.rpt",
           "antenna.rpt", "timing-summary.rpt"}
DIE_REPORTS = {"drc.klayout.json", "density.klayout.json", "antenna.klayout.json", "xor.klayout.xml"}
LIMITS = (
    "The package agrees with itself. No simulation or physical check was run again.",
    "The recorded pin comparisons cover the applied vectors only. They do not prove equivalence or the specification.",
    "This is not sign-off or approval to manufacture.",
)
DIE_CLOCK_ERROR = "The die clock must start at the external clk_PAD port. Rebuild the die to include the clock pad delay."


class Problem(Exception):
    """A failed check. Its text never holds a host path or a value from the package."""


def need(ok, message):
    if not ok:
        raise Problem(message)


def same(left, right):
    """Equal as JSON, so that true is not 1 and 0 is not false."""
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def safe(name):
    """A relative POSIX path that means the same file on every system."""
    return (
        0 < len(name) <= 240
        and name.isprintable()
        and not re.search(r'[\\:*?"<>|]', name)
        and all(part and part not in (".", "..") and part[-1] not in ". " for part in name.split("/"))
    )


def parse(data, what, constants=False):
    """Read an object with unique keys. Only raw timing reports may use Infinity."""

    def unique(pairs):
        found = dict(pairs)
        need(len(found) == len(pairs), f"{what} repeats a key.")
        return found

    def constant(word):
        need(constants and word == "Infinity", f"{what} is not standard JSON.")
        return float(word)

    def decimal(text):
        value = float(text)
        need(math.isfinite(value), f"{what} has a number out of range.")
        return value

    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=unique, parse_constant=constant, parse_float=decimal)
    except (ValueError, RecursionError):
        raise Problem(f"{what} is not readable JSON.") from None
    need(isinstance(value, dict), f"{what} is not a JSON object.")
    return value


def tree(data, what):
    """The root of an XML report. A document type is refused, as it can define entities."""
    text = data.decode("utf-8", "replace")
    need("<!" not in text, f"{what} has a declaration that is not allowed.")
    try:
        return ET.fromstring(text)
    except (ET.ParseError, ValueError):
        raise Problem(f"{what} is not readable XML.") from None


def local(value):
    """Whether any text in a JSON value is a path of the computer that wrote it."""
    if isinstance(value, dict):
        return any(local(item) for pair in value.items() for item in pair)
    if isinstance(value, list):
        return any(local(item) for item in value)
    return isinstance(value, str) and bool(re.match(r"[/~\\]|[A-Za-z]:[/\\]|file:", value))


class Package:
    """The entries of a ZIP, after its index has been checked against the limits."""

    def __init__(self, handle, size):
        # Read the end record first: a huge index must not reach zipfile.
        need(size <= ARCHIVE_BYTES, "The package is too large.")
        need(size >= 42, "The package is not a ZIP file.")
        handle.seek(size - 42)
        tail = handle.read(42)
        mark, disk, first, here, count, length, start, comment = struct.unpack("<4s4H2LH", tail[20:])
        need(mark == b"PK\5\6" and not comment, "The package is not a ZIP file, or it has data after its end.")
        need(tail[:4] != b"PK\6\7" and not disk and not first and here == count, "The ZIP layout is not supported.")
        need(count <= ENTRIES and length <= INDEX_BYTES, "The package has too many entries.")
        need(start + length + 22 == size, "The ZIP index is not where it should be.")
        self.zip = zipfile.ZipFile(handle)
        self.entries, folded, used, total = {}, set(), 0, 0
        for info in self.zip.infolist():
            name = info.orig_filename
            mode = info.external_attr >> 16
            need(name == info.filename and safe(name), "An entry has an unsafe name.")
            need(name == "manifest.json" or name.split("/")[0] in FOLDERS, "An entry is outside the known folders.")
            need(stat.S_IFMT(mode) in (0, stat.S_IFREG), "An entry is a link or another special file.")
            need(not info.flag_bits & 1, "An entry is encrypted.")
            need(info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED), "An entry uses unknown compression.")
            key = unicodedata.normalize("NFC", name).casefold()
            need(key not in folded, "Two entries have the same name.")
            folded.add(key)
            self.entries[name] = info
            limit = LAYOUT_BYTES if name.startswith("layout/") else FILE_BYTES
            if name in ("reports/tb.txt", "reports/routed.txt"):
                limit = TRANSCRIPT_BYTES
            total += info.file_size
            need(info.file_size <= limit and total <= TOTAL_BYTES, "The unpacked package is too large.")
            # Studio writes entries back to back, so anything between them is hidden data.
            need(info.header_offset == used and not info.extra and not info.comment, HIDDEN)
            used += 30 + len(name.encode("utf-8" if info.flag_bits & 0x800 else "cp437")) + info.compress_size
        need(len(self.entries) == count, "The ZIP index is damaged.")
        parents = {key[:at] for key in folded for at in range(len(key)) if key[at] == "/"}
        need(not parents & folded, "An entry is both a file and a folder.")
        need(used == start, HIDDEN)

    def read(self, name, limit=FILE_BYTES):
        need(name in self.entries, f"Missing from the package: {name}")
        need(self.entries[name].file_size <= limit, f"Too large: {name}")
        return self.zip.read(self.entries[name])  # also checks the CRC

    def text(self, name):
        data = self.read(name).decode("utf-8", "replace")
        return data.replace("\r\n", "\n").replace("\r", "\n")

    def digest(self, name):
        block = hashlib.sha256()
        with self.zip.open(self.entries[name]) as file:
            for chunk in iter(lambda: file.read(1 << 20), b""):
                block.update(chunk)
        return block.hexdigest()


def digests(value, what):
    need(
        isinstance(value, dict) and value and all(isinstance(v, str) and SHA.fullmatch(v) for v in value.values()),
        f"{what} has no valid list of SHA-256 values.",
    )
    return value


def check_index(package):
    """Every entry has its recorded SHA-256, and nothing is missing or left over."""
    manifest = parse(package.read("manifest.json", JSON_BYTES), "manifest.json")
    hashes = digests(manifest.get("hashes"), "manifest.json")
    need(set(hashes) == set(package.entries) - {"manifest.json"}, "The entries differ from the list in manifest.json.")
    for number, name in enumerate(sorted(hashes), 1):
        # A file name can be private, so the message gives its folder and its place in the sorted list.
        need(package.digest(name) == hashes[name],
             f"A file in {name.split('/')[0]}/ does not match its SHA-256 (number {number} by name).")  # fmt: skip
    return manifest, hashes


def check_record(manifest, result):
    """The recorded verdict and the settings that both JSON files repeat. Returns kind and top."""
    kind = manifest.get("kind")
    need(kind in ("die", "shuttle"), "The package is not a die or shuttle package.")
    options = manifest.get("options")
    need(isinstance(options, dict) and options.get("only_plan") is False, "The package is not from a full build.")
    task = result.get("task")
    need(isinstance(task, str) and re.fullmatch(r"[A-Za-z_]\w*", task, re.A), "The task name is not valid.")
    need(manifest.get("task") == task, "The task names differ.")
    need(not local(manifest) and not local(result), "The package records a path of the computer that wrote it.")
    need(result.get("passed") is True and "error" not in result and "routed_error" not in result,
         "The recorded build did not pass.")
    need(result.get("function_checked") is False, "The record must say that the function was not checked.")
    for key in ("wrapper_checks", "generic_checks", "routed_checks"):
        need(same(result.get(key), CLOCKS), f"The wrapper was not compared on {CLOCKS} clocks.")
    need(re.fullmatch(r"sha256:[0-9a-f]{64}", str(result.get("image_id"))), "The tool image ID is not valid.")
    need(result.get("process") in PROCESSES[kind], "The process is not known.")
    top = "chip_top"
    if kind == "shuttle":
        top = result.get("top")
        need(isinstance(top, str) and re.fullmatch(r"tt_um_[a-z0-9_]{1,200}", top), "The top module is not valid.")
        need(options.get("top") in (None, top), "The build does not have the requested top module.")
        need(options.get("pdk") == result["process"], "The build does not have the requested process.")
    size = "slot" if kind == "die" else "tiles"
    need(options.get(size) and options[size] == result.get(size), "The build does not have the requested size.")
    clock, asked = result.get("clock_ns"), options.get("clock_ns")
    need(type(clock) in (int, float) and math.isfinite(clock) and clock > 0, "The clock period is not valid.")
    # The shuttle's configuration holds the clock with six digits.
    matches = asked is None or type(asked) in (int, float) and f"{asked:g}" == f"{clock:g}"
    need(matches, "The build does not have the requested clock.")
    return kind, top


def check_sources(manifest, result, hashes):
    """The design files, and one digest of their `shasum -a 256` listing sorted by name."""
    sources = digests(result.get("sources"), "checks.json")
    need(same(manifest.get("sources"), sources), "The two source lists differ.")
    stored = {name[7:]: mark for name, mark in hashes.items() if name.startswith("design/")}
    need(stored == sources, "The design files differ from the source list.")
    listing = "".join(f"{sources[name]}  {name}\n" for name in sorted(sources))
    mark = hashlib.sha256(listing.encode()).hexdigest()
    need(result.get("source_sha256") == mark == manifest.get("source_sha256"), "The source digest does not match.")
    names = [name for name in sorted(sources) if name.endswith(".v") and "/" not in name]
    need(names, "The package has no Verilog source.")
    return names


def check_files(kind, top, result, hashes, sources):
    """Tie every entry to the record that explains it."""
    layout = f"layout/{top}.gds"
    need(result.get("gds") == layout, "The selected layout is not the one in the package.")
    need(result.get("gds_sha256") == hashes.get(layout), "The selected layout does not match its SHA-256.")
    generated = digests(result.get("generated"), "checks.json")
    need(set(generated) == WRITTEN[kind], "The list of generated files is not complete.")
    base = "chip/final" if kind == "die" else "final"
    physical = digests(result.get("physical_sha256"), "checks.json")
    required = {"log.txt", "pdk.txt", "routed.txt", "reports/resolved.json", f"{base}/metrics.json",
                f"{base}/nl/{top}.nl.v", f"{base}/pnl/{top}.pnl.v", f"{base}/sdc/{top}.sdc"}
    required.update(f"{base}/spef/{rc}/{top}.{rc}.spef" for rc in extractions(result["process"]))
    required.update("reports/" + name for name in REPORTS)
    if kind == "shuttle":
        required |= {"precheck/results.xml", "precheck/log.txt", f"{base}/lef/{top}.lef"}
    else:
        required.add("pads.v")
        required.update("reports/" + name for name in DIE_REPORTS)
    need(required <= set(physical), "The list of physical evidence is not complete.")
    extra = set(physical) - required
    need(all(re.fullmatch(r"reports/timing-[\w.-]+\.rpt", n, re.A) for n in extra), "Unexpected physical evidence is listed.")
    # The design files were checked before.
    expected = {name: mark for name, mark in hashes.items() if name.startswith("design/")}
    expected[layout] = result["gds_sha256"]
    expected["reports/checks.json"] = hashes["reports/checks.json"]
    if kind == "shuttle":
        replay = {"project/LICENSE", "project/test/requirements.txt", "project/test/README.md"}
        replay.update("project/src/" + name for name in sources)
        replay.update(name for name in generated if name.startswith("project/"))
        project = digests(result.get("project_sha256"), "checks.json")
        for name, mark in project.items():
            need("project/" + name in replay, "Unexpected project file in the record.")
            expected["project/" + name] = mark
        need(all(name[8:] in project for name in generated if name.startswith("project/")),
             "The record lacks a generated project file.")
    for name, mark in [*generated.items(), *physical.items()]:
        entry = name if name.startswith("project/") else "reports/" + name
        need(expected.get(entry, mark) == mark, "Two records of one file differ.")
        expected[entry] = mark
    need(expected == hashes, "The entries differ from the files that checks.json records.")
    if kind == "shuttle":
        need(hashes["reports/project.v"] == hashes["project/src/project.v"], "The project has another wrapper.")
        for name in sources:
            need(hashes.get("project/src/" + name) == hashes["design/" + name], "The project has another source file.")
    else:
        need(hashes["reports/chip_core.sv"] == hashes["reports/chip/src/chip_core.sv"], "The die has another wrapper.")
    return layout, f"reports/{base}/"


def check_layout(data, top):
    """Read the layout's structure references and labels, without interpreting masks or connectivity."""
    need(data[:4] == b"\0\6\0\2", "The layout is not a complete GDS file of the top cell.")
    at, active, found, instance = 0, False, False, False
    defined, targets, refs, labels = set(), set(), Counter(), defaultdict(set)
    name, writing = None, False
    while at + 4 <= len(data):
        size, kind = struct.unpack_from(">HH", data, at)
        need(size >= 4 and size % 2 == 0 and at + size <= len(data), "The GDS record is incomplete.")
        if kind == 0x0606:  # STRNAME
            name = data[at + 4:at + size].rstrip(b"\0").decode("ascii")
            need(name and name not in defined, "A GDS cell name is missing or repeated.")
            defined.add(name)
            active = name == top
        elif kind == 0x0700:  # ENDSTR
            need(not instance, "The GDS contains an incomplete cell reference.")
            found |= active
            active = instance = writing = False
            name = None
        elif kind == 0x0400:  # ENDLIB, sometimes followed by zero padding
            need(size == 4 and found and not active and not data[at + 4:].strip(b"\0"),
                 "The layout is not a complete GDS file of the top cell.")
            need(refs and targets <= defined, "The GDS has no instances or refers to an absent cell.")
            return refs, labels
        elif kind in (0x0A00, 0x0B00):  # SREF or AREF, including inside vias and library cells
            need(name and not instance, "The GDS contains an incomplete cell reference.")
            instance = True
        elif kind == 0x1206:  # SNAME
            need(instance, "The GDS contains an incomplete cell reference.")
            target = data[at + 4:at + size].rstrip(b"\0").decode("ascii")
            targets.add(target)
            if active:
                refs[target] += 1
            instance = False
        elif kind == 0x0C00:  # TEXT
            writing = True
        elif kind == 0x1906 and writing and name and not active:  # STRING
            labels[name].add(data[at + 4:at + size].rstrip(b"\0"))
            writing = False
        elif kind == 0x1100:  # ENDEL
            need(not instance, "The GDS contains an incomplete cell reference.")
            writing = False
        at += size
    raise Problem("The layout is not a complete GDS file of the top cell.")


# The structural subset OpenROAD writes. Anything else (comments, directives, parameters,
# behaviour) is refused, never skipped, so nothing can hide a missing body.
TOKEN = re.compile(r"\\\S+|\d+'[bdho][0-9a-fxz_]+|\d+|[a-z_][\w$]*|[()\[\]{},;.:=]", re.A | re.I)
NAME = re.compile(r"\\\S+|[a-z_][\w$]*", re.A | re.I)
PLAIN = re.compile(r"\\[a-z_][\w$]*", re.A | re.I)
WORDS = {"module", "endmodule", "input", "output", "inout", "wire", "assign"}


class Netlist:
    """One flat module: ports, wires, cells {name: (type, {pin: net})} and assigns."""

    def __init__(self, text, top, what):
        words = TOKEN.findall(text)
        need("".join(words) == "".join(text.split()), f"The {what} netlist has text that is not structural Verilog.")
        # \abc and abc are one name in Verilog.
        self.words = [w[1:] if PLAIN.fullmatch(w) and w[1:] not in WORDS else w for w in words]
        self.at, self.what = 0, what
        self.ports, self.wires, self.cells, self.assigns, self.used = {}, {}, {}, {}, set()
        self.take("module")
        need(self.name() == top, f"The {what} netlist is not of the top module.")
        self.take("(")
        header = self.listed(self.name, ")")
        self.take(";")
        while (word := self.next()) != "endmodule":
            if word in ("input", "output", "inout", "wire"):
                self.declare(word)
            elif word == "assign":
                left = self.net()
                self.take("=")
                self.add(self.assigns, left, self.net())
            else:
                self.at -= 1
                kind, cell = self.name(), self.name()
                self.take("(")
                pins = {}
                for pin, net in self.listed(self.pin, ")"):
                    self.add(pins, pin, net)
                self.add(self.cells, cell, (kind, pins))
            self.take(";")
        need(self.at == len(self.words), f"The {what} netlist has text after its module.")
        need(len(set(header)) == len(header) and set(header) == set(self.ports), f"The {what} netlist has an undeclared port.")
        need(not self.ports.keys() & self.wires.keys(), f"The {what} netlist repeats a name.")
        need(self.used <= self.ports.keys() | self.wires.keys(), f"The {what} netlist uses an undeclared net.")
        need(self.cells, f"The {what} netlist has no cells.")

    def next(self):
        need(self.at < len(self.words), f"The {self.what} netlist is cut short.")
        self.at += 1
        return self.words[self.at - 1]

    def take(self, word):
        need(self.next() == word, f"The {self.what} netlist is malformed.")

    def name(self):
        word = self.next()
        need(NAME.fullmatch(word) and word not in WORDS, f"The {self.what} netlist is malformed.")
        return word

    def add(self, into, key, value):
        need(key not in into, f"The {self.what} netlist repeats a name.")
        into[key] = value

    def listed(self, item, end):
        found = []
        if self.words[self.at : self.at + 1] == [end]:
            self.at += 1
            return found
        while True:
            found.append(item())
            word = self.next()
            if word == end:
                return found
            need(word == ",", f"The {self.what} netlist is malformed.")

    def range(self):
        """[a] or [a:b] as a tuple, or an empty tuple."""
        found = ()
        if self.words[self.at : self.at + 1] == ["["]:
            self.at += 1
            while True:
                word = self.next()
                need(word.isdigit() and len(word) < 7, f"The {self.what} netlist is malformed.")
                found += (int(word),)
                word = self.next()
                if word == "]":
                    break
                need(word == ":" and len(found) == 1, f"The {self.what} netlist is malformed.")
        return found

    def declare(self, word):
        span = self.range()
        need(len(span) != 1, f"The {self.what} netlist is malformed.")
        while True:
            self.add(self.wires if word == "wire" else self.ports, self.name(), (word, span))
            if self.words[self.at : self.at + 1] != [","]:
                return
            self.at += 1

    def net(self):
        """A net, a bit or slice of one, a constant or a {list} of them."""
        word = self.next()
        if word == "{":
            return tuple(self.listed(self.net, "}"))
        if "'" in word and word[0] != "\\":
            return word
        self.at -= 1
        name = self.name()
        self.used.add(name)
        return name, self.range()

    def pin(self):
        self.take(".")
        pin = self.name()
        self.take("(")
        if self.words[self.at : self.at + 1] == [")"]:  # an open pin
            self.at += 1
            return pin, None
        net = self.net()
        self.take(")")
        return pin, net


def check_netlists(bare_text, powered_text, metrics, top, references):
    """Match both netlists to the totals and to top-level GDS instance references."""
    bare, powered = Netlist(bare_text, top, "bare"), Netlist(powered_text, top, "powered")
    rails = {name: port for name, port in powered.ports.items() if name not in bare.ports}
    need(all(powered.ports.get(name) == port for name, port in bare.ports.items()), "The two netlists have different signal ports.")
    need(len(rails) >= 2 and all(port == ("inout", ()) for port in rails.values()), "The powered netlist does not add its supply ports.")
    need(bare.wires == powered.wires and bare.assigns == powered.assigns, "The two netlists have different nets.")
    need(bare.cells.keys() == powered.cells.keys(), "The two netlists have different cells.")
    supply, fed = {}, set()
    for name, (kind, pins) in powered.cells.items():
        old_kind, old = bare.cells[name]
        need(kind == old_kind, "A cell has another type in the powered netlist.")
        need(all(pin in pins and pins[pin] == net for pin, net in old.items()), "A cell has other connections in the powered netlist.")
        added = {pin: net for pin, net in pins.items() if pin not in old}
        need(all(net and net[0] in rails and net[1:] == ((),) for net in added.values()), "The powered netlist adds a connection that is not a supply.")
        # One type has one set of supply pins, and one pin name goes to one rail everywhere.
        need(supply.setdefault((kind,), added) == added, "A cell lacks a supply that others of its type have.")
        need(all(supply.setdefault(pin, net) == net for pin, net in added.items()), "One supply pin goes to two rails.")
        fed.update(net[0] for net in added.values())
    need(fed == set(rails), "A supply port feeds no cell.")
    bits = sum(abs(span[0] - span[1]) + 1 if span else 1 for _, span in powered.ports.values())
    for key, value in (("design__instance__count", len(bare.cells)), ("design__io", bits)):
        need(type(metrics.get(key)) is int and metrics[key] == value, f"The netlists differ from the metrics ({key}).")
    population = Counter(kind for kind, _ in bare.cells.values())
    # The layout can also contain vias, fill structures and seal rings.
    need(all(references[k] == n for k, n in population.items()),
         "The GDS instance counts differ from the netlists.")
    libraries = ("gf180mcu_fd_", "sky130_fd_", "sg13g2_")
    need(not any(name.startswith(libraries) for name in references if name not in population),
         "The GDS has a library cell that the netlists lack.")
    return bare, powered, dict(
        instances=len(bare.cells), instance_types=len(population), port_bits=bits,
        without_supply_pins=sum(len(powered.cells[n][1]) == len(bare.cells[n][1]) for n in bare.cells),
    )


def check_wrapper(package, kind, result, sources):
    """The transcript is a full pass, and its key belongs to this bench, wrapper and design."""
    text = package.text("reports/tb.txt")
    lines = [line for line in text.split("\n") if re.search(r"WRAPPER (PASS|FAIL)", line)]
    found = len(lines) == 1 and re.fullmatch(
        r"WRAPPER PASS key=([0-9a-f]{16}) checks=(\d+) known=(\d+) moved=([01]+)", lines[0], re.A
    )
    need(found and not re.search(r"^MISMATCH at ", text, re.M), "The wrapper transcript is not one clean pass.")
    need(found[2] == found[3] == str(CLOCKS), f"The wrapper transcript does not cover {CLOCKS} clocks.")
    rows = text.removesuffix("\n").split("\n")
    if re.fullmatch(r"/out/tb\.v:\d+: \$finish called at \d+ \(\d+\w+\)", rows[-1]):
        rows.pop()
    need(rows[-1] == lines[0] and all(kind == "shuttle" and row.startswith("VEC ") for row in rows[:-1]),
         "The wrapper transcript includes unexpected simulator output.")
    # The bench prints a key made from itself, the wrapper and the sources.
    bench = package.read("reports/tb.v")
    # The generated reference packs each port from bit zero up. The printed
    # binary vector starts at the other end. Reconstruct the names in order.
    error = "The recorded output activity differs from the transcript."
    names, ports = [], set()
    need("1" in found[4] and len(found[4]) <= 8192, error)
    for hi, lo, name in re.findall(
        rb"^    assign ref_out\[(\d{1,6}):(\d{1,6})\] = port_([A-Za-z_][\w$]*);$", bench, re.M
    ):
        port = name.decode("ascii")
        need(port not in ports and len(names) == int(lo) <= int(hi) < len(found[4]), error)
        ports.add(port)
        width = int(hi) - int(lo) + 1
        names.extend([port] if width == 1 else [f"{port}[{i}]" for i in range(width)])
    need(len(names) == len(found[4]) and same(result.get("outputs_moved"), found[4].count("1"))
         and result.get("outputs_still") == [name for name, bit in zip(names, reversed(found[4])) if bit == "0"], error)
    line = b'$display("WRAPPER PASS key='
    need(bench.count(line + found[1].encode() + b" ") == bench.count(line) == 1, "The transcript has another key.")
    parts = [package.read("reports/" + WRAPPER[kind]), bench.replace(line + found[1].encode(), line + b"none")]
    block = hashlib.sha256()
    for part in parts + [package.read("design/" + name) for name in sources]:
        block.update(len(part).to_bytes(8, "big") + part)
    need(block.hexdigest()[:16] == found[1], "The transcript key does not belong to these files.")
    return text


def check_vector_motion(bench, mode, moved, vectors):
    """A bit observed at both levels during replay cannot be marked still."""
    error = "The replay pin selection differs from the recorded outputs."
    wires = re.findall(r"^    wire \[(\d+):0\] seen = \{([^{}]+)\};$", bench, re.M)
    need(mode in ("direct", "bus") and len(wires) == 1, error)
    width = 8 if mode == "bus" else len(moved)
    pins = wires[0][1].split(", ")
    need(int(wires[0][0]) == width - 1 and len(set(pins)) == len(pins) == width <= 16, error)
    selection = []
    for pin in reversed(pins):
        source = re.fullmatch(r"(uo|uio)_out\[([0-7])\]", pin)
        need(source, error)
        selection.append((2 if source[1] == "uo" else 3, int(source[2])))
    if mode == "bus":
        address = re.findall(r"^ +uio_in\[([0-7])\] = addr\[([0-7])\];$", bench, re.M)
        need(1 <= len(address) <= 6 and len(moved) <= 8 << len(address)
             and address == [(str(i + 2), str(i)) for i in range(len(address))], error)
    first, changed = {}, 0
    for row in vectors[SETTLE - 1:]:
        byte = ((row[1] >> 2) & ((1 << len(address)) - 1)) if mode == "bus" else 0
        sample = 0
        for i, (word, bit) in enumerate(selection):
            need(word == 2 or (row[4] >> bit) & 1, error)
            sample |= ((row[word] >> bit) & 1) << i
        changed |= (first.setdefault(byte, sample) ^ sample) << (8 * byte)
    need(not changed & ~int(moved, 2), "The recorded replay shows a change on an output marked still.")


def check_replay(package, top, result, sources, transcript):
    """The project replays the recorded clocks, and its own test passed on them."""
    need(
        result.get("replay_passed") is True and same(result.get("replay_vectors"), REPLAYED),
        f"The project replay does not cover {REPLAYED} clocks.",
    )
    totals = re.findall(r"\bTESTS=(\d+) PASS=(\d+) FAIL=(\d+) SKIP=(\d+)\b", package.text("reports/test.txt"))
    need(totals == [("1", "1", "0", "0")], "The replay transcript is not one clean pass.")
    rows = [line for line in transcript.split("\n") if line.startswith("VEC ")]
    rows = [re.fullmatch("VEC" + " ([0-9a-f]{2})" * 5, row) for row in rows]
    need(len(rows) == REPLAYED and all(rows), f"The transcript does not record {REPLAYED} clocks.")
    moved = re.search(r"^WRAPPER PASS .* moved=([01]+)$", transcript, re.M)[1]
    check_vector_motion(package.text("reports/tb.v"), result.get("mode"), moved,
                        [tuple(int(v, 16) for v in row.groups()) for row in rows])
    listed = "".join("    (" + ", ".join("0x" + v for v in row.groups()) + "),\n" for row in rows)
    script = package.text("project/test/test.py")
    need(script.count("VECTORS = [\n") == 1 and f"\nVECTORS = [\n{listed}]\n" in script,
         "The replay test does not hold the recorded clocks.")  # fmt: skip
    build = parse(package.read("reports/build.json", JSON_BYTES), "build.json")
    wanted = {"pdk": result["process"], "tiles": result["tiles"], "top": top, "sources": ["project.v", *sources]}
    need(same(build, wanted), "The build settings differ from the record.")


def signal(net):
    """Use the same bit names as the OpenROAD extractor."""
    need(isinstance(net, tuple) and len(net) == 2 and isinstance(net[0], str) and len(net[1]) <= 1,
         "The extracted wiring needs single-bit cell connections.")
    return net[0].removeprefix("\\") + (f"[{net[1][0]}]" if net[1] else "")


def port_bits(bare, count, error):
    """Check the count first so a malformed bus cannot expand without bound."""
    need(count == sum(abs(span[0] - span[1]) + 1 if span else 1 for _, span in bare.ports.values()), error)
    declared = {}
    for name, (direction, span) in bare.ports.items():
        # OpenROAD lists bidirectional pads as inputs in the SPEF header.
        sense = "O" if direction == "output" else "I"
        if span:
            declared.update((f"{name}[{n}]", sense) for n in range(min(span), max(span) + 1))
        else:
            declared[name] = sense
    return declared


NUMBER = r"(-?\d+(?:\.\d+)?)"
EDGE = re.compile(rf"\s+{NUMBER}\s+{NUMBER}\s+clock (\S+?)('?) \((rise|fall) edge\)")
PIN = re.compile(r"[\s\d.-]+ [v^] (\S+) \((\S+)\)")
LIMIT = re.compile(rf"^(\S+)[ \t]+{NUMBER}[ \t]+{NUMBER}[ \t]+{NUMBER} \(VIOLATED\)$", re.M)
BLANK_FANOUT = re.compile(r"^(\S+) +(\d+) +(\d+) +\(VIOLATED\)$", re.M)
UNITS = {"slew": " ns", "fanout": "", "cap": " pF"}


def pin_finder(netlist):
    """A function from a pin or port, as the timing tool prints it, to its (type, net) or None."""

    cells = {name.removeprefix("\\"): cell for name, cell in netlist.cells.items()}
    ports = {name.removeprefix("\\"): port for name, port in netlist.ports.items()}
    alias = {signal(left): signal(right) for left, right in netlist.assigns.items()}

    def find(name):
        cell, _, pin = name.rpartition("/")
        if cell in cells:
            kind, net = cells[cell][0], cells[cell][1].get(pin)
            net = net and signal(net)
        else:
            bus = re.fullmatch(r"(.+)\[(\d{1,6})\]", name)
            way, span = ports.get(bus[1] if bus else name, ("", ()))
            inside = min(span) <= int(bus[2]) <= max(span) if bus and span else not bus and not span
            kind, net = way.removesuffix("put"), name if way and inside else None
        return (kind, alias.get(net, net)) if net else None

    return find


def fanout_rows(table, netlist, find, ports):
    """Recount the loads on every reported driver, including top-level ports."""
    terminals = Counter()
    for cell, (_, pins) in netlist.cells.items():
        for pin in pins:
            found = find(cell.removeprefix("\\") + "/" + pin)
            if found:
                terminals[found[1]] += 1
    for bit in ports:
        found = find(bit.removeprefix("\\"))
        need(found, "A timing report has a port that is not in the netlist.")
        terminals[found[1]] += 1
    rows = LIMIT.findall(table)
    for pin, limit, value in BLANK_FANOUT.findall(table):
        # OpenSTA can leave slack blank when there is exactly one extra load.
        need(int(value) == int(limit) + 1, "The blank fanout slack is not one extra load.")
        rows.append((pin, limit, value, "-1"))
    for pin, _, value, _ in rows:
        found = find(pin)
        need(found and float(value) == terminals[found[1]] - 1,
             "The fanout differs from the number of loads on the net.")
    return rows


def printed_sum(left, right, total, floor):
    """Compare three OpenSTA times, each converted to ns and printed to six decimals."""
    # Conversion from single precision and independent decimal rounding
    # both contribute. A fixed tolerance can reject real slow-clock paths.
    rounding = 1.5e-6 + 2**-23 * (abs(left) + abs(right) + abs(total))
    return math.isfinite(rounding) and abs(left + right - total) < max(floor, rounding)


def check_timing(said, netlist, clock, period, ports, *, hold=False):
    """Tie one timing report to the netlist and the clock. Returns its rows over a limit, by kind."""
    find = pin_finder(netlist)
    paths = [part.split("\n=========")[0] for part in re.split(r"^Startpoint: ", said, flags=re.M)[1:]]
    # checks.rpt has an additional list of violating paths. min.rpt does not.
    empty = int(not paths) + int(not hold)
    need(said.count("No paths found.") == empty, "A timing report has no list of paths.")
    need(len(re.findall(r"^.*\bslack \(", said, re.M)) == sum(len(re.findall(r"^.*\bslack \(", p, re.M)) for p in paths),
         "A timing report has a slack outside a path.")
    for path in paths:
        sense = "min" if hold else "max"
        ends = re.match(rf"(\S+)\s+\([^()]*\)\nEndpoint: (\S+)\s+\([^()]*\)\nPath Group: .+\nPath Type: {sense}\n", path)
        need(ends, "A path in a timing report is malformed.")
        need(set(re.findall(r"\bclock(?:ed by)? (\S+?)'?\)$", path[:ends.end()], re.M)) <= {clock},
             "A timing report uses another clock.")
        edges, seen, last, net = [], set(), None, None
        receivers, leg, last_pin = [], set(), None
        for line in path[ends.end():].split("\n"):
            if edge := EDGE.fullmatch(line):
                need(net is None and edge[3] == clock, "A timing report uses another clock.")
                edges.append((float(edge[2]), edge[4], edge[5]))
                leg.clear()
                last_pin = None
                last = None
            elif line.endswith(" (net)"):
                need(last and net is None and line.split() == [last[1], "(net)"], "A timing path differs from the netlist.")
                net = last[1]
            elif row := PIN.fullmatch(line):
                pin, owner = find(row[1]), row[1].rpartition("/")[0]
                need(pin and pin[0] == row[2], "A timing path has a pin or cell type that is not in the netlist.")
                fields = line.split()
                if clock == "clk_PAD" and row[1] in ("clk_pad/PAD", "clk_pad/Y"):
                    output = row[1] == "clk_pad/Y"
                    previous = "clk_pad/PAD" if output else "clk_PAD"
                    need(row[2] == "gf180mcu_fd_io__in_s" and edges and previous in leg
                         and last_pin and last_pin[0] == previous and len(fields) >= 5
                         and all(re.fullmatch(NUMBER, n) for n in (last_pin[1], fields[-5], fields[-4])),
                         DIE_CLOCK_ERROR)
                    start, delay, end = map(float, (last_pin[1], fields[-5], fields[-4]))
                    # The reviewed SDC has no source latency. Check the wire
                    # from the port before checking the receiver itself.
                    need(delay > 0 if output else start == edges[-1][0], DIE_CLOCK_ERROR)
                    need(printed_sum(start, delay, end, 3.1e-6), "The reported clock pad times do not add up.")
                    if output:
                        receivers.append(len(edges))
                # A path alternates between a wire and a cell.
                need(last is None or (pin[1] == net if net else owner and owner == last[0]),
                     "A timing path differs from the netlist.")
                seen |= {row[1], owner}
                leg.add(row[1])
                last_pin = (row[1], fields[-4] if len(fields) >= 4 else "")
                last, net = (owner, pin[1]), None
            else:
                need(net is None, "A timing path differs from the netlist.")  # a wire leads to a pin
                if line.endswith("data arrival time"):
                    last = None
                need(not line.endswith(")") or line.endswith((" slack (MET)", " delay (propagated)", " delay (ideal)"))
                     or line == "(Path is unconstrained)",
                     "A path in a timing report is malformed.")
        need({ends[1], ends[2]} <= seen, "A timing path does not reach its endpoints.")
        if clock == "clk_PAD":
            # Use the actual endpoints, including recovery/removal checks on
            # asynchronous resets. A forwarded clock is its own launch source.
            required = [i for i in (1, 2) if ends[i] not in ports or (i == 1 and ends[i] == clock)]
            need(receivers == required, DIE_CLOCK_ERROR)
            if 2 in required:
                need(last_pin and last_pin[0].rpartition("/")[0] == ends[2], DIE_CLOCK_ERROR)
        timed = len(re.findall(r" slack \(MET\)$", path, re.M))
        need(timed < 2 and (len(edges) == 2 if timed else len(edges) < 2), "A path in a timing report is malformed.")
        if timed:
            ends = [re.findall(rf"^\s*{NUMBER}\s+{word}$", path, re.M) for word in ("data arrival time", "data required time", r"slack \(MET\)")]
            need(ends[0] and ends[1] and len(ends[2]) == 1, "A timing path has incomplete times.")
            arrival, required, slack = (float(values[0]) for values in ends)
            end, start = (arrival, required) if hold else (required, arrival)
            need(slack >= 0 and printed_sum(end, -start, slack, 1e-5),
                 "The hold slack differs from arrival time less required time." if hold else
                 "The slack in a timing report is not its required time less its arrival time.")
        halves = []
        for time, inverted, way in edges:
            half = round(2 * time / period)
            # A prime marks an inverted clock, whose edge names can be the other way round.
            need(near(time, half * period / 2) and (inverted or half % 2 == (way == "fall")),
                 "A timing report has another clock period.")
            halves.append(half)
        if timed:  # Setup uses the next edge. Hold uses this edge or the preceding opposite edge.
            apart = halves[1] - halves[0]
            if not hold and clock == "clk_PAD" and "time borrowed from endpoint" in path:
                # OpenSTA measures a transparent latch from its opening edge.
                borrow = re.findall(rf"^actual time borrow\s+{NUMBER}$", path, re.M)
                limit = re.findall(rf"^max time borrow\s+{NUMBER}$", path, re.M)
                need(re.search(r"^Endpoint: \S+ \((?:positive|negative) level-sensitive latch clocked by clk_PAD\)$",
                               path, re.M) and len(borrow) == len(limit) == 1
                     and 0 <= float(borrow[0]) <= float(limit[0]) and apart in (0, 1),
                     "A timing report has inconsistent latch borrowing.")
            else:
                need(apart in ((-1, 0) if hold else (1, 2)), "A timing report has another clock period.")
    limits = {}
    parts = re.split(r"^max (slew|fanout|capacitance)\n", said, flags=re.M)
    for kind, part in zip(parts[1::2], parts[2::2]):
        table = part.split("\n===")[0]
        rows = fanout_rows(table, netlist, find, ports) if kind == "fanout" else LIMIT.findall(table)
        kind = "cap" if kind == "capacitance" else kind
        need(rows and kind not in limits and len({row[0] for row in rows}) == len(rows) == table.count("(VIOLATED)"),
             "A list of limits in a timing report is malformed.")
        for pin, limit, value, slack in rows:
            # These names are shown, so they must not hold control characters.
            need(find(pin) and pin.isprintable(), "A timing report limits a pin that is not in the netlist.")
            need(0 <= float(limit) <= float(value) and float(slack) < 0
                 and abs(float(limit) - float(value) - float(slack)) < 0.0000021 + 1e-6 * abs(float(value)),
                 "A limit in a timing report does not add up.")
        limits[kind] = rows
    for kind, count in re.findall(r"^max (slew|fanout|cap) violation count (\d+)$", said, re.M):
        need(len(limits.get(kind, ())) == int(count), "A list of limits in a timing report is not complete.")
    return limits


def near(left, right):
    # The constraint file holds four decimals, and the timing tool works in single precision.
    return math.isclose(left, right, rel_tol=1e-6, abs_tol=0.0001)


def worst_limits(reports):
    """{corner: check_timing(...)} to the largest excess of each kind, with every corner that shares it."""
    found = {}
    for kind in UNITS:
        rows = [(float(row[3]), corner, row) for corner, limits in sorted(reports.items()) for row in limits.get(kind, ())]
        if rows:
            low = min(rows)[0]
            ties = [(corner, row) for slack, corner, row in rows if slack == low]
            pin, limit, value, _ = ties[0][1]
            found[kind] = {
                "pin": pin, "limit": float(limit), "value": float(value), "over": -low,
                "corners": sorted({corner for corner, row in ties if row[:3] == (pin, limit, value)}),
                "pins_tied": len({row[0] for _, row in ties}),
                "corners_over": sum(kind in limits for limits in reports.values()),
                "most_rows": max(len(limits.get(kind, ())) for limits in reports.values()),
            }  # fmt: skip
    return found


def limit_lines(found, corners):
    """One sentence for each kind of limit. `corners` is the number of corners measured."""
    names, lines = {"slew": "slew", "fanout": "fanout", "cap": "load"}, []
    for kind, worst in found.items():
        value, limit, over = (f"{worst[key]:g}{UNITS[kind]}" for key in ("value", "limit", "over"))
        first, *others = worst["corners"]
        where = f"in {first}" + (f" and {len(others)} more" if others else "")
        where = "in every corner" if len(worst["corners"]) == corners else where
        equal = f", equal at {worst['pins_tied'] - 1} more pins" if worst["pins_tied"] > 1 else ""
        lines.append(f"{worst['pin']} exceeds the {names[kind]} limit by {over} "
                     f"({value} against {limit}) {where}{equal}. "
                     f"This limit is exceeded in {worst['corners_over']} of {corners} corners.")
    return lines


def check_rc(cap, caps, resistors, pins):
    """The resistance network must span the terminals and the capacitances must add up."""
    error = "An extracted wiring network is incomplete or inconsistent."
    graph = defaultdict(set)
    for index, row in enumerate(resistors.splitlines(), 1):
        fields = row.split()
        need(len(fields) == 4 and fields[0] == str(index), error)
        _, a, b, value = fields
        need(a != b and 0 <= float(value) < math.inf, error)
        graph[a].add(b)
        graph[b].add(a)
    connected, pending = set(), list(pins)[:1]
    while pending:
        node = pending.pop()
        if node not in connected:
            connected.add(node)
            pending.extend(graph.get(node, ()))
    need(graph and pins <= connected == graph.keys(), error)
    values, nodes, coupling = [], set(), set()
    for index, row in enumerate(caps.splitlines(), 1):
        fields = row.split()
        need(len(fields) in (3, 4) and fields[0] == str(index), error)
        value = float(fields[-1])
        need(0 <= value < math.inf and sum(n in connected for n in fields[1:-1]) == 1, error)
        if len(fields) == 4:
            a, b = fields[1:3]
            local, other = (a, b) if a in connected else (b, a)
            need((local, other, value) not in coupling, error)
            coupling.add((local, other, value))
        nodes.update(fields[1:-1])
        values.append(value)
    # OpenRCX rounds each entry and the total separately to six significant digits.
    need(connected <= nodes and math.isclose(math.fsum(values), cap, rel_tol=0.00002), error)
    return connected, coupling


def check_wiring(text, top, bare, kind):
    """Compare every extracted terminal to the actual connections of the bare netlist."""
    error = "The extracted wiring is incomplete or differs from the netlist."
    header, *blocks = text.split("\n*D_NET ")
    need(header.startswith('*SPEF "') and re.findall(r'^\*DESIGN "([^"]+)"$', header, re.M) == [top]
         and blocks and "\n*C_UNIT 1 PF\n" in header and "\n*R_UNIT 1 OHM\n" in header, error)
    entries = re.findall(r"^\*(\d+) (\S+)$", header, re.M)
    names = dict(entries)
    need(len(names) == len(entries), error)

    def expand(word):
        if word.startswith("*"):
            need(word[1:] in names, error)
            word = names[word[1:]]
        return word.replace("\\", "")

    cells = {name.removeprefix("\\"): cell for name, cell in bare.cells.items()}
    nets = defaultdict(set)
    for name, (_, pins) in cells.items():
        for pin, net in pins.items():
            if net is not None:
                nets[signal(net)].add((name, pin))
    # In a die the unconnected terminal of a single pad has no extracted wire.
    skipped = set()
    if kind == "die":
        for net, pins in nets.items():
            if len(pins) == 1 and cells[next(iter(pins))[0]][0].startswith("gf180mcu_fd_io__"):
                skipped.add(net)
    aliases = {signal(a): signal(b) for a, b in bare.assigns.items()}
    ports = re.findall(r"^(\S+) ([IOB])$", header.partition("\n*PORTS\n")[2], re.M)
    declared = port_bits(bare, len(ports), error)
    need(declared == dict(ports), error)
    terminals = {p: aliases.get(p, p) for p in declared if aliases.get(p, p) in nets}
    seen, extracted, coupling, drivers, directions = {}, set(), set(), {}, {}
    for block in blocks:
        title, sep, body = block.partition("\n*CONN\n")
        words = title.split()
        need(sep and len(words) == 2 and body.rstrip().endswith("\n*END"), error)
        net, total = expand(words[0]), float(words[1])
        need(net in nets and net not in seen and 0 <= total < math.inf, error)
        seen[net] = total
        conns, sep, rest = body.rstrip()[:-5].partition("\n*CAP\n")
        caps, split, resistors = rest.partition("\n*RES\n")
        need(sep and split, error)
        pins, points, driving = set(), set(), set()
        for row in conns.splitlines():
            fields = row.split()
            need(len(fields) >= 3 and fields[1] not in points and fields[2] in ("I", "O", "B"), error)
            points.add(fields[1])
            if fields[0] == "*P":
                port = expand(fields[1])
                need(len(fields) == 3 and declared.get(port) == fields[2] and terminals.pop(port, None) == net, error)
                if fields[2] in ("I", "B"):
                    driving.add(port)
            else:
                need(len(fields) == 5 and fields[0] == "*I" and fields[3] == "*D", error)
                instance, _, pin = fields[1].rpartition(":")
                cell = expand(instance)
                need(cell in cells and fields[4] == cells[cell][0] and (cell, pin) not in pins, error)
                need(directions.setdefault((fields[4], pin), fields[2]) == fields[2],
                     "The same cell pin has different directions in the extracted wiring.")
                pins.add((cell, pin))
                if fields[2] in ("O", "B"):
                    driving.add(cell + "/" + pin)
        need(pins == nets[net], error)
        # The supported templates route single-driver digital nets.
        need(len(driving) == 1, "An extracted net does not have exactly one driver.")
        drivers[driving.pop()] = len(points) - 1
        connected, cross = check_rc(total, caps, resistors, points)
        need(extracted.isdisjoint(connected), error)
        extracted.update(connected)
        coupling.update(cross)
    # OpenRCX lists each coupling at both nets. The reverse entry also
    # confirms that the remote node exists on its own resistance network.
    need(all((b, a, value) in coupling for a, b, value in coupling),
         "An extracted coupling has no matching value at the other net.")
    missing = nets.keys() - seen.keys()
    need(missing <= skipped and set(terminals.values()) <= missing, error)
    return seen.keys(), math.fsum(seen.values()), len(missing), drivers


def check_die_constraints(sdc, config, bare, clock_line, top):
    """Compare the literal write_sdc output to the pinned GF180MCU template. Never run Tcl."""
    rows = [s.strip() for s in sdc.splitlines() if s.strip() and not s.lstrip().startswith("#")]
    # The header and fanout command are checked separately against the flow.
    expected = {f"current_design {top}", clock_line,
                "set_propagated_clock [get_clocks {clk_PAD}]",
                "set_clock_transition 0.1500 [get_clocks {clk_PAD}]",
                "set_clock_uncertainty 0.2500 clk_PAD",
                "set_timing_derate -early 0.9500", "set_timing_derate -late 1.0500",
                "set_max_transition 3.0000 [current_design]",
                "set_max_capacitance 0.2000 [current_design]"}
    settings = {"CLOCK_TRANSITION_CONSTRAINT": 0.15, "CLOCK_UNCERTAINTY_CONSTRAINT": 0.25,
                "IO_DELAY_CONSTRAINT": 20, "OUTPUT_CAP_LOAD": 72.91, "TIME_DERATING_CONSTRAINT": 5,
                "MAX_TRANSITION_CONSTRAINT": 3, "MAX_CAPACITANCE_CONSTRAINT": 0.2}
    need(all(config.get(key) == value for key, value in settings.items()), DIE_CLOCK_ERROR)
    bits = port_bits(bare, sum(s.startswith("set_load ") for s in rows), DIE_CLOCK_ERROR)
    # The routed pad cells expose all five port groups as inouts. Only the
    # bidirectional bank carries outputs. Clock and analog pads have no data delay.
    delay = config["CLOCK_PERIOD"] * 0.2
    for pin, direction in bits.items():
        port = f"[get_ports {{{pin}}}]"
        expected.add(f"set_load -pin_load 0.0729 {port}")
        if pin == "clk_PAD" or pin.startswith("analog_PAD["):
            continue
        if direction == "I":
            expected.add("set_input_delay 0.0000 -clock [get_clocks {clk_PAD}] -min -add_delay " + port)
            expected.add(f"set_input_delay {delay:.4f} -clock [get_clocks {{clk_PAD}}] -max -add_delay {port}")
        if direction == "O" or pin.startswith("bidir_PAD["):
            expected.add(f"set_output_delay {delay:.4f} -clock [get_clocks {{clk_PAD}}] -add_delay {port}")
    other = []
    for row in rows:
        if row.startswith("set_max_fanout "):
            continue
        if row.startswith(("set_input_delay ", "set_output_delay ")) and " -min " not in row:
            command, _, rest = row.partition(" ")
            value, _, target = rest.partition(" ")
            need(re.fullmatch(r"[0-9]+\.[0-9]{4}", value) and sdc_time(float(value), delay), DIE_CLOCK_ERROR)
            row = f"{command} {delay:.4f} {target}"
        other.append(row)
    need("\\" not in sdc and len(other) == len(expected) and set(other) == expected, DIE_CLOCK_ERROR)


def sdc_time(actual, expected):
    """One single-precision conversion and the half-unit from a four-decimal SDC."""
    return math.isfinite(actual) and abs(actual - expected) <= 0.000051 + abs(expected) * 2**-23


def check_inputs(package, kind, result, folder, top, bare, rails, corners):
    """Cross-check the saved flow configuration, constraints and extracted views."""
    process, period = result["process"], result["clock_ns"]
    revision = result.get("pdk_revision")
    need("pdk_revision" in result and (revision is None or re.fullmatch(r"[a-f0-9]{40}", str(revision)))
         and package.text("reports/pdk.txt").split() == [process, revision or "unavailable"],
         "The recorded process revision differs from the kit used for layout.")
    raw = package.read("reports/reports/resolved.json", JSON_BYTES)
    config = parse(raw, "resolved.json")
    meta = config.get("meta")
    version = result.get("librelane_version")
    need(isinstance(meta, dict) and isinstance(version, str) and re.fullmatch(r"[a-zA-Z0-9._+-]+", version)
         and meta.get("librelane_version") == version and config.get("DESIGN_NAME") == top
         and config.get("PDK") == process and config.get("STD_CELL_LIBRARY") == result.get("cell_library") == LIBRARIES[process]
         and type(config.get("CLOCK_PERIOD")) in (float, int) and f"{config['CLOCK_PERIOD']:g}" == f"{period:g}",
         "The effective layout settings differ from the build record.")
    sdc = package.text(folder + f"sdc/{top}.sdc")
    clock = "clk_PAD" if kind == "die" else "clk"
    commands = re.findall(r"^[ \t]*create_clock\b.*$", sdc, re.M)
    spec = re.fullmatch(r"create_clock -name (\S+) -period ([0-9]+(?:\.[0-9]+)?) (.+)", commands[0]) if len(commands) == 1 else None
    need(re.findall(r"^current_design (\S+)$", sdc, re.M) == [top] and spec and spec[1] == clock
         and config.get("CLOCK_PORT") == clock
         and sdc_time(float(spec[2]), config["CLOCK_PERIOD"]),
         "The final clock constraint differs from the design, clock or period.")
    if kind == "die":
        need(spec[3] == "[get_ports {clk_PAD}]" and config.get("CLOCK_NET") == "clk_PAD"
             and result.get("clock_reference") == "clk_PAD", DIE_CLOCK_ERROR)
        check_die_constraints(sdc, config, bare, commands[0], top)
    commands = re.findall(r"^\s*set_max_fanout\b.*$", sdc, re.M)
    fanout = re.fullmatch(r"\s*set_max_fanout ([0-9]+(?:\.[0-9]+)?) \[current_design\]", commands[0]) if len(commands) == 1 else None
    maximum = config.get("MAX_FANOUT_CONSTRAINT")
    need(fanout and type(maximum) in (float, int) and 0 < maximum < math.inf and float(fanout[1]) == maximum,
         "The final fanout constraint differs from the layout settings.")
    planned = config.get("STA_CORNERS")
    need(isinstance(planned, list) and planned and all(isinstance(c, str) for c in planned)
         and sorted(planned) == sorted(corners), "The measured corners differ from the corners in the layout settings.")
    # Neither of the bundled flows writes timing exceptions.
    need(not re.search(r"^\s*(?:set_(?:false_path|multicycle_path|disable_timing|max_delay|min_delay|clock_groups|case_analysis)"
                       r"|group_path)\b", sdc, re.M), "The final constraints exclude or relax a path.")
    nets, drivers, capacitance = None, None, {}
    for rc in extractions(process):
        data = package.text(folder + f"spef/{rc}/{top}.{rc}.spef")
        try:
            names, total, skipped, sources = check_wiring(data, top, bare, kind)
        except (ValueError, OverflowError):
            raise Problem("The extracted wiring contains an invalid number.") from None
        need(nets is None or (names == nets and drivers == sources), "The extracted wiring differs across views.")
        nets, drivers = names, sources
        capacitance[rc] = total
    if "min" in capacitance:
        need(capacitance["min"] < capacitance["nom"] < capacitance["max"],
             "The extracted wiring corners are duplicated or out of order.")
    if kind == "shuttle":
        lef = package.text(folder + f"lef/{top}.lef")
        size = re.findall(r"^  SIZE ([0-9.]+) BY ([0-9.]+) ;$", lef, re.M)
        tile = result.get("tile_um")
        need(re.findall(r"^MACRO (\S+)$", lef, re.M) == [top] and f"\nEND {top}\n" in lef
             and len(size) == 1 and isinstance(tile, list) and len(tile) == 2
             and all(type(n) in (float, int) and abs(float(s) - n) < 0.00051 for s, n in zip(size[0], tile)),
             "The tile outline differs from the shuttle design or dimensions.")
        pins = re.findall(r"^  PIN (\S+)$", lef, re.M)
        bits = set(port_bits(bare, len(pins) - len(rails), "The tile outline has other pins than the netlist."))
        need(len(pins) == len(set(pins)) and set(pins) == bits | rails, "The tile outline has other pins than the netlist.")
    facts = dict(extracted_nets=len(nets), unrouted_pad_terminals=skipped, total_capacitance_pf=capacitance)
    if kind == "die":
        facts["clock_reference"] = "clk_PAD"
    return facts, drivers, maximum


def check_metrics(package, kind, result, folder, top, references, labels, transcript):
    """Work out the physical verdict again from the raw metrics."""
    # LibreLane writes Infinity for a slack that does not exist.
    metrics = parse(package.read(folder + "metrics.json", JSON_BYTES), "metrics.json", constants=True)

    def count(key):
        value = metrics.get(key)
        return value if type(value) is int and value >= 0 else None

    def reading(key):
        value = metrics.get(key)
        return value if type(value) in (int, float) and math.isfinite(value) else None

    checks = [{"label": n, "metric": k, "value": count(k), "ok": count(k) == 0} for n, k in CHECKS[kind]]
    need(all(check["ok"] for check in checks), "The raw metrics do not pass every physical check.")
    need(all(count(key) == 0 for key in CLEAN), "Another error count in the raw metrics is missing or not zero.")
    need(same(result.get("checks"), checks), "The recorded checks differ from the raw metrics.")
    notes = [{"label": n, "metric": k, "value": count(k)} for n, k in NOTES if kind == "die" or count(k)]
    need(same(result.get("notes"), notes), "The recorded warnings differ from the raw metrics.")
    readings = {name: reading(key) for name, key in READINGS[kind].items()}
    for name, value in readings.items():
        need(name in result and same(result[name], value), f"The recorded {name} differs from the raw metrics.")
    need(type(readings["cells"]) is int and readings["cells"] > 0, "The raw metrics have no cell count.")
    corners = {key.split("__corner:", 1)[1] for key in metrics
               if key.startswith(("timing__setup", "timing__hold")) and "__corner:" in key}
    timing = {name for name in result["physical_sha256"] if name.startswith("reports/timing-")}
    expected = {"reports/timing-summary.rpt", *(f"reports/timing-{c}.rpt" for c in corners)}
    if kind == "die":
        expected.update(f"reports/timing-hold-{c}.rpt" for c in corners)
    need(corners and timing == expected,
         "The timing reports differ from the measured corners.")
    for path in ("setup", "hold", "setup_r2r", "hold_r2r"):
        count_key, slack_key = f"timing__{path}_vio__count", f"timing__{path}__ws"
        values = []
        for suffix in ["", *("__corner:" + c for c in corners)]:
            need(count(count_key + suffix) == 0, "A timing violation count is missing or not zero.")
            value = metrics.get(slack_key + suffix)
            # Infinity means there is no timed path in that group.
            need(type(value) in (float, int) and value >= 0, "A slack is negative or missing.")
            values.append(value)
            for total in () if "r2r" in path else ("tns", "wns"):
                value = metrics.get(f"timing__{path}__{total}{suffix}")
                need(type(value) in (float, int) and value == 0, "A negative slack total is missing or not zero.")
        need(values[0] == min(values[1:]), "The worst slack differs from the measured corners.")
    for name in result["physical_sha256"]:
        if name.startswith("reports/") and name != "reports/overlap.magic.rpt":
            need(package.read("reports/" + name, JSON_BYTES).strip(), "A physical report is empty.")
    bare, powered, population = check_netlists(
        package.text(folder + f"nl/{top}.nl.v"), package.text(folder + f"pnl/{top}.pnl.v"), metrics, top, references,
    )
    build = package.text("reports/log.txt")
    need(build.strip(), "The build log is empty.")
    steps = ("Yosys.Synthesis", "OpenROAD.DetailedRouting", "OpenROAD.RCX",
             "OpenROAD.STAPostPNR", "Magic.DRC", "Netgen.LVS")
    positions = [build.find(f"Running '{step}'") for step in steps] + [build.rfind("Flow complete.")]
    need(f"\\{top}'" in build and f"/foss/pdks/{result['process']}/" in build
         and positions[0] >= 0 and positions == sorted(positions)
         and "Saving views to '/work/final'" in build and "LVS failed" not in build
         and not re.search(r"Flow failed|Traceback \(most recent", build[build.rindex("Flow complete."):]),
         "The build log does not show this design and kit completing layout.")
    after = build[positions[-1]:]
    recorded = re.findall(r"^WRAPPER PASS .*$", transcript, re.M)
    need(recorded == re.findall(r"^WRAPPER PASS .*$", after, re.M)
         and not re.search(r"^WRAPPER FAIL|^MISMATCH\b", after, re.M),
         "The build log does not confirm the recorded pin comparison after layout.")
    rails = powered.ports.keys() - bare.ports.keys()
    inputs, drivers, maximum = check_inputs(package, kind, result, folder, top, bare, rails, corners)
    population.update(inputs)
    population.update(check_reports(package, kind, metrics, corners, top, bare, powered, result, drivers, maximum, labels))
    return checks, notes, readings, population


def lvs_nets(cells, powered, listed, labels, error):
    """Recount Netgen nodes from cell interfaces and the powered netlist.

    An unused top-level input has no device. An unused pin on an instantiated
    device, such as a tie cell's second output, has a node of its own.
    """
    interfaces = {}
    for block in cells.split("\nSubcircuit pins:\n")[1:]:
        pins, marker, tail = block.partition("\nCell pin lists are equivalent.\n")
        kind = re.match(r"Device classes (\S+) and \1 are equivalent\.", tail)
        need(marker and kind and kind[1] in listed and kind[1] not in interfaces, error)
        header = re.match(r"Circuit 1: (\S+) *\|Circuit 2: \1 *\n", pins)
        need(header and header[1] in (kind[1], kind[1][:31]), error)
        pairs = re.findall(r"^([^\s-]\S*) *\|(\S+) *$", pins, re.M)
        names = {a for a, _ in pairs}
        no_pins = re.search(r"^\(no pins\) *\|\(no pins\) *$", pins, re.M)
        need(bool(names) != bool(no_pins) and len(names) == len(pairs) and all(a == b for a, b in pairs), error)
        # A pin can be unused in every instance of a cell. In these kits it
        # still has a label in that cell's own GDS structure.
        if labels is not None:
            need(all(name.encode() in labels.get(kind[1], ()) for name in names),
                 "A Netgen pin has no matching label in its GDS cell.")
        interfaces[kind[1]] = names
    need(interfaces.keys() == listed.keys(), error)
    wired, open_pins = set(), 0
    for kind, pins in powered.cells.values():
        if kind not in listed:  # Physical-only cells omitted by the extraction deck.
            continue
        need(pins.keys() <= interfaces[kind], error)
        open_pins += len(interfaces[kind])
        for net in pins.values():
            if net is not None:
                wired.add(powered.assigns.get(net, net))
                open_pins -= 1
    return len(wired) + open_pins


def check_lvs(text, top, bare, powered, labels=None):
    """Reconcile the top comparison, including Netgen's reduction of parallel cells."""
    error = "The Netgen device summary differs from the netlist or the two sides disagree."
    cells, marker, summary = text.rpartition("\nSubcircuit summary:\n")
    need(marker, error)
    pair = re.findall(r"^Circuit 1: (\S+) *\|Circuit 2: (\S+) *$", summary, re.M)
    need(len(pair) == 2 and all(a == b and a in (top, top[:31], top[:32]) for a, b in pair), error)
    summary, marker, pins = summary.partition("\nSubcircuit pins:\n")
    need(marker and "Cell pin lists are equivalent." in pins, error)
    need("do not match" not in summary and "no matching" not in summary + pins and "Mismatch" not in summary, error)
    pin_rows = re.findall(r"^([^\s-]\S*) *\|(\S+) *$", pins, re.M)
    rails = powered.ports.keys() - bare.ports.keys()
    ports = port_bits(bare, len(pin_rows) - len(rails), error)
    need(all(a == b for a, b in pin_rows) and {a for a, _ in pin_rows} == set(ports) | rails, error)
    counts = Counter(kind for kind, _ in bare.cells.values())
    connected = {kind for kind, pins in bare.cells.values() if pins}
    # Parallel protection diodes merge once per protected net. For example,
    # two on a and one on b leave two devices, even though all have one type.
    connections = defaultdict(set)
    for kind, pins in powered.cells.values():
        group = tuple(sorted((pin, powered.assigns.get(net, net)) for pin, net in pins.items()))
        connections[kind].add(group)
    reduced, listed = 0, {}
    for left, right in re.findall(r"^(\S+ \([^|\n]+)\|([^\n]+)$", summary, re.M):
        row = left.rstrip()
        name = row.split(" ", 1)[0]
        need(row == right.rstrip() and name in counts and name not in listed, error)
        count = listed[name] = counts[name]
        initial = f"{name} ({count}"
        groups = len(connections[name])
        if row == initial + ")":
            # Pad-ring cells can stay separate even with the same supplies.
            if name.endswith("__antenna") or "__diode_" in name:
                need(groups == count, error)
            reduced += count
            continue
        # Netgen prints 42 characters per side. The cut may fall before
        # the arrow for fill capacitors or in the reduced diode count.
        # Reconstruct the entire row from the GDS and the powered netlist
        # before comparing the visible prefix and the final totals.
        parallel = initial + f"->{groups})"
        fill = name.startswith("gf180mcu_fd_sc_mcu7t5v0__fillcap_") and name not in connected
        diode = name == "gf180mcu_fd_sc_mcu7t5v0__antenna" and name in connected
        clipped = (fill or diode) and len(initial) <= 42 < len(parallel) and row == parallel[:42]
        need(0 < groups < count and (row == parallel or clipped), error)
        reduced += groups
    # These four GF180 physical-only types are omitted by the extraction deck.
    omitted = {"gf180mcu_fd_sc_mcu7t5v0__" + suffix for suffix in ("fill_1", "fill_2", "filltie", "endcap")}
    need(listed and counts.keys() - listed.keys() <= omitted, error)
    totals = re.findall(r"^Number of (devices|nets): (\d+) *\|Number of \1: (\d+) *$", summary, re.M)
    nets = lvs_nets(cells, powered, listed, labels, error)
    need(nets > 0 and totals == [("devices", str(reduced), str(reduced)), ("nets", str(nets), str(nets))], error)
    return dict(lvs_cell_types=len(listed), lvs_devices=reduced, lvs_nets=nets)


def check_endpoints(said, kind, pads, ports):
    """Keep the die's non-output pad warnings separate from untimed logic."""
    error = "A timing report lists pins or paths that were not timed."
    head = re.search(r"^check_setup .*\n=+\n", said, re.M)
    need(head and len(re.findall(r"^check_setup ", said, re.M)) == 1, error)
    tail = said[head.end():].strip()
    if not tail:
        return [], []
    need(kind == "die" and isinstance(pads, list), error)
    allowed = {"clk_PAD", "rst_n_PAD"}
    seen = set()
    for row in pads:
        name = row.get("pad") if isinstance(row, dict) else None
        need(isinstance(name, str) and re.fullmatch(r"(?:input|bidir)\[\d+\]", name)
             and name not in seen and row.get("use") in ("in", "out", "unused"), error)
        seen.add(name)
        if row["use"] != "out":
            allowed.add(name.replace("[", "_PAD["))
    inputs = {"clk_PAD"}
    for name in ports:
        if re.fullmatch(r"analog_PAD\[\d+\]", name):
            inputs.add(name)
            allowed.add(name)
    # OpenSTA prints each count followed by the corresponding pin names.
    # Never accept an internal endpoint or an active output here.
    warnings = {"input ports missing set_input_delay": inputs, "unconstrained endpoints": allowed}
    found = {}
    lines = tail.splitlines()
    i = 0
    while i < len(lines):
        desc = re.fullmatch(r"Warning: There are ([1-9]\d*) (.+)\.", lines[i])
        need(desc and desc[2] in warnings and desc[2] not in found, error)
        n = int(desc[1])
        pins = [s.strip() for s in lines[i + 1:i + 1 + n]]
        need(len(pins) == len(set(pins)) == n and set(pins) <= warnings[desc[2]] & ports, error)
        found[desc[2]] = sorted(pins)
        i += n + 1
    return tuple(found.get(name, []) for name in warnings)


def check_reports(package, kind, metrics, corners, top, bare, powered, result, drivers, maximum, labels):
    """Read the tools' own reports. A failed one, or one from another build, contradicts the metrics."""

    def text(name):
        return package.text("reports/reports/" + name)

    said = text("lvs.netgen.rpt")
    # Cells are compared before the top module, so only the last comparison and the result count.
    final = re.split(r"^Final result: ", said, flags=re.M)
    need(len(final) == 2 and final[1].startswith("Circuits match") and "error" not in final[1].lower(),
         "The Netgen report is not a clean match.")  # fmt: skip
    pairs = re.findall(r"^Device classes (\S+) and (\S+) are equivalent\.$", said, re.M)
    need(pairs and pairs[-1] == (top, top), "The Netgen report does not match the top module.")
    lvs = check_lvs(said, top, bare, powered, labels)
    said = text("drc.magic.rpt")
    need(re.findall(r"\bCOUNT: *(\S+)", said) == ["0"], "The Magic report does not count zero errors.")
    need(said.split("\n")[0].strip() == top, "The Magic report is not of the top module.")
    # This file also holds harmless feedback, such as labels on pads.
    need("illegal overlap" not in text("overlap.magic.rpt").lower(), "The Magic feedback lists an illegal overlap.")
    said = text("antenna.rpt")
    need("Required" in said and "│" not in said, "The antenna report is not an empty table.")
    lines = [line.strip() for line in text("manufacturability.rpt").split("\n") if line.strip()]
    passed = {title for title, verdict in zip(lines, lines[1:]) if verdict == "Passed ✅"}
    need({"* Antenna", "* LVS", "* DRC"} <= passed and all(n.startswith("* ") or n == "Passed ✅" for n in lines),
         "The manufacturability report is not a full pass.")  # fmt: skip

    def cell(key):
        value = metrics.get(key)
        if "__count" in key:
            return str(value)
        return f"{value:.4f}" if math.isfinite(value) else "N/A"

    rows = [line.split("│")[1:-1] for line in text("timing-summary.rpt").split("\n") if "│" in line]
    rows = [[value.strip() for value in row] for row in rows]
    wanted = [["Overall", *map(cell, COLUMNS)]]
    wanted += [[c, *(cell(f"{key}__corner:{c}") for key in COLUMNS)] for c in corners]
    need(sorted(rows) == sorted(wanted), "The timing summary differs from the raw metrics.")
    limits, exceptions, raw_counts = {}, set(), []
    supply_count = len(powered.ports) - len(bare.ports)
    ports = set(port_bits(bare, metrics["design__io"] - supply_count, "Timing report port count differs."))
    period = result["clock_ns"]
    for corner in corners:
        said = text(f"timing-{corner}.rpt")
        need(set(re.findall(r"^=+ (\S+) Corner =+$", said, re.M)) == {corner}, "A timing report is of another corner.")
        counts = re.findall(r"^max (slew|fanout|cap) violation count (\d+)$", said, re.M)
        need(counts == [(n, str(metrics.get(f"design__max_{n}_violation__count__corner:{corner}")))
                        for n in ("slew", "fanout", "cap")],
             "The warnings in a timing report differ from the raw metrics.")  # fmt: skip
        # The report shows the slowest setup paths. It has no hold paths, and it also marks slew limits as VIOLATED.
        slacks = re.findall(r"^[ \t]+(\S+)[ \t]+slack \((\w+)\)$", said, re.M)
        worst = min((float(value) for value, _ in slacks), default=math.inf)
        need(all(verdict == "MET" for _, verdict in slacks)
             and math.isclose(worst, metrics[f"timing__setup__ws__corner:{corner}"], rel_tol=1e-6, abs_tol=2e-6),
             "The setup slack in a timing report differs from the raw metrics.")  # fmt: skip
        cases = check_endpoints(said, kind, result.get("pads"), ports)
        if kind == "die":
            need("clk_PAD" not in cases[0], DIE_CLOCK_ERROR)
            hold = text(f"timing-hold-{corner}.rpt")
            need(re.findall(r"^=+ (\S+) Corner =+$", hold, re.M) == [corner]
                 and hold.count("report_checks -path_delay min (Hold)") == 1,
                 "A hold timing report is missing or of another corner.")
            check_timing(hold, bare, "clk_PAD", period, ports, hold=True)
            held = re.findall(r"^[ \t]+(\S+)[ \t]+slack \((\w+)\)$", hold, re.M)
            worst_hold = min((float(value) for value, _ in held), default=math.inf)
            need(all(verdict == "MET" for _, verdict in held)
                 and math.isclose(worst_hold, metrics[f"timing__hold__ws__corner:{corner}"], rel_tol=1e-6, abs_tol=2e-6),
                 "The hold slack in a timing report differs from the raw metrics.")
        exceptions.add(tuple(map(tuple, cases)))
        raw = re.findall(r"^Found (\d+) unannotated drivers\.$", said, re.M)
        partial = re.findall(r"^Found (\d+) partially unannotated drivers\.$", said, re.M)
        need(partial == ["0"] and same(metrics.get(f"timing__unannotated_net_filtered__count__corner:{corner}"), 0),
             "A timing report has wires without complete extracted values.")
        need(len(raw) == 1 and same(int(raw[0]), metrics.get(f"timing__unannotated_net__count__corner:{corner}")),
             "The unannotated driver count differs from the timing report.")
        raw_counts.append(int(raw[0]))
        limits[corner] = check_timing(said, bare, "clk_PAD" if kind == "die" else "clk", period, ports)
    # For these kits the cell can specify a stricter fanout than the design.
    # The driver, its limit and its load count are independent of RC and PVT.
    fanouts = set()
    for rows in limits.values():
        fanout = rows.get("fanout", ())
        for pin, limit, _, _ in fanout:
            need(pin in drivers, "A fanout violation is assigned to a load instead of its driver.")
            need(float(limit).is_integer() and float(limit) <= maximum,
                 "A fanout limit exceeds or contradicts the design constraint.")
        fanouts.add(tuple(sorted((pin, float(limit), float(value)) for pin, limit, value, _ in fanout)))
    need(len(fanouts) == 1, "The fanout violations differ across timing corners.")
    reported = {pin for pin, _, _ in fanouts.pop()}
    need(all(loads <= maximum or pin in reported for pin, loads in drivers.items()),
         "A driver above the design fanout limit is missing from the timing reports.")
    need(len(exceptions) == 1, "The untimed pad lists differ across corners.")
    inputs, endpoints = exceptions.pop()
    need(same(max(raw_counts), metrics.get("timing__unannotated_net__count")),
         "The overall unannotated driver count differs from the timing reports.")
    if kind == "die":
        for name in sorted(DIE_REPORTS - {"xor.klayout.xml"}):
            rules = parse(package.read("reports/reports/" + name, JSON_BYTES), name)
            need("total" in rules and all(same(value, 0) for value in rules.values()), f"{name} does not count zero errors.")
        root = tree(package.read("reports/reports/xor.klayout.xml", JSON_BYTES), "xor.klayout.xml")
        items = root.find("items")
        need(root.findtext("top-cell") == top and items is not None and not len(items),
             "xor.klayout.xml is not an empty comparison of the top module.")  # fmt: skip
    return {**lvs, "corners": sorted(corners), "largest_excess": worst_limits(limits),
            "missing_input_delays": list(inputs), "unconstrained_endpoints": list(endpoints),
            "unannotated_drivers": max(raw_counts), "unannotated_after_filtering": 0}


def check_precheck(package, result, top):
    """Read Tiny Tapeout's own report again. Anything reported in a case fails it."""
    root = tree(package.read("reports/precheck/results.xml", JSON_BYTES), "The precheck report")
    cases = [
        {"name": case.get("name") or "-", "ok": not any(e.tag in ("error", "failure", "skipped") for e in case.iter())}
        for case in root.iter("testcase")
    ]
    clean = not any(e.tag in ("error", "failure", "skipped") for e in root.iter())
    need(cases and clean, "The precheck report is not a clean pass.")
    need(result.get("precheck_passed") is True and same(result.get("precheck"), cases),
         "The recorded precheck differs from its report.")  # fmt: skip
    log = package.text("reports/precheck/log.txt").strip()
    target = f"/tmp/p/tt_submission/{top}.gds"
    # Magic may flush its LEF diagnostics after the precheck's final INFO line.
    # No later decision or failure can override a recorded success.
    decisions = re.findall(r"^INFO: .+$", log, re.M)
    need(decisions and log.count("Precheck passed for ") == 1
         and decisions[-1].startswith(f"INFO: Precheck passed for {target}!")
         and not re.search(r"^(?:ERROR:|CRITICAL:|FATAL:|Traceback |fail(?:ed|ure)?\b)|Precheck failed", log, re.M | re.I),
         "The precheck log does not end in a pass.")
    need(re.findall(r"^INFO: Tech: (\S+)$", log, re.M) == [result["process"]]
         and re.search(r"^INFO: Running .+ " + re.escape(target) + r"$", log, re.M),
         "The precheck log does not identify this kit and layout.")
    return len(cases)


def check(path, expected=None):
    """Check one package. Returns what it holds, or raises Problem."""
    with open(os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)), "rb") as handle:
        info = os.fstat(handle.fileno())
        need(stat.S_ISREG(info.st_mode), "The package is not a regular file.")
        need(info.st_size <= ARCHIVE_BYTES, "The package is too large.")
        block = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            block.update(chunk)
        mark = block.hexdigest()
        need(expected is None or mark == expected, "The package does not have the expected SHA-256.")
        package = Package(handle, info.st_size)
        manifest, hashes = check_index(package)
        result = parse(package.read("reports/checks.json", JSON_BYTES), "checks.json")
        kind, top = check_record(manifest, result)
        sources = check_sources(manifest, result, hashes)
        layout, folder = check_files(kind, top, result, hashes, sources)
        references, labels = check_layout(package.read(layout, LAYOUT_BYTES), top)
        transcript = check_wrapper(package, kind, result, sources)
        checks, notes, readings, population = check_metrics(package, kind, result, folder, top, references, labels, transcript)
        found = {
            "ok": True,
            "sha256": mark,
            "sha256_expected": expected is not None,
            "kind": kind,
            "task": result["task"],
            "top": top,
            "process": result["process"],
            "files": len(hashes),
            "source_sha256": result["source_sha256"],
            "gds_sha256": result["gds_sha256"],
            "image_id": result["image_id"],
            "pdk_revision": result["pdk_revision"],
            "librelane_version": result["librelane_version"],
            "cell_library": result["cell_library"],
            "rc_views": list(extractions(result["process"])),
            "wrapper_clocks": CLOCKS,
            "outputs_moved": result["outputs_moved"],
            "outputs_still": result["outputs_still"],
            "physical_checks": len(checks),
            "warnings": {note["metric"]: note["value"] for note in notes},
            **population,
            **readings,
            "function_checked": False,
        }
        if kind == "shuttle":
            check_replay(package, top, result, sources, transcript)
            found["replay_clocks"] = REPLAYED
            found["precheck_cases"] = check_precheck(package, result, top)
        else:
            need(package.read("reports/pads.v").strip(), "The pad simulation adapter is empty.")
        need(hashes["reports/routed.txt"] == hashes["reports/tb.txt"],
             "The routed pin transcript differs from the original wrapper test.")
        found["routed_clocks"] = CLOCKS
    limits = list(LIMITS)
    if kind == "die":
        limits.append("Timing uses the external clk_PAD port. Check the template delays and loads against the actual interface.")
    if expected is None:
        limits.append("Origin not checked. Pass --sha256 with a value received some other way.")
    return {**found, "limits": limits}


def report(found):
    def ns(value):
        return "not reported" if value is None else f"{value:.3f} ns"

    lines = [
        f"PASS  {found['kind']} package of {found['task']}, {found['top']} on {found['process']} (package integrity only)",
        f"SHA-256 {found['sha256']}" + (", as expected" if found["sha256_expected"] else ""),
        f"{found['files']} files match the index. Recorded wrapper and routed pin checks cover {found['routed_clocks']} clocks.",
        f"{found['extracted_nets']} extracted nets match the netlist in {len(found['rc_views'])} wiring views."
        f" Netgen lists {found['lvs_cell_types']} cell types.",
        f"{found['physical_checks']} physical checks pass in the raw metrics. {found['cells']} cells,"
        f" setup slack {ns(found['setup_slack_ns'])}, hold slack {ns(found['hold_slack_ns'])} over {len(found['corners'])} corners.",
    ]
    if found["kind"] == "shuttle":
        lines.append(f"Replay of {found['replay_clocks']} clocks and {found['precheck_cases']} precheck cases pass.")
    if found["unrouted_pad_terminals"]:
        lines.append(f"{found['unrouted_pad_terminals']} single-pin pad nets have no extracted wire.")
    if found["unconstrained_endpoints"] or found["missing_input_delays"]:
        lines.append(f"Timing excludes {len(found['unconstrained_endpoints'])} non-output endpoints. "
                     f"{len(found['missing_input_delays'])} ports lack an input delay. See --json for pad names.")
    if found["unannotated_drivers"]:
        lines.append(f"The timing tool lists {found['unannotated_drivers']} unannotated drivers before filtering, zero after.")
    if found["outputs_still"]:
        lines.append("No change observed on these output pins: " + ", ".join(found["outputs_still"]))
    warnings = [f"{key} {value}" for key, value in found["warnings"].items() if value]
    lines += ["Warnings: " + ", ".join(warnings)] if warnings else []
    lines += limit_lines(found["largest_excess"], len(found["corners"]))
    return "\n".join(lines + ["Limits:"] + ["  " + line for line in found["limits"]])


class Arguments(argparse.ArgumentParser):
    def error(self, message):  # argparse would repeat the arguments, which can hold a path
        self.exit(2, "usage: check_handoff.py handoff.zip [--sha256 EXPECTED] [--json]\n")


def main(argv=None):
    parser = Arguments(prog="check_handoff.py", description="Check a finished die or shuttle package.")
    parser.add_argument("package", metavar="handoff.zip")
    parser.add_argument("--sha256", metavar="EXPECTED", help="the SHA-256 of the package, received some other way")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    expected = args.sha256.lower() if args.sha256 is not None else None
    if expected is not None and not SHA.fullmatch(expected):
        parser.error("")
    try:
        found = check(args.package, expected)
    except Problem as error:
        found = {"ok": False, "error": str(error)}
    except OSError:
        found = {"ok": False, "error": "The package could not be read."}
    except Exception:  # a damaged file must fail without a traceback, which would show paths
        found = {"ok": False, "error": "The package is damaged."}
    if args.json:
        print(json.dumps(found, indent=2))
    elif found["ok"]:
        print(report(found))
    else:
        print("FAIL  " + found["error"], file=sys.stderr)
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
