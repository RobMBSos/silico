"""Match a guided-wave routing animation to the verified compact-model response."""


def masks(c, lib, kdb, targets):
    result = {"nm": targets, "width_um": float(c.insts["entry"].ports["o1"].width)}
    for key in ("split", "mmi"):
        cell = c.insts["root_" + key].cell
        region = kdb.Region(
            lib.cell(cell.name).begin_shapes_rec(lib.layer(1, 0))
        ).merged()
        if region.count() != 1:
            raise ValueError("Expected one connected core for " + key)
        ports = {p.name: [*map(float, p.center), float(p.width)] for p in cell.ports}
        mid = (
            max(v[0] for v in ports.values()) + min(v[0] for v in ports.values())
        ) / 2
        for p in ports.values():
            p[0] = round(p[0] - mid, 5)
        outline = [
            [round(p.x * lib.dbu - mid, 5), round(p.y * lib.dbu, 5)]
            for p in next(region.each()).each_point_hull()
        ]
        result[key] = {"ports": ports, "outline": outline}
    return result


def routes(c, net, spectrum):
    """Cascade reflectionless PDK blocks and check every port against the full SAX solve."""
    import numpy as np
    import ubcpdk

    wl = np.asarray(spectrum["nm"]) / 1000
    paths = []
    stages = {}

    def scattering(name):
        part = net["instances"][name]
        return ubcpdk.PDK.models[part["component"]](wl=wl, **part["settings"])

    def port(name, key):
        return [round(float(x), 5) for x in c.insts[name].ports[key].center]

    def db(amplitude):
        return (20 * np.log10(np.maximum(np.abs(amplitude), 1e-7))).round(6).tolist()

    def route(names, start):
        a = start
        for name in names:
            part = net["instances"][name]
            a = a * scattering(name)["o2", "o1"]
            paths.append(
                dict(
                    name=name,
                    kind=part["component"],
                    p=port(name, "o1"),
                    q=port(name, "o2"),
                    db=db(a),
                )
            )
        return a

    def stage(name, amplitude):
        split = name + "_split"
        mmi = name + "_mmi"
        y = scattering(split)
        m = scattering(mmi)
        a, b = [
            route([f"{name}_{side}{i}" for i in range(1, 8)], amplitude * y[pin, "o1"])
            for side, pin in (("u", "o2"), ("l", "o3"))
        ]
        outputs = [a * m[pin, "o2"] + b * m[pin, "o1"] for pin in ("o3", "o4")]
        stages[name] = dict(
            split=[port(split, p) for p in ("o1", "o2", "o3")],
            mmi=[port(mmi, p) for p in ("o2", "o1", "o3", "o4")],
            relative_phase_rad=np.angle(b / a).round(7).tolist(),
            out_db=[db(v) for v in outputs],
        )
        return outputs

    first = stage("root", route(["entry"], np.ones_like(wl)))
    for i, branch in enumerate(("upper", "lower")):
        pair = stage(branch, route([branch + "_feed"], first[i]))
        for side, signal in enumerate(pair):
            index = i + 2 * side
            key = f"ch{index + 1}"
            output = route([key + "_route", key + "_exit"], signal)
            expected = spectrum["outputs_db"][index]
            if not np.allclose(db(output), expected, rtol=0, atol=0.0001):
                raise ValueError(f"{key} path amplitudes disagree with SAX")
    return {"paths": paths, "stages": stages}
