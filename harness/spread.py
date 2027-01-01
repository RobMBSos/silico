"""What the fixed test of an RF design does not say: which corner sets each result,
how many manufactured chips would pass, and which part makes the noise.

Every simulated chip runs the task's own test code, unchanged. Only its model
library is switched to the statistical sections that the PDK ships, at 27 °C.
Nothing here is a verdict: the fixed test still decides.
"""

import json
import math
import os
import re
import statistics
import subprocess
import tempfile
import threading
import tomllib
import uuid
from pathlib import Path

from harness import cli, context, rf

CHIPS = 200
# Chips of each extra run where only one kind of part varies.
PARTS = 50
# Analog circuits on SKY130: only the differences between the transistors of one chip can vary at any size.
ANALOG = ("ldo", "miller", "ota5t", "comparator", "iref", "ringosc")
ANALOG_CHIPS = 100
KINDS = ("transistors", "resistors", "capacitors")
TIMEOUT = 600
# Standard deviations left between the middle chip and a limit by a search with room for the spread.
ROOM = 2
LOCK = threading.Lock()
DRIVER = Path(__file__).with_name("chips.py")

PORTS = re.compile(
    r"^Vp1 rfin +0 dc 0 ac 1 portnum 1 z0 50\nVp2 rfout 0 dc 0 ac 1 portnum 2 z0 50$",
    re.MULTILINE,
)


def covers(name):
    """Whether the chips of this design can be simulated here."""
    return name in rf.BENCHES or name in ANALOG


def interval(passed, count):
    """The 95% Wilson interval of a pass rate, as two shares from 0 to 1."""
    z, share = 1.96, passed / count
    middle = share + z * z / (2 * count)
    reach = z * math.sqrt(share * (1 - share) / count + (z / (2 * count)) ** 2)
    low, high = ((middle + s * reach) / (1 + z * z / count) for s in (-1, 1))
    return [max(0.0, low), min(1.0, high)]


def noise_deck(bench, name="lna"):
    """The LNA's own bench with its two ports as plain 50 ohm resistors, for a noise breakdown."""
    if len(PORTS.findall(bench)) != 1 or len(rf.CONTROL.findall(bench)) != 1:
        raise ValueError("The RF testbench changed: its ports are not readable.")
    bench = PORTS.sub(
        "Vsource src 0 dc 0 ac 1\nRsource src rfin 50\nRload rfout 0 50", bench
    )
    middle = rf.centre(name)
    control = (
        ".control\nset num_threads=1\nset filetype=ascii\n"
        f"noise v(rfout) Vsource lin 1 {middle}G {middle}G 1\n"
        "setplot noise1\nwrite noise.raw\nquit\n.endc\n"
    )
    return rf.nominal(rf.CONTROL.sub(lambda _: control, bench), name)


def noise_parts(raw):
    """Which part makes the output noise, from ngspice's own per-device figures.

    Shares are of the noise the amplifier adds, without the source and the load
    resistor: that is what a noise figure counts. None when the parts do not
    add up to the total, so a wrong reading is never shown.
    """
    head, _, body = raw.partition("\nValues:\n")
    names = [
        line.split()[1].lower()
        for line in head.partition("\nVariables:\n")[2].splitlines()
        if len(line.split()) >= 3
    ]
    cells = body.split()[1 : len(names) + 1]
    if len(cells) != len(names) or "onoise_spectrum" not in names:
        return None
    values = dict(zip(names, map(float, cells)))
    total = values["onoise_spectrum"] ** 2
    parts = {}
    for name, value in values.items():
        if not name.startswith("onoise_") or name == "onoise_spectrum":
            continue
        # A device's own total is followed by its mechanisms: name_thermal, name_1overf.
        if any(
            name.startswith(other + "_")
            for other in values
            if other != "onoise_spectrum"
        ):
            continue
        place = name.removeprefix("onoise_").split(".")
        key = place[2] if len(place) > 2 and place[1] == "xdut" else place[0]
        parts[key] = parts.get(key, 0) + value**2
    source, load = parts.pop("rsource", 0), parts.pop("rload", 0)
    added = sum(parts.values())
    if not source or not added or not math.isclose(source + load + added, total, rel_tol=1e-3):  # fmt: skip
        return None
    figure = 10 * math.log10(1 + added / source)
    return {
        "nf_db": figure,
        "parts": [
            {
                "part": key,
                "share": value / added,
                # The noise figure with this part silent and everything else as it is.
                "without_db": 10 * math.log10(1 + (added - value) / source),
            }
            for key, value in sorted(parts.items(), key=lambda kv: -kv[1])
        ],
    }


def settles(corners, metric, value):
    """The corner that gave a reported worst value, as the test named it."""
    for name, row in corners.items():
        if row.get(metric) == value:
            return name
    return None


def conditions(files):
    """Test decks, model choices and conditions independent of the scoring rules."""
    config = tomllib.loads(files["task.toml"])
    # A run writes its own time and review settings here. They change nothing that is measured.
    for key in ("objective", "constraints", "research"):
        config.pop(key, None)
    return context.digest(
        [config, {k: v for k, v in files.items() if k.startswith("eval/")}]
    )


def bounds(task):
    rules = {}
    for rule in task["constraints"]:
        limits = rules.setdefault(rule["metric"], {})
        for key, tighter in (("min", max), ("max", min)):
            if key in rule:
                limits[key] = tighter(limits.get(key, rule[key]), rule[key])
    return rules


def summarize(found, task):
    """Pass rate, spread per metric and what drives it, from the chips' raw metrics."""
    chips = found["all"]
    rules = bounds(task)
    cased = any("corners" in c for c in chips)
    # An analog chip that gives no value for one measurement, such as a wrong decision, is a chip that fails it.
    good = [c for c in chips if (all(c["corners"].values()) if "corners" in c else c and not cased)]
    if len(good) < len(chips) / 2:
        raise ValueError("The chips could not be simulated with this design.")
    passed = sum(cli.judge(task, c)["passed"] for c in good)
    (fixed,) = found["corners"]
    rules.setdefault(task["objective"]["metric"], {})
    metrics = []
    for metric, rule in rules.items():
        values = [c[metric] for c in good if metric in c]
        silent = len(good) - len(values)
        if silent and cased or len(values) < 2:
            continue
        outside = silent + sum(
            v < rule.get("min", -math.inf) or v > rule.get("max", math.inf)
            for v in values
        )
        # What every chip shares, like the inductance drawn, is shown only when it breaks a limit.
        if max(values) == min(values) and not outside:
            continue
        share = {}
        for kind in KINDS:
            alone = [c[metric] for c in found.get(kind, ()) if metric in c]
            if len(alone) > 1:
                share[kind] = statistics.stdev(alone)
        metrics.append(
            {
                "metric": metric,
                **rule,
                "values": [float(f"{v:.5g}") for v in values],
                "mean": statistics.fmean(values),
                "sd": statistics.stdev(values),
                "failed": outside,
                "silent": silent,
                "sd_alone": share,
                "fixed": fixed.get(metric),
                "corner": settles(fixed.get("corners", {}), metric, fixed.get(metric)),
            }
        )
    return {
        "chips": len(chips),
        "simulated": len(good),
        "passed": passed,
        # A chip that did not simulate counts as one that does not pass.
        "interval": interval(passed, len(chips)),
        "metrics": metrics,
    }


def room(data):
    """Where a search should aim so that a chip two standard deviations from the middle still meets
    the limits that simulated chips miss.

    The fixed test reads its worst condition and the chips run at 27 °C, so each aim counts the
    distance between both readings. It takes the spread and that distance as they are now: only
    simulating the chips of the new version says what they became.
    """
    rows = []
    for m in (data or {}).get("metrics") or ():
        if not m.get("failed") or m.get("silent") or m.get("fixed") is None:
            continue
        for bound, sign in (("min", 1), ("max", -1)):
            limit = m.get(bound)
            if limit is None:
                continue
            aim = limit + sign * ROOM * m["sd"] - (m["mean"] - m["fixed"])
            if sign * (aim - limit) <= 0:
                continue
            row = {"metric": m["metric"], "bound": bound, "limit": limit, "aim": float(f"{aim:.4g}")}
            if bound == "max" and aim < 0 <= min(m["values"]):
                # A size that cannot go below zero: the spread alone is wider than the limit.
                row.update(aim=0.0, wide=True)
            rows.append(row)
    return rows


def aimed(task, rows):
    """The task with the limits of rows moved to their aims. It steers a search and judges nothing."""
    aims = {(r["metric"], r["bound"]): r["aim"] for r in rows}
    rules = [
        {**rule, **{b: aims[rule["metric"], b] for b in ("min", "max") if b in rule and (rule["metric"], b) in aims}}
        for rule in task["constraints"]
    ]
    return {**task, "constraints": rules}


def check(name, task, folder, image, *, retain=False):
    """Simulate the chips of one design. folder holds the task with the design written in."""
    if not covers(name):
        raise ValueError("This design has no chip-to-chip check.")
    if not LOCK.acquire(blocking=False):
        raise ValueError("Another chip check is running. Try again when it ends.")
    container = "chip-spread-" + uuid.uuid4().hex[:10]
    try:
        with tempfile.TemporaryDirectory() as work:
            out = Path(work).resolve()
            workers = min(4, os.cpu_count() or 1)
            sky = name in ANALOG
            runs = [["corners", 1], ["all", ANALOG_CHIPS if sky else CHIPS], *([k, PARTS] for k in KINDS if not sky)]
            (out / "plan.json").write_text(json.dumps({"runs": runs, "workers": workers, "sky130": sky}))  # fmt: skip
            (out / "driver.py").write_bytes(DRIVER.read_bytes())
            command = "python3 /out/driver.py"
            if not sky and rf.family(name) == "lna":
                bench = (folder / "eval" / rf.BENCHES[name][0]).read_text()
                (out / "noise.spice").write_text(noise_deck(bench, name))
                (out / ".spiceinit").write_text(
                    "".join(
                        f"osdi '{rf.OSDI}/{m}.osdi'\n"
                        for m in ("psp103", "psp103_nqs", "r3_cmc", "mosvar")
                    )
                )
                command += " && (ngspice -b noise.spice || true)"
            try:
                done = subprocess.run(
                    [
                        "docker", "run", "--rm", "--pull=never", "--name", container,
                        "--network", "none", *cli.run_as(), "-v", f"{folder}:/task:ro", "-v", f"{out}:/out",
                        "-w", "/out", f"--cpus={workers}", "--memory=4g",
                        "--entrypoint", "/bin/bash", image, "-lc", command,
                    ],
                    capture_output=True, timeout=TIMEOUT, check=False,
                )  # fmt: skip
            except subprocess.TimeoutExpired:
                subprocess.run(
                    ["docker", "kill", container], capture_output=True, check=False
                )
                raise ValueError("The chip check timed out.") from None
            result = out / "found.json"
            if done.returncode or result.is_symlink() or not result.is_file():
                raise ValueError("The chip check did not run. Check the local tools.")
            samples = json.loads(result.read_text())
            data = summarize(samples, task)
            if retain:
                data["samples"] = samples
            raw = out / "noise.raw"
            if not sky and rf.family(name) == "lna" and raw.is_file() and not raw.is_symlink():
                data["noise"] = noise_parts(raw.read_text())
            return data
    finally:
        LOCK.release()


def of_folder(name, folder, image):
    """The same check for a saved build, with the limits it was built against."""
    rules = tomllib.loads((folder / "task.toml").read_text())
    return check(
        name,
        {"constraints": rules["constraints"], "objective": rules["objective"]},
        folder,
        image,
    )


def note(data):
    """What a model is told about a design whose chips were simulated."""
    if not data:
        return None
    return {
        "chips_tried": data["chips"],
        "chips_that_simulated": data.get("simulated", data["chips"]),
        "chips_that_meet_every_limit": data["passed"],
        "conditions": "27 C, PDK one-sigma process spread of transistors, resistors and capacitors. Inductors are exact.",
        "limits": [
            {
                "metric": m["metric"],
                **{k: m[k] for k in ("min", "max") if k in m},
                "mean": m["mean"],
                "standard_deviation": m["sd"],
                "chips_outside": m["failed"],
                "standard_deviation_when_only_these_vary": m["sd_alone"],
                "worst_fixed_corner": m["corner"],
            }
            for m in data["metrics"]
        ],
        **(
            {
                "share_of_added_noise_by_part": {
                    p["part"]: p["share"] for p in data["noise"]["parts"]
                }
            }
            if data.get("noise")
            else {}
        ),
    }
