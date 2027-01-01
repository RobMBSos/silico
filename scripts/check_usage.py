"""Pair each measured container with one archived job and calculate resource summaries offline."""

import json
import math
import re

from harness import cli


def expected(label, folder, interfaces):
    """The fault probe and the corrected frame share their parent directory."""
    if label.startswith("fault-"):
        folder = folder / "frame_guard-wrong-sky130A"
    elif label.startswith("frame-"):
        folder = folder / "frame_guard-sky130A"
    for path in folder.rglob("metrics.json"):
        if (path.parent / "log.txt").is_file() and re.fullmatch(cli.RUN_ID_PATTERN, path.parent.name):
            yield "eval-" + path.parent.name
    for path in folder.rglob("info.json"):
        if (path.parent / "task/job.json").is_file() and re.fullmatch(cli.RUN_ID_PATTERN, path.parent.name):
            yield "rtl-" + path.parent.name
            if (path.parent / "layout/result.json").is_file():
                yield "layout-" + path.parent.name
    if (folder / "arithmetic/check.cpp").is_file():
        yield "arithmetic"
    for index in range(len(interfaces)):
        yield f"interface-{index}"


def read(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 1024:
        raise ValueError("Missing or invalid job profile")
    row = json.loads(path.read_text())
    valid = (isinstance(row, dict) and set(row) == {"exit", "wall_s", "cpu_s", "largest_process_bytes", "container_peak_bytes"}
             and type(row["exit"]) is int and row["exit"] == 0
             and all(type(row[k]) in (float, int) and math.isfinite(row[k]) and row[k] > 0 for k in ("wall_s", "cpu_s"))
             and type(row["largest_process_bytes"]) is int and row["largest_process_bytes"] > 0
             and (row["container_peak_bytes"] is None
                  or type(row["container_peak_bytes"]) is int and row["container_peak_bytes"] > 0))
    if not valid:
        raise ValueError(f"Invalid or failed resource measurement {path.name}")
    return row


def stage(label, folder, directory, interfaces):
    keys = list(expected(label, folder, interfaces))
    if (not keys or len(set(keys)) != len(keys) or directory.resolve() != directory
            or {p.name for p in directory.iterdir()} != {k + ".json" for k in keys}):
        raise ValueError(f"Resource profiles do not match {label}")
    rows = [read(directory / (k + ".json")) for k in sorted(keys)]
    peaks = [row["container_peak_bytes"] for row in rows if row["container_peak_bytes"] is not None]
    return dict(jobs=len(rows), cpu_s=round(sum(r["cpu_s"] for r in rows), 3),
                largest_process_bytes=max(r["largest_process_bytes"] for r in rows),
                container_peaks=len(peaks), container_peak_bytes=max(peaks, default=None))


def table(steps):
    if not steps:
        return []
    def mib(n):
        return f"{n / 2**20:.1f}" if n else "unavailable"
    lines = ["", "## Resource use", "",
             "CPU seconds sum the child processes of each measured tool command. Wall time above includes startup and verification.",
             "The largest process is its resident peak. A container peak also includes other workers and cache where cgroup v2 reported it.",
             "These are observed peaks per job, not totals for the host or minimum system requirements.", "",
             "| Stage | Jobs | CPU seconds | Largest process (MiB) | Container peak (MiB) | Peaks available |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for step in steps:
        data = step["resources"]
        lines.append(f"| {step['label']} | {data['jobs']} | {data['cpu_s']:.1f} | {mib(data['largest_process_bytes'])} "
                     f"| {mib(data['container_peak_bytes'])} | {data['container_peaks']} / {data['jobs']} |")
    return [*lines, ""]
