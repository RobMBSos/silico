Design a 10 GHz low-noise amplifier for a biomedical radar receiver in IHP SG13G2
(130 nm CMOS only), with a 1.2 V supply and 50 ohm ports.
The radar needs S21 >= 15 dB, NF <= 3 dB and Pdc <= 2 mW.

- Edit `design/lna10.spice`. Keep the interface: `.subckt lna rfin rfout vdd vss`.
- Both RF ports are 50 ohm and sit at 0 V DC, so the design needs its own DC blocks and
  its own bias generation from vdd. There is no bias pin.
- Only `X` instances of these, or of subcircuits you define in the same file:
  `sg13_lv_nmos`, `sg13_lv_pmos` (pins d g s b; `w=160u l=0.13u ng=32 m=1`, L >= 0.13u),
  resistors `rhigh` (about 1.4 kohm/square), `rppd` (about 260 ohm/square), `rsil`
  (pins a b substrate; `w=0.5u l=8u m=1 b=0`), MIM capacitor `cap_cmim` (pins top bottom;
  `w=13u l=13u m=1`, about 1.5 fF/um2), and the inductor `ind` (pins a b; `l=2.5n`).
  To compare designs, the `ind` model assumes a peak Q near 10 at 10 GHz.
  This is a design assumption. There is no spiral geometry or extracted coil here.
  Series and parallel losses make Q fall above the band. No ideal elements.
- Measured: worst case over five process/temperature corners and 9.925-10.075 GHz.
  `mu` is the minimum stability factor from 0.1 to 20 GHz. `l_total_nh` is the sum of
  all inductances.
- Objective: minimize `nf_db` while meeting every constraint.
- Start with width and current. At 54.1 µm XM1 draws 1.43 mA at TT (26.4 µA/µm).
  Tune XLg against gate capacitance and XLs for a match without losing gain.
  The 10 pH XLs stands for a short connection. Check that assumption in layout.
  Tune the cascode, XLd and XCo together. Watch S22 and gain at the hot corner.
- Use `design/tune.json` to search bias and matching values under the same test.
