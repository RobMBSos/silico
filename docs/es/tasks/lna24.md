Diseña un amplificador de bajo ruido de 24 GHz para un receptor de radar en IHP SG13G2 con sus
transistores bipolares de SiGe, alimentación de 2.0 V y puertos de 50 ohm.
El radar exige S21 >= 18 dB, NF <= 3 dB y Pdc <= 20 mW.

- Edita `design/lna24.spice`. Mantén la interfaz: `.subckt lna rfin rfout vdd vss`.
- Los dos puertos de RF son de 50 ohm y están a 0 V DC, así que el diseño necesita sus propios
  bloqueos de DC y su propia generación de polarización a partir de vdd. No hay pin de polarización.
- Solo instancias `X` de estos elementos, o de subcircuitos que definas en el mismo archivo:
  el transistor bipolar `npn13G2` (pines c b e substrate; `Nx=8`, de 1 a 10 emisores de 0.07 x 0.9 um),
  `sg13_lv_nmos`, `sg13_lv_pmos` (pines d g s b; `w=160u l=0.13u ng=32 m=1`, L >= 0.13u),
  las resistencias `rhigh` (unos 1.4 kohm/cuadrado), `rppd` (unos 260 ohm/cuadrado), `rsil`
  (pines a b substrate; `w=0.5u l=8u m=1 b=0`), el condensador MIM `cap_cmim` (pines top bottom;
  `w=13u l=13u m=1`, unos 1.5 fF/um2) y el inductor `ind` (pines a b; `l=0.5n`).
  Para comparar diseños, el modelo de bobina `ind` supone un pico de Q cercano a 10 a 24 GHz.
  Es una hipótesis de diseño. Se desconoce la geometría y no se ha extraído la bobina.
  Las pérdidas en serie y en paralelo hacen que Q baje por encima de la banda. Sin elementos ideales.
- Se mide: el peor caso en cinco esquinas y en 24.0-24.25 GHz. En las esquinas `hbt_wcs` y
  `hbt_bcs` se mueven juntos los transistores, resistencias, condensadores y alimentación (1.9 y 2.1 V).
  `mu` es el factor de estabilidad mínimo de 0.1 a 100 GHz. `l_total_nh` es la suma de
  todas las inductancias.
- Objetivo: minimizar `nf_db` cumpliendo todos los límites.
- La tensión de ruptura de `npn13G2` es de 1.6 V con la base abierta. El cascodo reparte la alimentación
  entre dos transistores. Mantén cada colector por debajo de esa tensión, vista desde su emisor.
- `rppd` admite como máximo 1.2 mA por um de ancho y `rhigh` 0.6 mA. La prueba no lo comprueba.
- Empieza por XQ1 y su corriente. Más emisores con la misma corriente bajan la resistencia de base y
  el ruido. Ajusta XLb para la adaptación, y XLe para adaptar sin perder ganancia.
  Los 18 pH de XLe representan una conexión corta. Comprueba esa hipótesis con el layout.
- XRp baja el Q de la carga, para que S22 cumpla en todas las esquinas. Cuesta ganancia.
- Usa `design/tune.json` para explorar la polarización y la adaptación con la misma prueba.
