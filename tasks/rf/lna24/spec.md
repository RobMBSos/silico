Design a 24 GHz low-noise amplifier for a radar receiver in IHP SG13G2 with its SiGe
bipolar transistors, a 2.0 V supply and 50 ohm ports.
The radar needs S21 >= 18 dB, NF <= 3 dB and Pdc <= 20 mW.

- Edit `design/lna24.spice`. Keep the interface: `.subckt lna rfin rfout vdd vss`.
- Both RF ports are 50 ohm and sit at 0 V DC, so the design needs its own DC blocks and
  its own bias generation from vdd. There is no bias pin.
- Only `X` instances of these, or of subcircuits you define in the same file:
  the bipolar transistor `npn13G2` (pins c b e substrate; `Nx=8`, 1 to 10 emitters of 0.07 x 0.9 um),
  `sg13_lv_nmos`, `sg13_lv_pmos` (pins d g s b; `w=160u l=0.13u ng=32 m=1`, L >= 0.13u),
  resistors `rhigh` (about 1.4 kohm/square), `rppd` (about 260 ohm/square), `rsil`
  (pins a b substrate; `w=0.5u l=8u m=1 b=0`), MIM capacitor `cap_cmim` (pins top bottom;
  `w=13u l=13u m=1`, about 1.5 fF/um2), and the inductor `ind` (pins a b; `l=0.5n`).
  To compare designs, the `ind` model assumes a peak Q near 10 at 24 GHz.
  This is a design assumption. There is no spiral geometry or extracted coil here.
  Series and parallel losses make Q fall above the band. No ideal elements.
- Measured: worst case over five corners and 24.0-24.25 GHz. In the corners `hbt_wcs` and
  `hbt_bcs` the transistors, resistors, capacitors and supply (1.9 and 2.1 V) move together.
  `mu` is the minimum stability factor from 0.1 to 100 GHz. `l_total_nh` is the sum of
  all inductances.
- Objective: minimize `nf_db` while meeting every constraint.
- The breakdown voltage of `npn13G2` is 1.6 V with an open base. The cascode shares the supply
  between two transistors. Keep each collector below that voltage, seen from its emitter.
- `rppd` carries at most 1.2 mA per um of width and `rhigh` 0.6 mA. The test does not check it.
- Start with XQ1 and its current. More emitters at the same current lower the base resistance and
  the noise. Tune XLb for the match, and XLe for the match without losing gain.
  The 18 pH XLe stands for a short connection. Check that assumption in layout.
- XRp lowers the Q of the load, so that S22 holds in every corner. It costs gain.
- Use `design/tune.json` to search bias and matching values under the same test.
