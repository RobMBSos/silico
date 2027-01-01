Diseña un OTA diferencial de cinco transistores en SkyWater sky130A, con alimentación de 1.8 V.

- Edita `design/ota5t.spice`. Mantén la interfaz: `.subckt ota5t vinp vinn vout vdd vss ibias`.
  El evaluador lee solo este archivo.
- El banco de pruebas (`eval/tb.spice`) drena 5 uA de `ibias` a masa, mantiene las entradas a
  0.5 V de modo común, carga `vout` con el `load_pf` de `[test]` en `task.toml` (1 pF si la
  petición no pide otra carga) y mide la respuesta AC en lazo abierto.
  El punto de operación DC se fija en realimentación unitaria, así que `vout` queda cerca de 0.5 V.
- El diseño inicial tiene un par de entrada PMOS, una carga en espejo NMOS y un espejo de cola PMOS.
  Puedes cambiar los tamaños, las variantes de dispositivo y el propio circuito.
- Solo se permiten instancias `X` de primitivas de sky130 (`sky130_fd_pr__*`, tamaños en micras) y de
  subcircuitos definidos en el mismo archivo. Cada transistor y cada condensador indica
  `w=` y `l=`, cada resistencia `l=`. `m=` multiplica un dispositivo.
- Un tamaño es un número simple o un `{name}` de una línea `.param name=number` dentro del
  subcircuito. Los nombres de parámetro son una de las letras w, l, m, n, r, c seguida de un número
  del 1 al 99, por ejemplo `w1` o `l12`. No se permiten expresiones.
- Sin R, C, L ni fuentes ideales, sin `.include`, `.model` ni `.option`. Cualquier otra línea se
  cuenta en `illegal_lines` y hace fallar el diseño.
- Dispositivos útiles: `sky130_fd_pr__nfet_01v8` y `sky130_fd_pr__pfet_01v8` (W de 0.42 a 100,
  L de 0.15 a 100) y sus variantes `_lvt` (la PMOS necesita L >= 0.35).
- Cada métrica es el peor caso en siete esquinas: tt, ss, ff, sf y fs a 27 C, y tt
  a -40 C y 125 C. Una métrica que no se puede medir en una esquina se omite, lo que
  invalida la prueba.
- Objetivo: maximizar `fom` = ancho de banda de ganancia unidad [MHz] * carga [pF] / corriente de alimentación [mA].
- `gain_db` es la ganancia a 1 Hz. `ugb_mhz` es la frecuencia a la que la ganancia cruza 0 dB.
  `pm_deg` es 180 grados más la fase a esa frecuencia. `power_uw` es la corriente de
  alimentación por 1.8 V e incluye la referencia de 5 uA.
- `area_um2` es la suma de W * L * m de todos los transistores, condensadores y resistencias.
- `design/tune.json` nombra los tamaños que una búsqueda de dimensionado puede cambiar y sus rangos.
  Mantenlo al día con la netlist.
