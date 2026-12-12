# Fase 2: detección de frame, recorte y enderezado (HECHA y validada)

## Objetivo
Detectar automáticamente el frame de cada foto, recortarlo y enderezarlo, y marcar las detecciones dudosas.

## Entregado
- `core/frame.py`
  - Ángulo: búsqueda de ±5,5° (gruesa a media resolución, fina hasta 0,01°) que maximiza la nitidez de los perfiles de bordes por fila y columna.
  - Bordes: cobertura de borde por fila/columna. Primera pasada libre (prior 3:2) y segunda con el **tamaño de frame del rollo** (mediana de las detecciones seguras, ±3 %). En la segunda pasada se penalizan los bordes que tienen perforaciones o luz directa del lado de adentro (y, apenas, margen sin exponer), y se permiten bordes fuera de la foto (frame corrido).
  - Sombra del portanegativos fuera de foco: cada borde se mete hacia adentro hasta que el perfil se estabiliza (máx. 4 %).
  - Recorte: margen hacia adentro (1,2 % del lado corto) y mayor 3:2 centrado (o libre).
  - Dudosa, con motivo: borde poco claro, frame cortado por el borde de la foto, frame chico, ángulo fuera de rango, o bordes flojos que además no coinciden con la detección libre.
  - `apply_crop`: endereza y recorta calculando solo los píxeles del recorte.
- `core/review.py`: aprobar, recorte manual (3:2 se ajusta solo), volver al automático, copiar al resto del rollo, selección del lote, resumen "N ok · M para revisar".
- `core/roll.py`: la detección libre corre en los procesos del análisis. La del rollo, el recorte y las estadísticas (ahora sobre el área del frame) van en el proceso principal. La exportación aplica el recorte sobre datos lineales.
- Estado: `auto_crop`, `crop`, `selected` por foto, más `aspect`, `margin` y `canvas`. Reanalizar conserva los recortes manuales y las aprobaciones vigentes.
- CLI: `convert --aspect/--margin/--no-crop/--debug`, `negconv review` y `negconv crop`.
- Tests: `tests/test_frame.py` y `tests/test_review.py` (sintéticos), `tests/test_samples.py` (NEF reales).

## Resultado con las muestras (57 fotos, 4 rollos)
- Todos los recortes automáticos caen sobre el frame correcto en la revisión visual.
- 13 de 57 (23 %) quedan para revisar: bordes de poco contraste (cielo denso contra el margen), frames tapados por el portanegativos o corridos fuera de la foto.
