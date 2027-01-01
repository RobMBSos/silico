"""Small component FDTD studies. System Python provides Meep and its MPB interface."""

import base64
import json
import math
from pathlib import Path

import meep as mp
import numpy as np


def field(sim, monitor, component, count, stride=1):
    """Quantize complex DFT samples as little-endian pairs. Rows start at +y or +z."""
    frames = []
    for i in range(count):
        raw = sim.get_dft_array(monitor, component, i)
        a = raw[::stride, ::stride].T[::-1]
        peak = float(np.abs(a).max())
        if not math.isfinite(peak) or peak < 1e-10:
            raise ValueError("Empty or invalid electromagnetic field")
        pairs = np.stack((a.real, a.imag), axis=-1)
        packed = np.rint(pairs * (32767 / peak)).astype("<i2").tobytes()
        frames.append({"peak": peak, "samples": base64.b64encode(packed).decode()})
    return {"width": a.shape[1], "height": a.shape[0], "frames": frames}


def planar(mask, freqs, res, splitter):
    # The MMI is excited at its upper input alone. Its response is separate from SAX.
    ports = mask["ports"]
    half = max(abs(x) for x, _, _ in ports.values()) + 4
    core = mp.Medium(index=2.8)
    vertices = [mp.Vector3(x, y) for x, y in mask["outline"]]
    shapes = [mp.Prism(vertices, height=mp.inf, material=core)]
    for x, y, width in ports.values():
        end = math.copysign(half, x)
        shapes.append(
            mp.Block(
                center=mp.Vector3((x + end) / 2, y),
                size=mp.Vector3(abs(x - end), width, mp.inf),
                material=core,
            )
        )
    source_y = ports["o1" if splitter else "o2"][1]
    sim = mp.Simulation(
        cell_size=mp.Vector3(2 * half, 12),
        resolution=res,
        geometry=shapes,
        eps_averaging=False,
        default_material=mp.Medium(index=1.444),
        boundary_layers=[mp.PML(1)],
        sources=[
            mp.Source(
                mp.GaussianSource(1 / 1.55, fwidth=0.15),
                component=mp.Hz,
                center=mp.Vector3(-half + 1.9, source_y),
                size=mp.Vector3(0, 1.8),
                amp_func=lambda p: math.exp(-((p.y / 0.32) ** 2)),
            )
        ],
    )
    monitors = [
        sim.add_flux(
            freqs,
            mp.FluxRegion(
                center=mp.Vector3(half - 2, ports[key][1]), size=mp.Vector3(0, 1.8)
            ),
        )
        for key in (("o2", "o3") if splitter else ("o3", "o4"))
    ]
    span = [2 * half - 3, 9]
    capture = sim.add_dft_fields(
        [mp.Hz], freqs, center=mp.Vector3(), size=mp.Vector3(*span)
    )
    sim.run(until_after_sources=100 if splitter else 360)
    flux = np.asarray([mp.get_fluxes(m) for m in monitors])
    if not np.all(np.isfinite(flux) & (flux > 0)):
        raise ValueError("Expected forward flux through both output planes")
    data = field(sim, capture, mp.Hz, len(freqs), stride=1 if splitter else 2)
    data.update(
        span_um=span,
        resolution=res,
        flux=flux.tolist(),
        upper_share=(flux[0] / flux.sum(axis=0)).tolist(),
    )
    sim.reset_meep()
    return data


def strip(width, freqs):
    # Assumed SOI strip in uniform oxide. Mirror parities select the TE-like mode.
    parity = mp.EVEN_Z + mp.ODD_Y
    plane = mp.Vector3(0, 2.2, 2)
    resolution = 30
    eig_res = 40
    core = mp.Block(
        size=mp.Vector3(mp.inf, width, 0.22), material=mp.Medium(index=3.48)
    )
    src = mp.EigenModeSource(
        src=mp.GaussianSource(1 / 1.55, fwidth=0.18),
        center=mp.Vector3(-1.35),
        size=plane,
        direction=mp.X,
        eig_parity=parity,
        eig_band=1,
        eig_resolution=eig_res,
    )
    sim = mp.Simulation(
        cell_size=mp.Vector3(5, 2.6, 2.4),
        resolution=resolution,
        geometry=[core],
        default_material=mp.Medium(index=1.444),
        boundary_layers=[mp.PML(0.6)],
        sources=[src],
        symmetries=[mp.Mirror(mp.Z, phase=1), mp.Mirror(mp.Y, phase=-1)],
    )
    monitors = [
        sim.add_dft_fields([mp.Ey], freqs, center=center, size=size)
        for center, size in [
            (mp.Vector3(), mp.Vector3(3.6, 2)),
            (mp.Vector3(1), mp.Vector3(0, 2, 1.8)),
        ]
    ]
    sim.init_sim()
    indices = []
    for f in freqs:
        mode = sim.get_eigenmode(
            frequency=f,
            direction=mp.X,
            where=mp.Volume(center=mp.Vector3(), size=plane),
            band_num=1,
            kpoint=mp.Vector3(f * 2.4),
            parity=parity,
            resolution=eig_res,
        )
        neff = mode.k.x / f
        if not 1.444 < neff < 3.48 or not 0 < mode.group_velocity < 1:
            raise ValueError("Expected a guided forward mode")
        indices.append({"neff": neff, "ng": 1 / mode.group_velocity})
    sim.run(until_after_sources=25)
    maps = {}
    for key, monitor, span in zip(("strip", "section"), monitors, ([3.6, 2], [2, 1.8])):
        maps[key] = field(sim, monitor, mp.Ey, len(freqs))
        maps[key].update(span_um=span, resolution=resolution)
    sim.reset_meep()
    return dict(
        **maps,
        modes=indices,
        mode_resolution=eig_res,
        strip_um=[width, 0.22],
        indices=[3.48, 1.444],
    )


def main():
    mp.verbosity(0)
    mask = json.loads(Path("optics.json").read_text())
    freqs = [1000 / x for x in mask["nm"]]
    result = strip(mask["width_um"], freqs)
    print("Waveguide and mode solve complete", flush=True)
    result["split"] = planar(mask["split"], freqs, 30, True)
    print("Splitter complete", flush=True)
    result["mmi"] = planar(mask["mmi"], freqs, 20, False)
    result.update(
        nm=mask["nm"],
        solver="Meep " + mp.__version__,
        planar_indices=[2.8, 1.444],
        encoding="int16-le real,imag / 32767 times peak, row-major from top left",
    )
    Path("fields.json").write_text(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
