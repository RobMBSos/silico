"""Rebuild one passing checkpoint using the installed evaluators and no provider."""

import base64
import hashlib
import io
import json
import os
import shlex
import statistics
import subprocess
import sys
import tempfile
import tomllib
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from harness import cli, context, lab, provenance, providers, rf, spread

FIELD_FILES = ("fields.json", "optics.json", "routing.json")
DIGITAL = (
    "drc_errors",
    "klayout_errors",
    "lvs_errors",
    "route_errors",
    "antenna_errors",
    "slew_errors",
    "fanout_errors",
    "cap_errors",
    "flow_errors",
)
FINAL = "runs/full/final/"
# The digital circuits that have a recipe for their layout.
GATES = ("mul16", "crc32", "popcount32")
# Steps of the digital layout in the pinned container image, for the first build on a computer.
FLOW_STEPS = 76
OUTPUTS = {
    **{name: rf.outputs(name) for name in cli.RF_TASKS},
    "wdm4": [
        "wdm4.gds",
        "layout_netlist.json",
        "netlist.json",
        "ports.json",
        "spectrum.csv",
        "corners.csv",
    ],
    "mzi": ["mzi.gds", "netlist.json", "spectrum.csv", "splitter.json", "fdtd.json"],
    "ota": [
        "metrics.json",
        "ota.gds",
        "extracted.spice",
        "layout.spice",
        "adc.csv",
        "adc.spice",
        "lvs.log",
        "violations.tsv",
    ],
    **{
        name: ["metrics.json", "gate.log", FINAL + "metrics.json", FINAL + f"gds/{name}.gds", FINAL + f"def/{name}.def"]
        + [FINAL + f"nl/{name}.nl.v"]
        + [FINAL + f"spef/{corner}/{name}.{corner}.spef" for corner in ("nom", "max", "min")]
        + (["netlist.v", "word.aig", "reduced.aig", "proof.log", "obligation.v"] if name == "popcount32" else [])
        for name in GATES
    },
}


def config_for(config, name, options):
    if name not in OUTPUTS:
        raise ValueError("No implementation recipe")
    if name in cli.RF_TASKS:
        if tomllib.loads(config).get("pdk") != "ihp-sg13g2":
            raise ValueError("RF characterization requires SG13G2")
        return config
    if name == "wdm4":
        if options.get("fields") is True:
            return (
                config
                + '\n[implementation]\nfields=true\n[[constraints]]\nmetric="fields_checked"\nmin=1\n'
            )
        return config
    if name == "mzi":
        return (
            config
            + '\n[implementation]\nfdtd=true\n[[constraints]]\nmetric="splitter_checked"\nmin=1\n'
        )
    if name == "ota":
        count = options.get("samples", 8)
        if type(count) is not int or not 2 <= count <= 100:
            raise ValueError("Choose 2–100 mismatch trials")
        config += (
            "\n[implementation]\nlayout=true\ncomparison=true\nadc=true\nsamples="
            + str(count)
            + "\n"
        )
        threshold = options.get("min_pass", 0)
        if type(threshold) not in (int, float) or not 0 <= threshold <= 100:
            raise ValueError("Choose a minimum observed pass rate from 0 to 100%")
        checks = {
            "drc_errors": 0,
            "lvs_errors": 0,
            "parasitic_caps": 1,
            "sample_pass_pct": threshold,
        }
    else:
        clock = options.get("clock", 20)
        if type(clock) not in (int, float) or not 1 <= clock <= 1000:
            raise ValueError("Use a clock period from 1 to 1000 ns")
        config += "\n[implementation]\nlayout=true\nclock=" + str(clock) + "\n"
        checks = dict.fromkeys(DIGITAL, 0) | dict(gate_pass=1, setup_ns=0, hold_ns=0)
    for k, v in checks.items():
        bound = "max" if k.endswith("_errors") else "min"
        config += f'\n[[constraints]]\nmetric="{k}"\n{bound}={v}\n'
    return config


def sha(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_nlink != 1
        or not 0 < path.stat().st_size <= 100_000_000
    ):
        raise ValueError("Missing or invalid build output")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def readme(info, command=None):
    """What is in the file and how to repeat its test without Studio."""
    limits = ", ".join(f"{r['metric']} {'at most' if r['bound'] == 'max' else 'at least'} {r['value']:g}" for r in info.get("limits") or [])
    clock = f"The layout was built and checked with a clock of {info['clock']:g} ns ({1000 / info['clock']:g} MHz).\n" if info.get("clock") else ""
    # The same command that measured it: the photonics tools use another Python than the circuit tools.
    command = command or cli.load_task(info["task"])["eval"]["cmd"]
    comparison = ""
    if info["task"] in (*GATES, "ota"):
        comparison = provenance.comparison("out")
    screening = ""
    if info["task"] == "ota":
        mismatch = info.get("metrics", {}).get("mismatch") or {}
        if "passed" in mismatch and "count" in mismatch:
            screening = f"Mismatch screen: {mismatch['passed']} of {mismatch['count']} samples passed. "
        else:
            screening = "No mismatch result was recorded. "
        screening += ("Check the sample_pass_pct threshold in task/task.toml. A threshold of 0% allows "
                      "every sample to fail. This screen does not predict production yield.\n")
    return f"""{info['task']}: Silicø simulation within the configured limits

task/           the circuit and the fixed test
results/        what the test measured and wrote
manifest.json   the limits, the tools, the metrics and a SHA-256 of every file

{clock}{screening}{"Limits of the request: " + limits + "." if limits else "The request set no limits of its own."}

{provenance.instructions(info)}

Only run files you trust. Use a fresh folder for each run. On native Linux with
a different account than UID 1000 and a standard rootful engine, add
--user "$(id -u):$(id -g)" -e HOME=/tmp to docker run to write into out.

Repeat the test with Docker, from this folder:

  mkdir -p out
  docker run --rm --pull=never --network none --entrypoint /bin/bash -v "$PWD/task:/task:ro" -v "$PWD/out:/out" \\
    -w /out --cpus=4 --memory=8g \\
    {shlex.quote(info.get('image_id', info['image']))} -lc {shlex.quote(command)}

- The new numbers are in out/metrics.json. Compare them with "metrics" in manifest.json.
{comparison}- These are block simulations. A chip still needs pads, die integration and foundry checks.
"""


def package(folder, out, info):
    """Offer the download only after the finished archive passes its own readback."""
    with tempfile.TemporaryDirectory(dir=folder, prefix="checking-") as work:
        archive = Path(work) / "candidate.zip"
        write_archive(folder, out, info, archive)
        checksum = sha(archive)
        if info["task"] in (*GATES, "ota"):
            from harness import exports

            exports.verify(archive, expected=checksum)
        archive.replace(folder / "verified.zip")
    info["archive"] = checksum


def write_archive(folder, out, info, archive):
    outputs = OUTPUTS[info["task"]]
    if info.get("fields"):
        outputs = [*outputs, *FIELD_FILES]
    inputs = context.inputs(folder / "task")
    if context.digest(inputs) != info["snapshot"]:
        raise ValueError("Source snapshot changed")
    files = {"task/" + name: folder / "task" / name for name in inputs}
    files.update({"results/" + p: out / p for p in outputs if p != "violations.tsv"})
    if any(p.resolve() != p for p in files.values()):
        raise ValueError("Linked outputs blocked")
    command = tomllib.loads(inputs["task.toml"])["eval"]["cmd"]
    if command != cli.load_task(info["task"])["eval"]["cmd"]:
        raise ValueError("The saved test command differs from the evaluator")
    said = readme(info, command)
    # Everything in the ZIP has a hash except manifest.json, which holds them.
    info["hashes"] = {name: sha(p) for name, p in files.items()}
    info["hashes"]["README.txt"] = hashlib.sha256(said.encode()).hexdigest()
    with zipfile.ZipFile(archive, "x", zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            z.write(path, name)
        z.writestr("manifest.json", json.dumps(info, indent=2))
        z.writestr("README.txt", said)


def unverified(folder, info):
    """Every file that a failed build left, to find out why it failed. Nothing in it is approved."""
    files = {"task/" + k: folder / "task" / k for k in context.inputs(folder / "task")}
    outs = [p for p in sorted((folder / "runs" / info["task"]).glob("*")) if p.is_dir() and not p.is_symlink()]
    for name in OUTPUTS[info["task"]] if outs else ():
        files["results/" + name] = outs[-1] / name
    files["build.log"] = folder / "build.log"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "NOT_VERIFIED.txt",
            "This build did not pass its checks. Do not send these files to a factory.\n\n"
            + "\n".join(str(reason) for reason in info.get("failed") or []) + "\n",
        )
        for name, path in files.items():
            if path.resolve() != path or not path.is_file() or path.stat().st_size > 100_000_000:
                continue
            z.write(path, name)
        z.writestr("manifest.json", json.dumps(info, indent=2))
    return base64.b64encode(buf.getvalue()).decode()


def worker(folder):
    os.umask(0o077)
    info = json.loads((folder / "build.json").read_text())
    try:
        name = info["task"]
        cli.RUNS = folder / "runs"
        files = context.inputs(folder / "task")
        if (
            context.digest(files) != info["snapshot"]
            or cli.image_for(name) != info["image"]
            or cli.image_id(info["image"]) != info["image_id"]
        ):
            raise ValueError("Build inputs changed")
        task = tomllib.loads(files["task.toml"])
        task.update(
            name=name,
            dir=folder / "task",
            eval=cli.load_task(name)["eval"],
            image_id=info["image_id"],
        )
        result = cli.evaluate(task)
        out = cli.RUNS / name / result["run_id"]
        info.update(result)
        info["state"] = "Passed" if result["passed"] else "Failed"
        if result["passed"]:
            if name in cli.RF_TASKS:
                info["rf"] = rf.characterize(out, name, info["metrics"])
            package(folder, out, info)
        if (
            name not in cli.RF_TASKS
            and (
                out / (FINAL + f"gds/{name}.gds" if name in GATES else name + ".gds")
            ).is_file()
        ):
            try:
                if name not in cli.PHOTONICS_TASKS:
                    lab.container(out, "geometry", name)
                geometry = out / "geometry.json"
                if geometry.resolve() != geometry:
                    raise ValueError("Invalid geometry")
                info["geometry"] = sha(geometry)
                geometry.replace(folder / "geometry.json")
            except (OSError, ValueError, subprocess.SubprocessError) as err:
                info["viewer_error"] = str(err)
    except Exception as exc:
        info.update(state="Failed", passed=False, failed=[str(exc)])
    context.save(folder / "build.json", json.dumps(info, allow_nan=False))


def active(folder):
    from harness import studio

    return (
        studio.ACTIVE_JOB == folder
        and studio.PROCESS is not None
        and studio.PROCESS.poll() is None
    )


def stages(name, out, info, config):
    """The steps of a build as (label, finished, done, total), read from what the tools wrote."""

    def made(path):
        return out is not None and (out / path).is_file()

    def count(pattern):
        return len(list(out.glob(pattern))) if out is not None else 0

    if name == "mzi":
        rows = [
            ("Draw the layout", made("mzi.gds"), None, None),
            ("Sweep the spectrum", made("spectrum.csv"), None, None),
            ("Simulate light in the Y splitter", made("fdtd.json"), None, None),
        ]
    elif name == "wdm4":
        rows = [
            ("Draw the layout", made("wdm4.gds"), None, None),
            ("Sweep the channels and corners", made("corners.csv"), None, None),
        ]
        if info.get("fields"):
            rows.append(("Simulate the light fields", made("fields.json"), None, None))
    elif name == "ota":
        samples = config.get("implementation", {}).get("samples", 8)
        rows = [
            ("Draw the layout", made("ota.gds"), None, None),
            ("Check the rules and extract the wiring", made("lvs.json"), None, None),
            (
                "Simulate the corners",
                made("adc.spice"),
                min(14, count("tb_[01]_*_0.spice")),
                14,
            ),
            ("Run the 3-bit converter", made("adc.csv"), None, None),
            (
                "Simulate mismatch",
                made("metrics.json"),
                min(samples, count("seed_*.spice")),
                samples,
            ),
        ]
    elif name in GATES:
        steps = count("runs/full/[0-9]*-*")
        routed = made(FINAL + "metrics.json")
        rows = [
            ("Test and synthesize", steps > 0, None, None),
            ("Place, route and check", routed, steps, None),
            ("Simulate the gates", made("gate.log") and routed, None, None),
        ]
    else:
        rows = [("Simulate the corners", made("metrics.json"), None, None)]
    return [*rows, ("Package the files", info["state"] == "Passed", None, None)]


def progress(builds, folder, info):
    """Where a running build is: its steps, its time against earlier builds and its log."""
    name = info["task"]
    runs = folder / "runs" / name
    outs = [p for p in sorted(runs.glob("*")) if p.is_dir() and not p.is_symlink()]
    out = outs[-1] if outs else None
    if out is not None and not out.resolve().is_relative_to(folder.resolve()):
        raise ValueError("Invalid build path")
    config = tomllib.loads((folder / "task" / "task.toml").read_text())
    earlier = []
    for path in sorted(builds.glob("*/build.json"), reverse=True):
        if path.resolve() != path or path.parent == folder or len(earlier) == 3:
            continue
        old = json.loads(path.read_text())
        if (
            old["task"] == name
            and old.get("passed")
            and old.get("duration_s")
            and bool(old.get("fields")) == bool(info.get("fields"))
        ):
            earlier.append((path.parent, old["duration_s"]))
    rows = [
        dict(zip(("label", "finished", "done", "total"), row))
        for row in stages(name, out, info, config)
    ]
    if name in GATES:
        # The flow has a fixed list of steps, so the last passing build says how many.
        rows[1]["total"] = (
            len(list(earlier[0][0].glob(f"runs/{name}/*/runs/full/[0-9]*-*"))) if earlier else 0
        ) or FLOW_STEPS
    began = datetime.strptime(folder.name[:15], "%Y%m%d-%H%M%S")
    events, log = [[began.strftime("%H:%M:%S"), "Starting the local tools"]], ""
    if out is not None:
        wrote = [p for p in out.iterdir() if p.is_file() and not p.is_symlink()]
        if name in GATES:
            wrote += [p for p in (out / "runs/full").glob("[0-9]*-*") if p.is_dir()]
        for path in sorted(wrote, key=lambda p: (p.stat().st_mtime, p.name))[-40:]:
            if path.name not in ("log.txt", ".spiceinit"):
                at = datetime.fromtimestamp(path.stat().st_mtime)
                events.append([at.strftime("%H:%M:%S"), path.name])
        if (out / "log.txt").is_file():
            lines = (out / "log.txt").read_text(errors="replace").splitlines()
            lines = [x.rstrip() for x in lines if x.strip() and "] Final P" not in x]
            log = "\n".join(lines[-14:])[-2000:]
    running = info["state"] == "Running"
    return {
        "state": "Interrupted" if running and not active(folder) else info["state"],
        "seconds": max(0.0, (datetime.now() - began).total_seconds()),
        "typical": statistics.median(d for _, d in earlier) if earlier else None,
        "stages": rows,
        "events": events,
        "log": log,
    }


def halt(folder, info):
    """Stop a running build: end its worker, then the container it started."""
    from harness import studio

    if not active(folder):
        raise ValueError("This build has already finished.")
    studio.PROCESS.terminate()
    studio.PROCESS.wait(timeout=10)
    for run in (folder / "runs" / info["task"]).glob("*"):
        subprocess.run(
            ["docker", "kill", "chip-" + run.name], capture_output=True, check=False
        )
    info.update(state="Stopped", passed=False, failed=["Stopped before it finished."])
    context.save(folder / "build.json", json.dumps(info))
    return True


def api(root, req):
    from harness import studio

    name = req["task"]
    if name not in OUTPUTS:
        raise ValueError("Unsupported implementation")
    builds = root.resolve() / "builds"
    if builds.is_symlink():
        raise ValueError("Linked storage blocked")
    builds.mkdir(mode=0o700, exist_ok=True)
    op = req["op"]
    if op == "build-list":
        items = []
        for path in sorted(builds.glob("*/build.json"), reverse=True):
            if path.resolve() != path:
                continue
            item = json.loads(path.read_text())
            if item["task"] == name:
                if item["state"] == "Running" and not active(path.parent):
                    # Studio closed while this one ran: nothing will finish it.
                    item.update(
                        state="Interrupted",
                        passed=False,
                        failed=["Studio closed while this build ran. Run it again."],
                    )
                items.append(item)
        if name in cli.RF_TASKS:
            links = root.resolve() / "rf-links"
            for path in sorted(links.glob("*/report.json"), reverse=True):
                if path.resolve() != path or path.stat().st_size > 100_000:
                    continue
                try:
                    report = json.loads(path.read_text())
                    for item in items[:25]:
                        if item.get("id") == report["builds"][name]:
                            item.setdefault("frontend", report)
                except (KeyError, ValueError, TypeError):
                    continue
        return items[:25]
    key = studio.label(req["id"])
    if op == "build-start":
        job = root / "jobs" / key
        if (job / "runs").is_symlink() or (job / "selection.json").is_symlink():
            raise ValueError("Invalid job")
        raw = studio.verified_export(job)
        data = json.loads((job / "selection.json").read_text())
        if data["task"] != name:
            raise ValueError("Wrong task")
        # Carry over reviewed limits, never provider notes or executable job files.
        data = dict(data, files=[], limits=data["limits"] + req.get("limits", []))
        saved_clock = data.get("clock")
        if saved_clock is not None and req.get("clock", saved_clock) > saved_clock:
            raise ValueError("Clock period cannot exceed the reviewed target")
        # Generate the physical constraints once, preserving any stricter clock.
        data.pop("clock", None)
        data.pop("extracted", None)
        # The design itself comes from the checkpoint, so where the run started does not matter here.
        data.pop("start", None)
        if saved_clock is not None:
            req = dict(req, clock=req.get("clock", saved_clock))
        _, config, _, _, _ = studio.prepare(data)
        if data.get("em"):
            original = job / "tasks" / "rf" / name / "task.toml"
            if tomllib.loads(original.read_text()).get("em") != tomllib.loads(
                config
            ).get("em"):
                raise ValueError("Reference spiral changed. Review a new run first.")
        files = context.inputs(cli.load_task(name)["dir"])
        files = {k: v for k, v in files.items() if not k.startswith("design/")}
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as z:
            for path in z.namelist():
                if not path.startswith("design/") or ".." in Path(path).parts:
                    raise ValueError("Unexpected design path")
                files[path] = z.read(path).decode()
        files["task.toml"] = config_for(config, name, req)
        context.scan("\n".join(files.values()))
        folder = builds / (
            datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        )
        folder.mkdir(mode=0o700)
        context.materialize(files, folder / "task")
        image = cli.image_for(name, name == "ota")
        info = dict(
            id=folder.name,
            task=name,
            job=key,
            commit=studio.job_git(job, "rev-parse", "HEAD"),
            image=image,
            image_id=cli.image_id(image),
            snapshot=context.digest(files),
            fields=name == "wdm4" and req.get("fields") is True,
            state="Running",
            limits=data["limits"],
            **({"clock": req.get("clock", 20)} if name in GATES else {}),
        )
        if name == "ota":
            prepared = tomllib.loads(files["task.toml"])
            rules = prepared["constraints"]
            info["samples"] = prepared["implementation"]["samples"]
            info["min_pass"] = max(r.get("min", 0) for r in rules if r["metric"] == "sample_pass_pct")
        info.update(provenance.local(image, info["image_id"]))
        context.save(folder / "build.json", json.dumps(info))
        env = providers.environment()
        for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "CHIP_IMAGE"):
            if k in os.environ:
                env[k] = os.environ[k]
        with (folder / "build.log").open("w") as log:
            studio.PROCESS = subprocess.Popen(
                [sys.executable, "-m", "harness.build", str(folder)],
                cwd=cli.ROOT,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
            )
        studio.ACTIVE_JOB = folder
        return folder.name
    folder = builds / key
    if (folder / "build.json").resolve() != folder / "build.json":
        raise ValueError("Invalid build path")
    info = json.loads((folder / "build.json").read_text())
    if info["task"] != name:
        raise ValueError("Wrong task")
    if op == "build-progress":
        return progress(builds, folder, info)
    if op == "build-stop":
        return halt(folder, info)
    if (
        op == "build-fields"
        and name == "wdm4"
        and info.get("fields")
        and info.get("passed")
    ):
        archive = folder / "verified.zip"
        if info.get("archive") != sha(archive):
            raise ValueError("The simulation archive has changed")
        with zipfile.ZipFile(archive) as z:
            return {
                Path(f).stem: json.loads(z.read("results/" + f)) for f in FIELD_FILES
            }
    if op == "build-response" and name in rf.BENCHES and info.get("passed"):
        saved = folder / "response.json"
        if saved.is_symlink():
            raise ValueError("Invalid build path")
        if saved.is_file():
            return json.loads(saved.read_text())
        if context.digest(context.inputs(folder / "task")) != info["snapshot"]:
            raise ValueError("Source snapshot changed")
        with tempfile.TemporaryDirectory() as work:
            try:
                data = rf.response(
                    name, folder / "task", Path(work).resolve() / "out", info["image"]
                )
            except (OSError, subprocess.SubprocessError):
                raise ValueError(
                    "Local evaluator unavailable. Check your installation."
                ) from None
        context.save(saved, json.dumps(data))
        return data
    if op == "build-chips" and name in rf.BENCHES and info.get("passed"):
        saved = folder / "chips.json"
        if saved.is_symlink():
            raise ValueError("Invalid build path")
        if saved.is_file():
            return json.loads(saved.read_text())
        if req.get("peek") is True:
            return None
        if context.digest(context.inputs(folder / "task")) != info["snapshot"]:
            raise ValueError("Source snapshot changed")
        try:
            data = spread.of_folder(name, folder / "task", info["image"])
        except (OSError, subprocess.SubprocessError):
            raise ValueError(
                "Local evaluator unavailable. Check your installation."
            ) from None
        context.save(saved, json.dumps(data))
        return data
    if op == "build-coils" and name in rf.BENCHES and name != "spdt" and info.get("passed"):
        from harness import coils

        wish = req.get("do", "read")
        if wish == "start":
            return coils.launch(folder, info)
        if wish == "stop":
            return coils.halt(folder)
        if wish == "save":
            return coils.export(folder)
        return coils.read(folder)
    if op == "build-view" and info.get("geometry") == sha(folder / "geometry.json"):
        return json.loads((folder / "geometry.json").read_text())
    if (
        op == "build-litho"
        and info.get("passed")
        and info.get("archive") == sha(folder / "verified.zip")
    ):
        from harness import litho

        member = "results/" + (FINAL + f"gds/{name}.gds" if name in GATES else name + ".gds")
        try:
            return litho.picture(folder, info, member, cli.load_task(name)["pdk"], req)
        except KeyError:
            raise ValueError("This build has no layout file.") from None
    if op == "build-failed" and info.get("passed") is False and not active(folder):
        return unverified(folder, info)
    if (
        op == "build-export"
        and info.get("passed")
        and info.get("archive") == sha(folder / "verified.zip")
    ):
        return base64.b64encode((folder / "verified.zip").read_bytes()).decode()
    raise ValueError("Unavailable or changed build output")


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
