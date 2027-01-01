Design a self-biased current reference in SkyWater sky130A for a 1.6 V to 2.0 V supply.

- Edit `design/iref.spice`. Keep the interface: `.subckt iref iout vdd vss`.
  The evaluator reads this one file.
- The reference sources its output current out of `iout`. The testbench (`eval/tb.spice`)
  holds `iout` at 0.9 V and measures the current into that load. Target:
  `iout_ua` of `[test]` in `task.toml`, 5 uA unless the request asks for another current.
- The testbench ramps vdd from 0 V to 1.6 V in 10 us, then holds 1.6 V, 1.8 V and 2.0 V
  for about 20 us each. There is no bias input: the circuit must start by itself, and the
  current must have settled within 1 percent before it is read.
- The starting design is a beta multiplier: two NMOS devices with a 1 to 4 width ratio,
  a polysilicon resistor in the source of the wide one, a PMOS mirror and a three-transistor
  startup circuit. You may change sizes, device flavours and the circuit itself.
- Only `X` instances of sky130 primitives (`sky130_fd_pr__*`, sizes in microns) and of
  subcircuits defined in the same file are allowed. Every transistor and capacitor states
  `w=` and `l=`, every resistor `l=`. `m=` multiplies a device.
- A size is a plain number or one `{name}` from a `.param name=number` line inside the
  subcircuit. Parameter names are one of the letters w, l, m, n, r, c followed by a number
  from 1 to 99, for example `w1` or `l12`. Expressions are not allowed.
- No ideal R, C, L or sources, no `.include`, `.model` or `.option`. Any other line is
  counted in `illegal_lines` and fails the design.
- Useful devices: `sky130_fd_pr__nfet_01v8` and `sky130_fd_pr__pfet_01v8` (W 0.42 to 100,
  L 0.15 to 100) and their `_lvt` variants (the PMOS one needs L >= 0.35),
  `sky130_fd_pr__res_xhigh_po_0p35` (about 2 kOhm per 0.35 um of length) and
  `sky130_fd_pr__res_high_po_0p35` (about 0.3 kOhm per 0.35 um). Resistor pins: a b substrate.
- Seven runs: tt, ss, ff, sf and fs at 27 C, and tt at -40 C and 125 C. A metric that
  cannot be measured in one run is left out, which makes the trial invalid.
- Objective: minimize `supply_pct`. In each run it is the highest minus the lowest of the
  three currents at 1.6 V, 1.8 V and 2.0 V, as a percentage of the current at 1.8 V.
  The reported value is the largest over the seven runs.
- `iout_ua` is the current at tt, 27 C and 1.8 V. It must stay within
  20 percent of the target: 4 uA to 6 uA for 5 uA.
- `temp_pct` is the spread of the 1.8 V current over -40 C, 27 C and 125 C at tt, as a
  percentage of `iout_ua`. `process_pct` is the same spread over the five corners at 27 C.
- `power_uw` is the highest supply current at 1.8 V times 1.8 V. It includes the output current.
- `area_um2` is the sum of W * L * m over all transistors, capacitors and resistors.
- `design/tune.json` names the sizes a sizing search may change and their ranges. Keep it
  in step with the netlist.
