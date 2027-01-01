Diseña un demultiplexor de longitud de onda TE pasivo 1×4 en un dado de ejemplo
de 900 × 740 µm. Edita solo design/wdm4.json. Especifica las longitudes adicionales de los brazos
inferiores en µm sobre una cuadrícula de 2 nm. Usa 40–70 para root_um y 18–38 para upper_um y lower_um.
La raíz separa los canales impares de los pares. Cada interferómetro de la segunda etapa
selecciona una de dos longitudes de onda con una rama en Y de EBeam y un MMI 2×2.

Encamina 1542.5, 1547.5, 1552.5 y 1557.5 nm a CH1, CH2, CH3 y CH4.
La matriz derecha, de arriba abajo, es REF_OUT, CH1, CH3, CH2, CH4, LONG_OUT.
La matriz izquierda usa una posición de cada dos para REF_IN, INPUT y LONG_IN.
El paso es de 127 µm dentro de cada matriz. Las coordenadas identifican los pines de guía de onda
de los acopladores de rejilla, no los puntos de incidencia de la fibra. Los dos caminos directos son
referencias de pérdida sin acoplar. El contorno 900/0 y el texto 901/0 son capas de documentación.

Maximiza la potencia mínima de la salida deseada dividida entre la potencia más fuerte de una
salida no deseada, en dB. Los límites de pérdida se aplican al canal deseado. Muestrea
cada longitud de onda objetivo y ±0.1 nm, en el caso nominal y en las ocho combinaciones de errores
diferenciales de brazo de ±10 nm. Este es un estudio discreto con modelos compactos. En el modelo strip
de la UBC, n_eff = 2.38 y n_g = 4.30 a 1.55 µm. Un solo acoplador de rejilla tiene
6 dB de pérdida nominal en el centro. Las estimaciones en el chip descuentan los dos modelos de rejilla.

Este banco comprueba la conectividad y la geometría del GDS. No evalúa los
cambios de polarización, la deriva térmica, las reflexiones más allá de los modelos suministrados,
el rendimiento del proceso, la alineación del encapsulado, el LVS óptico ni el DRC de la fundición.
