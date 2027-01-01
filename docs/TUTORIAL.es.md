# De cero a un layout verificado

[English](TUTORIAL.md)

Esta página te lleva de un ordenador vacío a un bloque de chip enrutado y comprobado, con un archivo GDSII.
No necesitas cuenta en ningún modelo ni experiencia en diseño de chips. Las pruebas y el layout se miden en tu ordenador con herramientas de simulación. No se fabrica nada.

El bloque es un multiplicador de 16 por 16 bits en el proceso abierto SkyWater SKY130.
Ejecutarás cuatro pruebas de diseño, conservarás la mejor, generarás su layout y descargarás un archivo verificado.

| | |
| --- | --- |
| Tiempo | Unos seis minutos de cálculo en un ordenador con Apple silicon una vez instaladas las herramientas. La primera descarga depende de tu conexión |
| Disco | 11.5 GB para la imagen de herramientas, más unos 0.4 GB para la ejecución y la generación |
| Ordenador | Cuatro CPU y 8 GB de memoria para Docker. Probado en macOS con Apple silicon |
| Coste | No se llama a ningún proveedor, así que no hay cargos de proveedor. La descarga usa tu conexión |
| Resultado | Un ZIP con el diseño, el GDSII enrutado, los informes y un manifiesto de hashes |

¿No conoces los términos? En Studio, **Guía → Glosario** define PDK, DRC, LVS, GDS y los demás.

## Mira primero una ejecución grabada

Con Python 3.11 o posterior puedes ver las mismas cuatro pruebas antes de instalar nada más. Ejecuta esto desde la carpeta del proyecto.

```sh
python3 -m harness ui
```

Abre http://127.0.0.1:8765/#welcome y elige **Leer una ejecución grabada**. Esos números se midieron con anterioridad y vienen con Silicø. No se simula nada en tu ordenador, y con una grabación no se puede generar un layout ni descargar un diseño. Si `python3` es demasiado antiguo, usa uno más reciente por su nombre, como `python3.11`. Pulsa Ctrl+C en Terminal antes de seguir, porque Studio usa el mismo puerto en el paso 2.

### Primera simulación opcional sin Docker

Si tienes Icarus Verilog, ejecuta `python3 -m harness --lang es demo` desde la misma carpeta. Compila dos pequeños búferes de tramas y usa un banco de pruebas para ambos. La versión defectuosa debe fallar en 60 comprobaciones. La corrección entrega 250 tramas, descarta 419 y borra dos durante los reinicios. En Studio también puedes elegir **Simular un búfer → Simular las dos versiones**. [Consulta el código y la explicación](release/RTL.md). El ejercicio del multiplicador utiliza otras herramientas.

## 1. Instala cuatro herramientas

| Herramienta | Para qué | macOS | Linux |
| --- | --- | --- | --- |
| [Git](https://git-scm.com/) | Registra cada cambio conservado | `brew install git` | `sudo apt install git` |
| [uv](https://docs.astral.sh/uv/) | Ejecuta la parte de Python | `brew install uv` | Consulta la página de uv |
| [Docker](https://www.docker.com/) | Ejecuta las herramientas de chip en un contenedor | Docker Desktop | [Docker Engine](https://docs.docker.com/engine/install/) |
| [Gitleaks](https://github.com/gitleaks/gitleaks) 8.24+ | Impide que los secretos lleguen a un modelo | `brew install gitleaks` | Consulta la página de Gitleaks |

Dile a Git quién eres. Solo se hace una vez.

```sh
git config --global user.name "Your Name"
git config --global user.email you@example.com
```

Después comprueba el ordenador. Esto no instala ni descarga nada.

```sh
bash scripts/start.sh --check
```

Cada línea indica `ready` o `missing`, con el comando que corrige lo que falta. Repite hasta que solo falte la imagen de simulación. La comprobación termina entonces con **Almost ready**.

## 2. Inicia Studio

```sh
bash scripts/start.sh
```

En macOS puedes abrir **Start Silico.command** en su lugar.
El primer inicio pregunta qué herramientas instalar. Elige **1**, todas las herramientas de chip. Este tutorial las necesita para la síntesis y el layout, y la opción pequeña no puede ejecutarlo. La descarga es de 11.5 GB y contiene los simuladores, las herramientas de síntesis y de layout y los kits de proceso. Si se corta, ejecuta otra vez el mismo comando.
Cuando aparezca la dirección, abre http://127.0.0.1:8765/#welcome en un navegador. Studio solo escucha en tu propio ordenador. Si el puerto está en uso, ejecuta `SILICO_PORT=8865 bash scripts/start.sh` y usa ese número en la dirección.

## 3. Ejecuta cuatro pruebas

1. Elige **Ejecutar cuatro pruebas aquí** en la página de inicio. Se abre el cuadro **Pruebas guiadas** con **Multiplicador** seleccionado.
2. El cuadro de diálogo comprueba Git, Docker, la imagen y Gitleaks. Cuando todas las líneas estén listas, elige **Ejecutar cuatro pruebas**.

Studio mide el diseño inicial y después cuatro variantes. Cada variante divide la multiplicación en tramos de un ancho distinto y añade un registro entre los tramos y la suma final.
Todos los diseños pasan por los mismos pasos fijos en un contenedor con la red desactivada. Son un banco de pruebas, la síntesis a celdas de SKY130, el mismo banco de pruebas sobre las puertas sintetizadas y el análisis estático de temporización.
Las cinco mediciones tardaron unos 30 segundos en el ordenador de referencia, con Apple silicon. La página las marca como **Ejecución en vivo**.

## 4. Lee el resultado

La pestaña **Ejecuciones** muestra una fila por diseño.

| Diseño | Puntuación | Veredicto |
| --- | --- | --- |
| Diseño inicial | 62.41 | Diseño inicial |
| Tramos de 6 bits | 57.59 | Conservado |
| Tramos de 8 bits | 63.45 | Descartado |
| Tramos de 10 bits | 54.20 | Conservado |
| Tramos de 7 bits | 52.40 | Conservado |

- La puntuación es el área de celdas en µm² por el periodo de reloj más corto en ns, dividido entre 1000. Cuanto más baja, mejor.
- Un diseño debe cumplir primero los límites. Tiene que superar el banco de pruebas y dar el resultado en un máximo de 8 ciclos de reloj. Un diseño que los cumple siempre gana a uno que falla.
- **Conservado** significa que el diseño cumplió los límites y superó al mejor hasta ese momento. **Descartado** significa que midió peor. Pasa el cursor sobre la palabra para ver el motivo.
- Abre una fila para ver todas las mediciones y el cambio exacto en el código fuente.

La mejor puntuación tiene un precio. La tabla siguiente compara el diseño inicial con el de 7 bits.

| Medición | Diseño inicial | Tramos de 7 bits |
| --- | --- | --- |
| Área de celdas | 9,062 µm² | 10,128 µm² |
| Periodo de reloj más corto, antes del layout | 6.89 ns | 5.17 ns |
| Ciclos de reloj hasta el resultado | 1 | 2 |

La puntuación baja un 16% porque el reloj puede ser más rápido, mientras que el área crece un 12% y el primer resultado tarda un ciclo más. Los dos diseños aceptan números nuevos en cada ciclo. Si necesitas el resultado tras un ciclo, fija antes ese límite.

Con la misma imagen de herramientas, tus puntuaciones deberían coincidir con un margen del 0.1% y deberían conservarse las mismas pruebas. Tres ejecuciones repetidas en el ordenador de referencia coincidieron. Las páginas en inglés [Benchmarks](release/BENCHMARKS.md) y [Reproduce the measurements](release/REPRODUCIBILITY.md) tienen la comparación completa y explican cómo comprobar la tuya.

## 5. Genera el layout

Las pruebas usaron estimaciones de síntesis. Ahora coloca y enruta de verdad el diseño conservado.

1. En **Ejecuciones**, elige **Generar layout**. Se abre la pestaña **Layout** con esta ejecución seleccionada.
2. Mantén el periodo de reloj de 20 ns y elige **Generar y verificar**.

La generación vuelve a medir primero el diseño guardado. Un diseño que haya cambiado desde la ejecución no se puede generar.
Después coloca las celdas, enruta las conexiones, extrae los parásitos y ejecuta las comprobaciones. Cubren las reglas de diseño (DRC) en Magic y KLayout, layout frente a esquemático (LVS) en Netgen, reglas de antena y temporización de setup y de hold en las esquinas de proceso con las conexiones extraídas.
También simula las puertas enrutadas con el mismo banco de pruebas.
Esto tardó unos cinco minutos en el ordenador de referencia.

Si la generación falla, **Descargar los archivos, sin verificar** te da el registro y lo que dejó. No se ofrece ningún ZIP verificado.

## 6. Inspecciónalo

La pestaña **Layout** muestra el bloque enrutado.

- Arrastra para desplazarte y usa **+** y **−** para acercar y alejar. **Encajar** vuelve al bloque completo.
- Activa y desactiva capas. Haz clic en una celda para ver su nombre.
- **Medir** da la distancia entre dos puntos en micrómetros.
- Los rectángulos rojos marcan errores de reglas de diseño. Una generación correcta no tiene ninguno.

La generación de referencia del 30 de diciembre de 2026 dio estos resultados.

| Medición | Valor |
| --- | --- |
| Tamaño del bloque | 0.197 mm por 0.207 mm, 0.041 mm² |
| Errores de reglas de diseño, Magic y KLayout | 0 |
| Errores de LVS, de enrutado y de antena | 0 |
| Errores de slew, de fanout y de capacidad | 0 |
| Holgura de setup a 20 ns | 3.22 ns |
| Holgura de hold | 0.105 ns |
| ZIP verificado | 17 archivos, 3.5 MB |

Estas cifras proceden de un solo ordenador con Apple silicon. En el tuyo, todos los recuentos de errores también deben ser cero y las dos holguras deben ser positivas. Las cifras de holgura no se han comparado entre máquinas.
El layout se generó y se comprobó para un reloj de 20 ns. Los 5.17 ns del paso 4 son una estimación sin conexiones, no un reloj que este layout haya demostrado.

## 7. Descarga el ZIP verificado

Elige **Descargar ZIP verificado**. Contiene el código fuente del diseño, la prueba fija, el GDSII enrutado, los resultados y `manifest.json` con las mediciones y un hash SHA-256 de cada uno de los demás archivos. `README.txt` tiene el comando de Docker que repite la prueba sin Studio.
Studio solo ofrece la descarga cuando todas las comprobaciones son correctas y los archivos siguen coincidiendo con sus hashes.

## Lo que tienes y lo que no

Tienes un bloque colocado, enrutado y limpio según las reglas abiertas de SKY130, con la temporización comprobada sobre las conexiones extraídas.

No tienes un chip listo para fabricación. Este bloque no tiene anillo de pads, ni anillo de sellado, ni encapsulado, ni la aprobación final de la fundición. `chip die` genera y comprueba un dado completo alrededor de un diseño digital en GF180MCU, y `chip shuttle` escribe y genera un proyecto de Tiny Tapeout para un shuttle compartido. Los dos son experimentales y no envían nada. Consulta [Generación del dado completo](../README.es.md#generación-del-dado-completo) y [Exportación para shuttle compartido](../README.es.md#exportación-a-un-shuttle-compartido). La simulación de puertas usa celdas de retardo cero. No se han medido el consumo, el calor ni el comportamiento en silicio. Trata el resultado como un bloque comprobado y dilo así cuando lo compartas.

## Próximos pasos

- **Cambia el diseño con un modelo.** Elige **Ejemplos → Multiplicador**, escribe una petición y después **Revisar y ejecutar**. Un modelo alojado recibe los archivos del diseño y usa la cuota de tu cuenta, así que lee la revisión antes de aprobarla. Consulta [Usa tus propias cuentas de proveedor](START.es.md#usa-tus-propias-cuentas-de-proveedor). Para que el diseño no salga de este ordenador, usa un [modelo local](START.es.md#usar-un-modelo-local).
- **Fija un límite de tamaño.** En **Límites**, aplica una huella, por ejemplo de 1 mm por 1 mm. Los candidatos que no caben fallan. Consulta [Fija un límite físico](START.es.md#fija-un-límite-físico).
- **Prueba un bloque analógico.** **Pruebas guiadas → OTA analógico** sigue los mismos pasos para un amplificador, con un layout apareado y extracción.
- **Trae tu propio bloque.** `uv run chip new-task analog/bias` escribe un punto de partida que funciona. Consulta [Añadir una tarea](../README.es.md#añadir-una-tarea).
- **Trabaja desde un terminal.** `uv run chip eval mul16` mide el diseño actual. Consulta [Usa la línea de comandos](START.es.md#usa-la-línea-de-comandos).
- **Resuelve un problema.** La guía enumera los mensajes habituales y qué hacer. Consulta [Si algo falla](START.es.md#si-algo-falla).
