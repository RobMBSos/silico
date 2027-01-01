Diseña un amplificador operacional de transconductancia en SkyWater sky130A, con alimentación de 1.8 V.

- Edita `design/ota.spice`. Mantén la interfaz: `.subckt ota vinp vinn vout vdd vss ibias`.
- El banco de pruebas (`eval/tb.spice`) inyecta 10 uA desde vdd en `ibias`, mantiene las entradas
  a 0.9 V de modo común, carga `vout` con 2 pF y mide la respuesta AC en lazo abierto.
- Solo se permiten instancias `X` de primitivas de sky130 (`sky130_fd_pr__*`, las unidades son micras:
  `w=2 l=0.5`, `nf` y `m` opcionales) y de subcircuitos que definas en el mismo archivo.
  Sin R, C, L ni fuentes ideales, sin `.include`, sin `.param`. Dispositivos útiles:
  `sky130_fd_pr__nfet_01v8`, `sky130_fd_pr__pfet_01v8` (L >= 0.15), sus variantes `_lvt`,
  `sky130_fd_pr__cap_mim_m3_1` (pines: top bottom, `w= l=`), `sky130_fd_pr__res_xhigh_po_0p35`
  (pines: a b substrate, `l=`).
- Escribe cada dimensión una sola vez, como número sin unidades, comillas ni llaves.
  Los multiplicadores y el número de dedos son enteros. Cada dispositivo debe estar
  dentro de un subcircuito. Deja un espacio a cada lado del signo de dólar en los comentarios.
- La salida debe estar en fase con la entrada positiva. Una salida invertida no pasa.
- Cada métrica es el peor caso en siete esquinas (tt/ss/ff/sf/fs a 27 C, tt a -40 C
  y 125 C). Una métrica que no se puede medir en una esquina hace fallar el diseño.
- Objetivo: FOM = ancho de banda de ganancia unidad [MHz] * 2 pF / corriente de alimentación [mA].
- La corriente de alimentación suma la de VDD y la corriente continua positiva que entrega
  la fuente de entrada de 0,9 V. La potencia se calcula con la tensión de cada fuente.
  La corriente devuelta a la entrada no se descuenta. La tensión continua de polarización
  debe quedar entre masa y VDD.
- `gate_area_um2` es la suma de W*L*m de todos los transistores. Cada subcircuito cuenta tantas veces como se utilice.
- La evaluación solo de esquemático acepta cualquier topología admitida. Cuando se piden límites
  físicos o la generación del layout, conserva la topología, los nombres de instancia,
  las conexiones y los modelos de dispositivo suministrados. Usa W/L apareados en XM1/XM2 y XM3/XM4.
  Usa w= y l= numéricos simples en µm sobre la cuadrícula de 0.005 µm, W 1–48 y L 0.5–2.
- El task.toml revisado especifica el objetivo activo y cualquier condición adicional.
