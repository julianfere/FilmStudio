# Fase 7: captura integrada

Parte del informe de la fase 6 (`docs/plan/fase-6-informe.md`): WPD + PTP directo, disparo a la tarjeta.

**Cambio de enfoque (2026-12-12):** el foco se ajusta mirando por el visor (el lente queda en infinito y se
enfoca acercando o alejando la cámara). La herramienta principal es la **toma de verificación**: disparar
desde el programa y ver el foco por zonas en pocos segundos. El Live View queda solo para encuadrar, sin
indicador de pico (ver "Live View: lo que se probó").

## Núcleo: `src/negconv/core/camera/` (sin Qt) — hecho
- `base.py`: interfaz `Camera` (`connect`, `close`, `settings`, `set`, `capture(carpeta) -> Path`,
  `liveview_start/frame/stop`), errores (`CameraError`, `NotConnected`, `Unsupported`), parámetros
  traducidos para mostrar (`Setting`, `format_value`) y `free_name` (nunca pisa un archivo del rollo).
- `nikon.py`: la D3400 por PTP sobre WPD (`wpd.py`, `ptp.py`; comtypes se importa recién al conectar).
  Disparo con 0x9207 → espera `CaptureComplete` → `GetObject` → `.part` y renombre → opcional borrar de la
  tarjeta. Reabre la conexión si una lectura la traba. Probado con la cámara: disparo + descarga ~2 s.
- `fake.py`: cámara simulada (NEF de `samples/`, Live View sintético). `worker.py`: hilo dueño de la conexión,
  órdenes por cola, avisos por callback, solo el último cuadro del Live View.
- `peak.py` y `lvfocus.py`: quedan en el núcleo (con tests) por si se retoma el foco en vivo; la interfaz no los usa.

## Live View: lo que se probó (no concluyente, se dejó)
- Con zoom 5 la D3400 muestra 640×480 px del sensor sin reducir (encabezado del cuadro) y el área ampliada
  se mueve a cualquier punto con `ChangeAfArea` (0x9205): se puede ver una perforación 1:1 a 30 cuadros/s.
- Pero el borde medido en el Live View no siguió al del NEF de forma estable (0,6×, 1,8× o igual según la
  corrida; nunca bajó de ~10 px aunque el NEF llegó a 8,2). Además, al enfocar moviendo la cámara la
  perforación se corre y la imagen vibra. Herramientas: `tools/camera_probe/lv_focus.py` y `lv_pairs.py`.

## Toma de verificación (lo principal)
- Disparo → NEF en la carpeta del rollo → `focus_map` → resultado por zonas: foco (lado más nítido del medio),
  izquierda / derecha, sentido horizontal / vertical, veredicto y aviso de plano inclinado o desparejo.
- Meta: resultado en 1–2 s después de la descarga. Medir tiempos de half_size contra verde crudo a resolución
  completa alrededor de las perforaciones (el piso del half_size es ~4 px y "bien" es ≤ 5).
- Las tomas de prueba se pueden descartar (se borran de la carpeta); las buenas quedan y entran a la grilla
  con un reanálisis rápido (`analyze_frames`, sin revelar el resto). Sumar fotos cambia un poco las estadísticas
  del rollo: aceptado, mientras se captura no hay nada exportado.

## Pantalla Captura
Sin diseño de referencia: sigue `docs/design/spec.md`. **Maqueta antes de programarla.**
- Centro: la última toma (o el Live View para encuadrar, si se prende), con las zonas de foco marcadas.
- Panel derecho: conexión, parámetros disponibles (los de solo lectura, deshabilitados), botón Disparar y el
  resultado de foco de la última toma.
- Abajo: tira con las tomas de la sesión, cada una con su veredicto; descartar o quedarse con cada una.
- Sin cámara: estado claro ("Conectá la cámara por USB, en modo M") y la app sigue funcionando.

## Empaquetado
- `comtypes` genera código en tiempo de ejecución (`GetModule`): generarlo al construir y empaquetarlo.
- Prueba de humo: `Negconv.exe --camera-smoke` (conecta, lee los parámetros y sale).

## Tests
- `FakeCamera` en todo lo de la interfaz y el núcleo; nada de tests que pidan la cámara real.

## Entregado (2026-12-12)
- `core/capture.py`: `check_shot` (foco a resolución completa con demosaico rápido) y `CaptureSession` (bandeja
  `<rollo>/.captura/`, dejar en el rollo sin pisar nada, descartar; lo que queda vuelve la próxima vez).
- Tiempos con la D3400: disparo + descarga 2,2 s, medición 1,2–2,5 s. La media resolución tardaba la mitad pero
  daba ~2 px de más (9,4 contra 7,3): cambiaba el veredicto entre aceptable y fuera de foco.
- Interfaz: `ui/camera_ctl.py` (puente con el hilo de la cámara) y `ui/capture_page.py`; botón **Captura** en el
  encabezado del Rollo. Una toma que se deja en el rollo se revela sola (el resto sale de la caché) y se repite
  la parte rápida del análisis (`Controller.roll_files_changed`). Sin rollo abierto se elige una carpeta.
- `NEGCONV_FAKE_CAMERA=<carpeta con NEF>` usa la cámara simulada. `negconv camera [--disparar CARPETA] [--borrar]`.
- Empaquetado: comtypes pasa a ser dependencia (Windows); el .spec genera `comtypes.gen` al construir y lo
  incluye. `Negconv.exe --camera-smoke` (0 = conecta, 3 = no la encuentra, 4 = falla): probado con la D3400.
- Tests con la cámara simulada (`tests/test_capture.py`), incluido el flujo de la pantalla hasta la grilla.
