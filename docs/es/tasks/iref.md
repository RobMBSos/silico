Diseña una referencia de corriente autopolarizada en SkyWater sky130A para una alimentación de 1.6 V a 2.0 V.

- Edita `design/iref.spice`. Mantén la interfaz: `.subckt iref iout vdd vss`.
  El evaluador lee solo este archivo.
- La referencia entrega su corriente de salida por `iout`. El banco de pruebas (`eval/tb.spice`)
  mantiene `iout` a 0.9 V y mide la corriente que entra en esa carga. Objetivo:
  el `iout_ua` de `[test]` en `task.toml`, 5 uA si la petición no pide otra corriente.
- El banco de pruebas sube vdd en rampa de 0 V a 1.6 V en 10 us y después mantiene 1.6 V, 1.8 V y 2.0 V
  durante unos 20 us cada uno. No hay entrada de polarización: el circuito debe arrancar solo, y la
  corriente debe haberse estabilizado dentro del 1 por ciento antes de leerse.
- El diseño inicial es un multiplicador beta: dos dispositivos NMOS con una relación de anchos de 1 a 4,
  una resistencia de polisilicio en la fuente del ancho, un espejo PMOS y un circuito de arranque
  de tres transistores. Puedes cambiar los tamaños, las variantes de dispositivo y el propio circuito.
- Solo se permiten instancias `X` de primitivas de sky130 (`sky130_fd_pr__*`, tamaños en micras) y de
  subcircuitos definidos en el mismo archivo. Cada transistor y cada condensador indica
  `w=` y `l=`, cada resistencia `l=`. `m=` multiplica un dispositivo.
- Un tamaño es un número simple o un `{name}` de una línea `.param name=number` dentro del
  subcircuito. Los nombres de parámetro son una de las letras w, l, m, n, r, c seguida de un número
  del 1 al 99, por ejemplo `w1` o `l12`. No se permiten expresiones.
- Sin R, C, L ni fuentes ideales, sin `.include`, `.model` ni `.option`. Cualquier otra línea se
  cuenta en `illegal_lines` y hace fallar el diseño.
- Dispositivos útiles: `sky130_fd_pr__nfet_01v8` y `sky130_fd_pr__pfet_01v8` (W de 0.42 a 100,
  L de 0.15 a 100) y sus variantes `_lvt` (la PMOS necesita L >= 0.35),
  `sky130_fd_pr__res_xhigh_po_0p35` (unos 2 kOhm por cada 0.35 um de longitud) y
  `sky130_fd_pr__res_high_po_0p35` (unos 0.3 kOhm por cada 0.35 um). Pines de la resistencia: a b substrate.
- Siete simulaciones: tt, ss, ff, sf y fs a 27 C, y tt a -40 C y 125 C. Una métrica que
  no se puede medir en una simulación se omite, lo que invalida la prueba.
- Objetivo: minimizar `supply_pct`. En cada simulación es la mayor menos la menor de las
  tres corrientes a 1.6 V, 1.8 V y 2.0 V, como porcentaje de la corriente a 1.8 V.
  El valor que se informa es el mayor de las siete simulaciones.
- `iout_ua` es la corriente a tt, 27 C y 1.8 V. Debe quedar a un
  20 % del objetivo como mucho: de 4 uA a 6 uA para 5 uA.
- `temp_pct` es la dispersión de la corriente a 1.8 V entre -40 C, 27 C y 125 C a tt, como
  porcentaje de `iout_ua`. `process_pct` es la misma dispersión entre las cinco esquinas a 27 C.
- `power_uw` es la mayor corriente de alimentación a 1.8 V por 1.8 V. Incluye la corriente de salida.
- `area_um2` es la suma de W * L * m de todos los transistores, condensadores y resistencias.
- `design/tune.json` nombra los tamaños que una búsqueda de dimensionado puede cambiar y sus rangos.
  Mantenlo al día con la netlist.
