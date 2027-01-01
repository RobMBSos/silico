Design a five-transistor differential OTA in SkyWater sky130A, 1.8 V supply.

- Edit `design/ota5t.spice`. Keep the interface: `.subckt ota5t vinp vinn vout vdd vss ibias`.
  The evaluator reads this one file.
- The testbench (`eval/tb.spice`) sinks 5 uA from `ibias` to ground, holds the inputs at
  0.5 V common mode, loads `vout` with `load_pf` from `[test]` in `task.toml` (1 pF unless the
  request asks for another load) and measures the open-loop AC response.
  The DC operating point is set in unity feedback, so `vout` sits near 0.5 V.
- The starting design has a PMOS input pair, an NMOS mirror load and a PMOS tail mirror.
  You may change sizes, device flavours and the circuit itself.
- Only `X` instances of sky130 primitives (`sky130_fd_pr__*`, sizes in microns) and of
  subcircuits defined in the same file are allowed. Every transistor and capacitor states
  `w=` and `l=`, every resistor `l=`. `m=` multiplies a device.
- A size is a plain number or one `{name}` from a `.param name=number` line inside the
  subcircuit. Parameter names are one of the letters w, l, m, n, r, c followed by a number
  from 1 to 99, for example `w1` or `l12`. Expressions are not allowed.
- No ideal R, C, L or sources, no `.include`, `.model` or `.option`. Any other line is
  counted in `illegal_lines` and fails the design.
- Useful devices: `sky130_fd_pr__nfet_01v8` and `sky130_fd_pr__pfet_01v8` (W 0.42 to 100,
  L 0.15 to 100) and their `_lvt` variants (the PMOS one needs L >= 0.35).
- Every metric is the worst case over seven corners: tt, ss, ff, sf and fs at 27 C, and tt
  at -40 C and 125 C. A metric that cannot be measured in one corner is left out, which
  makes the trial invalid.
- Objective: maximize `fom` = unity-gain bandwidth [MHz] * load [pF] / supply current [mA].
- `gain_db` is the gain at 1 Hz. `ugb_mhz` is the frequency where the gain crosses 0 dB.
  `pm_deg` is 180 degrees plus the phase at that frequency. `power_uw` is the supply
  current times 1.8 V and includes the 5 uA reference.
- `area_um2` is the sum of W * L * m over all transistors, capacitors and resistors.
- `design/tune.json` names the sizes a sizing search may change and their ranges. Keep it
  in step with the netlist.
