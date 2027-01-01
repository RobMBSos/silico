"""Pictures of a verified layout, drawn by LithoView: a die shot, a cut through the layers and a 3D page.

LithoView is a separate program in the viewers package. It only draws: it checks nothing and changes nothing.
"""

import base64
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from harness import lab

VERSION = "0.2.0"
# The layer stacks that LithoView knows, by the process name of a task.
STACKS = {"sky130A": "sky130", "ihp-sg13g2": "ihp-sg13g2", "gf180mcuD": "gf180mcu"}
SECONDS = 120
LARGEST = 60_000_000
# Pages made since Studio started, by the first letters of the hash of their verified file.
PAGES = {}


def program():
    return lab.DEPS / "lithoview" / "lithoview"


def status():
    """ready, install (the package lacks it) or none (no release for this computer)."""
    if program().is_file():
        return "ready"
    known = sys.platform == "darwin" or (sys.platform == "linux" and platform.machine() == "x86_64")
    return "install" if known else "none"


def quoted(path):
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def command(work):
    """On macOS the program runs without network, writes only its own folder and reads no file of the person."""
    binary = program().resolve()
    if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
        return [str(binary)]
    rules = (
        "(version 1)(allow default)(deny network*)(deny file-write*)"
        f"(allow file-write* (subpath {quoted(work)}))"
        f"(deny file-read* (subpath {quoted(Path.home())}))"
        f"(allow file-read* (subpath {quoted(binary.parent)}) (subpath {quoted(work)}))"
    )
    return ["sandbox-exec", "-p", rules, str(binary)]


def draw(work, *args):
    """Run LithoView in its own folder and return what it reports."""
    try:
        out = subprocess.run(
            [*command(work), *args],
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=SECONDS,
            env={"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work)},
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("LithoView took too long on this layout.") from None
    except OSError:
        raise ValueError("LithoView could not start. Install the package again under Tools.") from None
    if out.returncode:
        raise ValueError("LithoView could not draw this layout: " + (out.stderr.strip().splitlines() or ["no message"])[-1][:300])
    try:
        return json.loads(out.stdout)
    except ValueError:
        return {}


def line(box, axis, share):
    """A cut along x or y, at a share of the way across the layout."""
    x0, y0, x1, y1 = box
    if axis == "x":
        y = y0 + share * (y1 - y0)
        return [x0, y, x1, y]
    x = x0 + share * (x1 - x0)
    return [x, y0, x, y1]


def picture(folder, info, member, pdk, req):
    """One picture of the layout inside the verified file of a build."""

    def layout(target):
        with zipfile.ZipFile(folder / "verified.zip") as z:
            if z.getinfo(member).file_size > LARGEST:
                raise ValueError("This layout is too large for a picture here.")
            target.write_bytes(z.read(member))

    return view(folder, info["archive"][:16], layout, pdk, req)


def view(folder, key, layout, pdk, req):
    """One picture of a layout. Each one is drawn once and kept in the folder. layout(target) writes the GDS file."""
    kind = req.get("kind")
    if kind not in ("shot", "cut", "page"):
        raise ValueError("Unknown picture")
    if status() != "ready":
        raise ValueError("Install the package Drawing and 3D viewers first. It is under Tools, Packages.")
    stack = STACKS.get(pdk)
    if not stack:
        raise ValueError("LithoView has no layer stack for this process.")
    kept = folder / "litho" / VERSION
    if (folder / "litho").is_symlink() or kept.is_symlink():
        raise ValueError("Linked storage blocked")
    # A design can be removed while an external drawing request is in
    # flight. Only the cache folders may be created here.
    kept.parent.mkdir(mode=0o700, exist_ok=True)
    kept.mkdir(mode=0o700, exist_ok=True)
    original = kept.lstat()
    axis, share = "x", 0.5
    if kind == "cut":
        axis = req.get("axis", "x")
        share = req.get("at", 0.5)
        if axis not in ("x", "y") or not isinstance(share, (int, float)) or isinstance(share, bool) or not 0 <= share <= 1:
            raise ValueError("Unknown cut")
        share = round(share * 200) / 200
    name = {"shot": "shot.png", "page": "page.html", "cut": f"cut-{axis}-{round(share * 200)}.svg"}[kind]
    saved, facts = kept / name, kept / (name + ".json")
    if saved.is_symlink() or facts.is_symlink():
        raise ValueError("Linked storage blocked")
    try:
        cached = json.loads(facts.read_text()) if saved.is_file() and facts.is_file() else {}
    except (ValueError, OSError):
        cached = {}
    if not isinstance(cached, dict) or cached.get("source") != key:
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp).resolve()
            layout(work / "layout.gds")
            base = ["layout.gds", "--tech", stack]
            if kind == "shot":
                told = draw(work, "shot", *base, "-o", name, "-W", "1200", "-H", "900")
            elif kind == "page":
                told = draw(work, "export", *base, "-o", name, "--explode", "0.5")
            else:
                box = draw(work, "info", *base, "--json")["bbox_um"]
                cut = ",".join(f"{v:.3f}" for v in line(box, axis, share))
                told = draw(work, "section", *base, "-o", name, "-b", "light", "-W", "1400", "-H", "560", "--line", cut)
            made = work / name
            if made.is_symlink() or not made.is_file() or not 0 < made.stat().st_size <= LARGEST:
                raise ValueError("LithoView wrote no picture.")
            if not os.path.samestat(kept.lstat(), original):
                raise ValueError("The design folder changed. Open the design again.")
            # The facts go first, so a picture never appears without them.
            facts.write_text(json.dumps({"source": key, **{k: told[k] for k in (
                "from_um", "to_um", "vertical_exaggeration", "layers") if k in told}}))
            part = kept / (name + ".part")
            shutil.copyfile(made, part)
            part.replace(saved)
    result = {"kind": kind, "bytes": saved.stat().st_size, **json.loads(facts.read_text())}
    if kind == "page" and not req.get("save"):
        PAGES[key] = saved
        return {**result, "page": f"/litho/{key}.html"}
    result["type"] = {"shot": "image/png", "cut": "image/svg+xml", "page": "text/html"}[kind]
    result["data"] = base64.b64encode(saved.read_bytes()).decode()
    return result
