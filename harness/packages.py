"""Optional packages: what each one is for, how much disk it takes, and how to add or remove it.

Silicø itself is a few megabytes. The tools are large and nobody needs all of them, so
each one is installed only when its user asks for it. Installation uses the listed commands.
Some image tags and dependencies can change. Removal targets one image or its own folders.
"""

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from harness import cli

DEPS = cli.RUNS / "deps"
KEPT = cli.RUNS / "packages"
LOCK = threading.Lock()
ACTIVE = {}
PACKAGES = {
    "tools": {
        "name": "Chip tools",
        "use": "Simulates analog, RF and digital designs, and draws and checks layouts. Digital designs and every layout need it.",
        "image": cli.IMAGE,
        "install": ["docker", "pull", cli.IMAGE],
        "gigabytes": 11.5,
    },
    "analog": {
        "name": "Circuit simulation",
        "use": "The small choice for analog and RF work: the same simulator and transistor models, and xschem drawings. It has no layout or digital tools, and the chip tools already include it.",
        "image": cli.ANALOG_IMAGE,
        "install": ["bash", "scripts/setup-analog.sh"],
        "gigabytes": 0.47,
    },
    "photonics": {
        "name": "Photonics",
        "use": "Simulates and draws waveguide circuits. Only the two photonic designs need it.",
        "image": cli.PHOTONICS_IMAGE,
        "install": ["bash", "scripts/setup-photonics.sh"],
        "gigabytes": 2.3,
    },
    "viewers": {
        "name": "Drawing and 3D viewers",
        "use": "Draws a netlist as a schematic, opens layouts in 3D, shows a finished layout as a die shot or cut through its layers, and runs the two reference flows.",
        "folders": (
            "tiny_explorer",
            "chipleap",
            "silicon-forge",
            "sf-env",
            "bin",
            "lithoview",
        ),
        "extra": ("aispice-cli-*.tar.gz", "lithoview-*.tar.gz"),
        "install": ["bash", "scripts/setup-lab.sh"],
        "gigabytes": 0.17,
    },
    "ring": {
        "name": "Pad ring",
        "use": "Puts a finished digital design on a GF180MCU chip with pads. It also needs the chip tools.",
        "folders": ("gf180mcu-project-template",),
        "install": ["bash", "scripts/setup-die.sh"],
        "gigabytes": 0.002,
    },
    "shuttle": {
        "name": "Tiny Tapeout",
        "use": "Writes and builds a tile for a shared chip run. It also needs the chip tools.",
        "folders": (
            "tt-support-tools",
            "ttsky-verilog-template",
            "ttihp-verilog-template",
            "ttgf-verilog-template",
        ),
        "install": ["bash", "scripts/setup-shuttle.sh"],
        "gigabytes": 0.012,
    },
}


def chosen(key):
    if not isinstance(key, str) or key not in PACKAGES:
        raise ValueError("Unknown package. The names are: " + ", ".join(PACKAGES) + ".")
    return PACKAGES[key]


def size_of(path):
    """Bytes of a folder, without following links out of it."""
    total = 0
    for base, _, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(base, name)).st_blocks * 512
            except OSError:
                pass
    return total


def image_bytes(image):
    try:
        out = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Size}}", image],
            capture_output=True, text=True, timeout=10, check=False,
        )  # fmt: skip
        return int(out.stdout) if out.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def docker_ready():
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=8, check=False).returncode == 0  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False


def paths(item):
    """Everything that this package put on disk."""
    found = [DEPS / name for name in item.get("folders", ()) if (DEPS / name).is_dir()]
    return found + [p for rule in item.get("extra", ()) for p in DEPS.glob(rule)]


def progress(log):
    """How far an install is, from what Docker prints. None when it does not say."""
    layers = set(re.findall(r"^([0-9a-f]{12}): (?:Pulling fs layer|Already exists)", log, re.M))  # fmt: skip
    if layers:
        stage = lambda words: len(set(re.findall(rf"^([0-9a-f]{{12}}): (?:{words})", log, re.M)) & layers)  # fmt: skip
        ready = stage("Pull complete|Already exists")
        loaded = max(ready, stage("Download complete|Pull complete|Already exists"))
        return {"done": ready, "total": len(layers), "share": (loaded + ready) / (2 * len(layers))}  # fmt: skip
    # A recipe can have several stages. The longest one says most about the wait.
    steps = [(int(a), int(b)) for a, b in re.findall(r"\[(?:\S+ +)?(\d+)/(\d+)\]", log)]
    if steps:
        total = max(b for _, b in steps)
        done = max(a for a, b in steps if b == total) - 1
        return {"done": done, "total": total, "share": done / total}
    return None


def job(key):
    """The last install of this package, or nothing."""
    record = KEPT / f"{key}.json"
    if record.is_symlink() or not record.is_file():
        return None
    data = json.loads(record.read_text())
    process = ACTIVE.get(key)
    if data["state"] == "running" and (not process or process.poll() is not None):
        # The watcher may still be writing the result of an install that just ended.
        data["state"] = "interrupted"
    path = KEPT / f"{key}.log"
    log = path.read_text(errors="replace") if path.is_file() else ""
    data["log"] = "\n".join(log.replace("\r", "\n").splitlines()[-60:])[-6000:]
    data["progress"] = progress(log) if data["state"] == "running" else None
    data["seconds"] = round((data.get("ended") or time.time()) - data["started"])
    return data


def listing():
    docker, rows = docker_ready(), []
    for key, item in PACKAGES.items():
        if "image" in item:
            size = image_bytes(item["image"]) if docker else None
            installed = size is not None
        else:
            kept = paths(item)
            installed = all((DEPS / name).is_dir() for name in item["folders"])
            size = sum(size_of(p) if p.is_dir() else p.stat().st_size for p in kept)
        rows.append(
            {
                "key": key,
                "name": item["name"],
                "use": item["use"],
                "installed": installed,
                "bytes": size or 0,
                "gigabytes": item["gigabytes"],
                "docker": "image" in item,
                "command": f"chip packages install {key}",
                "job": job(key),
            }
        )
    return {
        "docker": docker,
        "packages": rows,
        "free": shutil.disk_usage(cli.ROOT).free,
        "results": size_of(cli.RUNS) if cli.RUNS.is_dir() and not cli.RUNS.is_symlink() else 0,  # fmt: skip
    }


def environment():
    """No token or key of the person reaches an installer."""
    keep = ("PATH", "HOME", "USER", "TMPDIR", "LANG", "DOCKER_HOST", "DOCKER_CONTEXT", "CHIP_IMAGE")  # fmt: skip
    return {k: v for k, v in os.environ.items() if k in keep} | {"SILICO_PYTHON": sys.executable}


def write(key, data):
    KEPT.mkdir(parents=True, exist_ok=True)
    part = KEPT / f"{key}.part"
    part.write_text(json.dumps(data))
    part.replace(KEPT / f"{key}.json")


def install(key):
    """Start the fixed installer of one package. Its log and progress are read with listing()."""
    item = chosen(key)
    if "image" in item and not docker_ready():
        raise ValueError("Start Docker first. This package is a Docker image.")
    with LOCK:
        if any(p.poll() is None for p in ACTIVE.values()):
            raise ValueError("Another package is being installed. Wait for it to end.")
        KEPT.mkdir(parents=True, exist_ok=True)
        data = {"state": "running", "started": time.time()}
        with (KEPT / f"{key}.log").open("w") as log:
            process = subprocess.Popen(
                item["install"],
                cwd=cli.ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=environment(),
                start_new_session=True,
            )
        ACTIVE[key] = process
        write(key, data)

    def watch():
        code = process.wait()
        state = "done" if code == 0 else "stopped" if code < 0 else "failed"
        write(key, {**data, "state": state, "ended": time.time()})

    threading.Thread(target=watch, daemon=True).start()
    return job(key)


def stop(key):
    """Stop an install that this process started. What was downloaded is kept for the next try."""
    chosen(key)
    process = ACTIVE.get(key)
    if not process or process.poll() is not None:
        raise ValueError("This package is not being installed.")
    os.killpg(process.pid, signal.SIGTERM)
    return True


def changed(folder):
    """Whether a fetched repository holds work that the installer did not put there."""
    if not (folder / ".git").exists():
        return False
    out = subprocess.run(
        ["git", "-C", str(folder), "status", "--porcelain", "--untracked-files=normal"],
        capture_output=True, text=True, timeout=30, check=False,
    )  # fmt: skip
    return out.returncode != 0 or bool(out.stdout.strip())


def remove(key):
    """Free the disk that one package takes. Projects and results are never touched."""
    item = chosen(key)
    process = ACTIVE.get(key)
    if process and process.poll() is None:
        raise ValueError("This package is being installed. Stop that first.")
    if "image" in item:
        out = subprocess.run(
            ["docker", "image", "rm", item["image"]],
            capture_output=True, text=True, timeout=300, check=False,
        )  # fmt: skip
        if out.returncode:
            if "is being used" in out.stderr or "is using" in out.stderr:
                raise ValueError("A simulation is using this package. Try again when it ends.")  # fmt: skip
            raise ValueError("Docker could not remove this package. Check that Docker is running.")  # fmt: skip
    else:
        if DEPS.is_symlink():
            raise ValueError("This folder belongs to another copy of Silicø. Remove the package there.")  # fmt: skip
        kept = paths(item)
        for path in kept:
            if path.is_symlink() or path.resolve().parent != DEPS.resolve():
                raise ValueError("This package is not where Silicø put it.")
            if path.is_dir() and changed(path):
                raise ValueError(f"{path.name} holds changes that Silicø did not make. Move them away first.")  # fmt: skip
        for path in kept:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    (KEPT / f"{key}.json").unlink(missing_ok=True)
    (KEPT / f"{key}.log").unlink(missing_ok=True)
    return True


def gigabytes(size):
    if size >= 1e12:
        return f"{size / 1e12:.1f} TB"
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{max(1, round(size / 1e6))} MB"


def command(args):
    """chip packages [install|remove] [name]"""
    if args.action == "list":
        found = listing()
        for p in found["packages"]:
            state = f"installed, {gigabytes(p['bytes'])}" if p["installed"] else f"not installed, about {gigabytes(p['gigabytes'] * 1e9)}"  # fmt: skip
            print(f"  {p['key']:<11}{p['name']:<26}{state}\n             {p['use']}")
        print(f"\nFree disk: {gigabytes(found['free'])}. Kept results: {gigabytes(found['results'])}.")  # fmt: skip
        if not found["docker"]:
            print("Docker is not running, so its packages show as not installed.")
        return
    if not args.name:
        raise ValueError("Name the package: " + ", ".join(PACKAGES) + ".")
    item = chosen(args.name)
    if args.action == "install":
        print(f"{item['name']}: about {gigabytes(item['gigabytes'] * 1e9)} on disk.")
        raise SystemExit(subprocess.run(item["install"], cwd=cli.ROOT, env=environment(), check=False).returncode)  # fmt: skip
    if not args.yes and input(f"Remove {item['name']}? Projects and results stay. [y/N] ").strip().lower() not in ("y", "yes"):  # fmt: skip
        raise SystemExit(1)
    remove(args.name)
    print(f"{item['name']} removed.")
