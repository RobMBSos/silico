Diseña un multiplicador sin signo de 16 x 16 en Verilog sintetizable para sky130_fd_sc_hd.

- Edita o añade archivos `.v` en `design/`. El módulo superior debe seguir siendo
  `mul16(clk, rst, in_valid, a[15:0], b[15:0], out_valid, p[31:0])`.
- Puede llegar una entrada nueva en cada ciclo de reloj (`in_valid` a nivel alto); no hay contrapresión.
  Cada una debe producir `out_valid` con `p = a * b` tras una latencia fija de 0 a 8
  ciclos, en orden. `rst` es síncrono y activo a nivel alto. Mientras esté activo, no se aceptan
  entradas y la señal de salida válida debe permanecer a nivel bajo. Un solo flanco
  ascendente con el reset activo cancela todos los productos pendientes, incluso
  con el pipeline lleno.
- El evaluador (`eval/run.py`) simula el banco de pruebas con Icarus Verilog, sintetiza
  con un script fijo de Yosys (`synth -flatten; dfflibmap; abc`) y analiza la temporización de la netlist con
  OpenSTA en la esquina tt 25 C 1.8 V sin parásitos de interconexión. Las entradas y las salidas se
  temporizan respecto al reloj con retardo externo cero.
- La netlist sintetizada debe pasar el mismo banco de pruebas con la misma latencia.
  No basta con código que solo ve el simulador. Cada registro usa el flanco de subida
  de la propia entrada de reloj. No se admiten latches ni relojes derivados, inhibidos
  o invertidos porque la medida del periodo supone un único reloj.
- Objetivo por defecto: minimizar ADP = área de celdas [um2] * periodo de reloj mínimo [ns] / 1000.
- Tú controlas la arquitectura (recodificación de Booth, árboles de Wallace o de Dadda, elección
  de compresores, sumador final, dónde van los registros de pipeline). Los biestables cuentan como área.

El task.toml revisado define el objetivo activo y cualquier límite físico. Un objetivo de reloj exige además setup y hold extraídos, comprobaciones físicas y simulación de puertas.
