"""Generate and evaluate a four-channel TE demultiplexer and two loss references."""

import csv
from itertools import product
import json
import subprocess
import tomllib
from pathlib import Path

TARGETS = (1542.5, 1547.5, 1552.5, 1557.5)
OUTPUTS = ("ch1", "ch2", "ch3", "ch4")
STAGES = ("root", "upper", "lower")
TASK = Path("/task")


def design(data):
    if not isinstance(data, dict) or set(data) != {s + "_um" for s in STAGES}:
        raise ValueError("Provide root_um, upper_um and lower_um only")
    for s in STAGES:
        x = data[s + "_um"]
        lo, hi = (40, 70) if s == "root" else (18, 38)
        if (
            type(x) not in (int, float)
            or not lo <= x <= hi
            or abs(x * 500 - round(x * 500)) > 1e-7
        ):
            raise ValueError(f"{s} imbalance requires {lo}–{hi} µm on a 2 nm grid")
    return [data[s + "_um"] for s in STAGES]


def save(name, data):
    Path(name).write_text(json.dumps(data, allow_nan=False, indent=2))


def layout(gf, deltas):
    c = gf.Component("WDM4")

    def add(name, component):
        return c.add_ref(gf.get_component(component), name=name)

    def link(name, part, port):
        ref = add(name, part)
        ref.connect("o1", port)
        return ref

    def straight(name, length, port):
        return link(name, gf.components.straight(length=length), port).ports["o2"]

    def fan(name, dx, dy, port):
        return link(name, gf.components.bend_s(size=(dx, dy)), port).ports["o2"]

    def turn(name, sign, port):
        bend = add(name, gf.components.bend_euler(radius=10))
        bend.connect("o1", port, mirror=sign < 0)
        return bend.ports["o2"]

    def source(name, y):
        r = add(name, "ebeam_gc_te1550")
        r.dmovey(y)
        return r.ports["o1"]

    def receiver(name, port):
        link(name, "ebeam_gc_te1550", port)

    def stage(name, port, delta):
        y = link(name + "_split", "ebeam_y_1550", port)
        ends = []
        for side, sign, p, extra in [("u", 1, "o2", 0), ("l", -1, "o3", delta / 2)]:
            k = name + "_" + side
            a = turn(k + "1", sign, y.ports[p])
            a = straight(k + "2", 9 + extra, a)
            a = turn(k + "3", -sign, a)
            a = straight(k + "4", 50, a)
            a = turn(k + "5", -sign, a)
            a = straight(k + "6", 10.75 + extra, a)
            ends.append(turn(k + "7", sign, a))
        m = add(name + "_mmi", "mmi2x2")
        m.connect("o2", ends[0])
        if m.ports["o1"].center != ends[1].center:
            raise ValueError("Arm did not reach its combiner")
        return m.ports["o3"], m.ports["o4"]

    branches = stage("root", straight("entry", 55, source("input", 0)), deltas[0])
    for i, branch in enumerate(branches):
        name = STAGES[i + 1]
        entry = fan(name + "_feed", 148, 126 if i == 0 else -126, branch)
        exits = stage(name, entry, deltas[i + 1])
        for j, port in enumerate(exits):
            ch = OUTPUTS[i + 2 * j]
            route = fan(ch + "_route", 132, 62.5 if j == 0 else -62.5, port)
            receiver(ch, straight(ch + "_exit", 40, route))
    # Each fiber array has 127 µm pitch. Leave alternate sites empty on the input side.
    span = c.insts["ch1"].ports["o1"].center[0]
    a = fan("ref_fan", 150, 63.5, source("ref_in", 254))
    receiver("ref_out", straight("ref_thru", span - 150, a))
    b = fan("long_fan", 150, -23.5, source("long_in", -254))
    b = straight("long_a", 480, b)
    for i, sign in enumerate((-1, 1)):
        b = turn(f"return{i}a", sign, b)
        b = turn(f"return{i}b", sign, b)
        if i == 0:
            b = straight("long_b", 440, b)
    receiver("long_out", straight("long_c", span - 190, b))
    return c


def circuit(raw, deltas):
    """Match every physical port and trace the 15 routes between device ports."""
    parts, ports, links = {}, {}, {}
    for name, obj in raw["instances"].items():
        kind = obj["component"]
        settings = {}
        if kind == "ebeam_gc_te1550":
            # PDK GDS exposes the waveguide pin. The second model port faces the fiber.
            kind = "gc_te1550"
            ports[name] = name + ",o2"
        elif kind in ("straight", "bend_s", "bend_euler"):
            settings["length"] = obj["info"]["length"]
        elif kind not in ("mmi2x2", "ebeam_y_1550"):
            raise ValueError("Unexpected device")
        parts[name] = dict(component=kind, settings=settings)
    for edge in raw["nets"]:
        a, b = edge["p1"], edge["p2"]
        if a == b or a in links or b in links:
            raise ValueError("Duplicate optical connection")
        links[a] = b
        links[b] = a
    if set(ports) != {"input", *OUTPUTS, "ref_in", "ref_out", "long_in", "long_out"}:
        raise ValueError("Unexpected fiber ports")
    used = set()

    def trace(src, dst):
        node = src
        total = 0
        while node in links and node not in used:
            peer = links[node]
            used.update([node, peer])
            if peer == dst:
                return round(total, 6)
            key, pin = peer.split(",")
            if pin not in ("o1", "o2") or "length" not in parts[key]["settings"]:
                break
            total += parts[key]["settings"]["length"]
            node = key + (",o1" if pin == "o2" else ",o2")
        raise ValueError(f"Broken route from {src} to {dst}")

    trace("input,o1", "root_split,o1")
    trace("root_mmi,o3", "upper_split,o1")
    trace("root_mmi,o4", "lower_split,o1")
    for stage, delta in zip(STAGES, deltas):
        upper = trace(stage + "_split,o2", stage + "_mmi,o2")
        lower = trace(stage + "_split,o3", stage + "_mmi,o1")
        if abs(lower - upper - delta) > 1e-6:
            raise ValueError("Incorrect routed arm lengths")
    for i, name in enumerate(OUTPUTS):
        trace(
            ("upper" if i % 2 == 0 else "lower") + "_mmi," + ("o3" if i < 2 else "o4"),
            name + ",o1",
        )
    refs = {s: trace(s + "_in,o1", s + "_out,o1") for s in ("ref", "long")}
    if used != set(links) or len(used) != 156 or len(parts) != 78:
        raise ValueError("Unaccounted ports or devices")
    return dict(
        instances=parts,
        connections={e["p1"]: e["p2"] for e in raw["nets"]},
        ports=ports,
    ), refs


def simulate(net):
    import numpy as np
    import sax
    import ubcpdk

    models = {
        v["component"]: ubcpdk.PDK.models[v["component"]]
        for v in net["instances"].values()
    }
    model, _ = sax.circuit(net, models=models)

    def evaluate(nm, errors):
        params = {
            s + "_l4": {
                "length": net["instances"][s + "_l4"]["settings"]["length"] + e / 1000
            }
            for s, e in zip(STAGES, errors)
        }
        response = model(wl=nm / 1000, **params)
        power = np.array([np.abs(response[name, "input"]) ** 2 for name in OUTPUTS])
        coupling = (
            np.abs(np.asarray(models["gc_te1550"](wl=nm / 1000)["o2", "o1"])) ** 4
        )
        chip = power / coupling
        if not np.isfinite(chip).all() or np.max(chip.sum(axis=0)) > 1.00001:
            raise ValueError("Non-passive or invalid transfer matrix")

        def db(v):
            return 10 * np.log10(np.maximum(v, 1e-15))

        refs = [
            db(np.abs(np.asarray(response[s + "_out", s + "_in"])) ** 2)
            for s in ("ref", "long")
        ]
        return db(chip), db(power), refs

    nm = np.linspace(1540, 1560, 401)
    nominal, fiber, refs = evaluate(nm, (0, 0, 0))
    with open("spectrum.csv", "w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "nm",
                *[n + "_chip_db" for n in OUTPUTS],
                *[n + "_fiber_db" for n in OUTPUTS],
                "ref_db",
                "long_db",
            ]
        )
        writer.writerows(zip(nm, *nominal, *fiber, *refs))
    channels = []
    for i, target in enumerate(TARGETS):
        j = np.searchsorted(nm, target)
        channels.append(
            dict(
                port=OUTPUTS[i],
                nm=target,
                outputs_db=nominal[:, j].round(5).tolist(),
                chip_loss_db=float(-nominal[i, j]),
                fiber_loss_db=float(-fiber[i, j]),
                ref_db=float(refs[0][j]),
                long_db=float(refs[1][j]),
            )
        )
    with open("corners.csv", "w") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "root_error_nm",
                "upper_error_nm",
                "lower_error_nm",
                "input_nm",
                "port",
                "chip_loss_db",
                "fiber_loss_db",
                "isolation_db",
            ]
        )
        waves = (np.array(TARGETS)[:, None] + np.array([-0.1, 0, 0.1])).ravel()
        # SAX normalizes the MMI envelope to the maximum over its input grid.
        # Always include 1550 nm, including when scoring off-centre samples.
        indices = np.searchsorted(nm, waves)
        if not np.allclose(nm[indices], waves, atol=1e-9, rtol=0):
            raise ValueError("Corner wavelength is missing from spectrum")
        for errors in [(0, 0, 0), *product((-10, 10), repeat=3)]:
            chip, fib, _ = evaluate(nm, errors)
            chip, fib = chip[:, indices], fib[:, indices]
            for j, wave in enumerate(waves):
                i = j // 3
                iso = float(chip[i, j] - np.max(np.delete(chip[:, j], i)))
                loss = float(-chip[i, j])
                external = float(-fib[i, j])
                writer.writerow([*errors, wave, OUTPUTS[i], loss, external, iso])
                ch = channels[i]
                ch["isolation_db"] = min(ch.get("isolation_db", iso), iso)
                ch["max_loss_db"] = max(ch.get("max_loss_db", loss), loss)
                ch["max_fiber_loss_db"] = max(
                    ch.get("max_fiber_loss_db", external), external
                )
    return dict(
        channels=channels,
        isolation_db=min(ch["isolation_db"] for ch in channels),
        insertion_loss_db=max(ch["max_loss_db"] for ch in channels),
        fiber_loss_db=max(ch["max_fiber_loss_db"] for ch in channels),
        spectrum=dict(
            nm=nm.round(3).tolist(),
            outputs_db=nominal.round(4).tolist(),
            fiber_db=fiber.round(4).tolist(),
        ),
    )


def mask(c, raw, kdb):
    # The outline and labels are documentation layers. Crosses are silicon features.
    frame = (-75, -370, 825, 370)
    x0, y0, x1, y1 = frame

    def rect(layer, x, y, w, h):
        c.add_polygon([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], layer=layer)

    for x in (x0, x1 - 1):
        rect((900, 0), x, y0, 1, y1 - y0)
    for y in (y0, y1 - 1):
        rect((900, 0), x0, y, x1 - x0, 1)
    for x in (-52, 802):
        for y in (-348, 348):
            rect((1, 0), x - 9, y - 1, 18, 2)
            rect((1, 0), x - 1, y - 9, 2, 18)
    ports = {}
    for name, obj in raw["instances"].items():
        if obj["component"] != "ebeam_gc_te1550":
            continue
        p = raw["placements"][name]
        ports[name] = dict(x=p["x"], y=p["y"], rotation=p["rotation"])
        c.add_label(name.upper(), position=(p["x"], p["y"] + 19), layer=(901, 0))
    c.add_label("WDM4 TE", position=(340, 342), layer=(901, 0))
    c.write_gds("wdm4.gds")
    lib = kdb.Layout()
    lib.read("wdm4.gds")
    top = lib.top_cell()
    if top.name != "WDM4" or lib.dbu != 0.001:
        raise ValueError("Unexpected mask or database grid")

    def region(layer):
        return kdb.Region(top.begin_shapes_rec(lib.layer(*layer)))

    core = region((1, 0)).merged()
    box = top.dbbox()
    if (box.left, box.bottom, box.right, box.top) != frame or core.bbox().enlarged(
        10000
    ).inside(top.bbox()) is False:
        raise ValueError("Die outline or edge clearance failed")
    # Group connected waveguide islands by the grating pins touched in the actual GDS.
    # Detached grating teeth and fiducials have no external port.
    groups = []
    for poly in core.each():
        if poly.bbox().width() < 100000:
            continue
        touched = sorted(
            n
            for n, p in ports.items()
            if poly.inside(kdb.Point(round(p["x"] * 1000), round(p["y"] * 1000)))
        )
        groups.append((touched, poly.holes()))
    expected = [
        (sorted(["input", *OUTPUTS]), 3),
        (["ref_in", "ref_out"], 0),
        (["long_in", "long_out"], 0),
    ]
    if sorted(groups) != sorted(expected):
        raise ValueError("Mask has an open, short or incorrect loop count")
    save(
        "ports.json",
        dict(
            units="um",
            origin="Waveguide pin of the input grating",
            pitch_um=127,
            targets_nm=dict(zip(OUTPUTS, TARGETS)),
            grating_pins=ports,
            die_um=frame,
        ),
    )

    def polygons(layer):
        return [
            [v / 1000 for p in shape.each_point_hull() for v in (p.x, p.y)]
            for shape in region(layer).each()
        ]

    def bounds(r):
        b = r.dbbox()
        return [r.name, b.left, b.bottom, b.right, b.top]

    save(
        "geometry.json",
        dict(
            bounds=frame,
            components=[bounds(r) for r in c.insts],
            markers=[],
            ports=ports,
            layers=dict(
                Waveguide=polygons((1, 0)),
                Outline=polygons((900, 0)),
                PinRec=polygons((1, 10)),
                DevRec=polygons((68, 0)),
            ),
        ),
    )
    return dict(
        width_mm=box.width() / 1000,
        height_mm=box.height() / 1000,
        footprint_mm2=box.area() / 1e6,
        min_bend_radius_um=min(
            v["info"]["min_bend_radius"]
            for v in raw["instances"].values()
            if v["component"].startswith("bend_")
        ),
        layout_connected=1,
        gratings=len(ports),
        instances=len(raw["instances"]),
        connections=len(raw["nets"]),
    )


def main():
    deltas = design(json.loads((TASK / "design/wdm4.json").read_text()))
    import gdsfactory as gf
    import klayout.db as kdb
    import ubcpdk

    ubcpdk.PDK.activate()
    c = layout(gf, deltas)
    raw = c.get_netlist(on_dangling_port="error")
    net, refs = circuit(raw, deltas)
    result = mask(c, raw, kdb)
    save("layout_netlist.json", raw)
    save("netlist.json", net)
    result.update(
        simulate(net), paths_um=dict(zip(STAGES, deltas)), reference_lengths_um=refs
    )
    config = tomllib.loads((TASK / "task.toml").read_text())
    if config.get("implementation", {}).get("fields"):
        import propagation

        lib = kdb.Layout()
        lib.read("wdm4.gds")
        save("optics.json", propagation.masks(c, lib, kdb, TARGETS))
        save("routing.json", propagation.routes(c, net, result["spectrum"]))
        subprocess.run(["/usr/bin/python3", "-u", "/task/eval/fields.py"], check=True)
        result["fields_checked"] = 1
    save("metrics.json", result)


if __name__ == "__main__":
    main()
