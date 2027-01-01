"""Measure the routed SKY130 block, using the same RTL as the benchmark."""

import json
import math
import re
import subprocess


def dimensions(text):
    units = re.findall(r"^UNITS DISTANCE MICRONS (\d+)\s*;", text, re.M)
    rects = re.findall(
        r"^DIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*;",
        text,
        re.M,
    )
    if len(units) != 1 or len(rects) != 1 or int(units[0]) <= 0:
        raise ValueError("Missing or nonrectangular routed DEF boundary")
    x0, y0, x1, y1 = map(int, rects[0])
    if x1 <= x0 or y1 <= y0:
        raise ValueError("Invalid routed DEF size")
    scale = int(units[0]) * 1000
    return dict(
        width_mm=(x1 - x0) / scale,
        height_mm=(y1 - y0) / scale,
        footprint_mm2=(x1 - x0) * (y1 - y0) / (scale * scale),
    )


def route(sources, out, *, full=False, clock=20, latency=None):
    config = dict(
        DESIGN_NAME="mul16",
        VERILOG_FILES=sources,
        CLOCK_PORT="clk",
        CLOCK_PERIOD=clock,
        FP_CORE_UTIL=40,
        PL_TARGET_DENSITY_PCT=50,
    )
    if full:
        # Use extra margin during optimization only. Check against the PDK limits.
        base = "/usr/local/lib/python3.12/dist-packages/librelane/scripts/base.sdc"
        config.update(
            {
                "PNR_CORNERS": [
                    "nom_tt_025C_1v80",
                    "max_ss_100C_1v60",
                    "min_ff_n40C_1v95",
                ],
                "RSZ_CORNERS": ["max_ss_100C_1v60", "min_ff_n40C_1v95"],
                "CTS_SINK_CLUSTERING_SIZE": 20,
                "CTS_SINK_CLUSTERING_MAX_DIAMETER": 150,
                "DESIGN_REPAIR_MAX_SLEW_PCT": 30,
                "GRT_DESIGN_REPAIR_MAX_SLEW_PCT": 20,
                "PNR_SDC_FILE": "/task/eval/opt.sdc",
                "CTS_SINK_CLUSTERING_ENABLE": False,
                "CTS_CLK_MAX_WIRE_LENGTH": 80,
                "CTS_DISTANCE_BETWEEN_BUFFERS": 35,
                # Weak gates that cannot drive a long wire and that the repair step gives up on.
                "EXTRA_EXCLUDED_CELLS": [
                    "sky130_fd_sc_hd__a222oi_1",
                    "sky130_fd_sc_hd__a2111oi_*",
                    "sky130_fd_sc_hd__a311oi_1",
                    "sky130_fd_sc_hd__a221oi_1",
                    "sky130_fd_sc_hd__o2111ai_1",
                ],
            },
            SIGNOFF_SDC_FILE=base,
            RCX_SDC_FILE=base,
        )
    tag = "full" if full else "size"
    (out / "layout.json").write_text(json.dumps(config))
    process = subprocess.run(
        [
            "librelane",
            "--manual-pdk",
            "--pdk-root",
            "/foss/pdks",
            "--pdk",
            "sky130A",
            "--scl",
            "sky130_fd_sc_hd",
            "--run-tag",
            tag,
            "--jobs",
            "4",
            *([] if full else ["--to", "OpenROAD.DetailedRouting"]),
            "--condensed",
            "layout.json",
        ],
        cwd=out,
        check=not full,
    )
    final = out / "runs" / tag / "final"
    metrics = json.loads((final / "metrics.json").read_text())
    size = dimensions((final / "def/mul16.def").read_text())
    if not full:
        if (
            type(metrics["route__drc_errors"]) is not int
            or metrics["route__drc_errors"] != 0
        ):
            raise ValueError("Routing violations, cannot verify footprint")
        return size
    checks = {
        "drc_errors": "magic__drc_error__count",
        "klayout_errors": "klayout__drc_error__count",
        "lvs_errors": "design__lvs_error__count",
        "route_errors": "route__drc_errors",
        "antenna_errors": "route__antenna_violation__count",
        "slew_errors": "design__max_slew_violation__count",
        "fanout_errors": "design__max_fanout_violation__count",
        "cap_errors": "design__max_cap_violation__count",
        "setup_ns": "timing__setup__ws",
        "hold_ns": "timing__hold__ws",
    }
    for key, source in checks.items():
        value = metrics[source]
        if key.endswith("_errors"):
            if type(value) is not int or value < 0:
                raise ValueError(f"Invalid violation count {key}")
        elif (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or abs(value) > 1e6
        ):
            raise ValueError(f"Missing timing result {key}")
        size[key] = value
    for corner in ("min", "nom", "max"):
        if not (final / f"spef/{corner}/mul16.{corner}.spef").stat().st_size:
            raise ValueError("Missing extraction")
    cells = "/foss/pdks/sky130A/libs.ref/sky130_fd_sc_hd/verilog/"
    subprocess.run(
        [
            "iverilog",
            "-g2012",
            "-DFUNCTIONAL",
            "-DUNIT_DELAY=",
            "-s",
            "tb",
            "-o",
            "gates",
            "/task/eval/tb.v",
            str(final / "nl/mul16.nl.v"),
            cells + "primitives.v",
            cells + "sky130_fd_sc_hd.v",
        ],
        cwd=out,
        check=True,
    )
    output = subprocess.check_output(["vvp", "gates"], cwd=out, text=True)
    (out / "gate.log").write_text(output)
    passed = (
        output.splitlines().count("TB PASS") == 1
        and "TB FAIL" not in output
        and "ERROR:" not in output
        and re.findall(r"METRIC latency_cycles (-?\d+)", output) == [str(latency)]
    )
    return dict(
        size,
        clock_ns=clock,
        flow_errors=int(process.returncode != 0),
        gate_pass=int(passed),
    )
