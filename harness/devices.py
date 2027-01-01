"""One transistor at a time. Sweep gate bias, size by gm/Id and check the actual fingers."""

import json
import math
import re
from functools import lru_cache
from itertools import pairwise
from typing import NamedTuple

from harness import context, workbench

WIDTH = 5  # µm, one reference finger
STEPS = 400
FIELDS = ("id", "gm", "gds", "cgg", "vth")


class Model(NamedTuple):
    kit: str
    volts: float
    min_l: float
    min_w: float


# Minimum L and finger W in µm from the SKY130 and GF180 bins and SG13G2 cells.
MODELS = {
    "sky130_fd_pr__nfet_01v8": Model("sky130A", 1.8, 0.15, 0.36),
    "sky130_fd_pr__pfet_01v8": Model("sky130A", 1.8, 0.15, 0.42),
    "sky130_fd_pr__nfet_g5v0d10v5": Model("sky130A", 5, 0.5, 0.42),
    "sky130_fd_pr__pfet_g5v0d10v5": Model("sky130A", 5, 0.5, 0.42),
    "sg13_lv_nmos": Model("ihp-sg13g2", 1.2, 0.13, 0.15),
    "sg13_lv_pmos": Model("ihp-sg13g2", 1.2, 0.13, 0.15),
    "sg13_hv_nmos": Model("ihp-sg13g2", 3.3, 0.45, 0.3),
    "sg13_hv_pmos": Model("ihp-sg13g2", 3.3, 0.4, 0.3),
    "nfet_03v3": Model("gf180mcuD", 3.3, 0.28, 0.22),
    "pfet_03v3": Model("gf180mcuD", 3.3, 0.28, 0.22),
    "nfet_05v0": Model("gf180mcuD", 5, 0.6, 0.3),
    "pfet_05v0": Model("gf180mcuD", 5, 0.5, 0.3),
    "nfet_06v0": Model("gf180mcuD", 6, 0.6, 0.3),
    "pfet_06v0": Model("gf180mcuD", 6, 0.5, 0.3),
}


def catalog():
    return [
        {"name": name, "kit": m.kit, "volts": m.volts, "min_l": m.min_l}
        for name, m in MODELS.items()
    ]


def outside(name, low, high, unit):
    return ValueError(f"{name} outside {low:g}–{high:g} {unit}.")


def bounded(value, name, low, high, unit):
    if type(value) not in (int, float, str) or len(str(value)) > 32:
        raise ValueError("Use finite numbers.")
    if not re.fullmatch(
        r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", str(value)
    ):
        raise ValueError("Use finite numbers.")
    number = workbench.number(value)
    if not low <= number <= high:
        raise outside(name, low, high, unit)
    return number


class Bias(NamedTuple):
    model: str
    corner: str
    temp: float
    vds: float
    vsb: float

    @property
    def sign(self):
        return -1 if "pfet" in self.model or "pmos" in self.model else 1

    def part(self, length, width, fingers):
        kit = MODELS[self.model].kit
        u = "" if kit == "sky130A" else "u"
        key = "ng" if kit == "ihp-sg13g2" else "nf"
        return f"{self.model} w={width:.12g}{u} l={length:.12g}{u} {key}={fingers}"

    def simulate(self, parts, gate=0, gates=()):
        kit = MODELS[self.model].kit
        text = [
            f"V1 g 0 {gate:.12g}",
            f"Vd d 0 {self.sign * self.vds:.12g}",
            f"Vb b 0 {-self.sign * self.vsb:.12g}",
            *(f"X{i} d g 0 b {part}" for i, part in enumerate(parts)),
        ]
        result = workbench.run(
            {
                "kit": kit,
                "corner": self.corner,
                "temp": self.temp,
                "text": "\n".join(text),
                "analysis": {"kind": "op"},
            },
            device_fields=FIELDS if gates else (),
            gates=gates,
        )
        if "error" in result:
            if kit == "sky130A" and re.search(
                "modelname|binning|[lw]min|[lw]max", result["log"], re.IGNORECASE
            ):
                raise ValueError("SKY130: L/W unsupported.")
            raise ValueError(result["error"])
        return result["results"][0]


# The widest device, as many groups in parallel, and the manufacturing grid, in µm.
WIDEST, GRID = 20000, 0.005


def settings(req):
    name, corner = req.get("model"), req.get("corner")
    if (
        not isinstance(name, str)
        or name not in MODELS
        or corner not in workbench.CORNERS
    ):
        raise ValueError("Choose a kit and a corner.")
    model = MODELS[name]
    if req.get("kit") != model.kit:
        raise ValueError("Choose a transistor inside the supported sizes.")
    lengths = req.get("lengths")
    if not isinstance(lengths, list) or not 1 <= len(lengths) <= 6:
        raise ValueError("Lengths: 1–6.")
    sky = model.kit == "sky130A"
    limit = 99.99 if sky else 10 if model.kit == "ihp-sg13g2" else 50
    label = "SKY130 bin · L" if sky else "L"
    lengths = tuple(bounded(v, label, model.min_l, limit, "µm") for v in lengths)
    if len(set(lengths)) != len(lengths):
        raise ValueError("Duplicate L.")
    bias = Bias(
        name,
        corner,
        bounded(req.get("temp"), "T", -100, 200, "°C"),
        bounded(
            req.get("vds"), "|VDS|", 0.01, 10.5 if "g5v0" in name else model.volts, "V"
        ),
        bounded(req.get("vsb"), "|VSB|", 0, model.volts, "V"),
    )
    return bias, lengths


def parse(curve, lengths, gates):
    """The columns are in device order, then field order, as written by wrdata."""
    columns = list(curve["series"].values())
    if len(columns) != len(lengths) * len(FIELDS) or len(curve["x"]) != len(gates):
        raise ValueError("Incomplete transistor sweep")
    lines = []
    for i, length in enumerate(lengths):
        data = columns[i * len(FIELDS) : (i + 1) * len(FIELDS)]
        points = []
        for expected, gate, current, gm, gds, cgg, vth in zip(
            gates, curve["x"], *data, strict=True
        ):
            if not math.isclose(expected, gate, rel_tol=1e-6) or not all(
                math.isfinite(v) for v in (current, gm, gds, cgg, vth)
            ):
                raise ValueError("Incomplete transistor sweep")
            current, gm, gds, cgg = map(abs, (current, gm, gds, cgg))
            if current <= 1e-12 or not min(gm, gds, cgg):
                continue
            density = current / WIDTH
            if points and density <= points[-1]["density"]:
                continue
            points.append(
                {
                    "density": density,
                    "vgs": gate,
                    "vov": abs(gate) - abs(vth),
                    "gm_id": gm / current,
                    "gain": gm / gds,
                    "ft": gm / (math.tau * cgg),
                    "cgg": cgg,
                }
            )
        if len(points) < 2:
            raise ValueError("Incomplete transistor sweep")
        lines.append({"length": length, "points": points})
    return lines


@lru_cache(maxsize=24)
def sweep(bias, lengths, image):
    stop = bias.sign * MODELS[bias.model].volts
    gates = [stop * i / STEPS for i in range(STEPS + 1)]
    parts = [bias.part(length, WIDTH, 1) for length in lengths]
    return parse(bias.simulate(parts, gates=gates)["curve"], lengths, gates)


def targets(raw):
    limits = {"gm": (1e-12, 1, "S"), "id": (1e-12, 1, "A"), "gm_id": (0.01, 100, "1/V")}
    if not isinstance(raw, dict) or len(raw) != 2 or not raw.keys() <= limits.keys():
        raise ValueError("Choose 2: " + ", ".join(limits))
    values = {k: bounded(v, k.replace("_", "/"), *limits[k]) for k, v in raw.items()}
    if "gm_id" not in values:
        values["gm_id"] = values["gm"] / values["id"]
    if "id" not in values:
        values["id"] = values["gm"] / values["gm_id"]
    return values["gm_id"], values["id"]


def interpolate(points, ratio):
    # Prefer the higher-current crossing if weak inversion has a second solution.
    for b, a in pairwise(reversed(points)):
        low, high = b["gm_id"], a["gm_id"]
        if min(low, high) <= ratio <= max(low, high):
            t = (ratio - low) / (high - low) if high != low else 0
            return {k: b[k] + t * (a[k] - b[k]) for k in b}
    ratios = [p["gm_id"] for p in points]
    raise outside("gm/Id", min(ratios), max(ratios), "1/V")


def size(bias, line, ratio, current, check):
    point = interpolate(line["points"], ratio)
    width = current / point["density"]
    model = MODELS[bias.model]
    if not model.min_w <= width <= WIDEST:
        raise outside(f"W = {width:.4g} µm", model.min_w, WIDEST, "µm")
    # ngspice can select a BSIM bin on total W even with nf set. Keep each
    # parallel group below that limit and its fingers near the reference W.
    groups = math.ceil(width / (500 if model.kit == "ihp-sg13g2" else 95))
    fingers = min(100, max(1, round(width / groups / WIDTH)))
    # Every kit draws on a 5 nm grid: a finger with more decimals cannot be made.
    finger = max(model.min_w, round(width / groups / fingers / GRID) * GRID)
    width = round(finger * fingers * groups, 4)
    part = bias.part(line["length"], width / groups, fingers)
    if groups > 1:
        part += f" m={groups}"
    predicted = {
        "vgs": point["vgs"],
        "id": current,
        "gm": current * ratio,
        "gm_id": ratio,
        "gain": point["gain"],
        "ft": point["ft"],
        "cgg": point["cgg"] * width / WIDTH,
    }
    out = {
        "width": width,
        "groups": groups,
        "fingers": fingers,
        "part": part,
        "predicted": predicted,
    }
    if check:
        rows = bias.simulate([part], point["vgs"])["devices"]
        if not rows or not set(predicted) <= rows[0].keys():
            raise ValueError("Incomplete transistor sweep")
        out["simulated"] = {k: abs(rows[0][k]) for k in predicted}
        out["simulated"]["vgs"] *= bias.sign
    return out


def run(req):
    bias, lengths = settings(req)
    action = req.get("action")
    if action not in ("sweep", "size", "check"):
        raise ValueError("Choose an analysis.")
    if action != "sweep":
        length = bounded(req.get("length"), "L", min(lengths), max(lengths), "µm")
        if length not in lengths:
            raise ValueError("Choose a transistor inside the supported sizes.")
        ratio, current = targets(req.get("targets"))
    lines = sweep(bias, lengths, workbench.cli.circuit_image())
    if action == "sweep":
        return {"lines": lines, "width": WIDTH}
    return size(bias, lines[lengths.index(length)], ratio, current, action == "check")


# Transistors the user kept for AI requests, newest first. A model reads them as the
# single-transistor data of the kit, so each one is simulated at its own size before it is kept.
KEPT = 8


def kept(root):
    try:
        rows = json.loads((root / "devices.json").read_text())
    except (OSError, ValueError):
        return []
    return [r for r in rows if isinstance(r, dict)][:KEPT] if isinstance(rows, list) else []


def keep(root, req):
    """Size one transistor, simulate that size and keep what it gave."""
    bias, _ = settings(req)
    found = run({**req, "action": "check"})
    got = found["simulated"]
    row = {
        "kit": MODELS[bias.model].kit,
        "device": bias.model,
        "corner": bias.corner,
        "temperature_C": bias.temp,
        "L_um": workbench.number(req["length"]),
        "W_um": found["width"],
        "fingers": found["fingers"] * found["groups"],
        "VDS_V": bias.sign * bias.vds,
        "VSB_V": bias.sign * bias.vsb,
        "VGS_V": got["vgs"],
        "Id_A": got["id"],
        "gm_S": got["gm"],
        "gm_over_Id_per_V": got["gm_id"],
        "fT_Hz": got["ft"],
        "intrinsic_gain_gm_over_gds": got["gain"],
        "Cgg_F": got["cgg"],
    }
    same = ("kit", "device", "corner", "temperature_C", "L_um", "W_um", "fingers", "VDS_V", "VSB_V")
    rows = [row] + [r for r in kept(root) if any(r.get(k) != row[k] for k in same)]
    context.save(root / "devices.json", json.dumps(rows[:KEPT]))
    return rows[:KEPT]


def forget(root, index=None):
    """Drop one kept transistor, or all of them."""
    rows = kept(root)
    if index is None:
        rows = []
    elif type(index) is int and 0 <= index < len(rows):
        del rows[index]
    else:
        raise ValueError("Choose a kept transistor.")
    context.save(root / "devices.json", json.dumps(rows))
    return rows
