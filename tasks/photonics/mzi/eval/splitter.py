"""Estimate relative split at a single wavelength on the exported Y mask."""

import json
import math
import sys
from pathlib import Path

import meep as mp


def split(mask, wavelength, resolution):
    core = mp.Medium(index=2.8)
    outline = iter(mask["outline"])
    vertices = [mp.Vector3(x, y) for x, y in zip(outline, outline)]
    geometry = [mp.Prism(vertices, height=mp.inf, material=core)]
    for x, y, width in mask["ports"].values():
        end = math.copysign(11.5, x)
        geometry.append(
            mp.Block(
                size=mp.Vector3(abs(end - x), width, mp.inf),
                center=mp.Vector3((x + end) / 2, y),
                material=core,
            )
        )
    f = 1000 / wavelength
    sim = mp.Simulation(
        # Sample the original polygon on both grids without smoothing its edges.
        eps_averaging=False,
        cell_size=mp.Vector3(23, 12),
        resolution=resolution,
        geometry=geometry,
        default_material=mp.Medium(index=1.444),
        boundary_layers=[mp.PML(1)],
        sources=[
            mp.Source(
                mp.GaussianSource(f, fwidth=0.15),
                component=mp.Hz,
                center=mp.Vector3(-9.6, 0),
                size=mp.Vector3(0, 1.8),
                amp_func=lambda p: math.exp(-((p.y / 0.32) ** 2)),
            )
        ],
    )
    monitors = [
        sim.add_flux(
            f,
            0,
            1,
            mp.FluxRegion(
                center=mp.Vector3(9, mask["ports"][port][1]), size=mp.Vector3(0, 1.8)
            ),
        )
        for port in ("o2", "o3")
    ]
    sim.run(until_after_sources=100)
    a, b = [mp.get_fluxes(m)[0] for m in monitors]
    if not all(math.isfinite(x) and x > 0 for x in (a, b)):
        raise ValueError("Both splitter outputs must carry forward flux")
    return dict(
        resolution=resolution,
        upper_pct=100 * a / (a + b),
        lower_pct=100 * b / (a + b),
        imbalance_db=abs(10 * math.log10(a / b)),
        upper_flux=a,
        lower_flux=b,
    )


if __name__ == "__main__":
    mp.verbosity(0)
    mask = json.loads(Path("splitter.json").read_text())
    wavelength = float(sys.argv[1])
    results = [split(mask, wavelength, res) for res in (20, 30)]
    report = dict(
        solver="Meep " + mp.__version__,
        wavelength_nm=wavelength,
        eps_averaging=False,
        share_change_pp=abs(results[1]["upper_pct"] - results[0]["upper_pct"]),
        coarse=results[0],
        **results[1],
    )
    Path("fdtd.json").write_text(json.dumps(report, indent=2, allow_nan=False))
