"""Shared by the fixed SPICE evaluators of the analog tasks. Runs inside the tool container.

check_netlist: the design may hold sky130 devices and sizes only, nothing ideal.
simulate:      fill a testbench template, run ngspice, read the METRIC lines.
"""

import json
import math
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TASK = Path("/task")
OUT = Path("/out")
SKY = Path("/foss/pdks/sky130A/libs.tech/ngspice")
LIBRARY = re.compile(r"(?m)^\.lib \S+sky130\.lib\.spice (tt|ss|ff|sf|fs)$")
PARAM_NAME = re.compile(r"[wlmnrc][1-9][0-9]?")
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?")
RES_WIDTH = {"0p35": 0.35, "0p69": 0.69, "1p41": 1.41, "2p85": 2.85, "5p73": 5.73}
SIZE_KEYS = {"w", "l", "m", "nf", "mult", "mf"}


def logical_lines(text):
    """Lower-case lines without comments, with + continuations joined."""
    lines = []
    for raw in text.splitlines():
        line = re.split(r"\$|;", raw)[0].strip().lower()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+") and lines:
            lines[-1] += " " + line[1:]
        else:
            lines.append(line)
    return [re.sub(r"\{\s*(\w+)\s*\}", r"{\1}", re.sub(r"\s*=\s*", "=", ln)) for ln in lines]


def check_netlist(text, top):
    """Return (illegal lines, device area in um2 of the subcircuit named top).

    Allowed: .subckt/.ends, `.param name=number` inside a subcircuit, and X instances
    of sky130_fd_pr__ devices or of subcircuits defined in the same file.
    """
    lines = logical_lines(text)
    local = [ln.split()[1] for ln in lines if ln.startswith(".subckt ") and len(ln.split()) > 1]
    params, illegal, inside = {}, [], None
    devices = {name: [] for name in local}  # subcircuit -> [(area or child name, count)]
    for ln in lines:
        tokens = ln.split()
        if tokens[0] == ".subckt":
            if inside or len(tokens) < 3 or "=" in ln or local.count(tokens[1]) != 1:
                illegal.append(ln)
            inside = tokens[1] if len(tokens) > 1 else None
        elif tokens[0] == ".ends":
            inside = None
        elif tokens[0] == ".param" and inside:
            for pair in tokens[1:]:
                name, _, value = pair.partition("=")
                if PARAM_NAME.fullmatch(name) and NUMBER.fullmatch(value) and name not in params:
                    params[name] = float(value)
                else:
                    illegal.append(ln)
                    break
        elif not tokens[0].startswith("x") or not inside:
            illegal.append(ln)
    if top not in local:
        illegal.append(f"no .subckt {top}")
    if illegal:
        return illegal, 0.0

    inside = None
    for ln in lines:
        tokens = ln.split()
        if tokens[0] == ".subckt":
            inside = tokens[1]
        if not tokens[0].startswith("x"):
            continue
        plain = [t for t in tokens[1:] if "=" not in t]
        model = plain[-1] if plain else ""
        size, ok = {}, model.startswith("sky130_fd_pr__") or model in local
        for pair in (t for t in tokens[1:] if "=" in t):
            key, _, value = pair.partition("=")
            if key in SIZE_KEYS and value.startswith("{") and value[1:-1] in params:
                size[key] = params[value[1:-1]]
            elif key in SIZE_KEYS and NUMBER.fullmatch(value):
                size[key] = float(value)
            else:
                ok = False
        count = size.get("m", 1)
        if model in local:
            ok = ok and set(size) <= {"m"}
            item = model
        elif "fet" in model or "cap_" in model:
            ok = ok and "w" in size and "l" in size
            item = size.get("w", 0) * size.get("l", 0) * size.get("mf", 1)
        elif "res_" in model:
            width = size.get("w", RES_WIDTH.get(model.rsplit("_", 1)[-1]))
            ok = ok and "l" in size and width is not None
            item = (width or 0) * size.get("l", 0)
        else:
            item = 0.0
        if not ok or count <= 0 or any(v <= 0 for v in size.values()):
            illegal.append(ln)
        else:
            devices[inside].append((item, count))

    def area(name, path=()):
        if name in path:
            illegal.append(f"subcircuit {name} contains itself")
            return 0.0
        return sum(
            n * (area(item, path + (name,)) if isinstance(item, str) else item)
            for item, n in devices[name]
        )

    total = area(top)
    return illegal, (0.0 if illegal else round(total, 3))


def models(corner):
    """The lines that load one corner of the library, with only the transistor families of the design.

    The whole library takes seconds to read and a design uses two or three of its files. The corner
    section of the library names the same files, so the numbers are the same. None when the design
    uses a device that this short list does not cover: the test then reads the whole library.
    """
    used = set()
    for path in (TASK / "design").glob("*.spice"):
        used |= set(re.findall(r"sky130_fd_pr__\w+", path.read_text().lower()))
    fets = {m for m in used if re.fullmatch(r"sky130_fd_pr__[np]fet_01v8(?:_[lh]vt)?", m)}
    rest = used - fets
    if not fets or not all(re.fullmatch(r"sky130_fd_pr__(?:res_x?high_po_\w+|cap_mim_\w+)", m) for m in rest):
        return None
    corners = SKY / "corners"
    try:
        listed = (corners / f"{corner}.spice").read_text().splitlines()
    except OSError:
        return None
    lines = [".param mc_mm_switch=0 mc_pr_switch=0", f'.include "{SKY}/all.spice"']
    for line in listed:
        if any(f"/{m}__" in line for m in fets) or rest and "nonfet" in line:
            lines.append(line.replace('.include "', f'.include "{corners}/'))
    if rest:
        lines += [f'.include "{SKY}/r+c/res_typical__cap_typical{end}.spice"' for end in ("", "__lin")]
    return "\n".join(lines)


def simulate(deck, label, timeout=120, **fill):
    """Run eval/<deck> with every @KEY@ replaced. Returns the finite METRIC values it printed."""
    text = (TASK / "eval" / deck).read_text()
    for key, value in fill.items():
        text = text.replace(f"@{key.upper()}@", str(value))
    text = LIBRARY.sub(lambda hit: models(hit[1]) or hit[0], text)
    path = OUT / f"{label}.spice"
    path.write_text(text)
    try:
        proc = subprocess.run(
            ["ngspice", "-b", str(path)], capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        (OUT / f"{label}.measures").write_text("timeout\n")
        print(f"--- {label}: ngspice stopped after {timeout} s")
        return {}
    # Keep every measurement even when the log only has room for the end of a long deck.
    lines = [line for line in proc.stdout.splitlines() if line.split()[:1] == ["METRIC"]]
    (OUT / f"{label}.measures").write_text("\n".join([f"exit {proc.returncode}", *lines]) + "\n")
    print(f"--- {label}\n{proc.stdout[-3000:]}\n{proc.stderr[-1500:]}")
    if proc.returncode:
        print(f"--- {label}: ngspice exited with status {proc.returncode}")
        return {}
    raw = {}
    for line in lines:
        parts = line.split()
        if len(parts) == 3 and parts[0] == "METRIC":
            try:
                value = float(parts[2])
            except ValueError:
                continue  # ngspice prints "failed" when a measurement has no answer
            if math.isfinite(value):
                if parts[1] in raw:
                    print(f"--- {label}: duplicate measurement {parts[1]}")
                    return {}
                raw[parts[1]] = value
    return raw


def each(function, cases, workers=4):
    """Run function(*case) for every case side by side. Returns {case: result}."""
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = {case: pool.submit(function, *case) for case in cases}
        return {case: job.result() for case, job in jobs.items()}


def worst(rows, key, pick):
    """The worst value of key over all rows, or None when any row lacks it."""
    values = [row.get(key) for row in rows]
    return None if any(v is None for v in values) else pick(values)


def known(values):
    """The numbers that were measured. A value of None was not, and is left out."""
    return {k: round(v, 4) for k, v in values.items() if v is not None and math.isfinite(v)}


def write(metrics, rows=None):
    """Write metrics.json: the worst case of every metric and, under corners, what each condition gave."""
    data = known(metrics)
    if rows:
        data["corners"] = {f"{name}_{temp}": known(row) for (name, temp), row in rows.items()}
    (OUT / "metrics.json").write_text(json.dumps(data, indent=1, allow_nan=False))
    print(json.dumps(data, indent=1))
