"""Fabrication steps for Studio: whole die, shared shuttle export and guard rings.

Studio starts one of the three commands as a worker process, shows its progress and
then its result. The worker is this file run as a module. It calls the same code as
`chip die`, `chip shuttle` and `chip ring`, on the current design of an example task.
One step runs at a time.
"""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

from harness import cli, context, die, installation, provenance, ring, shuttle

FAB = cli.RUNS / "fab"
ACTIVE = {}
KINDS = ("die", "shuttle", "ring")
JOB = re.compile("[a-f0-9]{12}")
# The id of a run whose kept design a die can be built from.
RUN = re.compile(r"\d{8}-\d{6}-[a-f0-9]{6}")
IMAGE = re.compile(r"/fab/(die|shuttle|ring)/([a-z0-9_]+)/([a-f0-9]{12})\.png")
PROCESSES = {
    "sky130A": "SKY130",
    "ihp-sg13g2": "IHP SG13G2",
    "gf180mcuD": "GF180MCU",
}


def api(req):
    """Resolve the checkpoint in the caller's workspace before copying any files."""
    from harness import projects, studio

    kind, project, block = req["kind"], req.get("project", ""), req.get("block", "")
    task = studio.tasks().get(req["task"])
    if not task:
        raise ValueError("Unknown design")
    if (
        not isinstance(project, str)
        or not isinstance(block, str)
        or (block and not project)
    ):
        raise ValueError("Choose a project.")
    if project and kind != "ring":
        raise ValueError("Switch to Examples first.")
    root = studio.workspace((project, block) if block else project)
    if block:
        item = projects.block(projects.read(studio.workspace(project)), block)
        if item["bench"] != task["name"]:
            raise ValueError("Wrong task")
    if project:
        task = dict(task, scope=[project, block])
    if req["op"] == "fab-status":
        return status(kind, task)
    if req["op"] == "fab-stop":
        return stop(kind, task)
    if (
        studio.systems.ACTIVE
        or studio.assistant.busy()
        or (studio.PROCESS and studio.PROCESS.poll() is None)
    ):
        raise ValueError("Wait for the active run to finish first.")
    options = req.get("options", {})
    if not isinstance(options, dict) or (
        kind == "ring" and set(options) - {"checkpoint"}
    ):
        raise ValueError("Check the fabrication options.")
    checkpoint = clean(kind, options).get("checkpoint")
    if project and not checkpoint:
        raise ValueError("Choose a passing run from this project.")
    design = None
    if checkpoint:
        job = root / "jobs" / checkpoint
        selection = job / "selection.json"
        if (
            job.is_symlink()
            or (job / "runs").is_symlink()
            or selection.is_symlink()
            or not selection.is_file()
        ):
            raise ValueError("Invalid job")
        if json.loads(selection.read_text())["task"] != task["name"]:
            raise ValueError("Wrong task")
        raw = studio.verified_export(job)
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as archive:
            design = {path: archive.read(path).decode() for path in archive.namelist()}
    return start(kind, task, options, design)


def kinds(task):
    """The steps a task's design can take."""
    found = []
    if any((Path(task["dir"]) / "design").glob("*.v")):
        found += ["die", "shuttle"]
    if ring.supported(task):
        found.append("ring")
    return found


def sources(kind, task):
    folder = Path(task["dir"]) / "design"
    if kind == "ring":
        return [folder / f"{task['name']}.spice"]
    return sorted(folder.glob("*.v"))


def digest(kind, task):
    mark = hashlib.sha256()
    if kind == "ring":
        paths = [(path.name, path) for path in sources(kind, task)]
    else:
        # A header or ROM in a subdirectory can change the circuit just as
        # much as changing the top module. Use the same names as die.freeze.
        paths = design_files(Path(task["dir"])).items()
    for name, path in paths:
        mark.update(name.encode() + b"\0" + path.read_bytes() + b"\0")
    return mark.hexdigest()


def design_files(root):
    """Regular design inputs from the same checked task snapshot as the worker."""
    return {key[7:]: root / key for key in context.inputs(root) if key.startswith("design/")}


def choices(kind):
    """What the form offers, or the command that makes the step ready."""
    try:
        if kind == "die":
            slots = die.slots(die.template())
            return {
                "ready": True,
                "slot": die.DEFAULT_SLOT,
                "clock_ns": 40,
                "slots": {
                    name: {
                        "die_um": slot["die_um"],
                        "signal_pads": slot["input"] + slot["bidir"],
                    }
                    for name, slot in sorted(slots.items())
                },
            }
        if kind == "shuttle":
            kit = shuttle.tools()
            tiles = {}
            for pdk in shuttle.TEMPLATES:
                shuttle.template(pdk)
                tiles[pdk] = shuttle.tile_sizes(kit, pdk)
            return {
                "ready": True,
                "pdk": "sky130A",
                "clock_ns": 20,
                "processes": PROCESSES,
                "tiles": tiles,
            }
    except ValueError as error:
        setup = die.SETUP if kind == "die" else shuttle.SETUP
        return {"ready": False, "setup": setup, "package": setup.split()[-1], "why": str(error)}
    return {"ready": True}


def period(value, default):
    if value in (None, ""):
        return default
    if type(value) not in (int, float) or not 1 <= value <= 1000:
        raise ValueError("Use a clock period from 1 to 1000 ns.")
    return float(value)


def clean(kind, options):
    """The options of a request, checked, in the form the worker passes on."""
    if kind not in KINDS:
        raise ValueError("Unknown fabrication step")
    options = options if isinstance(options, dict) else {}
    kept = options.get("checkpoint")
    if kept is not None and (
        kind == "shuttle" or not isinstance(kept, str) or not RUN.fullmatch(kept)
    ):
        raise ValueError("Choose a design kept by a run.")
    if kind == "ring":
        return {"checkpoint": kept} if kept else {}
    only_plan = options.get("plan") is True
    if kind == "die":
        slot = options.get("slot", die.DEFAULT_SLOT)
        if not isinstance(slot, str) or not re.fullmatch(r"\w{1,16}", slot):
            raise ValueError("Choose a slot.")
        return {
            "slot": slot,
            "clock_ns": period(options.get("clock_ns"), 40.0),
            "only_plan": only_plan,
            **({"checkpoint": kept} if kept else {}),
        }
    pdk, tiles = options.get("pdk", "sky130A"), options.get("tiles", "1x1")
    top = options.get("top") or None
    if pdk not in shuttle.TEMPLATES:
        raise ValueError("Choose SKY130, IHP SG13G2 or GF180MCU.")
    if not isinstance(tiles, str) or not re.fullmatch(r"\d{1,2}x\d{1,2}", tiles):
        raise ValueError("Choose a tile size.")
    if top is not None and (not isinstance(top, str) or not shuttle.TOP.fullmatch(top)):
        raise ValueError(
            "The top module must start with tt_um_ and use a-z, 0-9 and _."
        )
    return {
        "pdk": pdk,
        "tiles": tiles,
        "top": top,
        "clock_ns": period(options.get("clock_ns"), None),
        "only_plan": only_plan,
    }


def active():
    """The step that is running, as its kind and its task, or None."""
    for key, process in ACTIVE.items():
        if process.poll() is None:
            kind, name = key.split("-", 1)
            return {"kind": kind, "task": name}
    return None


def busy():
    return active() is not None


def home(kind, task):
    if kind not in KINDS or kind not in kinds(task):
        raise ValueError("This design cannot take that step.")
    base = FAB / f"{kind}-{task['name']}"
    if FAB.is_symlink() or base.is_symlink():
        raise ValueError("Invalid run ID")
    return base


def pointer_path(base, task):
    scope = task.get("scope")
    return base / ("latest-" + context.digest(scope) if scope else "latest")


def latest(kind, task):
    """The folder of the most recent job of a step, or None."""
    base = home(kind, task)
    pointer = pointer_path(base, task)
    if not pointer.is_file() or pointer.is_symlink():
        return None
    job = pointer.read_text().strip()
    if not JOB.fullmatch(job) or (base / job).is_symlink():
        raise ValueError("Invalid run ID")
    folder = base / job
    request = folder / "request.json"
    if request.is_symlink() or (folder / "result.json").is_symlink():
        raise ValueError("Invalid run ID")
    try:
        scope = json.loads(request.read_text()).get("scope")
    except (OSError, ValueError):
        scope = None
    if scope != task.get("scope"):
        raise ValueError("Invalid run ID")
    return folder


def running(folder):
    process = ACTIVE.get(folder.parent.name)
    if process and process.args[-1] == folder.name and process.poll() is None:
        return process
    return None


def run_folder(folder):
    """Where the step itself writes: runs/<task>/<kind>-<id>, once the worker reported it."""
    try:
        out = Path((folder / "out.txt").read_text().strip())
    except OSError:
        return None
    return out if out.resolve().is_relative_to(cli.RUNS.resolve()) else None


def progress(folder):
    """The last tool step in the build log and how many steps have started."""
    out = run_folder(folder)
    text = ""
    if out and (out / "log.txt").is_file():
        text = (out / "log.txt").read_text(errors="replace")
    steps = re.findall(r"Running '([^']+)'", text)
    lines = [
        line.rstrip()
        for line in text.splitlines()
        if line.strip() and "[INFO] Final P" not in line
    ]
    return {
        "step": steps[-1] if steps else "",
        "steps": len(steps),
        "log": "\n".join(lines[-12:])[-1500:],
    }


def usual(kind, folder):
    """How long this kind of step last took on this computer, and how many tool steps it had."""
    done = []
    for path in folder.parent.parent.glob(f"{kind}-*/*/result.json"):
        if path.is_symlink() or path.parent == folder:
            continue
        try:
            built = json.loads(path.read_text()).get("result") or {}
            request = json.loads((path.parent / "request.json").read_text())
        except (OSError, ValueError):
            continue
        if built.get("passed") and not request.get("options", {}).get("only_plan"):
            done.append((path.parent.name, built["duration_s"], path.parent))
    if not done:
        return {}
    # Job names are random, so the newest is the one whose result was written last.
    _, seconds, last = max(done, key=lambda d: (d[2] / "result.json").stat().st_mtime)
    return {"typical": seconds, "expected": progress(last)["steps"] or None}


def intact(path, digest, root):
    try:
        return bool(
            digest
            and path.resolve() == path
            and path.is_relative_to(root.resolve())
            and path.is_file()
            and path.stat().st_nlink == 1
            and die.digest(path) == digest
        )
    except OSError:
        return False


PROJECT_CHANGED = "The shuttle project is missing or changed. Run the step again."
OLD_PINS = "This result lacks current pin checks. Run the step again."
PINS_CHANGED = "The wrapper, testbench, transcript or build settings have changed. Run the step again."
PHYSICAL_CHANGED = "A physical report, netlist or raw measurement is missing or changed. Run the step again."
PIN_VERSION = 9


def pin_files(kind, plan):
    """Files whose absence or alteration invalidates a recorded pin comparison."""
    if kind == "die":
        paths = {"chip_core.sv", "tb.v", "tb.txt"}
        if not plan:
            paths.update("chip/" + name for name in die.WRITTEN)
    else:
        paths = {"project.v", "tb.v", "tb.txt", "test.txt", *("project/" + name for name in shuttle.WRITTEN)}
        if not plan:
            paths.add("build.json")
    return paths


def pin_record(kind, built, plan, out):
    """Check all the files before packing and again before showing a current verdict."""
    paths = pin_files(kind, plan)
    marks = built.get("generated")
    if (not out or not isinstance(marks, dict) or set(marks) != paths
            or built.get("function_checked") is not False or built.get("wrapper_checks") != die.CYCLES
            or built.get("generic_checks") != die.CYCLES
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(built.get("image_id")))
            or not isinstance(built.get("sources"), dict) or not built["sources"]
            or built.get("source_sha256") != die.fingerprint(built["sources"])
            or any(key not in built for key in ("registers", "clock", "reset", "reset_active_low",
                                                 "outputs_moved", "outputs_still"))
            or kind == "shuttle" and built.get("replay_passed") is not True):
        raise ValueError(OLD_PINS)
    for name in paths:
        if not intact(out / name, marks[name], out):
            raise ValueError(PROJECT_CHANGED if name.startswith("project/") else PINS_CHANGED)


def build_settings(kind, built, out):
    """Tie the requested design and period to LibreLane's effective settings."""
    process = built.get("process")
    top = "chip_top" if kind == "die" else built.get("top")
    version = die._report(out / "pdk.txt", out).decode().split()
    raw = die._report(out / "reports" / "resolved.json", out)
    if re.search(rb"/(?:Users|private|home)/|[A-Za-z]:\\\\", raw):
        raise ValueError(PHYSICAL_CHANGED)
    config = json.loads(raw)
    if (not isinstance(config, dict) or not isinstance(config.get("meta"), dict)
            or not isinstance(config["meta"].get("librelane_version"), str)
            or not re.fullmatch(r"[a-zA-Z0-9._+-]+", config["meta"]["librelane_version"])
            or not isinstance(process, str) or process not in shuttle.CELLS or kind == "die" and process != die.PDK
            or config.get("DESIGN_NAME") != top or config.get("PDK") != process
            or config.get("STD_CELL_LIBRARY") != shuttle.CELLS[process]
            or len(version) != 2 or version[0] != process
            or not re.fullmatch(r"[a-f0-9]{40}|unavailable", version[1])):
        raise ValueError(PHYSICAL_CHANGED)
    period = die.reading(config, "CLOCK_PERIOD")
    clock = die.reading(built, "clock_ns")
    if not period or period <= 0 or not clock or f"{period:g}" != f"{clock:g}":
        raise ValueError(PHYSICAL_CHANGED)
    return dict(pdk_revision=None if version[1] == "unavailable" else version[1],
                cell_library=config["STD_CELL_LIBRARY"], librelane_version=config["meta"]["librelane_version"])


def physical_record(kind, built, out):
    """Reconcile the headline measurements with the files behind a full build."""
    top = "chip_top" if kind == "die" else built.get("top")
    if not isinstance(top, str) or not die.NAME.fullmatch(top):
        raise ValueError(PHYSICAL_CHANGED)
    final = "chip/final" if kind == "die" else "final"
    hashes = {}

    def mark(name, allow_empty=False):
        path = out / name
        if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
                or not (0 if allow_empty else 1) <= path.stat().st_size <= 60_000_000):
            raise ValueError(PHYSICAL_CHANGED)
        hashes[name] = die.digest(path)
        return path

    try:
        mark("log.txt")
        mark("pdk.txt")
        mark("routed.txt")
        if (type(built.get("routed_checks")) is not int or built["routed_checks"] != die.CYCLES
                or "routed_error" in built or hashes["routed.txt"] != built["generated"]["tb.txt"]):
            raise ValueError(PHYSICAL_CHANGED)
        if kind == "die":
            mark("pads.v")
        mark("reports/resolved.json")
        if any(built.get(key) != value for key, value in build_settings(kind, built, out).items()):
            raise ValueError(PHYSICAL_CHANGED)
        constraints = mark(f"{final}/sdc/{top}.sdc")
        if kind == "die" and (built.get("clock_reference") != "clk_PAD"
                              or not die.external_clock(constraints, built["clock_ns"])):
            raise ValueError(die.CLOCK_ERROR)
        # IHP's installed kit extracts one nominal RC network for all three cell corners.
        for rc in (("nom",) if built["process"] == "ihp-sg13g2" else ("min", "nom", "max")):
            mark(f"{final}/spef/{rc}/{top}.{rc}.spef")
        for folder in ("nl", "pnl"):
            mark(f"{final}/{folder}/{top}.{folder}.v")
        metrics = die.read_metrics(mark(f"{final}/metrics.json"))
        checks, notes = die.judge(metrics)
        if kind == "shuttle":
            mark(f"{final}/lef/{top}.lef")
            checks = shuttle.judge(metrics)
            notes = [note for note in notes if note["value"]]
            cases = shuttle.prechecked(mark("precheck/results.xml"))
            mark("precheck/log.txt")
            if (not cases or not all(case["ok"] for case in cases) or not built.get("precheck_passed")
                    or cases != built.get("precheck")):
                raise ValueError(PHYSICAL_CHANGED)
        readings = {
            "cells": "design__instance__count__stdcell",
            "setup_slack_ns": "timing__setup__ws",
            "hold_slack_ns": "timing__hold__ws",
        }
        if kind == "die":
            readings.update(pad_cells="design__instance__count__padcells",
                            core_utilization="design__instance__utilization__stdcell")
        else:
            readings.update(utilization="design__instance__utilization")
        if (not all(check["ok"] for check in checks) or checks != built.get("checks")
                or notes != built.get("notes") or not die.count(metrics, readings["cells"])
                or any(name not in built or built[name] != die.reading(metrics, key)
                       for name, key in readings.items())):
            raise ValueError(PHYSICAL_CHANGED)
        for _, _, name in die.REPORTS:
            if kind == "die" or name.endswith(".rpt"):
                mark("reports/" + name, name in ("drc.magic.rpt", "overlap.magic.rpt"))
        prefix = "timing__setup__ws__corner:"
        corners = [key[len(prefix):] for key in metrics if key.startswith(prefix)]
        if not corners or not all(re.fullmatch(r"[a-zA-Z0-9_.-]+", c) for c in corners):
            raise ValueError(PHYSICAL_CHANGED)
        for corner in corners:
            mark(f"reports/timing-{corner}.rpt")
            if kind == "die":
                mark(f"reports/timing-hold-{corner}.rpt")
    except (OSError, RuntimeError, ValueError, OverflowError) as exc:
        if isinstance(exc, ValueError) and str(exc) == die.CLOCK_ERROR:
            raise
        raise ValueError(PHYSICAL_CHANGED) from exc
    return hashes


def project_files(out, built):
    """Recheck the generated project itself, including the code used to replay the pins."""
    project = out / "project" if out else None
    if not project or built.get("project") != str(project) or not project.is_dir() or project.resolve() != project:
        raise ValueError(PROJECT_CHANGED)
    hashes = {}
    # Keep local version control and replay outputs out of the source record.
    def unreadable(error):
        raise ValueError(PROJECT_CHANGED) from error

    for folder, dirs, files in os.walk(project, onerror=unreadable):
        parent = Path(folder)
        if parent == project:
            dirs[:] = [d for d in dirs if d != ".git"]
        if parent == project / "test":
            dirs[:] = [d for d in dirs if d not in ("sim_build", "__pycache__")]
        if any((parent / d).is_symlink() for d in dirs):
            raise ValueError(PROJECT_CHANGED)
        for file in files:
            path = parent / file
            if file == ".DS_Store" or path == project / ".git":
                continue
            if parent == project / "test" and (file == "results.xml" or file.endswith((".fst", ".fst.hier", ".vcd"))):
                continue
            if path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError(PROJECT_CHANGED)
            hashes[path.relative_to(project).as_posix()] = die.digest(path)
    if not {"src/project.v", "test/test.py", "test/tb.v", "test/Makefile", "info.yaml"} <= hashes.keys():
        raise ValueError(PROJECT_CHANGED)
    for name, value in built.get("generated", {}).items():
        if name.startswith("project/") and hashes.get(name[8:]) != value:
            raise ValueError(PROJECT_CHANGED)
    for name, value in built.get("sources", {}).items():
        if name.endswith(".v") and "/" not in name and hashes.get("src/" + name) != value:
            raise ValueError(PROJECT_CHANGED)
    return hashes


def package(folder, request, result):
    """Pin the exact source, layout and check reports at completion."""
    out = run_folder(folder)
    gds = Path(result["gds"])
    if not out or not intact(gds, result["gds_sha256"], out):
        raise ValueError("Layout missing or changed. Run the step again.")
    files = {f"layout/{gds.name}": gds}
    design = design_files(folder / "task")
    if "sources" in result and set(design) != set(result["sources"]):
        raise ValueError("Source changed. Run the step again.")
    for name, path in design.items():
        files["design/" + name] = path
    project = result.get("project_sha256", {})
    if project:
        # Include the exact replay files, not unrelated template and workspace metadata.
        replay = set(shuttle.WRITTEN) | {"LICENSE", "test/requirements.txt", "test/README.md"}
        replay.update("src/" + n for n in result["sources"] if n.endswith(".v") and "/" not in n)
        for name in sorted(replay.intersection(project)):
            files["project/" + name] = out / "project" / name
    for name in sorted(result.get("generated", {})):
        if not name.startswith("project/"):
            files["reports/" + name] = out / name
    for name in sorted(result.get("physical_sha256", {})):
        files["reports/" + name] = out / name
    if request["kind"] == "ring":
        for pattern in ("reports/*.rpt", "lvs.log", "violations.tsv", "extracted.spice"):
            for path in out.glob(pattern):
                files["reports/" + str(path.relative_to(out))] = path
    path = folder / "handoff.zip"
    hashes = {}
    with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED) as archive:
        for name, file in files.items():
            if file.resolve() != file or not file.is_file() or file.stat().st_nlink != 1:
                raise ValueError("Invalid handoff file.")
            data = file.read_bytes()
            hashes[name] = hashlib.sha256(data).hexdigest()
            if file == gds and hashes[name] != result["gds_sha256"]:
                raise ValueError("Layout changed. Run the step again.")
            if name.startswith("project/") and hashes[name] != project[name[8:]]:
                raise ValueError(PROJECT_CHANGED)
            if name.startswith("reports/") and name[8:] in result.get("generated", {}):
                if hashes[name] != result["generated"][name[8:]]:
                    raise ValueError(PINS_CHANGED)
            if name.startswith("reports/") and name[8:] in result.get("physical_sha256", {}):
                if hashes[name] != result["physical_sha256"][name[8:]]:
                    raise ValueError(PHYSICAL_CHANGED)
            if name.startswith("design/") and "sources" in result and hashes[name] != result["sources"].get(name[7:]):
                raise ValueError("Source changed. Run the step again.")
            archive.writestr(name, data)
        # Local working folders and the private project selector do not travel with a ZIP.
        local = {"folder", "project", "render", "log", "reports", "scope", "image"}
        exported = {k: v for k, v in result.items() if k not in local}
        exported["gds"] = f"layout/{gds.name}"
        if project:
            exported["project_sha256"] = {name[8:]: mark for name, mark in hashes.items() if name.startswith("project/")}
        report = json.dumps(exported, indent=2).encode()
        hashes["reports/checks.json"] = hashlib.sha256(report).hexdigest()
        archive.writestr("reports/checks.json", report)
        manifest = dict(request, hashes=hashes)
        manifest.pop("scope", None)
        if "sources" in result:
            if result["source_sha256"] != die.fingerprint(result["sources"]):
                raise ValueError("Source changed. Run the step again.")
            manifest.update(sources=result["sources"], source_sha256=result["source_sha256"])
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
    return die.digest(path)


CHECKER_MISSING = "The package checker is missing or changed in this installation."
CHECKER_FAILED = "The package checker could not run on this computer."
CHECKER_SLOW = "The package check did not finish within 3 minutes."
CHECKER_SILENT = "The package checker gave no usable answer."


class PackageCheck(ValueError):
    """The finished ZIP was not confirmed. The status says whether the reader judged it."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status  # refused, timeout or unavailable


def refusal(record, path):
    """The reader's own reason. It holds no local path, and one that did would not be repeated."""
    reason = record.get("error") if isinstance(record, dict) and record.get("ok") is False else None
    if not isinstance(reason, str) or not reason.strip():
        return None
    reason = " ".join("".join(c if c.isprintable() else " " for c in reason).split())
    places = {str(place) for place in (path.parent, cli.ROOT, cli.RUNS, os.path.expanduser("~"))} - {"/"}
    if any(place in reason for place in places):
        return None
    return reason[:300]


def check_package(path, digest):
    """Run the recipient's offline reader on the actual ZIP before offering it."""
    # A link above the installation is the user's own. One at or below it is not accepted.
    script = cli.ROOT.parent.resolve() / cli.ROOT.name / "scripts/check_handoff.py"
    try:
        if script.resolve() != script or not script.is_file():
            raise PackageCheck("unavailable", CHECKER_MISSING)
        if installation.BUNDLE:
            with zipfile.ZipFile(installation.BUNDLE) as source:
                if source.read("Silico/scripts/check_handoff.py") != script.read_bytes():
                    raise PackageCheck("unavailable", CHECKER_MISSING)
    except (OSError, RuntimeError, KeyError, zipfile.BadZipFile):
        raise PackageCheck("unavailable", CHECKER_MISSING) from None
    try:
        check = subprocess.run(
            [sys.executable, "-I", "-B", "-S", str(script), str(path), "--sha256", digest, "--json"],
            capture_output=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise PackageCheck("timeout", CHECKER_SLOW) from None
    except OSError:
        raise PackageCheck("unavailable", CHECKER_FAILED) from None
    try:
        record = json.loads(check.stdout)
    except ValueError:
        record = None
    if (check.returncode or not isinstance(record, dict) or record.get("ok") is not True
            or record.get("sha256") != digest or record.get("sha256_expected") is not True):
        reason = refusal(record, path)
        raise PackageCheck("refused", reason) if reason else PackageCheck("unavailable", CHECKER_SILENT)
    return {name: record[name] for name in ("extracted_nets", "rc_views", "corners", "largest_excess",
                                          "unrouted_pad_terminals", "lvs_cell_types", "unconstrained_endpoints",
                                          "missing_input_delays", "unannotated_drivers",
                                          "unannotated_after_filtering", "routed_clocks") if name in record}


def handoff(data, request, kind, task, folder):
    built = data.get("result") or {}
    options = request.get("options", {})
    data.update(options=options, digest=built.get("source_sha256") or request.get(
        "file_sha256", request.get("source_sha256", request.get("digest"))))
    target = dict(task, dir=folder / "task") if options.get("checkpoint") else task
    try:
        stale = request.get("digest") != digest(kind, target)
    except (OSError, ValueError):
        stale = True
    problem = "Source changed. Run the step again." if stale else ""
    # The tools passed this layout but its ZIP was not confirmed. The evidence is held to
    # the same comparisons as a pass, and nothing here can turn it back into one.
    unconfirmed = "package_check" in data
    measured = built.get("passed") or unconfirmed
    if measured and "result_sha256" in data and data["result_sha256"] != context.digest(built):
        problem = "The saved checks have changed. Run the step again."
    if kind in ("die", "shuttle") and built and (measured or (
            kind == "die" and options.get("only_plan") and not built.get("error"))):
        try:
            if kind == "die" and not options.get("only_plan") and built.get("clock_reference") != "clk_PAD":
                raise ValueError(die.CLOCK_ERROR)
            if (data.get("state") != "done" or data.get("pin_verdict") != PIN_VERSION or not data.get("result_sha256")
                    or not options.get("only_plan") and not unconfirmed and not data.get("package_sha256")):
                raise ValueError(OLD_PINS)
            if data.get("result_sha256") != context.digest(built) or data.get("request_sha256") != context.digest(request):
                raise ValueError(PINS_CHANGED)
            out = run_folder(folder)
            pin_record(kind, built, options.get("only_plan"), out)
            if kind == "shuttle" and built.get("project_sha256") != project_files(out, built):
                raise ValueError(PROJECT_CHANGED)
            if not options.get("only_plan") and physical_record(kind, built, out) != built.get("physical_sha256"):
                raise ValueError(PHYSICAL_CHANGED)
        except ValueError as exc:
            problem = str(exc) if str(exc) in (PROJECT_CHANGED, PINS_CHANGED, OLD_PINS, PHYSICAL_CHANGED,
                                                die.CLOCK_ERROR) else PINS_CHANGED
        except (OSError, TypeError, AttributeError, RuntimeError):
            problem = PINS_CHANGED
    if not options.get("only_plan") and (measured or built.get("gds")):
        path = Path(built.get("gds") or "")
        out = run_folder(folder)
        if not out or not intact(path, built.get("gds_sha256"), out):
            problem = "Layout missing or changed. Run the step again."
        package_path = folder / "handoff.zip"
        if data.get("package_sha256") and not intact(
            package_path, data["package_sha256"], folder
        ):
            problem = "Package missing or changed. Run the step again."
        if not problem and built.get("passed") and not unconfirmed:
            data["advice"] = {"die": die, "shuttle": shuttle, "ring": ring}[kind].ADVICE
            if data.get("package_sha256"):
                data["package"] = str(package_path)
    data["outdated"] = bool(problem)
    if problem:
        data["problem"] = problem
        built["previously_passed"] = built.get("passed")
    if problem or unconfirmed:
        built["passed"] = False
        for key in ("gds", "project", "render"):
            built.pop(key, None)


def status(kind, task):
    folder = latest(kind, task)
    data = {"state": "idle"}
    if folder:
        result = folder / "result.json"
        if result.is_file():
            data = json.loads(result.read_text())
            try:
                request = json.loads((folder / "request.json").read_text())
            except (OSError, ValueError):
                request = {}
            handoff(data, request, kind, task, folder)
            built = data.get("result") or {}
            render = built.get("render")
            if render and image_path(render):
                data["image"] = f"/fab/{kind}/{task['name']}/{folder.name}.png"
        elif running(folder):
            data = {"state": "running", **progress(folder), **usual(kind, folder)}
            data["options"] = json.loads((folder / "request.json").read_text())[
                "options"
            ]
            data["seconds"] = round(
                time.time() - (folder / "request.json").stat().st_mtime
            )
        else:
            stopped = (folder / "stopped").is_file()
            data = {"state": "stopped" if stopped else "interrupted"}
            data["log"] = (folder / "log.txt").read_text(errors="replace")[-1000:]
        data["job"] = folder.name
    data["active"] = active()
    data["busy"] = data["active"] is not None
    data["choices"] = choices(kind)
    return data


def start(kind, task, options=None, design=None):
    """Freeze the task with the chosen source before starting a worker."""
    options = clean(kind, options)
    if ("checkpoint" in options) != (design is not None):
        raise ValueError("The design kept by that run could not be read.")
    if design is not None:
        if kind == "ring":
            if set(design) != {f"design/{task['name']}.spice"}:
                raise ValueError("Choose a kept OTA netlist.")
        elif not design or any(
            not re.fullmatch(r"design/[\w.-]+\.v", path) for path in design
        ):
            raise ValueError("The design kept by that run has no Verilog.")
    base = home(kind, task)
    if busy():
        raise ValueError("A fabrication step is already running.")
    ready = choices(kind)
    if not ready["ready"]:
        raise ValueError(f"Run this once in Terminal first: {ready['setup']}")
    job = uuid.uuid4().hex[:12]
    folder = base / job
    folder.mkdir(parents=True)
    files = context.inputs(Path(task["dir"]))
    if design is not None:
        files = {k: v for k, v in files.items() if not k.startswith("design/")} | design
    context.materialize(files, folder / "task")
    built = dict(task, dir=folder / "task")
    request = {
        "kind": kind,
        "task": task["name"],
        "options": options,
        "digest": digest(kind, built),
        "snapshot": context.digest(files),
        "scope": task.get("scope"),
    }
    paths = sources(kind, built)
    if len(paths) == 1:
        request["file_sha256"] = die.digest(paths[0])
    (folder / "request.json").write_text(json.dumps(request))
    keep = ("PATH", "HOME", "USER", "TMPDIR", "LANG", "DOCKER_HOST", "DOCKER_CONTEXT")
    env = {k: v for k, v in os.environ.items() if k in (*keep, "CHIP_IMAGE")}
    with (folder / "log.txt").open("w") as log:
        ACTIVE[base.name] = subprocess.Popen(
            [sys.executable, "-u", "-m", "harness.fab", kind, task["name"], job],
            cwd=cli.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=env,
        )
    context.save(pointer_path(base, task), job)
    return status(kind, task)


def stop(kind, task):
    """Stop a running step: the worker first, then any container it started."""
    folder = latest(kind, task)
    process = running(folder) if folder else None
    if not process:
        raise ValueError("That step is no longer running.")
    (folder / "stopped").write_text("Stopped from Studio.\n")
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
    out = run_folder(folder)
    run_id = out.name.split("-", 1)[1] if out and "-" in out.name else ""
    if re.fullmatch(r"\d{8}-\d{6}-[a-f0-9]{6}", run_id):
        found = subprocess.run(
            ["docker", "ps", "-q", "--filter", f"name={run_id}"],
            capture_output=True, text=True, check=False, timeout=20,
        )  # fmt: skip
        for container in found.stdout.split():
            subprocess.run(
                ["docker", "kill", container],
                capture_output=True, check=False, timeout=20,
            )  # fmt: skip
    return status(kind, task)


def image_path(text):
    """A result image, if it is a PNG file inside the runs folder."""
    path = Path(text)
    inside = path.resolve().is_relative_to(cli.RUNS.resolve())
    if path.suffix != ".png" or path.is_symlink() or not inside or not path.is_file():
        return None
    return path


def image(url):
    """The image file behind a /fab/<kind>/<task>/<job>.png address, or None."""
    match = IMAGE.fullmatch(url)
    if not match:
        return None
    kind, name, job = match.groups()
    try:
        folder = FAB / f"{kind}-{name}" / job
        saved = json.loads((folder / "result.json").read_text())
        if "package_check" in saved:
            return None
        built = saved["result"]
        out = run_folder(folder)
        if kind == "die" and built.get("passed") and built.get("clock_reference") != "clk_PAD":
            return None
        if built.get("passed") and (
            not out or not intact(Path(built["gds"]), built["gds_sha256"], out)
        ):
            return None
        return image_path(built["render"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def work(kind, name, job):
    """The worker: run one step and write its result beside the request."""
    folder = FAB / f"{kind}-{name}" / job
    request = json.loads((folder / "request.json").read_text())
    options = request["options"].copy()
    options.pop("checkpoint", None)
    begin = time.monotonic()

    def started(out):
        (folder / "out.txt").write_text(str(out))

    step = {"die": die.run, "shuttle": shuttle.run, "ring": ring.run}[kind]
    try:
        copy = folder / "task"
        if context.digest(context.inputs(copy)) != request["snapshot"]:
            raise ValueError("Source changed. Run the step again.")
        target = {"name": name, "dir": copy}
        result = step(target, started=started, **options)
        payload = {"state": "done", "result": result, "result_sha256": context.digest(result)}
        if kind in ("die", "shuttle") and (result.get("passed") or (
                kind == "die" and options.get("only_plan") and not result.get("error"))):
            out = run_folder(folder)
            pin_record(kind, result, options.get("only_plan"), out)
            if kind == "shuttle":
                result["project_sha256"] = project_files(out, result)
            if not options.get("only_plan"):
                result.update(build_settings(kind, result, out))
                result.update(provenance.local(result.get("image"), result["image_id"]))
                result["physical_sha256"] = physical_record(kind, result, out)
            payload.update(pin_verdict=PIN_VERSION, result_sha256=context.digest(result), request_sha256=context.digest(request))
        if result.get("passed") and not options.get("only_plan"):
            if context.digest(context.inputs(copy)) != request["snapshot"]:
                raise ValueError("Source changed. Run the step again.")
            payload["package_sha256"] = package(folder, request, result)
            if kind in ("die", "shuttle"):
                try:
                    # This summary comes from reading the finished file. Keep it
                    # with the saved verdict rather than rewriting the checked ZIP.
                    result["package_review"] = check_package(folder / "handoff.zip", payload["package_sha256"])
                    payload["result_sha256"] = context.digest(result)
                except PackageCheck as error:
                    # The layout took far longer than this check, so its measurements stay.
                    print("Package check failed.", error)
                    del payload["package_sha256"]
                    result["passed"] = False
                    payload.update(result_sha256=context.digest(result),
                                   package_check={"status": error.status, "reason": str(error)})
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        print(error)
        payload = {"state": "failed", "error": str(error)}
    payload["seconds"] = round(time.monotonic() - begin, 1)
    tmp = folder / "result.tmp"
    tmp.write_text(json.dumps(payload))
    tmp.replace(folder / "result.json")
    return payload


if __name__ == "__main__":
    done = work(*sys.argv[1:])
    sys.exit(0 if done["state"] == "done" and done["result"].get("passed") else 1)
