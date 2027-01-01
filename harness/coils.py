"""The coils of an RF design as shapes on the chip, solved by a field simulator.

The fixed test of every RF circuit writes a coil as an inductance with an assumed
quality. This takes the same design, draws each coil with the kit's own shape,
solves its fields with openEMS and repeats the fixed test with what came out. The
design, the limits and the test code stay as they are: only the model of the
coils changes. Nothing here is a verdict on the design: the fixed test decides.

Coils are kept by shape, so one that was solved before costs nothing.
"""

import base64
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from harness import assistant, cli, context, explore, providers, rf, spread

RECIPES = Path(__file__).with_name("flows") / "coil"
# Track and gap in um. The top metal of the kit is 3 um thick, so this keeps the loss low and the coil small.
WIDTH, SPACE = 5, 3
TURNS = (1, 2, 3, 4, 5, 6)
# A wider hole costs area for little. It is taken only when one more turn does not fit the shape.
COMFORTABLE, WIDE = 115, 260
# Below this a coil is a short line between two parts, which the layout sets.
LINE_NH = 0.1
# How far the solved inductance may be from the one drawn, and how often a size is corrected.
CLOSE, TRIES = 0.02, 3
CPUS = 4
TIMEOUT = 5400
# Tests of the search with stretched coils, and of the last one with the coils solved again.
TUNE, LAST = 120, 60
ROUNDS = 2  # passes of tuning while a limit is still missed
# How far the search may move a coil from the size that was solved.
STRETCH = 1.25
# How far inside a limit the search aims, in dB.
GUARD = 0.15
COIL = re.compile(r"(?im)^(?P<head>(?P<part>x\w+)\s+\S+\s+\S+\s+)ind\s+l=(?P<l>[\d.]+(?:e-?\d+)?)(?P<unit>[npu]?)[ \t]*$")
ENERGY = re.compile(r"\(-? ?(\d+\.\d+)dB\)")
ACTIVE = {}


def stop(name):
    """The last frequency solved: past twice the carrier, where the test still looks at stability."""
    return 60 if rf.centre(name) > 12 else 30 if rf.centre(name) > 6 else 20


def formula(d, n, w=WIDTH, s=SPACE):
    """Inductance in nH of an octagonal coil at low frequency (Mohan, Hershenson, Boyd and Lee, 1999)."""
    out = d + 2 * (n * w + (n - 1) * s)
    fill = (out - d) / (out + d)
    return 4e-7 * math.pi * n * n * (out + d) / 2 * 1e-6 * 1.07 / 2 * (math.log(2.29 / fill) + 0.19 * fill**2) * 1e9


def seen(d, n, ghz, w=WIDTH, s=SPACE):
    """Inductance in nH that a circuit sees at a frequency, or infinity close to the coil's own resonance.

    The two constants come from nine coils of the IHP kit solved with openEMS at 5.8, 10 and 24 GHz.
    They give all nine within 6%, which is where the first guess starts.
    """
    metal = 0.87 * formula(d, n, w, s)
    length = n * 8 * (math.sqrt(2) - 1) * (d + n * w + (n - 1) * s)
    near = (2 * math.pi * ghz * 1e9) ** 2 * metal * 1e-9 * 0.019e-15 * length
    return metal / (1 - near) if near < 0.45 else math.inf


def smallest(n, w=WIDTH, s=SPACE):
    """The smallest hole that the kit draws with these turns, and a little more."""
    if n == 1:
        d = (s + 2 * w) * (1 + math.sqrt(2))
    elif n == 2:
        d = 2 * (w / math.sqrt(2) + s / 2 + s * 0.4143 + w) * (1 + math.sqrt(2))
    else:
        d = (2 * (w / math.sqrt(2) + s / 2 + s * 0.4143) + 2 * s + 4 * w) * (1 + math.sqrt(2))
    return math.ceil(d + 0.3)


def hole(l_nh, n, gain, ghz):
    """Inner diameter that gives an inductance, on a grid of 0.2 um."""
    low, high = 1.0, 600.0
    for _ in range(60):
        middle = (low + high) / 2
        low, high = (middle, high) if gain * seen(middle, n, ghz) < l_nh else (low, middle)
    return round(round(high / 0.2) * 0.2, 1)


def pick(l_nh, ghz, gains=None):
    """Turns and inner diameter for an inductance: the fewest turns that stay small enough."""
    gains = gains or {}

    def reached(d, n):
        # Close to its resonance no size gives the inductance: the search for one ends at the edge.
        return abs(gains.get(n, 1) * seen(d, n, ghz) / l_nh - 1) < 0.03

    for n in TURNS:
        d = hole(l_nh, n, gains.get(n, 1), ghz)
        if n > 1 and d < smallest(n):
            # The kit does not draw these turns this small: take one turn less and a wider hole.
            n, d = n - 1, hole(l_nh, n - 1, gains.get(n - 1, 1), ghz)
            return {"turns": n, "hole_um": d} if d <= WIDE and reached(d, n) else None
        if smallest(n) <= d <= COMFORTABLE and reached(d, n):
            return {"turns": n, "hole_um": d}
    return None


def find(source):
    """The coils written in a design: part, inductance and whether it is a coil or a short line."""
    found = []
    for match in COIL.finditer(source):
        scale = {"n": 1, "p": 1e-3, "u": 1e3, "": 1e9}[match["unit"].lower()]
        l_nh = float(match["l"]) * scale
        found.append({"part": match["part"], "wanted_nh": float(f"{l_nh:.6g}"), "line": l_nh < LINE_NH})
    return found


def recipe():
    return {p.name: p.read_text() for p in sorted(RECIPES.iterdir()) if p.is_file()}


def shelf():
    folder = cli.RUNS / "coils"
    if folder.is_symlink():
        raise ValueError("Linked storage blocked")
    return folder


def key(shape, name, image):
    return context.digest([shape, WIDTH, SPACE, rf.centre(name), stop(name), image, recipe()])[:24]


def load(folder):
    """One coil that was solved before, or None."""
    path = folder / "coil.json"
    if path.resolve() != path or not path.is_file():
        return None
    return dict(json.loads(path.read_text()), id=folder.name)


def solved(name, image):
    """The coils on the shelf that this design could use as they are."""
    kept = [load(path.parent) for path in sorted(shelf().glob("*/coil.json"))]
    return [c for c in kept if c and c["id"] == key(c["shape"], name, image)]


def gains(coils):
    """How far solved coils were from the formula, by turns: the next guess starts there."""
    found = {}
    for coil in coils:
        n, hole_um = coil["shape"]["turns"], coil["shape"]["hole_um"]
        found.setdefault(n, []).append((hole_um, coil["l_nh"] / seen(hole_um, n, coil["carrier"])))
    return found


def guess(l_nh, known, ghz):
    """A shape for an inductance. Solved coils near its size correct the formula."""
    shape = pick(l_nh, ghz, {n: sorted(g for _, g in rows)[len(rows) // 2] for n, rows in known.items()})
    if shape and known.get(shape["turns"]):
        rows = sorted(known[shape["turns"]], key=lambda row: abs(row[0] - shape["hole_um"]))[:2]
        gain = rows[0][1]
        if len(rows) == 2 and rows[0][0] != rows[1][0]:
            # What the formula misses changes slowly with the size.
            slope = (rows[1][1] - rows[0][1]) / (rows[1][0] - rows[0][0])
            gain += max(-0.05, min(0.05, slope * (shape["hole_um"] - rows[0][0])))
        d = hole(l_nh, shape["turns"], gain, ghz)
        if d >= smallest(shape["turns"]):
            shape = {"turns": shape["turns"], "hole_um": d}
    return shape


def solve(shape, name, image, report=lambda share: None, keep=None):
    """Solve one coil, or read it back. Takes minutes the first time."""
    folder = shelf() / key(shape, name, image)
    if coil := load(folder):
        return coil
    work = shelf() / f".{folder.name}-{uuid.uuid4().hex[:6]}"
    work.mkdir(parents=True, mode=0o700)
    container = "chip-coil-" + uuid.uuid4().hex[:10]
    if keep is not None:
        keep.add(container)
    log = work / "log.txt"
    command = 'timeout 5300 bash /recipes/run.sh "$0" "$1" "$2" "$3" "$4" "$5"'
    sizes = [WIDTH, SPACE, shape["hole_um"], shape["turns"], stop(name), rf.centre(name)]
    with log.open("w") as stream:
        process = subprocess.Popen(
            [
                "docker", "run", "--rm", "--pull=never", "--name", container, "--network", "none", *cli.run_as(),
                f"--cpus={CPUS}", "--memory=6g", "-v", f"{work}:/out", "-v", f"{RECIPES}:/recipes:ro",
                "--entrypoint", "/bin/bash", image, "-lc", command, *(f"{v:g}" for v in sizes),
            ],
            stdout=stream, stderr=subprocess.STDOUT,
        )  # fmt: skip
        until = time.monotonic() + TIMEOUT
        while process.poll() is None:
            if time.monotonic() > until:
                subprocess.run(["docker", "kill", container], capture_output=True, check=False)
                process.wait()
                raise ValueError("The field simulation of a coil timed out.")
            report(progress(log))
            time.sleep(1)
    result = work / "coil.json"
    if process.returncode or result.is_symlink() or not result.is_file():
        raise ValueError(reason(log))
    coil = json.loads(result.read_text())
    shapes = json.loads((work / "shapes.json").read_text())
    coil.update(shape=shape, width_um=WIDTH, space_um=SPACE, carrier=rf.centre(name), image=image, drawing=shapes["shapes"])
    if not coil["q"] > 0 or coil["spice"].count("@NAME@") != 2:
        raise ValueError("The field simulation of a coil gave no usable result.")
    context.save(result, json.dumps(coil, allow_nan=False))
    if not folder.exists():
        work.rename(folder)
    return dict(coil, id=folder.name)


def progress(log):
    """How far a field simulation is, from 0 to 1: two pulses, each followed until it has faded by 60 dB."""
    text = log.read_text(errors="replace") if log.is_file() else ""
    done = text.count("end-criteria of")
    faded = ENERGY.findall(text[text.rfind("end-criteria of") if done else 0 :])
    return min(1.0, (done + min(1.0, float(faded[-1]) / 60 if faded and done < 2 else 0)) / 2)


def reason(log):
    text = log.read_text(errors="replace") if log.is_file() else ""
    for said in ("resonates below the carrier", "does not draw a coil this small"):
        if said in text:
            if "resonates" in said:
                return "This coil cannot be drawn for this frequency: it resonates below the carrier."
            return "This coil cannot be drawn for this frequency: it is too small for its turns."
    return "The field simulation of a coil did not finish. Check the local tools."


def swap(source, used):
    """The design with each simulated coil in place of its assumed one."""

    def change(match):
        coil = used.get(match["part"].lower())
        return match["head"] + "coil_" + coil if coil else match[0]

    return COIL.sub(change, source)


def folder_with(files, path, source, used, models, work):
    """A copy of the task whose testbench reads the swapped design. The design that the test checks stays the same."""
    name = Path(path).name
    changed = {k: v for k, v in files.items() if k != path}
    changed[path] = source
    changed["eval/coils.spice"] = "* Circuits fitted to the field simulation of each coil.\n" + models
    changed["eval/with_coils.spice"] = swap(source, used)
    line, count = f".include /task/design/{name}", 0
    for key_, text in files.items():
        if key_.startswith("eval/") and key_.endswith(".spice") and text.count(line) == 1:
            changed[key_] = text.replace(line, ".include /task/eval/coils.spice\n.include /task/eval/with_coils.spice")
            count += 1
    if count != len([k for k in files if k.startswith("eval/tb") and k.endswith(".spice")]):
        raise ValueError("The RF testbench changed: the design it reads is not readable.")
    context.materialize(changed, work)


def test(task, files, path, source, used, models, keep=None):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work).resolve()
        folder_with(files, path, source, used, models, root / "task")
        outcome = cli.evaluate({**task, "dir": root / "task"}, runs=root / "runs")
        if keep and outcome["metrics"].get("corners"):
            # The response of the whole circuit at each corner, as an export of the design has it.
            out = root / "runs" / task["name"] / outcome["run_id"]
            rf.characterize(out, task["name"], outcome["metrics"])
            shutil.rmtree(keep, ignore_errors=True)
            keep.mkdir()
            for name in rf.outputs(task["name"]):
                shutil.copyfile(out / name, keep / name)
    metrics = {k: v for k, v in outcome["metrics"].items() if type(v) in (int, float)}
    if not metrics:
        raise ValueError("; ".join(outcome["failed"]) or "The test gave no numbers.")
    return {"readings": metrics, "passed": outcome["passed"], "failed": outcome["failed"], "corners": outcome["metrics"].get("corners", {})}  # fmt: skip


def inputs(name, source):
    """The sizes of this design that the search may change, or None when it has another circuit."""
    slots = assistant.SLOTS.get(name, {})
    values = {}
    for device, fields in slots.items():
        for field, slot in fields.items():
            if callable(slot) and field != "Nx":
                continue
            found = re.findall(rf"(?m)^{device}\s+[^\n]*?\b{field}=([\d.]+)(?=[nu]?\s)", source)
            if len(found) != 1:
                return None
            number = float(found[0])
            # The template writes 30u, not 30.0u.
            values[slot if not callable(slot) else {"XQ1": "q1", "XQ2": "q2"}.get(device)] = int(number) if number.is_integer() else number
    if set(values) != {row[0] for row in assistant.PARAMS[name]}:
        return None
    try:
        if assistant.candidate(name, source, values) != source:
            return None
    except ValueError:
        return None
    return values


def stretch(spice, ratio):
    """The circuit of a coil a little larger or smaller. Good enough to search with: the size it picks is solved."""

    def change(match):
        name, nodes, value, rest = match.groups()
        number = float(value.rstrip("nf"))
        # Wire length sets inductance, resistance and area. The path through the substrate gets wider.
        number = number / ratio if name.startswith("Rs") else number * ratio
        return f"{name} {nodes} {number:.6g}{value[len(value.rstrip('nf')) :]}{rest}"

    return re.sub(r"(?m)^([LRC]\w+) (\w+ \w+) ([-+.\de]+[nf]?)(.*)$", change, spice)


def circuits(rows, ratios=None):
    """Every coil of a design as a subcircuit named after its part."""
    ratios = ratios or {}
    return "".join(
        stretch(r["coil"]["spice"], ratios.get(r["part"].lower(), 1)).replace("@NAME@", "coil_" + r["part"].lower())
        for r in rows
    )


def slots_of(name, rows):
    """Which input of the design sets each coil."""
    places = {device.lower(): fields["l"] for device, fields in assistant.SLOTS[name].items() if "l" in fields}
    return {r["part"].lower(): places[r["part"].lower()] for r in rows if r["part"].lower() in places}


def resized(rows, slots, values):
    """The coils to solve after a search. One that no input sets keeps its size."""
    return [dict(part=r["part"], line=False, wanted_nh=values[slots[r["part"].lower()]] if r["part"].lower() in slots else r["wanted_nh"]) for r in rows]


def guarded(task):
    """The same task with every limit a little tighter.

    The search works with stretched coils and the solved ones come out up to 2% away, so a point
    that only just passes there often misses a limit by a hair afterwards.
    """
    rules = []
    for rule in task["constraints"]:
        near = rule["metric"].rsplit("_", 1)[-1]
        rule = dict(rule)
        for key, side in (("min", 1), ("max", -1)):
            if key in rule and near in ("db", "dbm", "dbc"):
                rule[key] = round(rule[key] + side * GUARD, 6)
            elif key in rule and near in ("mw", "pct"):
                rule[key] = round(rule[key] * (1 + side * 0.01), 6)
        rules.append(rule)
    return {**task, "constraints": rules}


def missed(limits, readings):
    """The limits that these readings miss, and by how much, for the page."""
    out = []
    for metric, rule in limits.items():
        value = readings.get(metric)
        if type(value) not in (int, float):
            continue
        away = max(rule["min"] - value if "min" in rule else 0, value - rule["max"] if "max" in rule else 0)
        if away > 0:
            out.append({"metric": metric, "away": away})
    return out


class Job:
    """One design, from its coils to the test with them. The state is saved as it goes."""

    def __init__(self, folder):
        self.folder, self.path = folder, folder / "coils.json"
        self.state = json.loads(self.path.read_text())
        self.info = json.loads((folder / "build.json").read_text())
        self.name, self.image = self.info["task"], self.info["image"]
        self.files = context.inputs(folder / "task")
        if context.digest(self.files) != self.info["snapshot"]:
            raise ValueError("Source snapshot changed")
        rules = tomllib.loads(self.files["task.toml"])
        self.task = {**rules, "name": self.name, "dir": folder / "task", "eval": cli.load_task(self.name)["eval"], "image_id": self.image}  # fmt: skip
        self.aim = guarded(self.task)
        self.design = assistant.design_file(self.files)
        self.containers, self.lock = set(), threading.Lock()

    def save(self, **fields):
        with self.lock:
            self.state.update(fields)
            text = json.dumps(self.state, allow_nan=False)
        context.save(self.path, text)

    def solve(self, rows):
        """Draw and solve coils until each inductance is the one the design asks for."""
        kept = solved(self.name, self.image)
        known = gains(kept)

        def one(row):
            near = {n: list(v) for n, v in known.items()}

            def off(coil):
                return abs(coil["l_nh"] / row["wanted_nh"] - 1)

            best = min(kept, key=off, default=None)
            if best and off(best) > CLOSE:
                best = None
            for turn in range(0 if best else TRIES):
                shape = guess(row["wanted_nh"], near, rf.centre(self.name))
                if not shape:
                    raise ValueError(f"The kit has no coil shape for {row['part']}, {row['wanted_nh']:g} nH.")
                if best and shape == best["shape"]:
                    break
                with self.lock:
                    row.update(shape=shape, turn=turn + 1, share=0)

                def told(share, row=row):
                    with self.lock:
                        row["share"] = share

                coil = solve(shape, self.name, self.image, told, self.containers)
                if best is None or off(coil) < off(best):
                    best = coil
                if off(coil) <= CLOSE:
                    break
                for n, found in gains([coil]).items():
                    near.setdefault(n, []).extend(found)
            with self.lock:
                row.pop("turn", None)
                row.update(share=1, done=True, shape=best["shape"], coil=best)

        with ThreadPoolExecutor(max(1, min(3, (os.cpu_count() or 4) // CPUS))) as pool:
            jobs = [pool.submit(one, row) for row in rows]
            while not all(j.done() for j in jobs):
                self.save()
                time.sleep(1)
            for job in jobs:
                job.result()
        self.save()

    def rank(self, found):
        """Inside the real limits first. Then the one with the most room to the limits."""
        if "readings" not in found:
            return [-1, 0, 0]
        real = cli.judge(self.task, found["readings"])
        return [real["rank"][0], *cli.judge(self.aim, found["readings"])["rank"]]

    def measure(self, values, rows, ratios=None, keep=None):
        """The fixed test of the design with these sizes and the coils as circuits."""
        source = self.files[self.design]
        if values is not None:
            source = assistant.candidate(self.name, source, values)
        used = {r["part"].lower(): r["part"].lower() for r in rows}
        return test(self.task, self.files, self.design, source, used, circuits(rows, ratios), keep)

    def tune(self, values, first, rows, budget, sizes=None):
        """Size the parts around the coils. With sizes, the coils may move too, as stretched circuits.

        values is the whole design and first its test. Returns the best point and its test.
        """
        sizes = sizes or {}
        given = {slot: next(r for r in rows if r["part"].lower() == part) for part, slot in slots_of(self.name, rows).items()}
        params = []
        for key_, label, start, low, high in assistant.PARAMS[self.name]:
            if key_ not in given:
                params.append((key_, label, start, low, high))
            elif sizes:
                here = values[key_]
                params.append((key_, label, start, float(f"{here / STRETCH:.4g}"), float(f"{here * STRETCH:.4g}")))
        tested = 0

        def measure(point):
            nonlocal tested
            tested += 1
            self.save(tested=tested)
            whole = {**values, **point}
            ratios = {row["part"].lower(): whole[slot] / row["wanted_nh"] for slot, row in given.items()} if sizes else None
            try:
                return self.measure(whole, rows, ratios)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                return {"error": str(exc)}

        start = {row[0]: values[row[0]] for row in params}
        found = explore.run(params, (start, first), measure, self.rank, budget, whole=assistant.WHOLE.get(self.name, ()), task=self.aim)
        points = [(p["values"], p["test"]) for p in found["points"]] + [(start, first)]
        best, result = max(points, key=lambda p: self.rank(p[1]))
        return {**values, **best}, result, len(found["points"])

    def retune(self, rows, first):
        """Size the design again around the simulated coils, with the limits of this design."""
        values = inputs(self.name, self.files[self.design])
        if values is None:
            return None
        tested, best, result, final = 0, dict(values), first, rows
        for turn in range(1, ROUNDS + 1):
            before = self.rank(result)
            if not result["passed"]:
                # The parts alone may not be enough: let the coils move too, then solve the sizes that the search picked.
                self.save(stage="resize", round=turn, again=[], tested=0, missed=missed(self.state["limits"], result["readings"]))
                slots = slots_of(self.name, rows)
                moved, _, count = self.tune(best, result, final, TUNE, sizes=slots)
                tested += count
                again = resized(rows, slots, moved)
                self.save(stage="solve", again=again, tested=0)
                self.solve(again)
                here = self.measure(moved, again)
                if self.rank(here) > self.rank(result):
                    best, result, final = moved, here, again
            self.save(stage="last", tested=0)
            best, result, count = self.tune(best, result, final, LAST)
            tested += count
            # A limit missed by little often needs one more pass, from the better point. Without progress there is no point.
            if result["passed"] or self.rank(result) <= before:
                break
        if self.rank(result) <= self.rank(first):
            return {"better": False, "tested": tested}
        labels = {row[0]: row[1] for row in assistant.PARAMS[self.name]}
        return {
            "better": True, "tested": tested, **result,
            "changes": [{"label": labels[k], "from": values[k], "to": best[k]} for k in labels if best[k] != values[k]],
            "source": assistant.candidate(self.name, self.files[self.design], best),
            "coils": final if final is not rows else None,
        }  # fmt: skip

    def run(self):
        began = time.monotonic()
        rows = [r for r in self.state["coils"] if not r["line"]]
        self.solve(rows)
        self.save(stage="test")
        first = self.measure(None, rows)
        self.save(after=first)
        tuned = self.retune(rows, first)
        final = (tuned or {}).get("coils") or rows
        self.state.pop("again", None)
        self.state.pop("missed", None)
        self.save(stage="keep")
        source = (tuned or {}).get("source") or self.files[self.design]
        try:
            test(self.task, self.files, self.design, source, {r["part"].lower(): r["part"].lower() for r in final}, circuits(final), self.folder / "amplifier")
        except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            # The result stands without these files. The export says that they are missing.
            print(f"The response at each corner was not kept: {exc}", flush=True)
        self.save(state="Done", stage="", tuned=tuned, models=circuits(final), seconds=round(time.monotonic() - began, 1))


def launch(folder, info):
    """Start the work for one finished result, in its own process. It goes on when the page closes."""
    if running():
        raise ValueError("Other coils are being simulated. Try again when they end.")
    files = context.inputs(folder / "task")
    rows = find(files[assistant.design_file(files)])
    if not [r for r in rows if not r["line"]]:
        raise ValueError("This design has no coil to simulate.")
    rules = tomllib.loads(files["task.toml"])
    state = {"state": "Running", "stage": "coils", "coils": rows, "limits": spread.bounds(rules), "ghz": rf.centre(info["task"]), "began": datetime.now().isoformat(timespec="seconds"),
             "before": {"readings": {k: v for k, v in info["metrics"].items() if type(v) in (int, float)}, "passed": True}}  # fmt: skip
    for left in shelf().glob(".*-*"):
        # What a stopped simulation had written. One runs at a time, so nothing else uses it.
        if left.is_dir() and not left.is_symlink():
            shutil.rmtree(left, ignore_errors=True)
    saved = folder / "coils.json"
    if saved.resolve() != saved:
        raise ValueError("Invalid build path")
    if saved.is_file() and json.loads(saved.read_text())["state"] == "Done":
        saved.replace(folder / "coils-before.json")
    context.save(saved, json.dumps(state))
    env = providers.environment()
    for name in ("DOCKER_HOST", "DOCKER_CONTEXT", "CHIP_IMAGE"):
        if name in os.environ:
            env[name] = os.environ[name]
    with (folder / "coils.log").open("w") as log:
        ACTIVE[folder] = subprocess.Popen(
            [sys.executable, "-m", "harness.coils", str(folder), str(cli.RUNS)],
            cwd=cli.ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
        )  # fmt: skip
    return read(folder)


def running():
    return any(p.poll() is None for p in ACTIVE.values())


STAGES = ("coils", "test", "resize", "solve", "last", "keep", "")


def steps(state):
    """What the page shows while it works: one step per coil, the test, and the tuning when it is needed."""
    now = STAGES.index(state["stage"])

    def fields(rows, renewed=False):
        out = []
        for row in rows:
            if not row["line"]:
                part, second = row["part"], row.get("turn", 1) > 1
                if renewed:
                    label = f"Solve the new size of {part} · size corrected" if second else f"Solve the new size of {part}"
                else:
                    label = f"Solve the fields of {part} · size corrected" if second else f"Solve the fields of {part}"
                out.append({"label": label, "finished": bool(row.get("done")),
                            "busy": "shape" in row, "done": round(100 * row.get("share", 0)) or None, "total": 100})  # fmt: skip
        return out

    def plain(label, place, total=None):
        counted = state.get("tested") if total and now == place else None
        return {"label": label, "finished": now > place, "done": counted or None, "total": total}

    rows = [*fields(state["coils"]), plain("Repeat the fixed test", 1)]
    if state.get("round", 1) > 1:
        rows.append({"label": "First pass of tuning: closer, a limit is still missed", "finished": True, "done": None, "total": None})
    if state.get("again") or state["stage"] == "resize":
        rows.append(plain("Tune the parts and the coils", 2, TUNE))
        rows += fields(state.get("again") or [], renewed=True)
    rows.append(plain("Tune the other parts", 4, LAST))
    rows.append(plain("Save the response at each corner", 5))
    return rows


def share(state):
    """How much of the work is done. Most of it is the fields, and a size may need a second or third pass."""
    passes = {1: (0, 0.6), 2: (0.6, 0.3), 3: (0.9, 0.1)}

    def solved_share(rows):
        rows, total = [r for r in rows if not r["line"]], 0
        for row in rows:
            start, size = passes[row.get("turn", 1)]
            total += 1 if row.get("done") else start + size * row.get("share", 0)
        return total / len(rows)

    now, tested = STAGES.index(state["stage"]), state.get("tested", 0)
    if now < 2:
        return round(0.55 * solved_share(state["coils"]), 3)
    if now == 2:
        part = 0.2 * min(1, tested / TUNE)
    elif now == 3:
        part = 0.2 + 0.7 * solved_share(state["again"])
    else:
        part = 0.9 + 0.1 * min(1, tested / LAST)
    # A second pass is not always needed, so the first one leaves room for it.
    return round(0.55 + 0.3 * part if state.get("round", 1) == 1 else 0.85 + 0.15 * part, 3)


def read(folder):
    """The saved state for the page. A Studio that closed while it ran left it unfinished."""
    path = folder / "coils.json"
    if path.resolve() != path:
        raise ValueError("Invalid build path")
    if not path.is_file():
        return None
    state = json.loads(path.read_text())
    if state["state"] == "Running":
        if folder not in ACTIVE or ACTIVE[folder].poll() is not None:
            # The process writes the last state just before it ends.
            state = json.loads(path.read_text())
            if state["state"] == "Running":
                return dict(state="Failed", error="The coil simulation was interrupted. Coils that were solved are kept: start it again.")
        else:
            seconds = (datetime.now() - datetime.fromisoformat(state["began"])).total_seconds()
            return {"state": "Running", "seconds": max(0.0, seconds), "share": share(state), "stages": steps(state), "missed": state.get("missed") or []}
    state.pop("models", None)
    for row in [*state.get("coils", []), *((state.get("tuned") or {}).get("coils") or [])]:
        (row.get("coil") or {}).pop("spice", None)
        (row.get("coil") or {}).pop("image", None)
    return state


def renamed(gds, old, new):
    """A layout file with one of its cells under another name, so that two coils fit in one library."""
    out, at = bytearray(), 0
    while at + 4 <= len(gds):
        size, kind = struct.unpack(">HH", gds[at : at + 4])
        if size < 4:
            break
        body = gds[at + 4 : at + size]
        # STRNAME and SNAME: the name of a cell and a reference to it.
        if kind in (0x0606, 0x1206) and body.rstrip(b"\0").decode("ascii", "replace") == old:
            body = new.encode() + b"\0" * (len(new) % 2)
        out += struct.pack(">HH", len(body) + 4, kind) + body
        at += size
    return bytes(out + gds[at:])


def readme(name, design, image, parts, kept, readings):
    """What is in the file and how to repeat its test without Studio."""
    amplifier = (
        "amplifier/        this circuit with these coils: S-parameters of each corner and sweep.csv with the noise\n"
        if kept
        else "The response at each corner is not here: run the test below to get it.\n"
    )
    result = ("The fixed test passed with these coils." if readings.get("passed") else "The fixed test did NOT pass with these coils: " + "; ".join(readings.get("failed") or [])) if readings else ""
    return f"""{name} with its coils solved by a field simulator

{result}

{design}   the circuit, with the sizes found around the coils
with_coils.spice  the same circuit with each solved coil in place of its assumed one
coils.spice       a small circuit fitted to each coil
{amplifier}XL.../            each coil: its layout (coil_<part>.gds), its S-parameters (one coil alone) and the log
task/             the fixed test, ready to run with these coils
results.json      every number

To use the circuit in a testbench of yours, include these two files in this order, next to the models of the kit:

  .include coils.spice
  .include with_coils.spice

A coil that stayed as an assumed line keeps its model "ind", which is in task/eval.

Repeat the test with Docker, from this folder:

  mkdir -p out
  docker run --rm --network none --entrypoint /bin/bash -v "$PWD/task:/task:ro" -v "$PWD/out:/out" \\
    {image} -lc 'exec python3 /task/eval/run.py'

Coils solved here: {", ".join(parts) or "none"}. The wires between the parts and the coupling between coils are not included.
"""


def export(folder):
    """The circuit with the solved coils, their shapes and their raw results, as a zip in base64."""
    state = json.loads((folder / "coils.json").read_text())
    if state["state"] != "Done":
        raise ValueError("The coil simulation has not finished.")
    info = json.loads((folder / "build.json").read_text())
    files = context.inputs(folder / "task")
    path = assistant.design_file(files)
    source = (state.get("tuned") or {}).get("source") or files[path]
    final = (state.get("tuned") or {}).get("coils") or [r for r in state["coils"] if r.get("coil")]
    used = {r["part"].lower(): r["part"].lower() for r in final}
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(Path(path).name, source)
        z.writestr("with_coils.spice", swap(source, used))
        z.writestr("coils.spice", state["models"])
        z.writestr("results.json", json.dumps({k: v for k, v in state.items() if k not in ("models", "saved")}, indent=1))
        for row in final:
            home = shelf() / context_id(row["coil"]["id"])
            for name in ("coil.gds", "coil.s2p", "log.txt"):
                file = home / name
                if file.resolve() != file or not file.is_file():
                    continue
                own = f"coil_{row['part']}"
                if name == "coil.gds":
                    z.writestr(f"{row['part']}/{own}.gds", renamed(file.read_bytes(), "coil", own))
                else:
                    z.write(file, f"{row['part']}/{name.replace('coil', own)}")
        kept = folder / "amplifier"
        names = [n for n in rf.outputs(info["task"]) if (kept / n).is_file() and (kept / n).resolve() == kept / n]
        for name in names:
            z.write(kept / name, "amplifier/" + name)
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            folder_with(files, path, source, used, state["models"], root)
            for file in sorted(p for p in root.rglob("*") if p.is_file()):
                z.write(file, f"task/{file.relative_to(root)}")
        readings = state.get("tuned") if (state.get("tuned") or {}).get("better") else state.get("after")
        z.writestr("README.txt", readme(info["task"], Path(path).name, info["image"], [r["part"] for r in final], names, readings))
    # The page of the project asks for this step until it is done once.
    context.save(folder / "coils.json", json.dumps({**state, "saved": True}))
    return base64.b64encode(buffer.getvalue()).decode()


def context_id(value):
    if not re.fullmatch(r"[0-9a-f]{24}", value):
        raise ValueError("Unknown coil")
    return value


def halt(folder):
    """End the work, then the containers it started. Solved coils stay."""
    process = ACTIVE.get(folder)
    if not process or process.poll() is not None:
        raise ValueError("No coil simulation is running here.")
    process.terminate()
    process.wait(timeout=20)
    state = json.loads((folder / "coils.json").read_text())
    if state["state"] == "Running":
        (folder / "coils.json").unlink()
        if (folder / "coils-before.json").is_file():
            # Stopping a repeat brings back the result that was there.
            (folder / "coils-before.json").replace(folder / "coils.json")
    return read(folder)


def main():
    import signal

    os.umask(0o077)
    folder, cli.RUNS = Path(sys.argv[1]), Path(sys.argv[2])
    job = Job(folder)

    def end(*_):
        for container in job.containers:
            subprocess.run(["docker", "kill", container], capture_output=True, check=False)
        os._exit(1)

    signal.signal(signal.SIGTERM, end)
    try:
        job.run()
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        said = str(exc) if isinstance(exc, ValueError) else "Local evaluator unavailable. Check your installation."
        job.save(state="Failed", error=said)
        raise


if __name__ == "__main__":
    main()
