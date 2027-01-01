"""Opt-in resource measurements for the Linux containers used by release-check."""

import os
import re
import shlex
from pathlib import Path

VARIABLE = "SILICO_PROFILE_DIR"
DESTINATION = "/tmp/silico-usage.json"
# Each process starts in a separate container. Preserve stdout, stderr and the exit code.
# On Linux ru_maxrss is in KiB. It covers the largest process, not all workers combined.
METER = r"""
import json, resource, subprocess, sys, time
from pathlib import Path

start = time.monotonic()
code = subprocess.call(["/bin/bash", "-c", sys.argv[1]])
elapsed = time.monotonic() - start
used = resource.getrusage(resource.RUSAGE_CHILDREN)
group = None
try:
    if Path("/proc/self/cgroup").read_text().strip() == "0::/":
        group = int(Path("/sys/fs/cgroup/memory.peak").read_text())
except (ValueError, OSError):
    pass
data = dict(exit=code, wall_s=round(elapsed, 6), cpu_s=round(used.ru_utime + used.ru_stime, 6),
            largest_process_bytes=used.ru_maxrss * 1024, container_peak_bytes=group)
Path("/tmp/silico-usage.json").write_text(json.dumps(data, sort_keys=True) + "\n")
sys.exit(code if code >= 0 else 128-code)
"""


def wrap(key, command, *, directory=None):
    """Supply one new output file. A container never sees another job's profile folder."""
    directory = directory or os.environ.get(VARIABLE)
    if not directory:
        return [], command
    root = Path(directory)
    if not root.is_dir() or root.resolve() != root or not re.fullmatch(r"[a-z0-9-]+", key):
        raise ValueError("Invalid resource measurement path")
    path = root / (key + ".json")
    path.touch(mode=0o600, exist_ok=False)
    return ["-v", f"{path}:{DESTINATION}"], "exec " + shlex.join(["python3", "-c", METER, command])
