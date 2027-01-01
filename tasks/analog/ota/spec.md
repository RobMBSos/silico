Design an operational transconductance amplifier in SkyWater sky130A, 1.8 V supply.

- Edit `design/ota.spice`. Keep the interface: `.subckt ota vinp vinn vout vdd vss ibias`.
- The testbench (`eval/tb.spice`) sources 10 uA from vdd into `ibias`, holds the inputs
  at 0.9 V common mode, loads `vout` with 2 pF, and measures open-loop AC response.
- Only `X` instances of sky130 primitives (`sky130_fd_pr__*`, units are microns:
  `w=2 l=0.5`, optional `nf`, `m`) and of subcircuits you define in the same file are
  allowed. No ideal R, C, L or sources, no `.include`, no `.param`. Useful devices:
  `sky130_fd_pr__nfet_01v8`, `sky130_fd_pr__pfet_01v8` (L >= 0.15), their `_lvt` variants,
  `sky130_fd_pr__cap_mim_m3_1` (pins: top bottom, `w= l=`), `sky130_fd_pr__res_xhigh_po_0p35`
  (pins: a b substrate, `l=`).
- Write each size once, as a plain number with no unit suffix, quotes or braces. Multipliers and
  finger counts are whole numbers. Every device sits inside a subcircuit. A dollar comment needs a
  blank on both sides.
- The output must follow the positive input in phase. An inverted output fails.
- Every metric is the worst case over seven corners (tt/ss/ff/sf/fs at 27 C, tt at -40 C
  and 125 C). A metric that cannot be measured in one corner fails the design.
- Objective: FOM = unity-gain bandwidth [MHz] * 2 pF / supply current [mA].
- Supply current includes current drawn from VDD and any positive DC current supplied
  by the 0.9 V input source. Power counts each at its own voltage. Returning current
  to the input earns no credit. The DC bias pin must stay between ground and VDD.
- `gate_area_um2` is the sum of W*L*m over all transistors, counting a subcircuit every time it is used.
- Schematic-only evaluation accepts any supported topology. When physical limits or
  layout generation are requested, retain the supplied topology, instance names,
  connections and device models. Use matched W/L on XM1/XM2 and XM3/XM4.
  Use plain numeric w= and l= in µm on the 0.005 µm grid, W 1–48 and L 0.5–2.
- The reviewed task.toml specifies the active objective and any additional conditions.
