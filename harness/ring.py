"""Guard rings for an analog layout on SKY130.

A layout from Build & verify has a few body contacts. A block that sits beside other
circuits also wants a closed ring of contacts around each device group: a p+ ring on
the substrate around the NMOS devices and an n+ ring in the well around the PMOS
devices. The rings collect stray substrate current before it reaches the devices and
lower the risk of latch-up.

`chip ring` draws the task's own layout from its current design, adds both rings,
ties each to its supply where the task's metal-1 drops already cross it, and then
runs the task's own design-rule and layout-against-schematic checks on the result.
The task's files are not changed: the work happens in a run folder.

This file also runs on its own inside the tool container, where gdstk is installed:
`python3 ring.py layout.gds`. The geometry below is plain Python so it can be tested
without the container.
"""

import json
import re
import shutil
import sys
import time
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path

LAYERS = {
    "nwell": (64, 20),
    "diff": (65, 20),
    "tap": (65, 44),
    "poly": (66, 20),
    "licon": (66, 44),
    "li": (67, 20),
    "mcon": (67, 44),
    "m1": (68, 20),
    "via": (68, 44),
    "m2": (69, 20),
    "nsdm": (93, 44),
    "psdm": (94, 20),
    "npc": (95, 20),
}
LABEL = (69, 5)
# What a device group is made of. Metal above it may cross a ring.
GROUP = ("diff", "tap", "poly", "licon", "li", "npc", "nsdm", "psdm")
GRID = 0.005
WIDTH = 0.5  # the ring's strip of tap and local interconnect
IMPLANT = 0.125  # implant past the tap
WELL = 0.2  # well past an n+ tap; the rule asks for 0.18
WELL_TO_TAP = 0.13  # well to a p+ tap
CONTACT = 0.085  # half a contact
PITCH = 0.5
# Room between the ring's tap and a shape inside it, by the shape's layer. The two
# implant entries are named from the ring's side: its own implant type or the other.
CLEAR = {
    "diff": 0.27,
    "tap": 0.27,
    "poly": 0.1,
    "npc": 0.1,
    "li": 0.17,
    "licon": 0.17,
    "same": 0.38 + IMPLANT,
    "other": IMPLANT,
}
RINGS = (
    # key, implant of the ring, what it surrounds
    ("p", "psdm", "NMOS"),
    ("n", "nsdm", "PMOS"),
)


def snap(value):
    return round(round(value / GRID) * GRID, 6)


def box(rects):
    return (
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    )


def grow(rect, by):
    return tuple(
        snap(v) for v in (rect[0] - by, rect[1] - by, rect[2] + by, rect[3] + by)
    )


def inside(point, rect):
    return rect[0] <= point[0] <= rect[2] and rect[1] <= point[1] <= rect[3]


def overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def split(shapes):
    """The device shapes outside the well and those inside it."""
    wells = shapes.get("nwell", [])
    groups = {"p": {}, "n": {}}
    for layer in GROUP:
        for rect in shapes.get(layer, []):
            centre = ((rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2)
            key = "n" if any(inside(centre, well) for well in wells) else "p"
            groups[key].setdefault(layer, []).append(rect)
    return groups


def keepout(group, implant):
    """The box a ring's tap must stay outside of, from the spacing rule of each layer."""
    other = "nsdm" if implant == "psdm" else "psdm"
    edges = []
    for layer, rects in group.items():
        clear = CLEAR[
            "same" if layer == implant else "other" if layer == other else layer
        ]
        edges.append(grow(box(rects), clear))
    return box(edges)


def strips(hole, width=WIDTH):
    """Four strips that close a ring around a box: bottom, top, left, right."""
    x1, y1, x2, y2 = hole
    ox1, oy1, ox2, oy2 = grow(hole, width)
    return [
        (ox1, oy1, ox2, y1),
        (ox1, y2, ox2, oy2),
        (ox1, y1, x1, y2),
        (x2, y1, ox2, y2),
    ]


def contacts(hole, width=WIDTH):
    """Contact centres along the ring, on one pitch all the way round."""
    x1, y1, x2, y2 = grow(hole, width / 2)
    nx, ny = int((x2 - x1 + 1e-9) // PITCH), int((y2 - y1 + 1e-9) // PITCH)
    # Spread the last gap over both ends so the corners keep their spacing.
    sx, sy = snap((x2 - x1 - nx * PITCH) / 2), snap((y2 - y1 - ny * PITCH) / 2)
    points = []
    for i in range(nx + 1):
        x = snap(x1 + sx + i * PITCH)
        points += [(x, y1), (x, y2)]
    for j in range(1, ny):
        y = snap(y1 + sy + j * PITCH)
        points += [(x1, y), (x2, y)]
    return points


def nets(shapes, labels):
    """The net of every metal-1 drop, read from the bus its via lands on."""
    named = []
    for bus in shapes.get("m2", []):
        name = next((text for text, point in labels if inside(point, bus)), None)
        named.append((bus, name))
    drops = []
    for drop in shapes.get("m1", []):
        net = None
        for via in shapes.get("via", []):
            centre = ((via[0] + via[2]) / 2, (via[1] + via[3]) / 2)
            if inside(centre, drop):
                net = next((n for bus, n in named if inside(centre, bus)), None)
                break
        drops.append((drop, net))
    return drops


def plan(shapes, labels):
    """Where both rings go. Raises ValueError when the layout leaves no room."""
    groups = split(shapes)
    drops = nets(shapes, labels)
    result = {}
    for key, implant, devices in RINGS:
        group = groups[key]
        if not group.get("diff") or not group.get("tap"):
            raise ValueError(
                f"The layout has no {devices} devices with a body contact to ring."
            )
        hole = keepout(group, implant)
        taps = strips(hole)
        # The ring takes the net of the body contacts it surrounds.
        net = None
        for drop, name in drops:
            if any(overlap(drop, tap) for tap in group["tap"]):
                net = name
                break
        if net is None:
            raise ValueError(f"The {devices} body contacts reach no labelled bus.")
        # A strap wherever a drop of that net already passes over the ring.
        straps = []
        for drop, name in drops:
            if name != net:
                continue
            x = snap((drop[0] + drop[2]) / 2)
            for strip in taps[:2]:
                y = snap((strip[1] + strip[3]) / 2)
                if (
                    drop[0] <= x - CONTACT - 0.03
                    and x + CONTACT + 0.03 <= drop[2]
                    and drop[1] <= y - CONTACT - 0.06
                    and y + CONTACT + 0.06 <= drop[3]
                ):
                    straps.append((x, y))
        if not straps:
            raise ValueError(
                f"No {net} drop crosses the ring around the {devices} devices."
            )
        result[key] = {
            "devices": devices,
            "implant": implant,
            "net": net,
            "hole": hole,
            "outer": grow(hole, WIDTH),
            "taps": taps,
            "implants": [grow(tap, IMPLANT) for tap in taps],
            "contacts": contacts(hole),
            "straps": straps,
        }
    well = grow(result["n"]["outer"], WELL)
    result["nwell"] = well
    if overlap(grow(well, WELL_TO_TAP), result["p"]["outer"]):
        raise ValueError(
            "The NMOS and PMOS groups are too close for a ring around each."
        )
    for key, other in (("p", "n"), ("n", "p")):
        for layer, rects in groups[other].items():
            if any(overlap(rect, result[key]["outer"]) for rect in rects):
                raise ValueError(
                    "The NMOS and PMOS groups interleave, so a ring cannot close around each."
                )
    return result


def rectangles(found):
    """Every rectangle to add, as (layer, rect)."""
    out = [("nwell", found["nwell"])]
    for key, _, _ in RINGS:
        ring = found[key]
        out += [("tap", tap) for tap in ring["taps"]]
        out += [("li", tap) for tap in ring["taps"]]
        out += [(ring["implant"], rect) for rect in ring["implants"]]
        for layer, points in (("licon", ring["contacts"]), ("mcon", ring["straps"])):
            out += [
                (
                    layer,
                    (
                        snap(x - CONTACT),
                        snap(y - CONTACT),
                        snap(x + CONTACT),
                        snap(y + CONTACT),
                    ),
                )
                for x, y in points
            ]
    return out


def main(path):
    import gdstk

    lib = gdstk.read_gds(path)
    (cell,) = lib.top_level()
    names = {pair: name for name, pair in LAYERS.items()}
    shapes = {}
    for polygon in cell.polygons:
        name = names.get((polygon.layer, polygon.datatype))
        (x1, y1), (x2, y2) = polygon.bounding_box()
        if name is None or len(polygon.points) != 4:
            continue
        shapes.setdefault(name, []).append(tuple(snap(v) for v in (x1, y1, x2, y2)))
    labels = [
        (label.text, tuple(label.origin))
        for label in cell.labels
        if (label.layer, label.texttype) == LABEL
    ]
    before = cell.bounding_box()
    found = plan(shapes, labels)
    for layer, rect in rectangles(found):
        a, b = LAYERS[layer]
        cell.add(gdstk.rectangle(rect[:2], rect[2:], layer=a, datatype=b))
    lib.write_gds(path)
    after = cell.bounding_box()

    def size(bounds):
        return [round(bounds[1][i] - bounds[0][i], 3) for i in (0, 1)]

    summary = {
        "cell": cell.name,
        "size_um_before": size(before),
        "size_um": size(after),
        "rings": [
            {
                "around": found[key]["devices"],
                "net": found[key]["net"],
                "box_um": list(found[key]["outer"]),
                "contacts": len(found[key]["contacts"]),
                "straps": len(found[key]["straps"]),
            }
            for key, _, _ in RINGS
        ],
    }
    Path("plan.json").write_text(json.dumps(summary, indent=1))


# From here on the code runs on the host.

FLOW = """\
set -eu
export PDK_ROOT=/foss/pdks PDK=sky130A
T=$PDK_ROOT/$PDK/libs.tech
cd /out
cp /task/design/{name}.spice .
python3 /task/eval/layout.py
check() { magic -dnull -noconsole -rcfile "$T/magic/sky130A.magicrc" /task/eval/extract.tcl > magic.log 2>&1; }
check
cp violations.tsv bare-violations.tsv
cp extracted.spice bare-extracted.spice
cp {name}.gds bare.gds
python3 /out/ring.py {name}.gds
check
netgen -batch lvs "layout.spice {name}" "{name}.spice {name}" "$T/netgen/sky130A_setup.tcl" \\
    lvs.log -json > netgen.log 2>&1
python3 - <<'EOF' || true
import klayout.lay as lay
view = lay.LayoutView()
view.load_layout("{name}.gds", True)
view.load_layer_props("/foss/pdks/sky130A/libs.tech/klayout/tech/sky130A.lyp")
view.max_hier()
view.zoom_fit()
view.set_config("background-color", "#ffffff")
view.save_image("ring.png", 1500, 1150)
EOF
"""
ADVICE = (
    "The ringed layout passed design rules and layout against schematic. Its"
    " performance was not measured again, and Build & verify still uses the bare layout."
)


def rules(path):
    """Design-rule messages in a Magic violation list, with how often each occurs."""
    try:
        rows = path.read_text().splitlines()
    except OSError:
        return None
    return dict(Counter(row.split("\t")[0] for row in rows))


def capacitance(path):
    """The sum of the extracted capacitors in femtofarads."""
    scale = {"a": 1e-3, "f": 1.0, "p": 1e3}
    try:
        found = re.findall(
            r"^C\d+ \S+ \S+ ([\d.eE+-]+)([afp])F?$", path.read_text(), re.M
        )
    except OSError:
        return None
    return round(sum(float(v) * scale[unit] for v, unit in found), 3) if found else None


def matched(out, name):
    """Whether Netgen found the layout and the schematic to be the same circuit."""
    try:
        log = (out / "lvs.log").read_text()
        last = json.loads((out / "lvs.json").read_text())[-1]
    except (OSError, ValueError, IndexError):
        return False
    return (
        last.get("name") == [name, name]
        and last.get("badnets") == []
        and last.get("badelements") == []
        and not last.get("properties")
        and "Final result: Circuits match uniquely." in log
        and "Cell pin lists are equivalent." in log
    )


def supported(task):
    """Whether a task has a layout generator this step can ring."""
    name, folder = task["name"], Path(task["dir"])
    needed = ("eval/layout.py", "eval/extract.tcl", f"design/{name}.spice")
    return all((folder / part).is_file() for part in needed)


def run(task, *, timeout=900, started=None):
    """Add guard rings to a task's layout and check the result."""
    from harness import cli, die

    if isinstance(task, str):
        task = cli.load_task(task)
    name = task["name"]
    if not supported(task):
        raise ValueError(
            f"{name} has no layout generator to ring. Today the OTA task has one: chip ring ota"
        )
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out = cli.RUNS / name / f"ring-{run_id}"
    out.mkdir(parents=True)
    if started:
        started(out)
    shutil.copy(Path(__file__), out / "ring.py")
    start = time.monotonic()
    error = die.container(
        task, out, f"chip-ring-{run_id}", FLOW.replace("{name}", name), timeout
    )
    try:
        found = json.loads((out / "plan.json").read_text())
    except (OSError, ValueError):
        found = {}
    bare, ringed = rules(out / "bare-violations.tsv"), rules(out / "violations.tsv")
    complete = "No errors found." in (
        (out / "magic.log").read_text(errors="replace")
        if (out / "magic.log").is_file()
        else ""
    )
    same = matched(out, name)
    result = {
        "task": name,
        "run_id": run_id,
        "process": "sky130A",
        "folder": str(out),
        "log": str(out / "log.txt"),
        "duration_s": round(time.monotonic() - start, 1),
        "rings": found.get("rings", []),
        "size_um_before": found.get("size_um_before"),
        "size_um": found.get("size_um"),
        "rules_before": bare,
        "rules": ringed if found else None,
        "capacitance_ff_before": capacitance(out / "bare-extracted.spice"),
        "capacitance_ff": capacitance(out / "extracted.spice") if found else None,
        "lvs_match": bool(found) and same,
    }
    result["passed"] = (
        error is None and bool(found) and ringed == {} and complete and same
    )
    if (out / f"{name}.gds").is_file() and found:
        result["gds"] = str(out / f"{name}.gds")
        result["gds_sha256"] = die.digest(out / f"{name}.gds")
    if (out / "ring.png").is_file():
        result["render"] = str(out / "ring.png")
    if error and not found:
        tail = (out / "log.txt").read_text(errors="replace").strip().splitlines()
        result["error"] = tail[-1] if tail else error
    elif error:
        result["error"] = error
    (out / "ring.py").unlink(missing_ok=True)
    (out / "ring.json").write_text(json.dumps(result, indent=1))
    return result


def _count(found):
    return "not checked" if found is None else str(sum(found.values()))


def _number(value):
    return "not read" if value is None else f"{value:.1f}"


def report(result):
    lines = [f"{result['task']} on {result['process']}, guard rings"]
    for ring in result["rings"]:
        x1, y1, x2, y2 = ring["box_um"]
        lines.append(
            f"Ring around the {ring['around']} devices: {x2 - x1:g} um by {y2 - y1:g} um,"
            f" {ring['contacts']} contacts, tied to {ring['net']} in {ring['straps']} places"
        )
    if not result["rings"]:
        return lines
    before, after = result["size_um_before"], result["size_um"]
    rows = [
        ("", "BARE", "RINGED"),
        ("Size, um", f"{before[0]:g} x {before[1]:g}", f"{after[0]:g} x {after[1]:g}"),
        (
            "Design rule violations",
            _count(result["rules_before"]),
            _count(result["rules"]),
        ),
        (
            "Extracted capacitance, fF",
            _number(result["capacitance_ff_before"]),
            _number(result["capacitance_ff"]),
        ),
        ("Layout against schematic", "", "match" if result["lvs_match"] else "FAIL"),
    ]
    from harness import i18n

    rows = i18n.cells(rows)
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines += [""] + [
        "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows
    ]
    for title, found in (
        ("The bare layout breaks", result["rules_before"]),
        ("The ringed layout breaks", result["rules"]),
    ):
        if found:
            lines += ["", title + ":"] + [
                f"  {n} x {rule}" for rule, n in found.items()
            ]
    return lines


def cmd_ring(args):
    result = run(args.task)
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        print("\n".join(report(result)))
        print()
        if "error" in result:
            print(f"The ring step did not finish: {result['error']}")
        elif result["passed"]:
            print(f"Rings pass [{result['duration_s']}s]")
            print(ADVICE)
        else:
            print(f"Rings FAIL [{result['duration_s']}s]")
        if "render" in result:
            print(f"image: {result['render']}")
        print(f"folder: {result['folder']}")
    sys.exit(0 if result["passed"] else 1)


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except ValueError as error:
        sys.exit(str(error))
