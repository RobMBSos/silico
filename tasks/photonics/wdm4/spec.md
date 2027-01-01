Design a passive TE 1×4 wavelength demultiplexer on a 900 × 740 µm example
die. Edit only design/wdm4.json. Specify the extra lower-arm lengths in µm
on a 2 nm grid. Use 40–70 for root_um and 18–38 for upper_um and lower_um.
The root splits odd and even channels. Each second-stage interferometer
selects one of two wavelengths with an EBeam Y branch and a 2×2 MMI.

Route 1542.5, 1547.5, 1552.5 and 1557.5 nm to CH1, CH2, CH3 and CH4.
The right array from top to bottom is REF_OUT, CH1, CH3, CH2, CH4, LONG_OUT.
The left array uses every other site for REF_IN, INPUT and LONG_IN.
Pitch is 127 µm within each array. Coordinates identify the grating waveguide
pins, not the fiber landing spots. The two through paths are uncoupled loss
references. Outline 900/0 and text 901/0 are documentation layers.

Maximize the minimum intended output power divided by the strongest unwanted
output power in dB. The loss limits apply to the desired channel. Sample
each target and ±0.1 nm, at nominal and all eight combinations of ±10 nm
differential arm errors. This is a discrete compact-model study. In the UBC
strip model n_eff = 2.38 and n_g = 4.30 at 1.55 µm. A single grating has
6 dB nominal center loss. On-chip estimates divide out both grating models.

This bench checks connectivity and GDS geometry. It does not evaluate
polarization changes, thermal drift, reflections beyond the supplied models,
process yield, package alignment, optical LVS or foundry DRC.
