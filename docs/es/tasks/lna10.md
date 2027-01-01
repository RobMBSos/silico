Diseña un amplificador de bajo ruido de 10 GHz para un receptor de radar biomédico en IHP SG13G2
(CMOS de 130 nm), con alimentación de 1.2 V y puertos de 50 ohm.
El radar exige S21 >= 15 dB, NF <= 3 dB y Pdc <= 2 mW.

- Edita `design/lna10.spice`. Mantén la interfaz: `.subckt lna rfin rfout vdd vss`.
- Los dos puertos de RF son de 50 ohm y están a 0 V DC, así que el diseño necesita sus propios
  bloqueos de DC y su propia generación de polarización a partir de vdd. No hay pin de polarización.
- Solo instancias `X` de estos elementos, o de subcircuitos que definas en el mismo archivo:
  `sg13_lv_nmos`, `sg13_lv_pmos` (pines d g s b; `w=160u l=0.13u ng=32 m=1`, L >= 0.13u),
  las resistencias `rhigh` (unos 1.4 kohm/cuadrado), `rppd` (unos 260 ohm/cuadrado), `rsil`
  (pines a b substrate; `w=0.5u l=8u m=1 b=0`), el condensador MIM `cap_cmim` (pines top bottom;
  `w=13u l=13u m=1`, unos 1.5 fF/um2) y el inductor `ind` (pines a b; `l=2.5n`).
  Para comparar diseños, el modelo de bobina `ind` supone un pico de Q cercano a 10 a 10 GHz.
  Es una hipótesis de diseño. Se desconoce la geometría y no se ha extraído la bobina.
  Las pérdidas en serie y en paralelo hacen que Q baje por encima de la banda. Sin elementos ideales.
- Se mide: el peor caso en cinco esquinas de proceso y temperatura y en 9.925-10.075 GHz.
  `mu` es el factor de estabilidad mínimo de 0.1 a 20 GHz. `l_total_nh` es la suma de
  todas las inductancias.
- Objetivo: minimizar `nf_db` cumpliendo todos los límites.
- Empieza por el ancho y la corriente. Con 54.1 µm, XM1 conduce 1.43 mA en TT (26.4 µA/µm).
  Ajusta XLg para compensar la capacidad de puerta y XLs para adaptar sin perder ganancia.
  Los 10 pH de XLs representan una conexión corta. Comprueba esa hipótesis con el layout.
  Ajusta el cascodo, XLd y XCo juntos. Vigila S22 y la ganancia en caliente.
- Usa `design/tune.json` para explorar la polarización y la adaptación con la misma prueba.
