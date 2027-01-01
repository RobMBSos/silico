"""shape.py width space inner_diameter turns out.gds shapes.json, inside the design image.

The kit's own coil, with one port box under each lead. Sizes in um.
"""

import json
import sys

KIT = "/foss/pdks/ihp-sg13g2/libs.tech/klayout/python"
sys.path[:0] = [KIT, KIT + "/pycell4klayout-api/source/python"]
import pya
import sg13g2_pycell_lib  # noqa: F401
from sg13g2_pycell_lib.ihp.utility_functions import inductor_minD

METALS = {(134, 0): "TopMetal2", (133, 0): "TopVia2", (126, 0): "TopMetal1"}
w, s, d, n = *map(float, sys.argv[1:4]), int(sys.argv[4])
if d < inductor_minD(w, s, n, 0.01) - 1e-6:
    raise SystemExit("The kit does not draw a coil this small with these turns")
layout = pya.Layout()
layout.dbu = 0.001
layout.technology_name = "sg13g2"
cell = layout.create_cell("inductor2", "SG13_dev", {"w": f"{w}u", "s": f"{s}u", "d": f"{d}u", "nr_r": n})
if cell is None:
    raise SystemExit("The kit has no coil cell")
top = layout.create_cell("coil")
top.insert(pya.DCellInstArray(cell.cell_index(), pya.DTrans()))
top.flatten(True)
leads = []
for info in layout.layer_infos():
    if (info.layer, info.datatype) in ((134, 2), (126, 2)):
        found = top.shapes(layout.find_layer(info)).each()
        leads += [(round(x.dbbox().left, 3), round(x.dbbox().right, 3), info.layer) for x in found]
leads = sorted(set(leads))
if len(leads) != 2 or leads[0][2] != leads[1][2]:
    raise SystemExit("The kit's coil changed: its two leads are not readable")
for info in layout.layer_infos():
    if (info.layer, info.datatype) not in METALS:
        top.shapes(layout.find_layer(info)).clear()
# The kit draws the leads as paths, which the field solver's reader leaves out.
drawing = {}
for key, name in METALS.items():
    shapes = top.shapes(layout.layer(*key))
    region = pya.Region(shapes)
    region.merge()
    shapes.clear()
    shapes.insert(region)
    drawing[name] = [
        [[p.x / 1000, p.y / 1000] for p in polygon.each_point_hull()] for polygon in region.each()
    ]
for port, (left, right, _) in enumerate(leads, 201):
    top.shapes(layout.layer(port, 0)).insert(pya.DBox(left, -1, right, 1))
# The reference of both ports: a plane under their ends only, away from the coil.
edge = max(60, leads[1][1] + 40)
top.shapes(layout.layer(250, 0)).insert(pya.DBox(-edge, -40, edge, 1))
layout.write(sys.argv[5])
with open(sys.argv[6], "w") as f:
    json.dump({"metal": METALS[leads[0][2], 0], "shapes": drawing}, f)
