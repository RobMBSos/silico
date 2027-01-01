# Silicø · Chip Harness

[English](README.md) · [Instalación](docs/START.es.md) · [Tutorial](docs/TUTORIAL.es.md) · [Limitaciones](docs/release/KNOWN_LIMITATIONS.md) · [Cambios](CHANGELOG.md) · [Cómo contribuir](CONTRIBUTING.md)

**Beta pública 1 · 0.4.0b1**

Cambia el diseño de un chip, pruébalo con límites fijos y comprueba cuánto costó el cambio.

Silicø es un entorno para experimentar con el diseño de chips en tu ordenador. Simula el circuito original y cada alternativa en las mismas condiciones. Conserva juntos el código, las medidas y el motivo de cada decisión, también los intentos fallidos. Puedes modificar un circuito a mano, dejar que una búsqueda numérica elija sus dimensiones o pedir propuestas a un modelo de lenguaje. Los ejemplos incluidos no necesitan una cuenta de IA.

Está pensado para estudiantes, ingenieros e investigadores que quieran comprobar por qué una versión de un circuito superó a otra. Los resultados proceden de herramientas de simulación y de diseño físico. Nada de lo que se muestra aquí se ha medido en un chip fabricado.

> [!WARNING]
> **Lee esto antes de conectar un modelo o de confiar en un resultado.**
>
> - **Gasto.** Los modelos externos pueden agotar tu cuota y generar cargos en tu cuenta. Silicø no puede ver ni limitar tu factura. Fija primero un límite con tu proveedor y lee [cómo controlar el gasto](#controla-el-gasto).
> - **Datos.** Una ejecución con un modelo externo envía archivos del diseño, archivos de prueba, las notas seleccionadas y los resultados a los proveedores que elijas. Consulta [qué sale de tu ordenador](docs/release/SECURITY_AND_PRIVACY.md#what-leaves-your-computer).
> - **Verificación.** Un resultado correcto solo cubre las comprobaciones realizadas. Verifica el diseño por otra vía antes de depender de él. Ningún resultado de Silicø autoriza la fabricación.

## Pruébalo sin ningún modelo

Necesitas Python 3.11 o posterior. Descarga el ZIP del código fuente y su archivo `.sha256` desde la página de la versión, abre un terminal en esa carpeta y ejecuta

```sh
shasum -a 256 -c Silico-source-*.zip.sha256
unzip Silico-source-*.zip
cd Silico
python3 --version
```

La primera línea debe terminar en `OK`. En un Mac, `python3` puede ser una versión anterior, como la 3.9. En ese caso instala una más reciente y usa su nombre en los comandos siguientes, por ejemplo `python3.13`.

### Lee un resultado grabado

```sh
python3 -m harness ui
```

Abre `http://127.0.0.1:8765/#recorded`. Si prefieres las pantallas en español, pulsa **Español** en la cabecera. Studio indica **Ejemplo grabado, no una ejecución en vivo** y muestra cuatro cambios en un multiplicador de 16 × 16. Puede añadir que los midió una versión anterior. Deberías encontrar estas puntuaciones.

| Prueba | Cambio | Producto área-retardo | Decisión |
| --- | --- | ---: | --- |
| 0 | Original | 62,4085 | Inicio |
| 1 | Segmentos de 6 bits | 57,5877 | Conservar |
| 2 | Segmentos de 8 bits | 63,4483 | Descartar |
| 3 | Segmentos de 10 bits | 54,2025 | Conservar |
| 4 | Segmentos de 7 bits | 52,4036 | Conservar |

Cuanto menor, mejor. La puntuación multiplica el área de las celdas por el periodo mínimo de reloj estimado antes del diseño físico. La alternativa elegida la reduce un 16,03 %. A cambio, necesita un 11,76 % más de área de celdas y dos ciclos de reloj en lugar de uno. Abre cada prueba para leer el cambio y sus medidas.

Pulsa Ctrl+C para cerrar Studio. Si el puerto está ocupado, añade `--port 8791` y abre la dirección que aparece en el terminal.

### Ejecuta una simulación real

Este ejercicio compila dos versiones de un pequeño búfer de datos y prueba ambas en tu ordenador. Instala Icarus Verilog con `brew install icarus-verilog` en macOS o `sudo apt install iverilog` en Debian y Ubuntu. Después ejecuta

```sh
python3 -m harness demo
```

La salida debe incluir estas líneas.

```text
frame_guard_wrong.v · FAIL: 60 checks
frame_guard.v · SILICO_RESULT PASS 671/671
250 frames arrived intact, 419 were dropped and reset cleared 2 more.
```

Para leer los mensajes en español, usa `python3 -m harness --lang es demo`. La primera versión tiene un fallo de una línea introducido a propósito. La misma prueba debe rechazarla y aceptar la corrección. El comando solo devuelve cero si ocurren ambas cosas. No consulta ningún modelo ni necesita Docker.

**Un resultado correcto tiene límites.** En una comprobación aparte, un búfer alterado a propósito superó las 671 pruebas y aun así aceptó una suma de comprobación errónea con un mensaje de dos bytes. El ejercicio no cubre los tiempos de las puertas, el área ni las conexiones. Para tu propio diseño, [fija el número de comprobaciones previstas](docs/release/RTL.md#write-a-testbench-verdict) para que no pase una prueba que termine antes de tiempo, y consulta [qué salidas erróneas puede no detectar una prueba](docs/release/RTL.md#does-the-bench-notice-a-wrong-output). En el [ejercicio completo](docs/release/RTL.md) puedes ver el fallo, generar el layout y [comparar dos simuladores](docs/release/RTL.md#check-the-pins-with-two-simulators).

En Studio, elige **Simular un búfer → Simular las dos versiones** para hacer la misma prueba. Elige **Explorar un trazado guardado** para ver dónde colocaron las celdas las herramientas de SKY130. Pulsa **mem** o **crc** para localizar las celdas que guardan los datos o la suma de comprobación. Los registros de memoria, en azul, ocupan el 41 % del área de celdas.

![Colocación de las celdas del búfer. La memoria aparece en azul, los registros del CRC en naranja y la lógica y los búferes en gris.](docs/release/frame-guard.es.png)

¿Has instalado un paquete wheel local de Python? Usa `chip ui` y `chip demo`. La primera ejecución descomprime los ejemplos en una carpeta privada, y `chip workspace` muestra su ruta. Consulta [las distribuciones de Python](docs/release/INSTALLATION_MATRIX.md#python-distributions).

## Qué muestran los ejemplos

Cada mejora tuvo un coste o una condición. Estas cifras se midieron con la versión 0.3.0rc1, antes de esta beta.

| Ejemplo | Qué mejoró | Qué costó |
| --- | --- | --- |
| Multiplicador guiado, dos ciclos | El producto área-retardo antes del diseño físico bajó un 16,03 % | El área de celdas antes del diseño físico subió un 11,76 %. La latencia pasó de uno a dos ciclos. El peor margen de mantenimiento (hold) bajó de 2,274 a 0,105 ns |
| Multiplicador con salidas registradas, un ciclo | El producto área-retardo antes del diseño físico bajó un 35,56 %. El área de celdas colocadas bajó un 20,68 % y la superficie del bloque un 25,04 % | En la condición lenta, el margen de establecimiento (setup) bajó de 3,000 a 2,035 ns y la peor ruta de entrada tardó un 9,04 % más |
| Amplificador con extracción del layout | La peor figura de mérito subió un 6,50 % en siete comprobaciones a 1,8 V | El área creció un 65,57 % y la ganancia en el peor caso bajó 1,51 dB. Al añadir una comprobación a 1,62 V, quedó un 4,02 % por debajo del original |
| Dimensionado automático de tres circuitos | En diez pares de semillas, más propuestas cumplieron los límites en cada circuito | Sin ventaja constante en la puntuación frente a la búsqueda aleatoria. Los tres intervalos del beneficio incluyeron el cero |

Los dos multiplicadores de un ciclo cumplieron con un reloj de 20 ns y un retardo de entrada de 4 ns. Ambos incumplieron el tiempo de mantenimiento en las nueve condiciones cuando la entrada más temprana llegó a 0 ns. **Estos resultados no demuestran un aumento de velocidad.**

Hicimos dos instalaciones nuevas de cada formato de paquete en un único equipo ARM64 con la misma imagen de herramientas. Las nueve comparaciones coincidieron según las reglas documentadas y los experimentos no consultaron ningún modelo. Falta que otra persona los reproduzca en un segundo equipo físico. Puedes [repetir las medidas](docs/release/REPRODUCIBILITY.md) o leer [cómo cambió el multiplicador](docs/release/SEARCH.md#compare-designs-with-the-same-output-registers) y [qué ocurrió con el amplificador](docs/release/BENCHMARKS.md#did-the-improvement-survive-layout).

## Ayuda a probar la beta

Una beta sirve para descubrir qué falla en equipos y diseños que no hemos probado. No garantiza que los resultados sean correctos, ni una fecha de corrección, ni una versión estable.

1. Haz los dos ejercicios anteriores.
2. Elige un camino de [la tabla siguiente](#elige-tu-camino) y síguelo.
3. Cuéntanos el primer punto en el que algo falle, parezca incorrecto o cueste entenderlo.

Nadie ha completado todavía la instalación de todas las herramientas en un equipo físico con Linux, un Mac con Intel o Windows con WSL 2. Tampoco se han probado Docker Desktop ni Colima. Un informe sobre cualquiera de ellos ayuda, aunque todo haya funcionado. La [matriz de instalación](docs/release/INSTALLATION_MATRIX.md) indica qué se probó.

### Escribe un informe útil

Silicø no envía datos de uso. Solo sabemos lo que tú decidas contar. En la página de GitHub, abre **Issues → New issue** y elige un formulario. Están en inglés, pero puedes escribir en español.

| Qué has encontrado | Dónde comunicarlo |
| --- | --- |
| Algo falla, se detiene o muestra información incorrecta | **Bug** |
| Un diseño incorrecto pasa, uno correcto falla o una cifra está mal | **Wrong pass or measurement** |
| Una idea para un ejemplo o un cambio | **Proposal** |
| Todo funciona en un sistema aún sin probar | Abre un issue en blanco e indica el sistema y los ejercicios que completaste |
| Un problema que podría exponer datos o un equipo | Sigue la [política de seguridad](SECURITY.md). No publiques los detalles |

**Incluye** la salida de `python3 -m harness --version`, tu sistema operativo, el procesador y la aplicación de Docker, el comando exacto y la primera línea que no coincidió con lo que esperabas. Di si vuelve a ocurrir con un ejemplo incluido, como `mul16`.

**No incluyas** contraseñas, tokens, nombres de cuentas, direcciones de correo, nombres de carpetas personales, diseños privados ni nada sujeto a un acuerdo con una fundición o una empresa. Los issues son públicos. Revisa las capturas y los registros antes de pegarlos y no adjuntes nunca una carpeta de ejecución completa. Si el problema solo aparece en un diseño privado, reprodúcelo con uno incluido o inventado.

## Controla el gasto

Todo lo anterior funciona sin ningún modelo. Si decides usar uno externo, sigue antes estos pasos.

1. Fija un límite de gasto en la cuenta de tu proveedor. Solo el proveedor puede hacerlo cumplir.
2. Calcula cuánto cuesta una **propuesta o revisión completa**. Cada una puede hacer varias peticiones. Introduce esa cifra como coste de una llamada y fija un presupuesto mayor que cero.
3. Lee la lista de archivos y proveedores antes de aprobarla. Una sola aprobación puede cubrir varias rondas y enviar resultados nuevos en cada una.
4. Empieza con una propuesta y compara la estimación con la página de consumo de tu proveedor.

**El presupuesto es una estimación.** Silicø cuenta cada propuesta o revisión externa antes de iniciarla y multiplica el total por la cifra que introduces. Los intentos fallidos o interrumpidos también cuentan, porque pueden costar dinero. La estimación no incluye las pruebas de conexión, las peticiones al asistente, los consejos de diseño ni las sugerencias de artículos. Si anotas en Studio un cargo mayor para una prueba, se descuenta ese importe. Cada ejecución nueva lleva su propia cuenta.

**Antes de reanudar una ejecución**, comprueba el consumo en tu proveedor. Una ejecución reanudada mantiene los proveedores y los límites que aprobaste y vuelve a pedir permiso para compartir. En la línea de comandos, añade `--allow-remote` cada vez. Para cambiar de proveedor o subir un límite, inicia una ejecución nueva.

Para que un diseño no salga de tu ordenador, usa [un modelo local](#modelo-local) o una [búsqueda de dimensionado](#búsqueda-de-dimensionado) sin modelo.

## Elige tu camino

| Objetivo | Por dónde empezar | Qué necesitas |
| --- | --- | --- |
| Medir un diseño | **Pruebas guiadas** en Studio o los [experimentos de referencia](docs/release/REPRODUCIBILITY.md) | Todas las herramientas en Docker. Las pruebas de Studio también usan Git y Gitleaks |
| Comparar formas de buscar | [Propuestas para el multiplicador](docs/release/SEARCH.md) o [dimensionado del amplificador](docs/release/OTA_SEARCH.md) | Docker. La comparación de multiplicadores también usa Gitleaks |
| Cuestionar los resultados | [Contrastar el RTL con las puertas](docs/release/RTL.md#check-the-mapped-logic) o [dos simuladores analógicos](docs/release/OTA_SEARCH.md#check-two-simulators) | Todas las herramientas para medir de nuevo. Basta Python para revisar lo guardado |
| Generar el layout de tu Verilog | [El ejercicio del búfer](docs/release/RTL.md) y después **Herramientas → Circuitos digitales** | Icarus para simular. Todas las herramientas para el layout |
| Describir un diseño o pedir a un modelo que lo mejore | **+ Nuevo proyecto** en Studio | Un [modelo local](#modelo-local) o una [cuenta de un proveedor](#configuración-de-proveedores) |
| Leer artículos | `bash scripts/start.sh --research` | Python 3.11 o posterior, o uv. Puedes importar texto local sin conexión |
| Añadir un circuito | [Crea una tarea](#añadir-una-tarea) | Python y la imagen de Docker correspondiente |

Más abajo encontrarás la [línea de comandos](#cli), las [tareas incluidas](#tareas), los [dados completos](#generación-del-dado-completo), los [tiles para shuttle](#exportación-a-un-shuttle-compartido) y los [anillos de guarda](#anillos-de-guarda).

## Los cinco pasos

1. **Código.** Parte de un circuito incluido o abre un archivo Verilog o SPICE compatible.
2. **Límites.** Elige qué quieres mejorar y qué condiciones debe cumplir el resultado.
3. **Ejecución.** Simula el diseño original y cada propuesta con el mismo evaluador. El contenedor no tiene red.
4. **Resultados.** Compara las medidas y los costes. Un diseño que cumple los límites gana a uno que no los cumple. Si ambos los cumplen, gana la mejor puntuación.
5. **Layout.** Si el diseño lo permite, genera la versión elegida, revisa las comprobaciones y exporta los archivos con las instrucciones para repetirlas.

La **Guía** de Studio explica términos como PDK, DRC y LVS.

## Instala todas las herramientas

Para hacer medidas nuevas y generar layouts necesitas Git, [uv](https://docs.astral.sh/uv/), Docker y [Gitleaks](https://github.com/gitleaks/gitleaks) 8.24 o posterior. Asigna a Docker al menos cuatro CPU y 8 GB de memoria. Esta comprobación indica qué falta y no instala nada.

```sh
bash scripts/start.sh --check
```

Si solo falta la imagen de simulación, verás **Almost ready** y el comando terminará con el código 1. Si ya está instalada, verás **Ready**. En ambos casos, ejecuta `bash scripts/start.sh`. Elige todas las herramientas para trabajar con circuitos digitales o generar layouts. Esa imagen ocupa 11,5 GB. Para circuitos analógicos y de RF sin layout basta una imagen de 0,5 GB. Puedes cambiarla después en **Herramientas → Paquetes**. En macOS, `Start Silico.command` hace lo mismo. No está firmado y macOS puede negarse a abrirlo. En ese caso usa el comando del terminal.

Con la imagen completa instalada, mide los dos diseños de referencia sin abrir Studio. Usa una carpeta de salida nueva cada vez.

```sh
python3 scripts/benchmark.py --out runs/first
python3 scripts/benchmark.py --verify runs/first
```

Consulta `runs/first/report.md`. Con las herramientas de referencia, el multiplicador pasa de 62,4085 a 52,4036, las mismas puntuaciones que el resultado grabado. La imagen, el procesador y las versiones de las herramientas pueden cambiar las cifras. [Compáralas con las tolerancias documentadas](docs/release/REPRODUCIBILITY.md#comparing-results).

El multiplicador SKY130, el amplificador SKY130 y el ejercicio de Verilog son los caminos principales que conviene probar en esta beta. RF, fotónica, estudios de sistemas, dados completos y tiles para shuttle son experimentales. Lee las [limitaciones](docs/release/KNOWN_LIMITATIONS.md) antes de usarlos.

Ejecuta los comandos de este README desde la carpeta del código fuente. `uv run chip` es el comando instalado. Para las funciones habituales puedes escribir `python3 -m harness` en su lugar.

### Herramientas opcionales

**Fotónica.** Instala la imagen con `uv run chip packages install photonics` y elige **Pruebas guiadas → MZI fotónico** o **Chip WDM4**. Puedes comparar espectros, inspeccionar el GDS y usar **Simulación → Simular la luz** en un punto de control correcto. Consulta [fotónica de silicio](docs/START.es.md#fotónica-de-silicio).

**Layout de un punto de control SKY130.** Elige **Ejecuciones → Generar layout**. El camino del amplificador incluye layout apareado, extracción, simulación antes y después del layout, una prueba de desajuste y una referencia de ADC flash de 3 bits. El del multiplicador incluye los tiempos tras el rutado y la simulación de las puertas. Ambos terminan con una vista del layout y un ZIP comprobado.

**Comprueba un layout guardado sin conexión.** Ejecuta `python3 -m harness verify-export design.zip` y añade `--sha256` con una suma de comprobación de confianza. Para comparar una repetición, sigue el `README.txt` del ZIP en una carpeta nueva y añade `--rerun out`. Para un layout Verilog usa `--rerun out-layout`. Lee [qué demuestra la comprobación](docs/release/REPRODUCIBILITY.md#verify-one-layout-export) y cómo [recalcular los tiempos](docs/release/REPRODUCIBILITY.md#recalculate-verilog-timing).

**Laboratorio de diseño.** Ejecuta `bash scripts/start.sh --lab` para los ejemplos de IHP y las herramientas de esquemáticos, que van aparte. El instalador usa Git, curl, shasum y un Python 3.12 gestionado por uv. Descarga los archivos en `runs/deps/`. El binario de aispice admite macOS y Linux x86-64. El visor del navegador necesita WebGL 2.

Ejecuta solo proyectos y archivos de confianza. Usa Studio solo en este ordenador y no expongas nunca su puerto. No pide iniciar sesión.

## Laboratorio de diseño

En Studio las herramientas están en **Herramientas** y los flujos fijos en **Ejemplos → Flujos de referencia**. Ninguno consulta un modelo.

- **Layout digital** genera el multiplicador original de 16 × 16 en IHP SG13G2 con un reloj de 20 ns. SymbiYosys demuestra el contrato RTL de un ciclo. ChipLeap ejecuta la síntesis, la colocación y el rutado. Puedes inspeccionar el GDSII, los tiempos, el DRC de KLayout y el LVS de Netgen. El laboratorio también aplica las reglas de antena de IHP al GDS final. Estas comprobaciones cubren un solo bloque. No incluyen la verificación final del chip completo ni la equivalencia a nivel de puertas.
- **Visor de layout** abre un archivo GDSII u OASIS de tu ordenador con [Tiny Tapeout Explorer](https://github.com/znah/tiny_explorer) de Alexander Mordvintsev.
- **Imagen del dado, corte y página 3D** dibujan un layout verificado con [LithoView](https://github.com/AuroralDiffraction/LithoView-GDS-Renderer) de AuroralDiffraction. En macOS Silicø no le da red ni ninguno de tus archivos.
- **Visor de parámetros S** lee un archivo Touchstone de uno a cuatro puertos. Muestra todas las curvas en dB, marcadores, el ancho de banda a 3 dB, una carta de Smith y un segundo archivo para comparar.
- **Calculadora de inductores en espiral** dimensiona una espiral plana para la inductancia deseada.
- **Simulador de circuitos** ejecuta tu netlist SPICE o tu dibujo de xschem con transistores de SKY130, IHP o GF180MCU y dibuja su esquemático.
- **Simulación de inductores** ejecuta dos inductores de referencia de IHP. Inspecciona el barrido de openEMS y descarga los datos Touchstone, o ejecuta una comprobación de dos puertos en Palace a 5,8 GHz. Las definiciones de los puertos y los modelos de sustrato son distintos. Revisa los avisos de malla y la convergencia antes de usar los resultados.
- **Esquemáticos RF** dibuja circuitos SPICE compatibles con aispice. La vista previa muestra inductores nominales. La simulación parte del netlist original. **Dibujar esquemático** hace lo mismo con otros netlists analógicos y de RF.

El laboratorio ejecuta una receta cada vez y guarda sus archivos en `runs/lab/<recipe>/<run-id>/`. Usa los ejemplos de esta copia del repositorio, aunque haya un proyecto privado seleccionado.

## Configuración de proveedores

Lee primero [Controla el gasto](#controla-el-gasto). Los experimentos con modelos también necesitan Gitleaks 8.24 o posterior.

Abre **Configurar modelos** en Studio. Ejecuta en un terminal el comando de inicio de sesión que aparece, termina en el navegador y actualiza el estado. Instala solo los clientes oficiales que vayas a usar.

| Cliente | Iniciar sesión | Comprobar el estado | Nombre para `--agents` |
| --- | --- | --- | --- |
| [Codex](https://developers.openai.com/codex/cli/) | `codex login` | `codex login status` | `codex` |
| [Claude Code](https://code.claude.com/docs/en/authentication) | `claude auth login` | `claude auth status` | `claude` |
| [Gemini mediante Antigravity](https://antigravity.google/docs/install/?tab=cli) | `agy login` | `agy login --status` | `antigravity` |

La prueba de conexión opcional envía una instrucción real y puede consumir cuota. Abrir **Configurar modelos** también puede hacer que la herramienta del proveedor compruebe tu cuenta.

En macOS, `brew install --cask antigravity-cli` instala el cliente de Google. Silicø consulta con `agy models` qué hay disponible y prefiere un modelo Gemini medio. Define `CHIP_GEMINI_MODEL` para elegir otro.

Cada cliente gestiona tu sesión según las condiciones y los límites del proveedor. Para cambiar de cuenta, cierra la sesión y vuelve a iniciarla, por ejemplo con `agy logout` y `agy login`. En macOS, **Cambiar de cuenta**, en **Configurar modelos**, abre Terminal con los dos comandos. Después elige **Actualizar estado**.

### Modelo local

Usa un modelo servido en este ordenador si un diseño no debe salir de él. Antes de usar `chip loop`, prepara un [repositorio Git sin cambios pendientes](docs/START.es.md#ejecuta-un-ciclo-con-modelo-desde-el-terminal). Inicia `ollama serve` si no está activo. En otro terminal, sustituye el nombre de ejemplo por el de un modelo que quepa en tu equipo. La primera descarga necesita Internet.

    export CHIP_LOCAL_MODEL='your-model-name'
    ollama pull "$CHIP_LOCAL_MODEL"
    uv run chip loop ota --agents local --iters 3

Silicø usa una dirección compatible con OpenAI, por defecto Ollama en `http://127.0.0.1:11434/v1`. Define `CHIP_LOCAL_URL` para otro servidor local, como LM Studio o llama.cpp. En Studio elige **Modelo local · este ordenador**.

El modo local solo acepta direcciones de este ordenador y rechaza proxies, redirecciones y modelos con la etiqueta `cloud`. Aun así, tu servidor local puede reenviar peticiones o guardar registros. Revisa su configuración.

Un modelo local no tiene herramientas. Recibe el encargo con los archivos del diseño y del evaluador y devuelve el texto completo de cada archivo que cambia en `design/`. Se aplican las mismas comprobaciones y la misma regla para conservar o descartar. Añade `--tune` para que una búsqueda numérica ajuste cada propuesta.

## Protege tu trabajo

- **Revisa antes de compartir.** Silicø busca posibles credenciales en el texto y exige un análisis de Gitleaks sin hallazgos antes de enviar una tarea. Ninguno de los dos reconoce un diseño confidencial. Tú decides qué puede salir.
- **Las herramientas de los proveedores se ejecutan con tus permisos.** Cada una arranca en una carpeta temporal con una copia de la tarea y sin el historial de Git. Aun así puede llegar a otros archivos, a otras herramientas y a la red. Revisa su configuración y su política de datos antes de usar trabajo confidencial o de terceros.
- **Un proyecto privado se guarda aparte, pero no está aislado.** Al iniciar una ejecución con un modelo compartes sus archivos de diseño con los proveedores seleccionados.
- **Instala las comprobaciones de Git en cada clon** con `sh scripts/protect-git.sh`. Analizan los archivos preparados para commit y el historial saliente. El instalador se detiene si encuentra un hook pre-commit o pre-push. Estas comprobaciones se pueden omitir y no detectan todos los secretos.

Lee [Seguridad y privacidad](docs/release/SECURITY_AND_PRIVACY.md) antes de usar `--allow-remote`.

## Bucle de experimentos

Cada iteración propone un cambio de diseño. Un evaluador fijo lo puntúa y Git conserva las mejoras. La idea procede de [autoresearch](https://github.com/karpathy/autoresearch), de Andrej Karpathy.

| autoresearch | Silicø |
| --- | --- |
| `train.py`, que edita el agente | `tasks/<domain>/<task>/design/` |
| `prepare.py`, fijo | `tasks/<domain>/<task>/eval/` y `task.toml` |
| `program.md`, que escribe una persona | `program.md` para todas las tareas y `spec.md` para cada una |
| `val_bpb` | El objetivo de la tarea, una vez cumplidos sus límites |
| `results.tsv` | `runs/experiments.jsonl`, con un registro opcional en PostgreSQL |

### CLI

Estos comandos muestran flujos de trabajo independientes. Un bucle con modelo necesita un repositorio Git sin cambios pendientes y puede crear ramas y commits locales. El ZIP del código fuente no tiene historial de Git. Permite ejecutar tal cual los experimentos de referencia, `eval` y las pruebas de Studio.

    uv run chip doctor                   # si este ordenador está listo
    uv run chip tasks                    # todas las tareas con su PDK, objetivo y límites
    uv run chip eval ota                 # puntúa el diseño actual
    uv run chip loop ota --agents local --iters 3
    uv run chip loop ota --agents local --resume --iters 2
    uv run chip loop ota5t --agents local --iters 3 --tune 12
    uv run chip log ota
    uv run chip audit ota                # especificaciones que la puntuación no cubre, solo orientativo
    uv run chip die mul16                # anillo de pads, anillo de sellado, relleno y comprobaciones del dado completo
    uv run chip shuttle crc32            # un proyecto de Tiny Tapeout, con el tile generado y precomprobado
    uv run chip ring ota                 # anillos de guarda alrededor del layout analógico, DRC y LVS
    uv run chip compare                  # pruebas conservadas, mejora, tiempo y coste de cada modelo
    uv run chip new-task analog/bias     # empieza tu propia tarea
    uv run chip tune bias --evals 24     # dimensiona los números de design/tune.json, sin modelo
    uv run chip --help                   # el mismo flujo de trabajo, resumido

`eval`, `log`, `tasks`, `doctor`, `tune`, `compare`, `audit`, `die`, `shuttle` y `ring` aceptan `--json` para scripts y CI. `eval --json` imprime el resultado completo con la ruta de su registro.

Un bucle hace una sola propuesta si no indicas `--iters`. Elige el proveedor con `--agents`. Para otra ejecución de la misma tarea, incluido el ejemplo externo del OTA que aparece a continuación, usa un espacio de trabajo limpio y distinto.

**Los dos ejemplos siguientes envían archivos a un proveedor y pueden costar dinero.** Los modelos externos necesitan `--allow-remote` en cada comando. Indica valores positivos para `--budget` y `--call-cost` salvo que la tarea fije ambos. Usa en su lugar `--calls-only` para limitar el número de llamadas sin una estimación en USD. Inicia sesión antes y elige solo proveedores que autorices. Los comandos suponen 0,40 USD por llamada. Sustituye esa cifra por tu propia estimación. La factura real puede superar el presupuesto.

    uv run chip loop ota --allow-remote --agents claude,codex --iters 1 --budget 0.40 --call-cost 0.40
    uv run chip loop mul16 --allow-remote --agents claude:opus --iters 1 --budget 0.40 --call-cost 0.40

La imagen predeterminada es `hpretl/iic-osic-tools:2026.11`. Incluye ngspice, Xyce, Yosys, OpenROAD, OpenSTA, LibreLane, Magic, KLayout, Netgen, Verilator e Icarus con los kits SKY130, GF180MCU e IHP SG13G2. Las evaluaciones se ejecutan sin red y solo pueden leer la tarea.

**Registro opcional en una base de datos.** Define `DATABASE_URL` en el entorno o en un archivo `.env` privado y ejecuta `uv run --extra postgres chip loop ota --agents local --postgres`. Esto envía a ese servidor las métricas, las hipótesis y los cambios de diseño. La primera escritura crea la tabla de `db/schema.sql`. Studio no usa esta conexión.

## Cómo funciona una iteración

1. El modelo recibe `program.md`, la especificación y los límites de la tarea, las mejores métricas hasta el momento y un resumen de los experimentos. Su acceso a herramientas depende del cliente.
2. Silicø rechaza los archivos enlazados, el borrado de fuentes y los cambios fuera de `design/`.
3. El evaluador se ejecuta en el contenedor y escribe `metrics.json`.
4. Un diseño que cumple los límites gana a cualquiera que no los cumpla. Los que cumplen se comparan por el objetivo. Los que fallan, por lo lejos que quedan de los límites.
5. El bucle hace commit de la mejora en la rama `auto/<task>` y descarta el resto.

## Tareas

- `digital/mul16` es un multiplicador de 16 × 16 con simulación RTL, síntesis en Yosys y análisis temporal en OpenSTA.
- `analog/ota` es un amplificador SKY130 medido con ngspice en siete condiciones, con comprobaciones opcionales del layout.
- `photonics/mzi` usa componentes SiEPIC EBeam, rutado con GDSFactory, simulación con SAX y una comprobación 2D del divisor en Meep.
- `photonics/wdm4` lleva cuatro longitudes de onda por tres interferómetros e incluye dos caminos de referencia para las pruebas.
- `rf/lna10` y `rf/pa10` son amplificadores para radar de 10 GHz en IHP SG13G2. `rf/lna24` es un amplificador de bajo ruido de 24 GHz con transistores bipolares. Sus bobinas son supuestas y no tienen layout. Consulta [la comprobación de RF](docs/START.es.md#reproduce-la-comprobación-de-rf).
- Ocho circuitos SKY130 más pequeños tienen cada uno su propio evaluador fijo.

  | Tarea | Circuito | Objetivo |
  | --- | --- | --- |
  | `analog/ota5t` | OTA de cinco transistores | Ancho de banda por corriente de polarización |
  | `analog/miller` | Amplificador operacional Miller de dos etapas | Ancho de banda por corriente de polarización |
  | `analog/comparator` | Comparador con reloj StrongARM | Energía por decisión |
  | `analog/ringosc` | Oscilador en anillo con limitación de corriente | Potencia de alimentación |
  | `analog/iref` | Referencia de corriente con multiplicador beta | Variación de la salida en el rango de alimentación |
  | `analog/ldo` | Regulador de baja caída, 1,2 V a 10 mA | Corriente de reposo |
  | `digital/popcount32` | [Contar los unos de una palabra de 32 bits](docs/release/RTL.md#compare-five-one-cycle-counters) | Área por retardo |
  | `digital/crc32` | Registro CRC-32, un byte por ciclo de reloj | Área por retardo |

Los seis circuitos analógicos usan ngspice en siete condiciones e informan del peor caso. Todavía no tienen paso de layout. Cada uno incluye un espacio de búsqueda para `chip tune` y **Dimensionar en local**. La prueba del LDO también varía su entrada para medir la regulación de línea y la caída.

Los dos circuitos digitales se pueden colocar, rutar y comprobar como el multiplicador. **Probar estructuras conocidas** mide cuatro formas de construir cada uno sin un modelo.

El plan de radar también prueba un oscilador y un mezclador de 10 GHz, un amplificador de banda base y un convertidor de doble rampa. Son simulaciones de circuitos. No demuestran que un radar funcione.

## Auditorías

El evaluador de una tarea mide solo lo que nombran su objetivo y sus límites, así que un diseño puede ganar aunque incumpla una especificación que nadie comprueba.
Una auditoría mide algunas de esas especificaciones en el diseño actual y compara cada una con un límite orientativo.

    uv run chip audit mul16    # temporización en las esquinas lenta y rápida
    uv run chip audit ota      # ruido, slew rate, rechazo de alimentación y excursión de salida

- Una auditoría nunca cambia qué diseño conserva una ejecución, y no se anota nada en el historial de experimentos.
- Se ejecuta en el mismo contenedor que una evaluación, sin red y con la tarea en solo lectura.
- Los archivos están en `audits/<domain>/<task>/`, fuera de la carpeta de la tarea, así que añadir una comprobación nunca cambia aquello contra lo que se puntuó una ejecución guardada.
- `audit.toml` enumera cada comprobación con un `min` o un `max`, una unidad y un `why`. Las filas `[[info]]` informan de un valor sin límite.
- El comando termina con estado 1 cuando una comprobación no se cumple, así que un script puede usarlo como condición.

El OTA incluido incumple, tal como se entrega, dos de sus cuatro comprobaciones orientativas, el rechazo de alimentación y la excursión de salida. La puntuación por sí sola no te lo diría.

## Generación del dado completo

Un layout de **Generar y verificar** es un bloque. Una fundición recibe un dado con pads protegidos, pads de alimentación y de masa, un anillo de alimentación del núcleo, un anillo de sellado en el borde y relleno en todas las capas.
`chip die` genera todo eso alrededor del diseño actual de una tarea digital y comprueba el dado completo. Esta función es experimental. Apunta a un slot de [wafer.space](https://wafer.space/) en GF180MCU.

    uv run chip packages install ring   # una vez: descarga la plantilla de proyecto de wafer.space
    uv run chip die mul16 --plan        # plan de pads y simulación del envoltorio, menos de un minuto
    uv run chip die mul16               # el dado completo, unos 20 minutos según el equipo
    uv run chip die crc32 --slot 1x1 --plan    # el plan de pads en el slot más grande

Qué hace

1. Lee los puertos del módulo superior del diseño, que se llama como la tarea. `clk` y `rst` o `rst_n` van a los pads de reloj y de reset.
2. Planifica los pads. Un diseño que cabe recibe un pad por cada bit de puerto. Uno más ancho recibe un bus de bytes con ocho pads de entrada de datos, ocho pads de salida de datos, un pulso de escritura `we`, un pulso de confirmación `go` y una dirección. Una confirmación pasa todos los bytes de entrada al diseño en un mismo ciclo de reloj, y las entradas se mantienen después hasta la siguiente confirmación.
3. Escribe el envoltorio y lo simula frente al diseño sin envoltorio durante 4.000 ciclos de reloj. Aplica dos palabras, una de unos y otra de ceros, además de entradas pseudoaleatorias. En un bus de bytes solo se cuenta un cambio si el pin cambia al seleccionar el byte correspondiente. Una discrepancia detiene la generación. Silicø también compara el circuito con su lógica sintetizada sin valores iniciales en los registros. Revisa el reloj, la polaridad del reinicio y las salidas que no cambiaron. La simulación no puede confirmar el enrutado de un bit que nunca cambió. Usa otro banco para verificar la función del diseño.
4. Ejecuta el flujo Chip de LibreLane en el contenedor con la red desactivada. Añade los anillos de pads, de alimentación del núcleo y de sellado y el relleno, y coloca y ruta las celdas.
5. Comprueba las reglas de diseño en Magic y KLayout, la densidad de metal, la antena, el layout frente al esquemático y la temporización de setup y de hold. Todos estos recuentos deben ser cero. Los límites eléctricos se indican aparte.
6. Repite la prueba de pines con las celdas del circuito rutado y los modelos de pads del kit. Las 4.000 comparaciones deben coincidir. Revisa por separado los pines sin restricciones de temporización y los avisos eléctricos.

Las salidas deben tener valores conocidos desde la primera comparación. Al menos una debe cambiar entre los ciclos 8 y 2.000, incluso en un diseño sin reinicio. Un decodificador que solo responda a unas pocas direcciones o un circuito con muchas etapas puede incumplir estas condiciones. En ese caso usa un banco específico antes de adoptar el plan de pines.

Studio incluye el banco de pruebas de los pines y su registro en el paquete como `reports/tb.v` y `reports/tb.txt`. Si cambia un registro, un informe físico o una lista de conexiones, la aprobación guardada deja de ser válida. Si faltan estos archivos, repite el paso. En **Verificar este paquete sin conexión** encontrarás el [verificador independiente](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) y el SHA-256 del ZIP.

El multiplicador en el slot más pequeño usa el pin externo de reloj como referencia de temporización.

| | |
| --- | --- |
| Dado | 1,936 mm por 2,531 mm, 56 pads, 21 pads de señal libres |
| Pads | Bus de bytes, 5 bytes de entrada y 5 bytes de salida |
| Temporización a 40 ns | El reloj parte de `clk_PAD` e incluye el retardo del pad |
| Antes de usarlo | Revisa los avisos eléctricos y las [condiciones de la interfaz](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package) |

Vuelve a generar los dados temporizados desde `clk_pad/Y`. Esa referencia omite el retardo del receptor de reloj y puede ocultar incumplimientos de hold.

Los resultados van a `runs/<task>/die-<id>/`. `die.json` contiene el mapa de pads, las comprobaciones y un SHA-256 del GDSII. Las vistas finales están en `chip/final/` y los informes de temporización y físicos en `reports/`.

Límites que conviene conocer

- **El dado es GF180MCU.** Una tarea SKY130 se sintetiza de nuevo con celdas de GF180MCU, así que su puntuación y su temporización no se trasladan.
- **Solo digital.** Las tareas analógicas y de RF se rechazan. El slot tiene pads analógicos, que se dejan sin conectar.
- **Es un ensayo local, no un envío.** No se ha ejecutado la precomprobación propia del shuttle, y el mapa de pads no se ha comprobado frente a un encapsulado ni una placa.
- **Solo se ha generado el slot más pequeño.** El plan de pads y la simulación del envoltorio son correctos en los cuatro slots. El flujo completo se ha ejecutado solo en `0p5x0p5`, y `--clock` solo con su valor por defecto de 40 ns.
- **Los dos dados de ejemplo necesitan una revisión eléctrica.** En el estudio de 0.3.0rc1, el multiplicador tuvo hasta 83 incumplimientos de capacidad, 23 de tiempo de transición y 2 de fanout. El contador de unos tuvo hasta 82 de capacidad y 20 de fanout. Sus informes indicaron 40 y 42 puntos finales sin restricciones, que los márgenes temporales no cubren. A cada diseño le faltaban además los retardos de entrada de cuatro pads analógicos.
- **Revisa los límites eléctricos aunque un paquete supere las comprobaciones.** Studio muestra el pin, la medición, el límite y la condición de mayor exceso para el tiempo de transición, las cargas por salida y la capacidad de carga. Un pad puede superar un límite pensado para redes internas. Revisa los pines afectados en `reports/reports/timing-*.rpt` antes de usar el trazado.
- **El bus de bytes cambia la temporización por ciclos.** Un diseño que debe ver una entrada nueva en cada ciclo de reloj, como una habilitación de flujo continuo, necesita un pad por cada bit.

Las definiciones de los slots, el anillo de pads y las celdas de identificación vienen de la plantilla de proyecto de wafer.space, bajo Apache-2.0. Se descarga en una revisión fijada a `runs/deps/` y no forma parte de este repositorio. Consulta los [créditos](THIRD_PARTY.md#whole-die-builds).

## Fabricación en Studio

La generación del dado completo, la exportación al shuttle y los anillos de guarda también tienen botones. En Studio, elige un ejemplo en **Ejemplos** y abre su pestaña **Fabricación**.
El multiplicador, el registro CRC-32 y el contador de unos muestran **Tu propio dado** y **Shuttle compartido**. El OTA muestra **Anillos de guarda**.

- **Planificar pads** y **Escribir proyecto** ejecutan la parte rápida, que incluye el plan de pines, el envoltorio y su simulación.
- **Generar dado**, **Generar tile** y **Añadir anillos de guarda** ejecutan el paso completo. La sección muestra el paso de la herramienta, el tiempo y el final del registro, y **Detener** lo termina.
- Un paso terminado muestra el veredicto, los números medidos, la tabla de comprobaciones, el mapa de pads, una imagen del layout cuando se ha dibujado, y la carpeta con los archivos.
- Un tile que no cabe ofrece el siguiente tamaño mayor como botón.

Límites que conviene conocer

- **Los pasos usan la fuente de la pestaña Fuente.** Un dado también se puede construir a partir de un diseño que una ejecución de Studio conservó y verificó. Elígelo en **Diseño**. La exportación al shuttle y el anillo de guarda siguen usando la pestaña Fuente. Los proyectos privados no tienen pestaña Fabricación.
- **Solo se ejecuta un paso cada vez**, y no mientras haya activa una ejecución, una ejecución del asistente o una prueba de sistema.
- **Los scripts de instalación se siguen ejecutando en Terminal.** Hasta entonces la sección muestra el comando que hay que ejecutar.
- Los resultados van a las mismas carpetas `runs/<task>/` que los comandos. Studio guarda sus propias notas en `runs/fab/`.

## Exportación a un shuttle compartido

Un shuttle compartido aporta los pads, la alimentación y el anillo de sellado. Tú entregas un bloque que cabe en un tile y usa una lista de pines fija.
`chip shuttle` convierte el diseño actual de una tarea digital en un proyecto de [Tiny Tapeout](https://tinytapeout.com/), genera su tile en local y ejecuta sobre el resultado la precomprobación propia de Tiny Tapeout. Esta función es experimental.

    uv run chip packages install shuttle           # una vez: descarga las plantillas y herramientas de Tiny Tapeout
    uv run chip shuttle crc32 --plan               # la carpeta del proyecto y sus simulaciones, segundos
    uv run chip shuttle crc32                      # además genera el tile y ejecuta la precomprobación
    uv run chip shuttle mul16 --tiles 2x2          # más espacio para el multiplicador
    uv run chip shuttle popcount32 --pdk gf180mcuD --clock 40
    uv run chip shuttle crc32 --name tt_um_yourname_crc32

Qué hace

1. Lee los puertos del módulo superior del diseño y planifica los 24 pines de Tiny Tapeout, con ocho entradas `ui`, ocho salidas `uo` y ocho pines bidireccionales `uio`. El reloj y el reset usan los `clk` y `rst_n` propios del shuttle. Un diseño que cabe recibe un pin por cada bit de puerto. Uno más ancho recibe el mismo bus de bytes que una generación del dado completo.
2. Escribe el envoltorio `tt_um_` y lo simula frente al diseño sin envoltorio durante 4.000 ciclos de reloj. Aplica dos palabras, una de unos y otra de ceros, además de entradas pseudoaleatorias. En un bus de bytes, Silicø comprueba cada bit solo cuando se selecciona su byte. Tras los primeros 200 ciclos puede pedir un byte para detectar un cambio poco frecuente. Una discrepancia detiene la exportación. El circuito sin envoltorio también debe coincidir con su lógica sintetizada sin valores iniciales en los registros. Verifica los supuestos de reloj y reinicio y revisa las salidas que no cambiaron. La simulación no puede confirmar el enrutado de un bit que nunca cambió. Verifica la función del diseño por separado.
3. Copia la plantilla de proyecto de Tiny Tapeout y la rellena. El envoltorio y el diseño van en `src/`. El título, el tamaño de tile, el módulo superior, la lista de fuentes y la asignación de pines van en `info.yaml`, y la descripción en `docs/info.md`. Una prueba de cocotb en `test/test.py` reproduce 200 ciclos de reloj grabados y comprueba todos los pines de salida. Se ejecuta con el Makefile de la propia plantilla.
4. Genera el tile con LibreLane en el contenedor, con la red desactivada, usando la configuración de Tiny Tapeout para ese tamaño de tile.
5. Comprueba las reglas de diseño en Magic, la antena, el layout frente al esquemático, los solapamientos ilegales y la temporización de setup y de hold. Todos estos recuentos deben ser cero.
6. Ejecuta la precomprobación de Tiny Tapeout sobre el layout, con 19 comprobaciones en SKY130, 10 en IHP SG13G2 y 13 en GF180MCU. Incluyen los conjuntos de reglas de diseño, los pines y el contorno frente a la plantilla del tile, y los pines de alimentación.
7. Repite la comparación de 4.000 ciclos con las celdas del circuito rutado. El resultado se guarda en `reports/routed.txt`. Puedes [repetir la simulación](docs/release/REPRODUCIBILITY.md#replay-a-trusted-pin-test) de tu propio paquete con la misma imagen local. La prueba usa modelos funcionales de las celdas. Revisa los informes de temporización por separado.

**Prueba un byte en CRC32.** El bus mantiene activas las entradas hasta el siguiente pulso de `go`. Si dejas `en` a uno, el circuito procesará el mismo byte en cada ciclo, incluso durante la lectura. Sigue los ocho flancos que indica el archivo `docs/info.md` del proyecto generado. Para el byte hexadecimal `31`, deberías leer `B7 EF DC 83` en orden de dirección. Vuelve a generar los proyectos anteriores para actualizar las instrucciones.

Para uno de los diseños originales admitidos, añade [`--example` al comando de verificación del paquete de Studio](docs/release/REPRODUCIBILITY.md#check-the-function-at-the-pins). Una segunda simulación compara los pines tras el enrutado con un modelo independiente y comprueba si la prueba detecta siete fallos introducidos a propósito.

Estas generaciones se midieron el 14 de diciembre de 2026 en un portátil con Apple silicon, antes de 0.3.0rc1. Son datos históricos, no los resultados que debes esperar en esta beta.

| Diseño | Proceso y tiles | Celdas | Tile ocupado | Holgura de setup y de hold | Resultado | Tiempo |
| --- | --- | --- | --- | --- | --- | --- |
| `crc32` | SKY130, 1x1 | 601 | 26 % | 13,42 ns y 0,11 ns a 20 ns | 6 comprobaciones y 19 de la precomprobación correctas | 1 min 53 s |
| `popcount32` | SKY130, 1x1 | 899 | 39 % | 8,89 ns y 0,12 ns a 20 ns | 6 comprobaciones y 19 de la precomprobación correctas | 4 min 10 s |
| `mul16` | SKY130, 1x1 | | necesita el 106 % | | No cabe. El comando lo indica y enumera los tiles más grandes | 11 s |
| `mul16` | SKY130, 1x2 | 2.814 | 52 % | 3,48 ns y 0,12 ns a 20 ns | 6 comprobaciones y 19 de la precomprobación correctas | 3 min 5 s |
| `popcount32` | IHP SG13G2, 1x1 | 827 | 42 % | 12,20 ns y 0,12 ns a 20 ns | 6 comprobaciones y 10 de la precomprobación correctas | 1 min 53 s |
| `popcount32` | GF180MCU, 1x1 | 1.185 | 44 % | -14,36 ns y 0,52 ns a 20 ns | El layout y 13 comprobaciones de la precomprobación son correctos. 18 violaciones de setup lo hacen fallar | 1 min 48 s |
| `popcount32` | GF180MCU, 1x1, `--clock 40` | 1.177 | 42 % | 4,19 ns y 0,52 ns a 40 ns | 6 comprobaciones y 13 de la precomprobación correctas | 1 min 39 s |

Los tiempos incluyen otros trabajos en el mismo ordenador. Los tres diseños necesitan el bus de bytes, porque cada uno tiene más de 24 bits de puerto.

Resuelve los avisos del compilador y quita del diseño los mensajes de simulación como `$display`. Solo el banco debe imprimir mensajes. Las salidas deben tener valores conocidos desde la primera comparación y al menos una debe cambiar entre los ciclos 8 y 2.000. Los avisos del compilador y los mensajes adicionales detienen el proceso antes de generar el layout.

Studio comprueba el registro de los pines `tb.txt` y el de la reproducción del proyecto `test.txt` antes de incluirlos en `reports/`. Revisa ambos archivos antes de compartir el paquete. Antes de ofrecer el ZIP, Studio ejecuta el [verificador sin conexión](docs/release/REPRODUCIBILITY.md#verify-a-die-or-shuttle-package). Coteja el código fuente, la configuración del reloj, las listas de conexiones, los recuentos de celdas del GDS, los informes y las medidas guardadas. Guarda el SHA-256 por separado para que el destinatario pueda comprobar el mismo archivo. La reproducción solo comprueba los vectores grabados.

Los resultados van a `runs/<task>/shuttle-<id>/`. `project/` es la carpeta que hay que publicar. `final/` contiene el layout y las demás vistas de la generación local, `precheck/` contiene el informe de Tiny Tapeout, y `shuttle.json` contiene el mapa de pines, las comprobaciones y un SHA-256 del GDSII.

Para enviarlo, crea un repositorio a partir de la plantilla de Tiny Tapeout para tu proceso, copia en él el contenido de `project/`, rellena el autor en `info.yaml` y haz push. Tiny Tapeout vuelve a generar el proyecto en GitHub Actions. Su sitio web explica cómo enviar esa generación a un shuttle.

Límites que conviene conocer

- **La generación local es un ensayo.** El contenedor tiene versiones de las herramientas distintas de las de la generación de Tiny Tapeout, por ejemplo KLayout 0.30.14 y Magic 8.3.706 donde su precomprobación nombra 0.30.4 y 8.3.568. Decide su generación en GitHub Actions.
- **Solo digital.** No se admiten pines analógicos ni tiles de señal mixta.
- **Elige tu propio nombre de módulo superior.** El nombre por defecto es `tt_um_silico_<task>`. Tiny Tapeout pide un nombre único que incluya tu nombre de usuario de GitHub, y `--name` lo fija. El autor se deja en blanco para que lo rellenes tú.
- **Solo se ejecutaron las generaciones de la tabla.** Los tamaños de tile por encima de 1x2 solo pasan el plan de pines y la comprobación de tamaño.
- **El bus de bytes cambia la temporización por ciclos**, igual que en un dado completo.
- **La temporización se comprueba con el reloj de 20 ns de Tiny Tapeout** salvo que pases `--clock`. `info.yaml` pide 10 MHz a la placa de demostración, o menos cuando el periodo que pasas es mayor de 100 ns.
- **Revisa los límites eléctricos en cada ejecución.** El multiplicador de dos tiles puede superar las comprobaciones de la plantilla con una transición lenta o un búfer de reloj sobrecargado. Studio muestra el mayor exceso de cada categoría. Consulta los informes de cada condición antes de usar el tile.
- **Aquí no se siguen las fechas de los shuttles.** Fabricación enumera tres servicios con el precio que publicó cada uno y el día en que se leyó. Consulta en [tinytapeout.com](https://tinytapeout.com/) el shuttle abierto para cada proceso.

Las plantillas de proyecto, los tamaños de tile y las posiciones de los pines, la configuración de generación y la precomprobación son de Tiny Tapeout, bajo Apache-2.0. Se descargan en revisiones fijadas a `runs/deps/` y no forman parte de este repositorio. Consulta los [créditos](THIRD_PARTY.md#shared-shuttle-export).

## Anillos de guarda

El layout del OTA de **Generar y verificar** tiene tres contactos de cuerpo. Un bloque situado junto a otros circuitos necesita además un anillo cerrado de contactos alrededor de cada grupo de dispositivos. Los anillos recogen la corriente parásita del sustrato antes de que llegue a los dispositivos y reducen el riesgo de latch-up.

    uv run chip ring ota

`chip ring` dibuja el layout propio de la tarea a partir de su diseño actual y añade un anillo p+ sobre el sustrato alrededor de los dispositivos NMOS y un anillo n+ en un pozo ensanchado alrededor de los dispositivos PMOS.
Cada anillo se conecta a su alimentación allí donde ya lo cruza una bajada de metal 1 de esa alimentación. Después se ejecutan sobre el layout con anillos las comprobaciones de Magic y Netgen propias de la tarea. Los archivos de la tarea no se modifican.

El OTA que se entrega se midió el 14 de diciembre de 2026, antes de 0.3.0rc1.

| | Sin anillos | Con anillos |
| --- | --- | --- |
| Tamaño | 39 um por 30,5 um | 40,835 um por 31,58 um |
| Violaciones de reglas de diseño | 0 | 0 |
| Capacidad extraída | 67,6 fF | 73,2 fF |
| Layout frente a esquemático | coincide | coincide |

El anillo alrededor de los dispositivos NMOS tiene 192 contactos y está conectado a `vss` en 4 puntos. El anillo alrededor de los dispositivos PMOS tiene 86 contactos y está conectado a `vdd` en 3 puntos. El paso tarda unos 2 segundos.

El mismo paso se ejecutó en otros 47 dimensionados repartidos por el rango permitido de anchos y longitudes. Los anillos no añadieron ninguna violación en ninguno de ellos.
En 21 de ellos el layout sin anillos incumple la regla de latch-up de que toda difusión debe estar a menos de 15 um de un contacto de cuerpo, porque los contactos de cuerpo no crecen con los dispositivos. El layout con anillos está limpio en los 21.
En 16 de ellos el layout sin anillos ya incumple reglas de ancho de contacto o de vía, lo que ocurre con algunas longitudes que están en la rejilla de 5 nm pero no en una de 10 nm. Los anillos no cambian eso.

Los resultados van a `runs/<task>/ring-<id>/`. El layout con anillos es `ota.gds`, el layout sin anillos es `bare.gds` y la imagen es `ring.png`. La carpeta también contiene los netlists extraídos, los registros de Magic y Netgen, y `ring.json` con los dos anillos y la comparación.

Límites que conviene conocer

- **Solo la tarea del OTA tiene un layout al que poner anillos.** Las seis tareas analógicas más pequeñas son solo esquemático.
- **El rendimiento no se vuelve a medir.** En el layout con anillos se comprueban las reglas de diseño y la correspondencia con el esquemático. Su netlist extraído se escribe pero no se simula.
- **Generar y verificar sigue usando el layout sin anillos.** Los anillos son un resultado aparte y no entran en una puntuación, un punto de control ni un paquete descargado.
- **Solo SKY130**, con un anillo por tipo de dispositivo. No se dibujan el aislamiento con pozo n profundo, los anillos dobles ni los anillos alrededor de dispositivos individuales.
- **Sin pads analógicos.** Llevar un bloque analógico a un pad sigue requiriendo un dado a medida o un tile de shuttle analógico, que Silicø no genera.

## Añadir una tarea

    uv run chip new-task analog/bias     # plantilla inicial de ngspice en SKY130
    uv run chip new-task digital/fifo    # plantilla inicial de Verilog con Icarus, Yosys y OpenSTA
    uv run chip eval bias                # la plantilla inicial se mide tal como está escrita

El comando escribe `tasks/<domain>/<name>/` y nunca sobrescribe una tarea. Los nombres de tarea son únicos entre dominios.
El dominio `digital` recibe la plantilla inicial de Verilog y todos los demás la de SPICE. Usa `--template rtl` o `--template spice` para elegir.

| Archivo | Para qué sirve |
| --- | --- |
| `task.toml` | El PDK, el comando del evaluador y su tiempo máximo, el objetivo y los límites. También los nombres que muestra Studio en `title`, `short` y `hint`, una tabla `[metrics]` con nombres sencillos de las métricas y una tabla `[goals]` con otros objetivos que puede elegir una ejecución. Cada campo está comentado |
| `spec.md` | El encargo que lee un modelo, con la interfaz, las condiciones de prueba y lo que puede cambiar |
| `design/` | El diseño inicial. Una ejecución solo edita esta carpeta |
| `design/tune.json` | Opcional. Los números que puede cambiar una búsqueda de dimensionado, con sus rangos. La plantilla inicial de SPICE incluye uno |
| `eval/` | El evaluador fijo. Se ejecuta en el contenedor con la tarea montada en solo lectura en `/task` y escribe `/out/metrics.json` |

`metrics.json` es un objeto JSON. El objetivo y todos los límites deben figurar en él como números finitos. Si falta alguno, la prueba no es válida.
La plantilla RTL prueba los 65.536 pares de entradas de un sumador de 8 bits y repite la prueba con las puertas sintetizadas. Rechaza llamadas al simulador en el diseño. La plantilla SPICE mide una esquina, limita la corriente de entrada y solo admite los dispositivos y dimensiones indicados. Antes de adaptarla, revisa la interfaz, los componentes permitidos, las unidades y los intervalos en `eval/run.py`. Las tareas existentes conservan su evaluador original.
Sustituye el diseño, el banco de pruebas y los límites por los tuyos, haz commit de la tarea y ejecuta `uv run chip loop <name> --agents local`.
Studio lista la tarea en **Ejemplos** con **Comprobar en local** y ejecuciones con modelo. Las pruebas guiadas y el flujo de layout cubren solo los ejemplos incluidos.
`uv run chip tasks --json` imprime el mismo listado para scripts. Un `task.toml` con un error se deja fuera de Studio, y `chip tasks` nombra el campo que hay que corregir.

### Búsqueda de dimensionado

La búsqueda de dimensionado prueba parámetros numéricos dentro de los límites que indiques. Funciona sin un modelo.
Nombra los números en `design/tune.json`.

```json
{"parameters": [
  {"name": "w1", "file": "bias.spice", "min": 0.5, "max": 20, "step": 0.05, "log": true},
  {"name": "wp", "key": "w", "on": ["XM3", "XM4"], "file": "bias.spice", "min": 1, "max": 40}
]}
```

- A `name` se le debe asignar un número exactamente una vez en ese archivo, como en `.param w1=2` o en `"w1": 2` en una fuente JSON.
- `key` con `on` liga dispositivos apareados. Cada línea que empieza por un nombre de instancia de la lista recibe el mismo valor para esa clave.
- `step` coloca los valores en una rejilla. `log` los reparte de forma uniforme por razón, lo que conviene a anchos y corrientes. Hasta 12 parámetros.
- En SPICE, elige nombres de parámetro que los modelos de transistor no usen. `lp` y `wl`, por ejemplo, rompen un netlist de SKY130.

`uv run chip tune <name> --evals 24` mide el diseño inicial, barre los rangos y después busca alrededor del mejor punto. Los candidatos se ejecutan en paralelo en contenedores separados, hasta tres a la vez, uno por cada cuatro núcleos de CPU.
Muestra los mejores valores y las diferencias. Guarda un informe en `runs/<name>/tune-*.json` con el identificador de la imagen, las huellas de los archivos de entrada, los límites, los valores probados, los fallos y los identificadores de cada ejecución. Cada identificador señala la carpeta con el registro y las medidas. No modifica Git.

Para repetir la búsqueda, mantén los mismos archivos, imagen, `--evals` y `--seed`. Cada lote propone hasta tres candidatos antes de usar los resultados, incluso cuando se ejecutan de uno en uno. Con `--space <file>` puedes indicar un espacio de búsqueda externo. Conserva también ese archivo.

Solo `--apply` modifica el diseño. Antes de guardar una mejora que cumpla todos los límites, comprueba si ha cambiado la tarea o el espacio de búsqueda. Si ningún diseño cumple todos los límites, conserva el informe, devuelve el código 1 y deja el diseño intacto.

[Compara el dimensionado con una búsqueda aleatoria](docs/release/REPRODUCIBILITY.md#optional-follow-up-experiments) en tres circuitos con los mismos límites y el mismo número de pruebas. Los intentos fallidos también cuentan.

`uv run chip loop <name> --agents local --tune 12` dimensiona cada propuesta del modelo con hasta 12 evaluaciones antes de la decisión de conservar o descartar. El modelo puede editar `tune.json` para cambiar lo que se busca. Un espacio de búsqueda roto omite el dimensionado en esa prueba y queda anotado en el historial.
En Studio, una tarea con espacio de búsqueda muestra **Dimensionar en local** junto a **Comprobar en local**, y en **Ajustes de ejecución** aparece **Evaluaciones de dimensionado por prueba**.

## Espacio de trabajo local

Ejecuta `uv run chip ui` en la carpeta del código fuente y abre `http://127.0.0.1:8765`.

**Archivos.** Añade notas en UTF-8, datos o extractos de PDF con texto que sean de confianza. Para importar PDF hace falta `pdftotext`. Un nombre de carpeta como RF/References los agrupa. La biblioteca guarda solo el texto extraído, hasta 80 KB por archivo. Los archivos seleccionados, la petición y `program.md` comparten un límite de 90 KB. Las casillas deciden qué se incluye en la petición. No restringen lo que pueden leer las herramientas propias de un modelo.

**Límites.** La pestaña **Límites** añade comprobaciones obligatorias a esa ejecución. En el LNA y el PA, `l_min_nh` mide el inductor más pequeño declarado en el banco de pruebas. Un mínimo exigido falla si no hay ninguno declarado. Solo comprueba el esquemático.

**Peticiones.** Escribe tu petición en **Vista general**. Los borradores se mantienen separados por espacio de trabajo y tarea mientras la página está abierta. **Ajustes de ejecución → Guardar perfil** guarda en tu ordenador la petición, los archivos seleccionados, los límites, el objetivo, los proveedores, la política de revisión y las condiciones de parada. Lee la revisión completa antes de iniciar una ejecución con modelo. Las rondas siguientes también envían resultados de simulación e historial nuevos.

**Proyectos privados.** Elige **+ Proyecto privado** para tener una biblioteca, unos perfiles, unos diseños iniciales y un historial aparte. La pestaña **Fuente** acepta un netlist o un archivo RTL compatible de hasta 250 KB. Se siguen aplicando la interfaz de la tarea y el evaluador fijo.

| Qué | Dónde se guarda |
| --- | --- |
| Proyectos privados | `~/.local/share/chip-harness/studio/projects/<name>/` |
| Ejemplos | `~/.local/share/chip-harness/studio/examples/` |
| Imágenes opcionales de cabecera | `silico.png` y `nucleo.png` en `~/.local/share/chip-harness/branding/` |

Define `SILICO_STUDIO_DATA` para guardar los proyectos y los ejemplos en otra carpeta, por ejemplo para probar una versión nueva con una copia. Los inicios de sesión de los proveedores siguen siendo los de tu cuenta. Las carpetas `runs/studio/` anteriores se quedan donde están.

### Puntos de control

Studio mantiene un repositorio Git local para cada trabajo. Después de cada evaluación o intento completado, el bucle guarda un diario y actualiza `runs/<task>/HANDOFF.md` y `checkpoint.json` en ese trabajo. Los trabajos de Studio no modifican esta copia del repositorio.

Elige **Ejecuciones → Actualizar → Revisar y reanudar** para comprobar la revisión guardada, las fuentes, las reglas, el PDK, la imagen del evaluador, el diario y el traspaso. Una discrepancia impide reanudar. Comprueba los archivos originales o inicia una ejecución nueva.

**Vuelve a leer los proveedores, el número de pruebas y el presupuesto antes de reanudar.** Reanuda los trabajos de Studio desde Studio. Una ejecución reanudada mide de nuevo el diseño guardado y mantiene los proveedores y los límites aprobados. En la línea de comandos, usa `--resume` en la misma tarea y añade de nuevo `--allow-remote` para los modelos externos. Consulta [Controla el gasto](#controla-el-gasto).

Usa `uv run chip loop ota --resume --show-plan` para ver los proveedores guardados y el saldo estimado sin contactar con ellos. Cada autorización añade como máximo el tamaño de la tanda original. Para reducirlo indica un valor menor de `--iters`. Se reinician el tiempo y el contador de pruebas sin mejora. La estimación se conserva. Comprueba la cuenta activa y las opciones predeterminadas en la herramienta del proveedor. Si la cuenta cambia o el punto de control es anterior a estas medidas, revisa una ejecución nueva.

La petición incluye hasta 15 pruebas recientes y 32 ideas anteriores descartadas. Omite las comprobaciones iniciales repetidas, los intentos interrumpidos y los proveedores no disponibles. Solo los últimos 2000 caracteres del registro del evaluador pueden entrar en la propuesta siguiente. El punto de control cubre los archivos guardados. Un proveedor puede gestionar su propia memoria.

Para probar el propio Silicø, instala Gitleaks e Icarus y ejecuta `python3 -m unittest discover -s tests`. [Cómo contribuir](CONTRIBUTING.md) explica las pruebas opcionales de simulación y layout y cómo interpretar las omitidas.

## Idioma

Silicø está escrito en inglés y tiene una opción en español.

- En Studio, **Español**, en la cabecera, muestra las pantallas en español y **English** vuelve al inglés. El navegador recuerda la elección.
- En la línea de comandos, añade `--lang es` en cualquier lugar de la línea o define `SILICO_LANG=es`. La ayuda, los informes y los mensajes salen entonces en español.
- El [README](README.es.md), la [guía de instalación](docs/START.es.md) y el [tutorial](docs/TUTORIAL.es.md) tienen copias en español. Las descripciones de las tareas están en `docs/es/tasks/`.

Los archivos fuente, los registros, la salida de `--json` y todo lo que se envía a un modelo siguen en inglés, así que una ejecución mide lo mismo en los dos idiomas.
En español, la descripción de una tarea se abre en español, con un botón para ver el texto en inglés que recibe el modelo.
Las frases están en `harness/locale/es.json`, un solo archivo para Studio y la línea de comandos. El texto sin entrada se queda en inglés.
`uv run python scripts/i18n-check.py` lista el texto de la línea de comandos sin entrada en español. `silicoUntranslated()`, en la consola del navegador, lista lo que una página de Studio dejó en inglés.

## Versiones

La beta pública 1 es la versión 0.4.0b1. Es la primera beta pública y sigue a la candidata privada 0.3.0rc1. Studio muestra la versión junto a su nombre y `uv run chip --version` la imprime. El [registro de cambios](CHANGELOG.md) enumera las novedades. La [hoja de ruta](docs/release/ROADMAP.md) recoge ideas sin fechas.

Para preparar un archivo del código fuente, ejecuta `python3 scripts/package-source.py --check` y después `python3 scripts/package-source.py`. El ZIP y su archivo SHA-256 aparecen en `runs/release/`.

Si usas Silicø en una investigación, usa la [referencia del software](CITATION.cff). Anota la versión, la suma de comprobación del archivo, las huellas de la tarea y del evaluador, el identificador de la imagen, las semillas y el [protocolo de pruebas](docs/release/REPRODUCIBILITY.md).

## Licencia y créditos

Copyright 2026 Roberto Medina y las personas que contribuyen a Silicø. Chip Harness se distribuye bajo la
[Apache License, Version 2.0](LICENSE). Consulta los [créditos de terceros](THIRD_PARTY.md)
para ver los autores, los proyectos de origen, las revisiones fijadas y las condiciones aplicables.
La licencia de Chip Harness no cambia la licencia de las herramientas, los PDK ni las bibliotecas externas.
