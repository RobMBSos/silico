Diseña un regulador de baja caída (LDO) en SkyWater sky130A: 1.8 V de entrada, 1.2 V de salida, hasta 10 mA.

- Edita `design/ldo.spice`. Mantén la interfaz: `.subckt ldo vin vout fb vref ibias vss`.
  El evaluador lee solo este archivo.
- `vref` es una referencia ideal de 1.2 V del banco de pruebas. `fb` es la entrada de realimentación: el
  banco de pruebas la conecta a `vout`, así que el diseño debe regular `fb` a `vref` y no debe
  medir `vout` de ninguna otra forma. El banco de pruebas inyecta 10 uA desde vin en `ibias`.
- El condensador de salida, en serie con 0.1 ohm, está fuera del diseño. La prueba lo lee de
  `load_pf`, en `[test]` de `task.toml`: 470 nF salvo que la petición pida otro.
- El banco de pruebas (`eval/tb.spice`) usa tres copias del diseño:
  - La copia 1 da la tensión de salida, la corriente de reposo y la ganancia de lazo con corrientes
    de carga de 10 mA y 0.1 mA. El lazo se abre entre `vout` y `fb` para la simulación AC.
  - La copia 2 tiene `fb` unido a `vout`. Su carga pasa de 1 mA a 10 mA y vuelve, con flancos de 1 us.
  - La copia 3 tiene `fb` unido a `vout` y una carga de 10 mA. Su entrada baja de 1.98 V a 1 V.
- El diseño inicial tiene un dispositivo de paso PMOS y un amplificador de error de cinco transistores con un
  par de entrada NMOS. Puedes cambiar los tamaños, las variantes de dispositivo y el propio circuito.
- Solo se permiten instancias `X` de primitivas de sky130 (`sky130_fd_pr__*`, tamaños en micras) y de
  subcircuitos definidos en el mismo archivo. Cada transistor y cada condensador indica
  `w=` y `l=`, cada resistencia `l=`. `m=` multiplica un dispositivo. Un transistor admite
  W hasta 100 um. Usa `m=` para dispositivos más anchos, como el dispositivo de paso.
- Un tamaño es un número simple o un `{name}` de una línea `.param name=number` dentro del
  subcircuito. Los nombres de parámetro son una de las letras w, l, m, n, r, c seguida de un número
  del 1 al 99, por ejemplo `w1` o `m1`. No se permiten expresiones.
- Sin R, C, L ni fuentes ideales, sin `.include`, `.model` ni `.option`. Cualquier otra línea se
  cuenta en `illegal_lines` y hace fallar el diseño.
- Dispositivos útiles: `sky130_fd_pr__nfet_01v8` y `sky130_fd_pr__pfet_01v8` (W de 0.42 a 100,
  L de 0.15 a 100) y sus variantes `_lvt` (la PMOS necesita L >= 0.35),
  `sky130_fd_pr__cap_mim_m3_1` (pines: top bottom, unos 2 fF por um2) y
  `sky130_fd_pr__res_xhigh_po_0p35` (pines: a b substrate, unos 2 kOhm por cada 0.35 um de longitud).
- Cada métrica es el peor caso en siete esquinas: tt, ss, ff, sf y fs a 27 C, y tt
  a -40 C y 125 C. Una métrica que no se puede medir en una esquina se omite, lo que
  invalida la prueba.
- Objetivo: minimizar `iq_ua`, la corriente tomada de vin menos la corriente de carga, con
  cualquiera de las dos cargas. Incluye los 10 uA de polarización.
- `vout_err_mv` es la mayor distancia de `vout` respecto a 1.2 V con cualquiera de las dos cargas.
- `load_reg_mv` es el cambio de `vout` entre 0.1 mA y 10 mA.
- `pm_deg` es el menor margen de fase del lazo con las dos cargas. Solo se informa
  cuando el lazo es de realimentación negativa a 1 Hz y su ganancia cruza 0 dB.
- `step_mv` es la mayor menos la menor tensión de salida durante el escalón de carga. Solo se
  informa cuando la salida vuelve a menos de 2 mV de donde empezó.
- `area_um2` es la suma de W * L * m de todos los transistores, condensadores y resistencias.
- `line_reg_mv` es el mayor cambio de `vout` a 10 mA mientras la entrada va de 1.62 V a
  1.98 V, es decir, 1.8 V con un 10 % menos y un 10 % más.
- `dropout_mv` es cuánto debe quedar la entrada por encima de la salida a 10 mA para que `vout` se
  mantenga dentro del 2 % (24 mV) de su valor con 1.8 V. Perder el control hacia arriba también cuenta.
- `psrr_db` es el rechazo de alimentación: cuántos dB más pequeño es en `vout` un rizado de `vin`.
  Es el valor más bajo entre 10 Hz y 1 MHz, con la peor de las dos cargas.
- `noise_uv` es el ruido de salida de 10 Hz a 100 kHz en microvoltios RMS, con la peor de las
  dos cargas. La tensión de referencia y la corriente de polarización del banco son ideales y no añaden.
- La regulación de línea, la caída, el rechazo de alimentación y el ruido no tienen límite aquí. Una
  petición puede poner uno. Solo la regulación de línea y la caída mueven la entrada de 1.8 V.
- `design/tune.json` nombra los tamaños que una búsqueda de dimensionado puede cambiar y sus rangos.
  Mantenlo al día con la netlist.
