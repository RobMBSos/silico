"""Generate a SiEPIC MZI, re-read its mask, and simulate its actual netlist."""

import csv
import json
import math
from pathlib import Path
import subprocess
import tomllib

TASK = Path("/task")


def design(data):
    if not isinstance(data, dict) or set(data) != {"imbalance_um", "straight_um"}:
        raise ValueError("Provide only imbalance_um and straight_um")
    for key, lo, hi, grid in [
        ("imbalance_um", 2, 80, 500),
        ("straight_um", 10, 300, 1000),
    ]:
        v = data[key]
        if (
            type(v) not in (int, float)
            or not lo <= v <= hi
            or abs(v * grid - round(v * grid)) > 1e-7
        ):
            raise ValueError(f"{key} must be {lo}–{hi} µm on a {1000 / grid:g} nm grid")
    return data["imbalance_um"], data["straight_um"]


def save(name, value):
    Path(name).write_text(json.dumps(value, indent=2, allow_nan=False))


def mask(c, kdb):
    c.write_gds("mzi.gds")
    lib = kdb.Layout()
    lib.read("mzi.gds")
    top = lib.top_cell()
    if top.name != c.name or not math.isclose(lib.dbu, 0.001):
        raise ValueError("Unexpected GDS top or grid")

    def region(cell, layer):
        return kdb.Region(cell.begin_shapes_rec(lib.layer(*layer))).merged()

    wg = region(top, (1, 0))
    if wg.count() != 1 or next(wg.each()).holes() != 1:
        raise ValueError(
            "Expected one continuous waveguide with one interferometer loop"
        )

    def coords(shape):
        return [
            round(v * lib.dbu, 4) for p in shape.each_point_hull() for v in (p.x, p.y)
        ]

    def polygons(cell, layer):
        return [
            coords(p)
            for p in kdb.Region(cell.begin_shapes_rec(lib.layer(*layer))).each()
        ]

    def bounds(rect):
        return [rect.left, rect.bottom, rect.right, rect.top]

    components = [
        [r.name + " · " + r.cell.name.split("_")[0], *bounds(r.dbbox())]
        for r in c.insts
    ]
    box = top.dbbox()
    save(
        "geometry.json",
        dict(
            bounds=bounds(box),
            components=components,
            markers=[],
            layers={
                "Waveguide": polygons(top, (1, 0)),
                "PinRec": polygons(top, (1, 10)),
                "DevRec": polygons(top, (68, 0)),
            },
        ),
    )
    splitter = next(r.cell for r in c.insts if r.name == "cp1")
    split = region(lib.cell(splitter.name), (1, 0))
    if split.count() != 1:
        raise ValueError("Disconnected splitter")
    save(
        "splitter.json",
        dict(
            outline=coords(next(split.each())),
            ports={p.name: [*p.center, p.width] for p in splitter.ports},
        ),
    )
    return dict(
        width_mm=box.width() / 1000,
        height_mm=box.height() / 1000,
        footprint_mm2=box.area() / 1e6,
    )


def circuit(net, delta):
    from collections import Counter

    instances = net["instances"]
    kind = Counter(v["component"] for v in instances.values())
    if kind != {"straight": 6, "bend_euler": 8, "ebeam_y_1550": 2} or net["ports"] != {
        "o1": "cp1,o1",
        "o2": "cp2,o1",
    }:
        raise ValueError("Unexpected optical topology")
    endpoints = [p for edge in net["nets"] for p in (edge["p1"], edge["p2"])] + list(
        net["ports"].values()
    )
    expected = {
        f"{k},o{i}"
        for k, v in instances.items()
        for i in range(1, 4 if v["component"] == "ebeam_y_1550" else 3)
    }
    if set(endpoints) != expected or len(endpoints) != len(expected):
        raise ValueError("Unconnected or duplicated optical port")
    links = {i["p1"]: i["p2"] for i in net["nets"]}
    paired = links | {b: a for a, b in links.items()}
    parts = {}
    for k, item in instances.items():
        name = item["component"]
        settings = {} if name == "ebeam_y_1550" else {"length": item["info"]["length"]}
        parts[k] = dict(component=name, settings=settings)
    used = set()

    def arm(port):
        length = 0
        node = paired["cp1," + port]
        while not node.startswith("cp2,"):
            key, pin = node.split(",")
            if key in used or key.startswith("cp"):
                raise ValueError("Unexpected optical cycle")
            used.add(key)
            length += parts[key]["settings"]["length"]
            node = paired[key + (",o2" if pin == "o1" else ",o1")]
        return length

    a, b = arm("o2"), arm("o3")
    if len(used) != 14 or abs(b - a - delta) > 1e-6:
        raise ValueError("Routed lengths do not match the requested imbalance")
    return dict(instances=parts, connections=links, ports=net["ports"]), a, b


def simulate(net, settings):
    import numpy as np
    import sax
    import ubcpdk

    model, _ = sax.circuit(
        net,
        models={
            v["component"]: ubcpdk.PDK.models[v["component"]]
            for v in net["instances"].values()
        },
    )
    target = settings.get("pass_nm", 1550)
    reject = settings.get("stop_nm", 1560)
    tolerance = settings.get("tolerance_nm", 10)
    wl = np.unique(np.append(np.linspace(1500, 1600, 401), [target, reject]))
    curves = {}
    scores = []
    losses = []
    for offset in sorted({-tolerance, 0, tolerance}):
        length = net["instances"]["sxb"]["settings"]["length"] + offset / 1000
        s = model(wl=wl / 1000, sxb={"length": length})
        power = np.abs(np.asarray(s["o2", "o1"])) ** 2
        if (
            power.shape != wl.shape
            or not np.all(np.isfinite(power))
            or np.max(power) > 1.00001
        ):
            raise ValueError("Invalid or non-passive optical response")
        db = 10 * np.log10(np.maximum(power, 1e-12))
        curves[offset] = db
        transmit, stop = db[np.searchsorted(wl, [target, reject])]
        scores.append(float(transmit - stop))
        losses.append(float(-transmit))
    with open("spectrum.csv", "w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ["wavelength_nm", *[f"transmission_db_offset_{v}_nm" for v in curves]]
        )
        writer.writerows(zip(wl, *curves.values()))
    return dict(
        contrast_db=round(min(scores), 5),
        insertion_loss_db=round(max(losses), 5),
        pass_nm=target,
        stop_nm=reject,
        tolerance_nm=tolerance,
        spectrum=dict(nm=wl.tolist(), db=curves[0].round(5).tolist()),
    )


def main():
    delta, straight = design(json.loads((TASK / "design/mzi.json").read_text()))
    import gdsfactory as gf
    import klayout.db as kdb
    import ubcpdk

    ubcpdk.PDK.activate()
    config = tomllib.loads((TASK / "task.toml").read_text())
    c = gf.components.mzi(
        delta_length=delta, length_x=straight, splitter="ebeam_y_1550"
    )
    result = mask(c, kdb)
    raw = c.get_netlist()
    net, a, b = circuit(raw, delta)
    save("netlist.json", net)
    result.update(
        layout_connected=1,
        imbalance_um=delta,
        upper_um=round(a, 4),
        lower_um=round(b, 4),
        min_bend_radius_um=min(
            v["info"]["min_bend_radius"]
            for v in raw["instances"].values()
            if v["component"] == "bend_euler"
        ),
    )
    result.update(simulate(net, config.get("optical", {})))
    if config.get("implementation", {}).get("fdtd"):
        subprocess.run(
            ["/usr/bin/python3", "/task/eval/splitter.py", str(result["pass_nm"])],
            check=True,
        )
        result["splitter"] = json.loads(Path("fdtd.json").read_text())
        result["splitter_checked"] = 1
    save("metrics.json", result)


if __name__ == "__main__":
    main()
