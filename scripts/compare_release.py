"""Compare two release-check.py runs exactly and offline.

Verify each directory with release-check.py --verify first. This reader then requires equal
measurements, decisions, seeds, sources, tool image, routed paths and exported files, with
no tolerance. It ignores run names, times, host details and tool logs. In GDS, SPEF, SDF and VCD files it
ignores only the date fields. A match does not show that the runs came from separate hosts.
"""

import hashlib
import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from harness import cli, exports

RUN_ID = re.compile(cli.RUN_ID_PATTERN)
# Values that belong to one execution or its host. The fields must still exist in both runs.
# A yes or no is always a result, such as "finished" in a layout record.
IGNORED = {"run_id", "run", "started", "finished", "elapsed_s", "duration_s", "seconds", "evaluator_s",
           "host", "system", "python", "revision", "uncommitted",
           "docker", "docker_cpus", "docker_memory_bytes", "image_bytes",
           "cpu_s", "largest_process_bytes", "container_peaks", "container_peak_bytes",
           # Binds dated files. The record it covers is compared field by field.
           "layout_sha256"}
# Logs with timings, a compiled testbench with memory addresses and a dated extraction file.
LOGS = {"log.txt", "yosys.log", "encode", "ota.ext"}
# OpenROAD writes the run time of these stages next to the routed measurements.
STAGE_TIME = re.compile(r"global_route__fastroute__\w+_s|dpl__legalize__runtime")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
SPEF_DATE = re.compile(r'\*DATE "(?P<time>\d\d:\d\d:\d\d) (?P<day>[A-Z][a-z]+) (?P<month>[A-Z][a-z]+) '
                       r'(?P<date>\d{1,2}), (?P<year>\d{4})"', re.ASCII)
CTIME = (r'(?P<day>[A-Z][a-z]{2}) (?P<month>[A-Z][a-z]{2}) (?P<date>[ \d]\d) '
         r'(?P<time>\d\d:\d\d:\d\d) (?P<year>\d{4})')
SDF_DATE = re.compile(r' ?\(DATE "' + CTIME + r'"\)', re.ASCII)
VCD_DATE = re.compile(r"\t" + CTIME, re.ASCII)
SHOWN = 12


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def label(name):
    """The place of a file in any run, without the run name."""
    return "/".join("<run>" if RUN_ID.fullmatch(part) else part for part in str(name).split("/"))


def read(root, name):
    path = root / name
    require(path.is_relative_to(root) and ".." not in Path(name).parts and path.resolve() == path and path.is_file()
            and 0 < path.stat().st_size <= exports.FILE_LIMIT, f"Missing, linked or oversized file {label(name)}")
    return path.read_bytes()


def parse(data, name):
    def unique(pairs):
        found = dict(pairs)
        require(len(found) == len(pairs), f"Repeated JSON key in {name}")
        return found

    value = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    require(isinstance(value, dict), f"Expected a JSON object in {name}")
    return value


def check_date(line, name, pattern, short):
    match = pattern.fullmatch(line.decode("ascii", "replace"))
    days, months = ([word[:3] for word in words] if short else list(words) for words in (DAYS, MONTHS))
    try:
        when = datetime(int(match["year"]), months.index(match["month"]) + 1, int(match["date"]),
                        *map(int, match["time"].split(":")))
        valid = days[when.weekday()] == match["day"]
    except (TypeError, ValueError):
        valid = False
    require(valid, f"Invalid date header in {name}")


def undated(data, name, row, mark, pattern, short):
    """Fingerprint a file without its one date header. The header must be a real date on its usual line."""
    lines = data.split(b"\n")
    require([i for i, line in enumerate(lines) if line.lstrip().startswith(mark)] == [row], f"Unexpected date header in {name}")
    check_date(lines[row], name, pattern, short)
    lines[row] = mark
    return "without date " + sha(b"\n".join(lines))


def content(name, data):
    """What must match in one file. Only the dates written by the tools and OpenROAD run times are left out."""
    if name.endswith(".gds"):
        return "without dates " + exports.gds_digest(data)
    if name.endswith(".spef"):
        return undated(data, name, 2, b"*DATE", SPEF_DATE, False)
    if name.endswith(".sdf"):
        return undated(data, name, 3, b"(DATE", SDF_DATE, True)
    if name.endswith("/wave.vcd"):
        # Icarus writes one ctime line. Never remove $date text elsewhere
        # or any dump times, signal names, initial values or transitions.
        header, stamp, end, rest = (data.split(b"\n", 3) + [b""] * 3)[:4]
        require(header == b"$date" and end == b"$end" and rest.startswith(b"$version\n"),
                f"Unexpected waveform header in {name}")
        check_date(stamp, name, VCD_DATE, True)
        return "without date " + sha(rest)
    if name.endswith(".json"):
        found = parse(data, name)
        if name.endswith(("final/metrics.json", "layout/metrics.json")):
            return {k: "run time" if STAGE_TIME.fullmatch(k) and type(v) in (int, float) else v for k, v in found.items()}
        return found
    return sha(data)


def dicts(value):
    if isinstance(value, dict):
        yield value
    for item in value.values() if isinstance(value, dict) else value if isinstance(value, list) else ():
        yield from dicts(item)


def document(step):
    """Each release step writes its results in one place."""
    name, folder = step["label"], step["command"][-1]
    if name == "guided":
        return folder + "/report.json"
    if name.startswith(("fault-", "frame-")):
        return folder + f"/frame_guard-{'wrong-' if name.startswith('fault-') else ''}sky130A/summary.json"
    return folder + "/results.json"


class Run:
    """The reports, exported files and archives that one verified run names. Nothing else is opened."""

    def __init__(self, root):
        self.root = root
        self.report = parse(read(root, "report.json"), "report.json")
        require(self.report.get("schema") == 1 and self.report.get("state") == "PASSED",
                "Compare only runs that passed release-check.py --verify")
        self.listed = self.report["evidence"]
        # Each installation is verified against the shared manifest before
        # comparison. A workspace and its installed package can run the same job.
        self.documents = {"report.json": {k: v for k, v in self.report.items()
                                          if k not in ("evidence", "engine")}}
        self.files, self.archives, self.ids = {}, {}, set()
        self.same = {}  # Recorded SHA-256 of a dated file to what must match instead.
        homes = {}
        for name in self.listed:
            path = PurePosixPath(name)
            if path.name in ("metrics.json", "info.json") and RUN_ID.fullmatch(path.parent.name):
                require(homes.setdefault(path.parent.name, path.parent) == path.parent, "Repeated run name")
        for step in self.report["steps"]:
            name = document(step)
            data = self.documents[name] = parse(self.check(name, self.listed[name]), name)
            for row in dicts(data):
                if RUN_ID.fullmatch(str(row.get("run_id"))) and "metrics" in row:
                    self.ids.add(row["run_id"])
                    self.outputs(homes[row["run_id"]], row.get("evidence", {}))
            if step["label"].startswith(("fault-", "frame-")):
                self.ids.add(data["run"])
                attempts = {"full": "layout"} if not data.get("first_layout") else {"first": "first_layout", "full": "second_layout"}
                for folder, key in attempts.items():
                    if made := data.get(key):
                        self.outputs(homes[data["run"]] / "layout/runs" / folder / "final", made["output_sha256"])
        for name, digest in self.listed.items():
            if name.endswith(".zip"):
                self.archive(name, digest)
            elif name.endswith("/wave.vcd"):
                key = label(name)
                require(key not in self.files, f"Two waveforms share {key}")
                self.files[key] = content(key, self.check(name, digest))

    def check(self, name, digest):
        data = read(self.root, name)
        require(sha(data) == digest, f"Changed file {label(name)}. Verify this run again.")
        return data

    def outputs(self, folder, hashes):
        for name, digest in hashes.items():
            path = str(folder / name)
            if path.endswith((".gds", ".spef", ".sdf", ".nl.v", "final/metrics.json")):
                key = label(path)
                value = content(key, self.check(path, digest))
                require(self.files.setdefault(key, value) == value, f"Two different runs share {key}")
                if not path.endswith(".nl.v"):
                    self.same[digest] = value if isinstance(value, str) else "without run times " + key

    def archive(self, name, digest):
        key = label(name)
        require(key not in self.archives, f"Two archives share {key}")
        with zipfile.ZipFile(io.BytesIO(self.check(name, digest))) as found:
            members = exports.contents(found)
        # The checksum list repeats the hashes of the members, which are compared here.
        self.archives[key] = {k: "checksums" if k == "SHA256SUMS" else content(k, v) for k, v in members.items()}
        self.same[digest] = "archive " + key

    def counts(self):
        rows = [row for doc in self.documents.values() for row in dicts(doc)]
        return dict(
            measurements=len(self.ids),
            decisions=sum(isinstance(trial, dict) and "status" in trial for row in rows
                          for trial in (row["trials"] if isinstance(row.get("trials"), list) else ())),
            routed_checks=sum(len(corner) for step in self.report["steps"] for route in step.get("routed", {}).values()
                              for corner in route["corners"].values()),
            **{key: sum(name.endswith(suffix) for name in self.files)
               for key, suffix in (("gds", ".gds"), ("spef", ".spef"), ("netlists", ".nl.v"))})


def show(value):
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 80 else text[:77] + "..."


def differences(left, right, same, where, exact=False):
    """Yield each changed place. A field that this reader does not know must match."""
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(left.keys() | right.keys()):
            place = where + key if where.endswith(":") else f"{where}.{key}"
            if key not in left or key not in right:
                yield f"{place} only in the {'left' if key in left else 'right'} run"
            elif not exact and (key in IGNORED and not isinstance(left[key], bool) and not isinstance(right[key], bool)
                                # Both verified runs already require the public reference digest.
                                # One engine may know additional registry aliases for that image.
                                or key == "digests" and all({"id", "versions"} <= d.keys() for d in (left, right))
                                or where.endswith("arithmetic") and key == "log"
                                or where.endswith((".evidence", ".exports")) and key in LOGS):
                continue
            else:
                yield from differences(left[key], right[key], same, place, exact or key == "metrics")
    elif isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            yield f"{where} has {len(left)} and {len(right)} entries"
        for i, pair in enumerate(zip(left, right)):
            yield from differences(*pair, same, f"{where}[{i}]", exact)
    else:
        a, b = (known.get(v, v) if isinstance(v, str) else v for v, known in zip((left, right), same, strict=True))
        if type(a) is not type(b) or a != b:
            yield f"{where} {show(left)} → {show(right)}"


def refuse(changes):
    if changes:
        more = [f"and {len(changes) - SHOWN} more"] if len(changes) > SHOWN else []
        raise ValueError("\n".join(["The release runs differ", *changes[:SHOWN], *more]))


def compare_release(left, right):
    """Return the number of items compared. Raise ValueError naming the changed places.

    Call this only after release-check.py has verified both directories.
    """
    roots = [Path(root).resolve() for root in (left, right)]
    require(not roots[0].is_relative_to(roots[1]) and not roots[1].is_relative_to(roots[0]),
            "Choose two separate release run directories")
    runs = []
    for side, root in zip(("left", "right"), roots, strict=True):
        try:
            runs.append(Run(root))
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, RecursionError,
                NotImplementedError, zipfile.BadZipFile) as error:
            detail = f"missing {error}" if isinstance(error, KeyError) else str(error)
            raise ValueError(f"Cannot compare the {side} run. {detail}") from error
    first, second = runs
    require(first.ids.isdisjoint(second.ids), "Both directories contain the same run. Compare two separate runs.")
    same = (first.same, second.same)
    # Different settings or sources change everything after them, so report those alone.
    refuse([change for key in ("silico", "image_id", "repeat", "search", "inputs")
            for change in differences(first.report[key], second.report[key], same, f"report.json:{key}")])
    changes = []
    for name in ("documents", "files", "archives"):
        a, b = getattr(first, name), getattr(second, name)
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                changes.append(f"{key} only in the {'left' if key in a else 'right'} run")
            else:
                where = key + ":" if isinstance(a[key], dict) else key
                changes.extend(differences(a[key], b[key], same, where, name == "files"))
    refuse(changes)
    counts = first.counts()
    require(all(counts.values()), "Nothing to compare for " + ", ".join(k for k, v in counts.items() if not v))
    return counts
