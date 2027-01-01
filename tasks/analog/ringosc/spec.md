Design a current-starved ring oscillator in SkyWater sky130A, 1.8 V supply.

- Edit `design/ringosc.spice`. Keep the interface: `.subckt ringosc out vdd vss ibias`.
  The evaluator reads this one file. The top subcircuit may use other subcircuits
  defined in the same file, as the starting design does for its delay stage.
- The testbench (`eval/tb.spice`) ramps vdd from 0 to 1.8 V in 100 ns, sources a control
  current from vdd into `ibias` and loads `out` with 20 fF. The oscillator must start
  by itself. Measurements use ten periods of `out` after 200 ns of a 600 ns run.
- The control current is 10 uA. One more run at 5 uA checks that it sets the frequency.
- The starting design has five starved inverter stages, a bias mirror and a two-inverter
  output buffer. You may change sizes, the number of stages, device flavours and the
  circuit itself.
- Only `X` instances of sky130 primitives (`sky130_fd_pr__*`, sizes in microns) and of
  subcircuits defined in the same file are allowed. Every transistor and capacitor states
  `w=` and `l=`, every resistor `l=`. `m=` multiplies a device or a subcircuit instance.
- A size is a plain number or one `{name}` from a `.param name=number` line inside a
  subcircuit. Parameter names are one of the letters w, l, m, n, r, c followed by a number
  from 1 to 99, for example `w1` or `l12`, and each name is defined once in the file.
  Expressions are not allowed.
- No ideal R, C, L or sources, no `.include`, `.model` or `.option`. Any other line is
  counted in `illegal_lines` and fails the design.
- Useful devices: `sky130_fd_pr__nfet_01v8` and `sky130_fd_pr__pfet_01v8` (W 0.42 to 100,
  L 0.15 to 100) and their `_lvt` variants (the PMOS one needs L >= 0.35).
- Seven corners are simulated at 10 uA: tt, ss, ff, sf and fs at 27 C, and tt at -40 C
  and 125 C. A metric that cannot be measured in one corner is left out, which makes
  the trial invalid.
- Objective: minimize `power_uw`, the highest average supply power over the corners.
  It includes the control current.
- `freq_mhz` is the frequency at the slowest corner and must reach 100 MHz.
- `swing_v` is the smallest peak-to-peak output voltage over the corners.
- `tuning_ratio` is the frequency at 10 uA divided by the frequency at 5 uA, at tt and 27 C.
- `mhz_per_uw` is the lowest frequency per microwatt over the corners. `spread_pct` is the
  gap between the fastest and the slowest corner as a percentage of the slowest.
- `area_um2` is the sum of W * L * m over all transistors, capacitors and resistors.
- `design/tune.json` names the sizes a sizing search may change and their ranges. Keep it
  in step with the netlist.
