"""Fixed-topology SKY130 OTA. Dimensions are microns. Routing uses M1 drops and M2 buses."""

import json
import re
from pathlib import Path

PINS = "vinp vinn vout vdd vss ibias".split()
# D G S B
DEVICES = {
    "xmb": "ibias ibias vss vss",
    "xmt": "tail ibias vss vss",
    "xm1": "n1 vinp tail vss",
    "xm2": "vout vinn tail vss",
    "xm3": "n1 n1 vdd vdd",
    "xm4": "vout n1 vdd vdd",
}


def sizes(text):
    lines = [
        " ".join(s.lower().split())
        for s in text.splitlines()
        if s.strip() and not s.lstrip().startswith("*")
    ]
    error = ValueError(
        "Layout requires the bundled OTA connectivity, paired W/L and 5 nm grid"
    )
    if (
        len(lines) != 8
        or lines[0] != ".subckt ota " + " ".join(PINS)
        or lines[-1] != ".ends ota"
    ):
        raise error
    values = {}
    for s in lines[1:-1]:
        name = s.split()[0]
        if name not in DEVICES or name in values:
            raise error
        mos = "p" if name in ("xm3", "xm4") else "n"
        prefix = f"{name} {DEVICES[name]} sky130_fd_pr__{mos}fet_01v8 "
        match = re.fullmatch(re.escape(prefix) + r"w=([0-9.]+) l=([0-9.]+)", s)
        if not match:
            raise error
        w, l = map(float, match.groups())
        if not (
            1 <= w <= 48
            and 0.5 <= l <= 2
            and all(abs(v * 200 - round(v * 200)) < 1e-6 for v in (w, l))
        ):
            raise error
        values[name] = w, l
    if values["xm1"] != values["xm2"] or values["xm3"] != values["xm4"]:
        raise error
    return values


def draw(text):
    import gdstk

    dims = sizes(text)
    lib = gdstk.Library()
    cell = lib.new_cell("ota")
    layers = dict(
        diff=(65, 20),
        tap=(65, 44),
        nwell=(64, 20),
        poly=(66, 20),
        ns=(93, 44),
        ps=(94, 20),
        npc=(95, 20),
        licon=(66, 44),
        li=(67, 20),
        mcon=(67, 44),
        m1=(68, 20),
        via=(68, 44),
        m2=(69, 20),
        pin=(69, 16),
    )

    def box(layer, x1, y1, x2, y2):
        a, b = layers[layer]
        cell.add(gdstk.rectangle((x1, y1), (x2, y2), layer=a, datatype=b))

    def square(layer, x, y, r):
        box(layer, x - r, y - r, x + r, y + r)

    buses = {pin: 1 + i * 1.1 for i, pin in enumerate(PINS + ["n1", "tail"])}
    for net, y in buses.items():
        box("m2", 1, y - 0.25, 39, y + 0.25)
        if net in PINS:
            box("pin", 1, y - 0.25, 1.6, y + 0.25)
            cell.add(gdstk.Label(net, (1.3, y), layer=69, texttype=5))

    def connect(x, y, net, high=None):
        bottom = buses[net]
        box("m1", x - 0.2, bottom - 0.2, x + 0.2, (high or y) + 0.2)
        square("via", x, bottom, 0.075)
        box("li", x - 0.18, y - 0.18, x + 0.18, (high or y) + 0.18)
        for i in range(1 + round(((high or y) - y) / 0.5)):
            yy = y + i * 0.5
            if yy <= (high or y) + 1e-6:
                square("licon", x, yy, 0.085)
                square("mcon", x, yy, 0.085)

    devices = []
    y = 11.0
    for name, x, side in [
        ("xmb", 4, 1),
        ("xmt", 9, 1),
        ("xm1", 16, 1),
        ("xm2", 24, -1),
        ("xm3", 30, 1),
        ("xm4", 35, -1),
    ]:
        w, l = dims[name]
        d, g, s, b = DEVICES[name].split()
        half = l / 2
        devices.append(
            [
                f"{name.upper()} · W {w:g} × L {l:g} µm",
                x - half - 0.8,
                y,
                x + half + 0.8,
                y + w,
            ]
        )
        box("diff", x - half - 0.8, y, x + half + 0.8, y + w)
        box(
            "ps" if b == "vdd" else "ns",
            x - half - 1,
            y - 0.2,
            x + half + 1,
            y + w + 0.2,
        )
        box("poly", x - half, y - 1, x + half, y + w + 0.25)
        square("npc", x, y - 0.68, 0.27)
        connect(x, y - 0.68, g)
        connect(x - side * (half + 0.44), y + 0.32, d, y + w - 0.32)
        connect(x + side * (half + 0.44), y + 0.32, s, y + w - 0.32)
    top = y + dims["xm3"][0]
    box("nwell", 27.5, y - 1.6, 39.6, top + 1.0)
    for x, body, implant in [
        (1.2, "vss", "ps"),
        (20, "vss", "ps"),
        (38.5, "vdd", "ns"),
    ]:
        reach = dims["xm1"][0] if x == 20 else 1
        box("tap", x - 0.4, y, x + 0.4, y + reach)
        box(implant, x - 0.6, y - 0.2, x + 0.6, y + reach + 0.2)
        connect(x, y + 0.5, body, y + reach - 0.5)
    Path("devices.json").write_text(json.dumps(devices))
    lib.write_gds("ota.gds")
    bounds = cell.bounding_box()
    w, h = [round(b - a, 5) for a, b in zip(*bounds)]
    return dict(width_mm=w / 1000, height_mm=h / 1000, footprint_mm2=w * h / 1e6)


if __name__ == "__main__":
    text = Path("ota.spice").read_text()
    Path("bounds.json").write_text(json.dumps(draw(text)))


def verify(folder):
    import subprocess

    subprocess.run(["bash", "/task/eval/physical.sh"], cwd=folder, check=True)
    violations = (folder / "violations.tsv").read_text().splitlines()
    if violations or "No errors found." not in (folder / "magic.log").read_text():
        raise ValueError(
            f"Magic DRC incomplete or failed ({len(violations)} rectangles)"
        )
    lvs = (folder / "lvs.log").read_text()
    report = json.loads((folder / "lvs.json").read_text())[-1]
    if (
        report.get("name") != ["ota", "ota"]
        or report.get("badnets") != []
        or report.get("badelements") != []
        or report.get("properties")
        or "Final result: Circuits match uniquely." not in lvs
        or "Cell pin lists are equivalent." not in lvs
    ):
        raise ValueError("Netgen LVS failed")
    spice = (folder / "extracted.spice").read_text()
    caps = len(re.findall(r"^C\d+ ", spice, re.M))
    if not caps or ".subckt ota " + " ".join(PINS) + "\n" not in spice:
        raise ValueError("Extracted capacitance or OTA pin order missing")
    return dict(
        **json.loads((folder / "bounds.json").read_text()),
        drc_errors=0,
        lvs_errors=0,
        parasitic_caps=caps,
    )
