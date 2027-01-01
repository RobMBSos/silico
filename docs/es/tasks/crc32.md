Diseña un registro CRC-32 que toma un byte por ciclo de reloj, en Verilog sintetizable para sky130_fd_sc_hd.

- Edita o añade archivos `.v` en `design/`. El módulo superior debe seguir siendo
  `crc32(clk, rst, en, data[7:0], crc[31:0])`.
- El CRC es el de IEEE 802.3 (Ethernet, zip, PNG): polinomio reflejado 0xEDB88320,
  valor inicial 0xFFFFFFFF, resultado invertido. Los bytes "123456789" dan 0xCBF43926.
- `rst` es síncrono y activo a nivel alto. Empieza un mensaje nuevo y tiene prioridad sobre `en`.
  Tras un reset sin haber tomado ningún byte, `crc` vale 0x00000000.
- En un flanco de subida con `en` a nivel alto y `rst` a nivel bajo, el diseño toma el byte de `data`.
  Con `en` a nivel bajo conserva su estado. Puede llegar un byte en cada ciclo de reloj.
- `crc` muestra el CRC de todos los bytes tomados desde el último reset. Debe ser válido antes
  del siguiente flanco de subida después de tomar el byte.
- Escribe RTL simple. No instancies celdas estándar: la simulación RTL no las carga.
- El evaluador (`eval/run.py`) ejecuta cuatro pasos:
  1. Simula el RTL con `eval/tb.v` en Icarus Verilog. Comprueba la respuesta conocida anterior,
     un pulso de reset entre flancos de subida, un mensaje vacío y 6000 ciclos aleatorios con pausas y resets.
  2. Sintetiza con un script fijo de Yosys (`synth -flatten; dfflibmap; abc`).
  3. Simula la netlist sintetizada con el mismo banco de pruebas.
  4. Analiza la temporización de la netlist con OpenSTA a tt, 25 C, 1.8 V sin parásitos de interconexión.
     Las entradas y las salidas se temporizan respecto al reloj con retardo externo cero.
- Cuando Studio construye el layout, `eval/layout.py` también coloca y conecta las puertas y comprueba formas,
  conexiones, función y tiempos con los cables, hasta 1.6 V a 100 C.
- `tests_passed` es 1 solo cuando las dos simulaciones son correctas. En caso contrario no se informa de nada más.
- Objetivo: minimizar `adp` = área de celdas [um2] * periodo de reloj mínimo [ns] / 1000.
- `area_um2` es el área de celdas estándar sintetizada, biestables incluidos. `delay_ns` es el
  periodo de reloj mínimo y debe ser de 5 ns o menos. `cells` se informa a título informativo.
- El diseño inicial usa una tabla de consulta de 256 entradas, como hace el software. Tú controlas la
  estructura: las ecuaciones XOR por bit, cómo se comparten los términos, cómo se guarda el estado y cómo
  se aplican el reset y la habilitación.
