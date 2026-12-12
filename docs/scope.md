# Negconv: alcance completo

Conversor de negativos de 35 mm (NEF → TIFF) para Windows. Los negativos se digitalizan con una Nikon D3400 (NEF de 24 MP), luz LED blanca de fondo y un portanegativos impreso en 3D. El setup no es muy rígido: algunas fotos salen torcidas o corridas.

La app convierte los negativos a positivos de forma **neutra y pareja por rollo**, recorta y endereza el frame y exporta TIFF para terminar la edición en Lightroom Classic. **No hace edición de imagen** (ni exposición, ni contraste, ni color creativo).

## Rollo
- Abrir la carpeta de un rollo, ver los NEF en una grilla de miniaturas y marcar cuáles entran al lote (todas / ninguna / una por una).
- Filtros de la grilla: todas, seleccionadas y "revisar recorte" (fotos donde la detección automática no está segura).
- Tipo de película por rollo: color C-41, cine ECN-2 (misma conversión que C-41, con otra máscara) y blanco y negro. Las diapositivas quedan fuera de alcance.
- Rotación de 90° y espejado horizontal aplicables a todo el rollo.

## Conversión
- Detección automática de la base del film, con plan B: el usuario hace clic en una zona sin imagen.
- Conversión neutra y consistente: las estadísticas de normalización se calculan una vez por ROLLO, no por frame.

## Recorte y enderezado
- Detección automática del frame, recorte y enderezado. El recorte automático deja un pequeño margen hacia adentro para que no quede borde del portanegativos.
- Proporción 3:2 por defecto, con opción libre.
- Cada foto marca si la detección es dudosa; esas fotos van al filtro "revisar recorte".
- Modo revisión: las fotos dudosas se revisan una por una, con "Anterior" y "Aprobar y seguir". El recorte se ajusta a mano arrastrando las esquinas (cambia el tamaño) o el recuadro (lo mueve). En 3:2 se mantiene la proporción mientras se arrastra. Hay un deslizador de corrección de ángulo, un botón para volver al recorte automático y otro para copiar el recorte al resto del rollo.
- Vista previa alternable entre negativo y positivo.

## Exportación
- TIFF de 16 bits sin compresión a `<rollo>/convertidos/<nombre>.tif`.
- Color: ProPhoto RGB con perfil ICC embebido. Blanco y negro: escala de grises de 16 bits.
- Copia de la fecha y los datos de cámara del NEF (opción activada por defecto).
- Demosaico configurable: rápido o calidad.
- Progreso por foto (en cola, revelando, invirtiendo, listo). Se puede cancelar y no bloquea el resto de la app.

## Estado
- Estado del rollo en `<rollo>/.negconv.json`: tipo de película, base detectada o elegida, rotación y espejado, recorte de cada foto (automático o manual), fotos aprobadas y fotos seleccionadas. Sirve para retomar y para reexportar.

## Interfaz y distribución
- Interfaz en PySide6, con tema oscuro neutro (gris sin tinte, para no influir en la percepción del color) y un solo color de acento.
- Diseño de referencia en `docs/design/` (pantallas: Rollo, Visor con modo revisión, Exportar). Se usa en la fase 3.
- Distribución como .exe con PyInstaller.

## Rendimiento (requisito central)
La app tiene que sentirse ágil:
- Miniaturas desde el JPEG embebido del NEF, cargadas en segundo plano.
- Vista previa con rawpy `half_size=True` (lineal, sin demosaico), con caché en memoria y en disco y precarga de las fotos siguientes.
- Detección de frame y de base sobre imágenes reducidas; la transformación se aplica después a resolución completa.
- Exportación en paralelo con procesos (ProcessPoolExecutor), TIFF sin compresión.
- La interfaz nunca se bloquea: todo lo pesado corre en hilos o procesos de fondo.
- Metas a validar con el benchmark: grilla de un rollo de 36 fotos visible en 1–2 s; cambio de foto sin espera perceptible si está en caché; ajuste de recorte instantáneo; exportación de un rollo de 36 fotos en un par de minutos como máximo.

## Stack
Python 3.12, rawpy, numpy, opencv-python, tifffile, PySide6, pytest. El núcleo de procesamiento (sin dependencias de Qt) va separado de la interfaz.

## Fases
1. Núcleo por consola: revelado, detección de base, inversión, exportación y benchmark. → `docs/plan/fase-1.md`
2. Detección automática de frame, recorte y enderezado, con la marca de "dudosa". → `docs/plan/fase-2.md`
3. Interfaz: grilla, visor, modo revisión y exportación con progreso. → `docs/plan/fase-3.md`
4. Exportación por lote pulida y empaquetado en .exe. → `docs/plan/fase-4.md`
