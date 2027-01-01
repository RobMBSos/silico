Design a 10 GHz power amplifier for a biomedical radar transmitter in IHP SG13G2
(130 nm CMOS only), with a 1.2 V supply and 50 ohm ports.
The radar needs Pout >= 0 dBm with -10 dBm drive and Pdc <= 3 mW.

- Edit `design/pa10.spice`. Keep the interface: `.subckt pa rfin rfout vdd vss`.
- The source and the load are 50 ohm and sit at 0 V DC, so the design needs its own DC
  blocks and its own bias generation from vdd. There is no bias pin.
- Only `X` instances of these, or of subcircuits you define in the same file:
  `sg13_lv_nmos`, `sg13_lv_pmos` (pins d g s b; `w=200u l=0.13u ng=40 m=1`, L >= 0.13u),
  resistors `rhigh` (about 1.4 kohm/square), `rppd` (about 260 ohm/square), `rsil`
  (pins a b substrate; `w=0.5u l=15u m=1 b=0`), MIM capacitor `cap_cmim` (pins top bottom;
  `w=30u l=30u m=1`, about 1.5 fF/um2), and the inductor `ind` (pins a b; `l=1.5n`).
  To compare designs, the `ind` model assumes a peak Q near 10 at 10 GHz.
  This is a design assumption. There is no spiral geometry or extracted coil here.
  Series and parallel losses make Q fall above the band. No ideal elements.
- Large signal (`eval/tb_large.spice`): a 10 GHz tone with -10 dBm available power
  (0.2 V peak behind 50 ohm). After 220 periods of settling, 20 periods are analysed:
  `pout_dbm` at the fundamental in the 50 ohm load, `pdc_mw` from the supply,
  `pae_pct` = (Pout - Pin) / Pdc, `h2_dbc` the second harmonic relative to the carrier.
  The bias must settle within the 220 periods: keep bias time constants short.
- Small signal (`eval/tb_small.spice`): `s11_db` across 9.925-10.075 GHz and the minimum
  stability factor `mu` from 0.1 to 20 GHz.
- Everything is the worst case over five process/temperature corners.
- Objective: maximize `pae_pct` while meeting every constraint.
- Start with bias. At 42.8 µm XM1 draws 0.773 mA at rest at TT (18.1 µA/µm).
  Drive raises that current. Tune XCin and XLg for a match without slowing startup.
  Supply power must drift by at most 1% between the two halves of the window.
  XLx and XCx tune the cascode node. Adjust XLd and XCo for power into the load.
  XC2 and XL2 shunt the second harmonic. Check H2 after changing the match.
- Use `design/tune.json` to search bias and matching values under the same test.
