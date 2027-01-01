Diseña un comparador con reloj de tipo StrongARM en SkyWater sky130A, con alimentación de 1.8 V.

- Edita `design/comparator.spice`. Mantén la interfaz:
  `.subckt comparator inp inn clk outp outn vdd vss`. El evaluador lee solo este archivo.
- Mientras `clk` está a nivel bajo, el comparador se reinicia y las dos salidas deben estar
  a nivel bajo. En el flanco de subida de `clk` decide: `outp` sube cuando `inp` está por
  encima de `inn`; en caso contrario sube `outn`. La decisión debe mantenerse hasta que `clk` baje.
- El banco de pruebas (`eval/tb.spice`) excita `clk` a 200 MHz a través de 200 ohm, mantiene
  las entradas en torno a 0.9 V y carga cada salida con 10 fF. Dispara ocho decisiones con
  diferencias de entrada de +5, -5, +5, -5, +300, -5, -300 y +5 mV.
- Una decisión cuenta cuando, 2.3 ns después del flanco de reloj, la salida correcta está por
  encima de 1.62 V y la otra por debajo de 0.18 V, y las dos salidas estaban por debajo de
  0.18 V justo antes del flanco.
- El diseño inicial es el latch StrongARM con una cola NMOS con reloj, un par de entrada NMOS,
  un latch de acoplamiento cruzado, cuatro interruptores de precarga PMOS y dos inversores de salida.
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
- Objetivo: minimizar `energy_fj`, la energía por decisión en femtojulios. Es la energía
  tomada de la alimentación más la energía tomada del excitador del reloj, promediada sobre los
  ocho periodos de reloj.
- `decisions_ok` es el número de decisiones correctas de ocho. Se exigen las ocho.
- `delay_ps` es el tiempo más largo desde que `clk` cruza 0.9 V hasta que la salida ganadora cruza
  0.9 V, en las seis decisiones de 5 mV. Solo se informa cuando las ocho decisiones son correctas.
- `edp` es `energy_fj * delay_ps / 1000`.
- `area_um2` es la suma de W * L * m de todos los transistores, condensadores y resistencias.
- `offset_mv` es la diferencia de entrada con la que la decisión cambia de lado. Trece decisiones
  la van cercando, hasta 0.03 mV. La prueba fija no tiene desajuste, así que un diseño simétrico
  da casi cero. La simulación de 100 chips da a cada transistor su propia pequeña
  diferencia, y ahí el offset dice qué entrada mínima puede decidir aún cada chip.
- `noise_uv` es el ruido térmico en la entrada en microvoltios RMS, en la esquina típica y a
  27 C. Una entrada de ese tamaño se decide mal más o menos una vez de cada seis. Sale de
  simulaciones transitorias que ponen una carga pequeña en cada transistor en catorce momentos de
  una decisión y leen cuánto se mueve la decisión. El ruido flicker se deja fuera. Solo se informa
  en un diseño que espera una perturbación cuando no tiene entrada.
- El ruido no tiene límite aquí. Una petición puede poner uno.
- `design/tune.json` nombra los tamaños que una búsqueda de dimensionado puede cambiar y sus rangos.
  Mantenlo al día con la netlist.
