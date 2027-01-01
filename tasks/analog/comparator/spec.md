Design a StrongARM-style clocked comparator in SkyWater sky130A, 1.8 V supply.

- Edit `design/comparator.spice`. Keep the interface:
  `.subckt comparator inp inn clk outp outn vdd vss`. The evaluator reads this one file.
- While `clk` is low the comparator resets and both outputs must be low. On the rising
  edge of `clk` it decides: `outp` goes high when `inp` is above `inn`, otherwise `outn`
  goes high. The decision must hold until `clk` falls.
- The testbench (`eval/tb.spice`) drives `clk` at 200 MHz through 200 ohm, holds the
  inputs around 0.9 V and loads each output with 10 fF. It clocks eight decisions with
  input differences of +5, -5, +5, -5, +300, -5, -300 and +5 mV.
- A decision counts when, 2.3 ns after the clock edge, the right output is above 1.62 V
  and the other below 0.18 V, and both outputs were below 0.18 V just before the edge.
- The starting design is the StrongARM latch with a clocked NMOS tail, an NMOS input pair,
  a cross-coupled latch, four PMOS precharge switches and two output inverters.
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
- Objective: minimize `energy_fj`, the energy per decision in femtojoules. It is the energy
  drawn from the supply plus the energy drawn from the clock driver, averaged over the
  eight clock periods.
- `decisions_ok` is the number of correct decisions out of eight. All eight are required.
- `delay_ps` is the longest time from `clk` crossing 0.9 V to the winning output crossing
  0.9 V, over the six 5 mV decisions. It is reported only when all eight decisions are correct.
- `edp` is `energy_fj * delay_ps / 1000`.
- `area_um2` is the sum of W * L * m over all transistors, capacitors and resistors.
- `offset_mv` is the input difference at which the decision changes side. Thirteen decisions
  close in on it, to within 0.03 mV. The fixed test has no mismatch, so a symmetric design
  reads near zero. The run that simulates 100 chips gives every transistor its own small
  difference, and there the offset says how small an input each chip can still decide.
- `noise_uv` is the thermal noise at the input in microvolts RMS, at the typical corner and
  27 C. An input of that size is decided wrongly about one time in six. It comes from
  transient runs that put a small charge across each transistor at fourteen moments of a
  decision and read how far the decision moves. Flicker noise is left out. It is reported
  only for a design that waits for a disturbance when it has no input.
- Noise has no limit here. A request can set one.
- `design/tune.json` names the sizes a sizing search may change and their ranges. Keep it
  in step with the netlist.
