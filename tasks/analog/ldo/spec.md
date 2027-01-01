Design a low-dropout regulator in SkyWater sky130A: 1.8 V in, 1.2 V out, up to 10 mA.

- Edit `design/ldo.spice`. Keep the interface: `.subckt ldo vin vout fb vref ibias vss`.
  The evaluator reads this one file.
- `vref` is an ideal 1.2 V reference from the testbench. `fb` is the feedback input: the
  testbench connects it to `vout`, so the design must regulate `fb` to `vref` and must not
  sense `vout` in any other way. The testbench sources 10 uA from vin into `ibias`.
- The output capacitor, in series with 0.1 ohm, is outside the design. The test reads it
  with `load_pf` from `[test]` in `task.toml`: 470 nF unless the request asks for another one.
- The testbench (`eval/tb.spice`) uses three copies of the design:
  - Copy 1 gives the output voltage, the quiescent current and the loop gain at load
    currents of 10 mA and 0.1 mA. The loop is opened between `vout` and `fb` for the AC run.
  - Copy 2 has `fb` tied to `vout`. Its load steps from 1 mA to 10 mA and back with 1 us edges.
  - Copy 3 has `fb` tied to `vout` and a load of 10 mA. Its input sweeps from 1.98 V down to 1 V.
- The starting design has a PMOS pass device and a five-transistor error amplifier with an
  NMOS input pair. You may change sizes, device flavours and the circuit itself.
- Only `X` instances of sky130 primitives (`sky130_fd_pr__*`, sizes in microns) and of
  subcircuits defined in the same file are allowed. Every transistor and capacitor states
  `w=` and `l=`, every resistor `l=`. `m=` multiplies a device. One transistor takes
  W up to 100 um. Use `m=` for wider devices such as the pass device.
- A size is a plain number or one `{name}` from a `.param name=number` line inside the
  subcircuit. Parameter names are one of the letters w, l, m, n, r, c followed by a number
  from 1 to 99, for example `w1` or `m1`. Expressions are not allowed.
- No ideal R, C, L or sources, no `.include`, `.model` or `.option`. Any other line is
  counted in `illegal_lines` and fails the design.
- Useful devices: `sky130_fd_pr__nfet_01v8` and `sky130_fd_pr__pfet_01v8` (W 0.42 to 100,
  L 0.15 to 100) and their `_lvt` variants (the PMOS one needs L >= 0.35),
  `sky130_fd_pr__cap_mim_m3_1` (pins: top bottom, about 2 fF per um2) and
  `sky130_fd_pr__res_xhigh_po_0p35` (pins: a b substrate, about 2 kOhm per 0.35 um of length).
- Every metric is the worst case over seven corners: tt, ss, ff, sf and fs at 27 C, and tt
  at -40 C and 125 C. A metric that cannot be measured in one corner is left out, which
  makes the trial invalid.
- Objective: minimize `iq_ua`, the current drawn from vin minus the load current, at
  either load. It includes the 10 uA bias.
- `vout_err_mv` is the largest distance of `vout` from 1.2 V at either load.
- `load_reg_mv` is the change of `vout` between 0.1 mA and 10 mA.
- `pm_deg` is the lower phase margin of the loop at the two loads. It is reported only
  when the loop is negative feedback at 1 Hz and its gain crosses 0 dB.
- `step_mv` is the highest minus the lowest output voltage during the load step. It is
  reported only when the output returns within 2 mV of where it started.
- `area_um2` is the sum of W * L * m over all transistors, capacitors and resistors.
- `line_reg_mv` is the largest change of `vout` at 10 mA while the input goes from 1.62 V to
  1.98 V, which is 1.8 V with 10 % less and 10 % more.
- `dropout_mv` is how far the input must stay above the output at 10 mA, so that `vout` holds
  within 2 % (24 mV) of its value at 1.8 V in. Losing control upwards counts too.
- `psrr_db` is the supply rejection: how many dB smaller a ripple on `vin` is at `vout`. It is
  the lowest value between 10 Hz and 1 MHz, at the worse of the two loads.
- `noise_uv` is the output noise from 10 Hz to 100 kHz in microvolts RMS, at the worse of the
  two loads. The reference voltage and the bias current of the testbench are ideal and add none.
- Line regulation, dropout, supply rejection and noise have no limit here. A request can set
  one. Only line regulation and dropout move the input away from 1.8 V.
- `design/tune.json` names the sizes a sizing search may change and their ranges. Keep it
  in step with the netlist.
