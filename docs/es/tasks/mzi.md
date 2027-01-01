Diseña un interferómetro Mach–Zehnder pasivo 1×1 para una guía de onda strip TE en
la adaptación de la UBC del PDK SiEPIC EBeam. Edita solo design/mzi.json.
Usa dos parámetros numéricos en micrómetros. imbalance_um es la longitud
adicional del brazo inferior (2–80, cuadrícula de 0.002). straight_um es el tramo
horizontal común a los dos brazos (10–300, cuadrícula de 0.001). Mantén las dos uniones en Y,
las ocho curvas y los seis tramos rectos. No se impone ningún tamaño de dado por defecto.

Deja pasar la luz a 1550 nm y suprímela a 1560 nm, salvo que los ajustes ópticos
revisados especifiquen otras longitudes de onda. Maximiza la peor relación de potencia
entre paso y rechazo en dB. El evaluador toma la mayor pérdida de paso y el menor contraste
en tres desviaciones del camino diferencial (nominal y ±10 nm por defecto).
El modelo strip de la UBC usa n_eff 2.38 y n_g 4.30 a 1.55 µm.
Mantén la longitud de onda de paso cerca de la interferencia constructiva y coloca la
longitud de onda de rechazo cerca de un nulo. Usa las longitudes de brazo reales ya ajustadas a la cuadrícula.

El espectro usa modelos compactos. Las generaciones completas ejecutan además una comprobación
independiente del divisor en 2D por índice efectivo. Ninguna de las dos cubre el acoplamiento a fibra,
la cualificación del proceso, la simulación de Maxwell del dispositivo completo ni la aprobación de fabricación.
