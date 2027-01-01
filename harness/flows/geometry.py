"""Read top-level GDS routing, instance extents and DRC markers in micrometres."""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import gdstk

NAMES = {
    "65/20": "Diffusion",
    "65/44": "Tap",
    "64/20": "N-well",
    "66/20": "Poly",
    "67/20": "LI",
    "68/20": "M1",
    "69/20": "M2",
    "70/20": "M3",
    "71/20": "M4",
    "72/20": "M5",
    "66/44": "Licon",
    "67/44": "Mcon",
    "68/44": "Via 1",
    "69/44": "Via 2",
    "70/44": "Via 3",
    "71/44": "Via 4",
}


def coords(points):
    return [round(float(c), 4) for pair in points for c in pair]


def markers():
    tsv = Path("violations.tsv")
    if tsv.exists():
        for line in tsv.read_text().splitlines():
            why, box = line.rsplit("\t", 1)
            yield [why, *[float(v) / 200 for v in box.split()]]
    for report in Path("runs/full").glob("*-drc/reports/*.lyrdb"):
        for item in ET.parse(report).iter("item"):
            for value in item.iter("value"):
                pts = re.findall(r"(-?[\d.]+),\s*(-?[\d.]+)", value.text or "")
                if pts:
                    x, y = zip(*((float(a), float(b)) for a, b in pts))
                    yield [item.findtext("category"), min(x), min(y), max(x), max(y)]


def main(name):
    file = "ota.gds" if name == "ota" else f"runs/full/final/gds/{name}.gds"
    cell = next(
        c for c in gdstk.read_gds(file, unit=1e-6).top_level() if c.name == name
    )
    layers = {}
    for poly in cell.get_polygons(depth=0):
        label = f"{poly.layer}/{poly.datatype}"
        layers.setdefault(NAMES.get(label, label), []).append(coords(poly.points))
    components = [
        [r.cell_name, *coords(r.bounding_box())]
        for r in cell.references
        if r.bounding_box()
    ]
    if name == "ota":
        components = json.loads(Path("devices.json").read_text())
    obj = dict(
        bounds=coords(cell.bounding_box()),
        layers=layers,
        components=components,
        markers=list(markers()),
    )
    Path("geometry.json").write_text(
        json.dumps(obj, separators=(",", ":"), allow_nan=False)
    )


if __name__ == "__main__":
    main(sys.argv[1])
