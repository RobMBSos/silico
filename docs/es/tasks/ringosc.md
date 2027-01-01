Diseña un oscilador en anillo con limitación de corriente en SkyWater sky130A, con alimentación de 1.8 V.

- Edita `design/ringosc.spice`. Mantén la interfaz: `.subckt ringosc out vdd vss ibias`.
  El evaluador lee solo este archivo. El subcircuito superior puede usar otros subcircuitos
  definidos en el mismo archivo, como hace el diseño inicial para su etapa de retardo.
- El banco de pruebas (`eval/tb.spice`) sube vdd en rampa de 0 a 1.8 V en 100 ns, inyecta una corriente
  de control desde vdd en `ibias` y carga `out` con 20 fF. El oscilador debe arrancar
  solo. Las mediciones usan diez periodos de `out` a partir de los 200 ns de una simulación de 600 ns.
- La corriente de control es de 10 uA. Una simulación más a 5 uA comprueba que fija la frecuencia.
- El diseño inicial tiene cinco etapas de inversor con limitación de corriente, un espejo de polarización
  y un buffer de salida de dos inversores. Puedes cambiar los tamaños, el número de etapas, las variantes
  de dispositivo y el propio circuito.
- Solo se permiten instancias `X` de primitivas de sky130 (`sky130_fd_pr__*`, tamaños en micras) y de
  subcircuitos definidos en el mismo archivo. Cada transistor y cada condensador indica
  `w=` y `l=`, cada resistencia `l=`. `m=` multiplica un dispositivo o una instancia de subcircuito.
- Un tamaño es un número simple o un `{name}` de una línea `.param name=number` dentro de un
  subcircuito. Los nombres de parámetro son una de las letras w, l, m, n, r, c seguida de un número
  del 1 al 99, por ejemplo `w1` o `l12`, y cada nombre se define una sola vez en el archivo.
  No se permiten expresiones.
- Sin R, C, L ni fuentes ideales, sin `.include`, `.model` ni `.option`. Cualquier otra línea se
  cuenta en `illegal_lines` y hace fallar el diseño.
- Dispositivos útiles: `sky130_fd_pr__nfet_01v8` y `sky130_fd_pr__pfet_01v8` (W de 0.42 a 100,
  L de 0.15 a 100) y sus variantes `_lvt` (la PMOS necesita L >= 0.35).
- Se simulan siete esquinas a 10 uA: tt, ss, ff, sf y fs a 27 C, y tt a -40 C
  y 125 C. Una métrica que no se puede medir en una esquina se omite, lo que invalida
  la prueba.
- Objetivo: minimizar `power_uw`, la mayor potencia media de alimentación entre las esquinas.
  Incluye la corriente de control.
- `freq_mhz` es la frecuencia en la esquina más lenta y debe alcanzar 100 MHz.
- `swing_v` es la menor tensión de salida de pico a pico entre las esquinas.
- `tuning_ratio` es la frecuencia a 10 uA dividida entre la frecuencia a 5 uA, a tt y 27 C.
- `mhz_per_uw` es la menor frecuencia por microvatio entre las esquinas. `spread_pct` es la
  diferencia entre la esquina más rápida y la más lenta como porcentaje de la más lenta.
- `area_um2` es la suma de W * L * m de todos los transistores, condensadores y resistencias.
- `design/tune.json` nombra los tamaños que una búsqueda de dimensionado puede cambiar y sus rangos.
  Mantenlo al día con la netlist.
