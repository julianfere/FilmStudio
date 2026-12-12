# Fase 1: núcleo por consola (HECHA y validada)

## Objetivo
Núcleo de procesamiento sin Qt + CLI + benchmark + tests.

## Entregado
- `core/develop.py`: revelado lineal con rawpy (`gamma=(1,1)`, `no_auto_bright`, 16 bits, WB fijo del rollo, ProPhoto, `user_flip=0`), en modo completo y `half_size`. Demosaico `fast` = LINEAR y `quality` = AHD.
- `core/base.py`: detección de la base sobre la imagen reducida (zonas planas del borde agrupadas por color; la luz directa de perforaciones y fugas se reconoce por tener el color del LED). Base manual por zona (`--base-rect`) o por archivo (`--base-file`). Avisos si la base varía entre fotos (posible mezcla de rollos) o si la toma está sub- o sobreexpuesta.
- `core/invert.py`: división por la base → densidad → percentiles por canal sobre todo el rollo (p0,1 / p99,9, 70 % central, sin film sin exponer ni luz directa) → curva `L = (10^(k(t−1)) − 10^−k)/(1 − 10^−k)` con k = 1,5 → TRC gamma 1,8. B/N en un solo canal (Y de ProPhoto). Aplicación con LUT de 16 bits.
- `core/icc.py`: perfiles ICC v2 ProPhoto RGB y Gris gamma 1,8, generados en código.
- `core/export.py`: TIFF de 16 bits sin compresión con ICC, Make/Model/DateTime y XMP (DateTimeOriginal/CreateDate). Escritura atómica.
- `core/roll.py`: análisis en paralelo, exportación en paralelo con eventos por foto (en cola / revelando / invirtiendo / escribiendo / listo / error / cancelado) y `CancelToken`.
- `core/state.py`: `.negconv.json` (esquema v1).
- `cli.py`: `negconv convert` y `negconv bench`.
- Tests: `tests/` (negativos sintéticos + NEF reales marcados `samples`).

## Decisiones posteriores
- Demosaico por defecto: `fast`, como en el diseño (diálogo Exportar).
- La dominante del rollo "color B" venía sobre todo de que las estadísticas incluían el entorno del frame; desde la fase 2 se calculan sobre el frame detectado y casi desaparece.

## Sigue abierto
- Curva de salida (k = 1,5) y percentiles (0,1 / 99,9) definitivos.
- Corrección de campo plano (la luz LED no es pareja: ~20 % de caída hacia los bordes).
