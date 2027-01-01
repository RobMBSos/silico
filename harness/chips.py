"""Runs in the container, never in Studio: the simulated chips of one RF or analog design.

It loads the task's own run.py and calls its main() for each chip with a private
output folder, so limits and measurements have one definition. See spread.py.
"""

import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def code():
    """The task's own test without the line that starts it."""
    text = Path("/task/eval/run.py").read_text().rstrip()
    if not text.endswith("\nmain()"):
        raise SystemExit("The test has no main() to call")
    return text[: -len("main()")]


SKY = Path("/foss/pdks/sky130A/libs.tech/ngspice")


def mismatch():
    """The typical SKY130 models where each transistor of a chip differs a little from its neighbour.

    The whole library takes seconds to read for every chip. The transistor families that the design uses
    are enough, with the files of the typical resistors and capacitors when it has any.
    """
    used = set()
    for path in Path("/task/design").glob("*.spice"):
        used |= set(re.findall(r"sky130_fd_pr__\w+", path.read_text().lower()))
    fets = {m for m in used if re.fullmatch(r"sky130_fd_pr__[np]fet_01v8(?:_[lh]vt)?", m)}
    rest = used - fets
    if not used or not all(re.fullmatch(r"sky130_fd_pr__(?:res_x?high_po_\w+|cap_mim_\w+)", m) for m in rest):
        return f'.lib "{SKY}/sky130.lib.spice" tt_mm'
    corners = SKY / "corners"
    lines = [".param mc_mm_switch=1 mc_pr_switch=0", f'.include "{SKY}/all.spice"']
    for line in (corners / "tt.spice").read_text().splitlines():
        if any(f"/{m}__" in line for m in fets) or rest and "nonfet" in line:
            lines.append(line.replace('.include "', f'.include "{corners}/'))
    if rest:
        lines += [f'.include "{SKY}/r+c/res_typical__cap_typical{end}.spice"' for end in ("", "__lin")]
    return "\n".join(lines)


def analog(job):
    """One chip of a SKY130 task: its own test at typical process, with mismatch and a seed."""
    kind, seed = job
    out = Path("/out/work") / f"{kind}-{seed}"
    task = out / "task"
    (task / "eval").mkdir(parents=True)
    (task / "design").symlink_to("/task/design")
    (task / "task.toml").symlink_to("/task/task.toml")
    for path in Path("/task/eval").glob("*.spice"):
        text = path.read_text()
        if kind != "corners":
            text, found = re.subn(r"(?m)^\.lib \S+sky130\.lib\.spice @CORNER@$", lambda _: mismatch(), text)
            if not found:
                raise SystemExit("The testbench changed: a model library is not readable")
            title, rest = text.split("\n", 1)
            text = f"{title}\n.options seed={seed}\n{rest}"
        (task / "eval" / path.name).write_text(text)
    sys.path.insert(0, "/task/eval")
    import spice

    spice.TASK, spice.OUT = task, out
    space = {"__name__": "evaluator"}
    exec(compile(code(), "run.py", "exec"), space)
    if kind != "corners":
        # One chip has one process. A test that also moves the temperature keeps doing it, with the same chip.
        for name in ("CORNERS", "PROCESS"):
            if name in space:
                space[name] = [("tt", 27)]
        # A test that marks a measurement as shared between chips skips it here. See main().
        if "CHIP" in space:
            space["CHIP"] = True
    screen, sys.stdout = sys.stdout, open(out / "log.txt", "w")
    try:
        space["main"]()
        return json.loads((out / "metrics.json").read_text())
    except Exception:
        return {}
    finally:
        sys.stdout = screen


def share(found):
    """Give every chip the measurements that the test reads once, from the fixed test.

    A measurement that the differences between transistors do not move, such as thermal noise,
    costs a long run. The test names those in SHARED and skips them for a chip.
    """
    sys.path.insert(0, "/task/eval")
    space = {"__name__": "evaluator"}
    exec(compile(code(), "run.py", "exec"), space)
    fixed = found.get("corners", [{}])[0]
    for kind, rows in found.items():
        for row in rows if kind != "corners" else ():
            for key in space.get("SHARED", ()):
                if row and key in fixed:
                    row.setdefault(key, fixed[key])


def one(job):
    kind, seed = job
    out = Path("/out/work") / f"{kind}-{seed}"
    task = out / "task"
    (task / "eval").mkdir(parents=True)
    (task / "design").symlink_to("/task/design")
    # A reference coil adds a second sweep at a fixed path. It sets no limit, so chips skip it.
    rules = Path("/task/task.toml").read_text()
    (task / "task.toml").write_text(re.sub(r"(?ms)^\[em\].*?(?=^\[|\Z)", "", rules))
    swaps = []
    if kind in ("all", "resistors"):
        swaps.append(("cornerRES.lib res_typ", "cornerRES.lib res_stat"))
    if kind in ("all", "capacitors"):
        swaps.append(("cornerCAP.lib cap_typ", "cornerCAP.lib cap_typ_stat"))
    for path in Path("/task/eval").glob("*.spice"):
        text = path.read_text()
        for old, new in swaps:
            if old not in text:
                raise SystemExit(
                    "The testbench changed: a model library is not readable"
                )
            text = text.replace(old, new)
        title, rest = text.split("\n", 1)
        if kind != "corners":
            title += f"\n.options seed={seed}"
        (task / "eval" / path.name).write_text(title + "\n" + rest)
    space = {"__name__": "evaluator"}
    exec(compile(code(), "run.py", "exec"), space)
    space.update(TASK=task, OUT=out)
    if kind != "corners":
        # The first corner of every test is the typical one.
        typical = space["CORNERS"][0][0]
        space["CORNERS"] = [(typical + "_stat" if kind in ("all", "transistors") else typical, 27)]
    screen, sys.stdout = sys.stdout, open(out / "log.txt", "w")
    try:
        space["main"]()
        return json.loads((out / "metrics.json").read_text())
    except Exception:
        return {}
    finally:
        sys.stdout = screen


def main():
    plan = json.loads(Path("/out/plan.json").read_text())
    jobs = [
        (kind, seed) for kind, count in plan["runs"] for seed in range(1, count + 1)
    ]
    with ProcessPoolExecutor(plan["workers"]) as pool:
        rows = list(pool.map(analog if plan.get("sky130") else one, jobs, chunksize=1))
    found = {}
    for (kind, _), row in zip(jobs, rows):
        found.setdefault(kind, []).append(row)
    if plan.get("sky130"):
        share(found)
    Path("/out/found.json").write_text(json.dumps(found))


if __name__ == "__main__":
    main()
