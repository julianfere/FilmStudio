# Negconv: alcance completo

Conversor de negativos de 35 mm (NEF → PNG o JPG) para Windows. Los negativos se digitalizan con una Nikon D3400 (NEF de 24 MP), luz LED blanca de fondo y un portanegativos impreso en 3D. El setup no es muy rígido: algunas fotos salen torcidas, corridas o con el foco desparejo.

La app convierte los negativos a positivos de forma **neutra y pareja por rollo**, recorta y endereza el frame y exporta PNG de 16 bits (para seguir editando) o JPG (para ver y compartir). Desde la fase 5 también edita: copia del rollo (como negadoctor) y edición por foto, para no depender de Lightroom. La conversión del rollo sigue siendo neutra; la edición va encima. Además ayuda a capturar: dice si cada escaneo está bien enfocado y controla la cámara por USB (disparar desde la PC y medir el foco de cada toma).

## Rollo
- Abrir la carpeta de un rollo, ver los NEF en una grilla de miniaturas y marcar cuáles entran al lote (todas / ninguna / una por una).
- Filtros de la grilla: todas, seleccionadas, "revisar recorte" (fotos donde la detección automática no está segura) y "revisar foco" (fotos fuera de foco o con el foco desparejo).
- Tipo de película por rollo: color C-41, cine ECN-2 (misma conversión que C-41, con otra máscara) y blanco y negro. Las diapositivas quedan fuera de alcance.
- Rotación de 90° y espejado horizontal aplicables a todo el rollo, más un giro propio por foto.

## Conversión
- Detección automática de la base del film, con plan B: el usuario hace clic en una zona sin imagen.
- Conversión neutra y consistente: las estadísticas de normalización se calculan una vez por ROLLO, no por frame.
- Gris con un clic sobre el positivo (balance de luces o de sombras, como negadoctor).

## Recorte y enderezado
- Detección automática del frame, recorte y enderezado. El recorte automático deja un pequeño margen hacia adentro para que no quede borde del portanegativos.
- Proporción 3:2 por defecto, con opción libre.
- Cada foto marca si la detección es dudosa; esas fotos van al filtro "revisar recorte".
- Modo revisión: las fotos dudosas se revisan una por una, con "Anterior" y "Aprobar y seguir". El recorte se ajusta a mano arrastrando las esquinas (cambia el tamaño) o el recuadro (lo mueve). En 3:2 se mantiene la proporción mientras se arrastra. Hay un deslizador de corrección de ángulo, un botón para volver al recorte automático y otro para copiar el recorte al resto del rollo.
- Vista previa alternable entre negativo y positivo.

## Edición (fase 5)
- Deshacer / rehacer de todo lo que cambia el estado del rollo. Un arrastre de deslizador es un solo paso.
- Copia del rollo (como negadoctor): Dmax, negro y grado del papel, brillo del papel, exposición de copia, balance de luces y de sombras. Cada foto puede sumar su propio ajuste.
- Por foto (módulos de darktable reescritos sin copiar código): exposición, temperatura y tinte; contraste, luces y sombras; saturación, vibrance y virado; contraste local, enfoque y reducción de ruido.
- Copiar la edición a las seleccionadas y volver a cero por foto.
- Fuera de alcance por ahora: máscaras y pinceles locales, retoque, corrección de lente, catálogo.

## Análisis de foco
- Objetivo: decir si el escaneo está bien enfocado y si el negativo y el sensor están paralelos.
- Se mide en los bordes de las perforaciones, no en la escena (medir en la escena no es confiable: probado). Por cada lado de cada perforación se promedian los perfiles a lo largo del borde y se mide el ancho del borde en px del sensor: bien ≤ 5 px, fuera de foco > 9 px.
- Separa foco y rinde del lente: el foco es el lado más nítido de las perforaciones del medio; las diferencias entre lados opuestos (coma) o entre sentidos (astigmatismo) son del lente, no del foco.
- Resultado por foto guardado en el estado del rollo y usado por el filtro "revisar foco". Detalle por zonas a resolución completa: `negconv focus --detalle`.
- Funciona con rollos ya escaneados, sin cámara conectada.
- Grano por FFT: solo como experimento por consola (fase 8b), comparado con la métrica de perforaciones. No reemplaza nada hasta validarlo.

## Captura con la cámara (fases 6–7)
- Conexión con la D3400 por USB (WPD + PTP directo, fase 6) detrás de una interfaz propia en el núcleo (`connect`, `settings`, `set`, `capture -> ruta del NEF`, Live View). Reemplazable sin tocar el resto de la app; hay una cámara simulada para pruebas.
- Con el 50 mm y tubos el cuadro casi llena la toma y no hay perforaciones para medir: el foco se busca con **autofoco confirmado** o con una **serie de foco**, que mide el grano de la película. Es relativo: solo compara tomas del mismo negativo (validado en B/N, no en color).
- Con perforaciones a la vista, el foco se ajusta por el visor. La herramienta es la **toma de verificación**: disparo, descarga y foco de las perforaciones a resolución completa, por zonas y con diagnóstico, en unos segundos.
- El Live View queda solo para encuadrar. Medir el foco en él se probó (zoom 1:1 sobre una perforación) y no siguió de forma estable al NEF: se dejó.
- Las tomas bajan a `<rollo>/.captura/`; cada una se deja en el rollo (pasa a la carpeta y aparece en la grilla) o se descarta.
- Limitaciones conocidas: el dial de modos es físico (usar M); algunos parámetros pueden no estar expuestos o ser de solo lectura; el Live View se corta por timeout; conectar la cámara directo a la PC, sin hubs ni adaptadores. Nikon no soporta oficialmente el tethering de la D3400: qué se puede hacer lo dice la fase 6.

## Exportación
- PNG de 16 bits (ProPhoto, sin pérdida) o JPG de 8 bits (sRGB) a `<rollo>/convertidos/<nombre>.png|.jpg` o a la carpeta elegida para el rollo. (Antes TIFF de 16 bits sin compresión: se reemplazó.)
- Color: ProPhoto RGB con perfil ICC embebido. Blanco y negro: escala de grises de 16 bits.
- Copia de la fecha y los datos de cámara del NEF (opción activada por defecto).
- Demosaico configurable: rápido o calidad.
- Progreso por foto (en cola, revelando, invirtiendo, listo). Se puede cancelar y no bloquea el resto de la app.
- "Saltear las que no cambiaron": cada exportación deja una huella por foto; las que fallan se reintentan una vez.

## Estado
- Estado del rollo en `<rollo>/.negconv.json`: tipo de película, base detectada o elegida, gris elegido, rotación y espejado, recorte de cada foto (automático o manual), fotos aprobadas y seleccionadas, foco por foto, copia del rollo y edición por foto, destino y formato de exportación, huellas de lo exportado. Sirve para retomar y para reexportar.

## Interfaz y distribución
- Interfaz en PySide6, con tema oscuro neutro (gris sin tinte, para no influir en la percepción del color) y un solo color de acento.
- Diseño de referencia en `docs/design/` (pantallas: Rollo, Visor con modo revisión, Exportar). Se usó en la fase 3.
- Pantalla Captura (fase 7): `docs/design/spec.md`, pantalla 4.
- Distribución como .exe con PyInstaller.

## Rendimiento (requisito central)
La app tiene que sentirse ágil:
- Miniaturas desde el JPEG embebido del NEF, cargadas en segundo plano.
- Vista previa con rawpy `half_size=True` (lineal, sin demosaico), con caché en memoria y en disco y precarga de las fotos siguientes.
- Detección de frame y de base sobre imágenes reducidas; la transformación se aplica después a resolución completa.
- Exportación en paralelo con procesos (ProcessPoolExecutor).
- La interfaz nunca se bloquea: todo lo pesado corre en hilos o procesos de fondo, incluida la comunicación con la cámara (un hilo propio, dueño de la conexión).
- Metas a validar con el benchmark: grilla de un rollo de 36 fotos visible en 1–2 s; cambio de foto sin espera perceptible si está en caché; ajuste de recorte instantáneo; exportación de un rollo de 36 fotos en un par de minutos como máximo; verificación de foco de una toma en 1–2 s.

## Stack
Python 3.12, rawpy, numpy, opencv-python, tifffile, PySide6, pytest. La cámara se maneja con comtypes (WPD). El núcleo (procesamiento, foco y captura, sin dependencias de Qt) va separado de la interfaz.

## Fases
1. Núcleo por consola: revelado, detección de base, inversión, exportación y benchmark. → `docs/plan/fase-1.md`
2. Detección automática de frame, recorte y enderezado, con la marca de "dudosa". → `docs/plan/fase-2.md`
3. Interfaz: grilla, visor, modo revisión y exportación con progreso. → `docs/plan/fase-3.md`
4. Exportación por lote pulida y empaquetado en .exe. → `docs/plan/fase-4.md`
5. Edición: deshacer, copia del rollo y edición por foto. → `docs/plan/fase-5.md`
6. Prueba de conexión con la D3400 en Windows, aislada; informe antes de seguir. → `docs/plan/fase-6.md`
7. Captura integrada: interfaz de cámara, pantalla Captura, toma de verificación. → `docs/plan/fase-7.md`
8. Foco: filtro "revisar foco" en la grilla y experimento de grano por FFT. Independiente de la 6 y la 7. → `docs/plan/fase-8.md`
