Diseña un contador de unos de 32 bits con salida registrada en Verilog sintetizable para sky130_fd_sc_hd.

- Edita o añade archivos `.v` en `design/`. El módulo superior debe seguir siendo
  `popcount32(clk, a[31:0], count[5:0])`.
- `count` debe ser igual al número de unos de `a`, de 0 a 32, un ciclo de reloj después de que `a` se
  muestree. Llega una palabra nueva en cada flanco de subida de `clk`. No hay reset.
- Escribe RTL simple. No instancies celdas estándar: la simulación RTL no las carga.
- El evaluador (`eval/run.py`) ejecuta cinco pasos:
  1. Simula 4104 palabras dirigidas y aleatorias con Icarus Verilog y `eval/tb.v`.
     La entrada cambia después de cada flanco de subida para comprobar que la salida conserva el recuento muestreado.
  2. Sintetiza con un script fijo de Yosys (`synth -flatten; dfflibmap; abc`).
  3. Simula la netlist sintetizada con el mismo banco de pruebas.
  4. Comprueba simbólicamente todas las palabras binarias en las puertas sintetizadas con Yosys y ABC.
     Para cualquier estado inicial, la salida tras el flanco de subida debe dar el número de unos
     muestreados, independientemente de la palabra siguiente. Usa solo flancos de subida de `clk`.
     Si hay una celda no admitida, la prueba no es concluyente o se agota el tiempo, no se asigna puntuación.
  5. Analiza la temporización de la netlist con OpenSTA a tt, 25 C, 1.8 V sin parásitos de interconexión.
     Las entradas y las salidas se temporizan respecto al reloj con retardo externo cero.
- Cuando Studio construye el layout, `eval/layout.py` también coloca y conecta las puertas y comprueba formas,
  conexiones, función y tiempos con los cables, hasta 1.6 V a 100 C.
- `tests_passed` es 1 solo cuando se superan las dos simulaciones y la comprobación de todas las palabras.
  Si se detecta un recuento incorrecto, consulta la entrada en el registro y en `witness.json`.
- Objetivo: minimizar `adp` = área de celdas [um2] * periodo de reloj mínimo [ns] / 1000.
- `area_um2` es el área de celdas estándar sintetizada, biestables incluidos. `delay_ns` es el
  periodo de reloj mínimo y debe ser de 10 ns o menos. `cells` se informa a título informativo.
- Tú controlas la estructura: cadena de sumadores, árbol de sumadores completos, consulta de grupos pequeños
  y cómo se comparte la lógica. La latencia sigue siendo de un ciclo.
