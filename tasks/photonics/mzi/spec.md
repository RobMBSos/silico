Design a passive 1×1 Mach–Zehnder interferometer for a TE strip waveguide in
the UBC adaptation of the SiEPIC EBeam PDK. Edit only design/mzi.json.
Use two numeric parameters in micrometres. imbalance_um is the additional
length in the lower arm (2–80, 0.002 grid). straight_um is the common
horizontal segment in both arms (10–300, 0.001 grid). Keep the two Y junctions,
eight bends and six straights. No default die size is imposed.

Pass light at 1550 nm and suppress it at 1560 nm unless the reviewed optical
settings specify other wavelengths. Maximize the worst pass-to-stop power
ratio in dB. The evaluator takes the largest pass loss and smallest contrast
over three differential path offsets (nominal and ±10 nm by default).
The UBC strip model uses n_eff 2.38 and n_g 4.30 at 1.55 µm.
Keep the pass wavelength close to constructive interference while placing the
stop wavelength near a null. Use the actual snapped arm lengths.

The spectrum uses compact models. Full builds also run an independent 2D
effective-index splitter check. Neither covers coupling to fiber, process
qualification, full-device Maxwell simulation or fabrication signoff.
