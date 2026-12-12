# Fase 7: captura integrada

Depende del informe de la fase 6 (qué opción de conexión y qué operaciones funcionan). Si la fase 6 cambia algo de lo de abajo, se ajusta este plan antes de empezar.

## Núcleo: `src/negconv/core/camera/` (sin Qt)
- `base.py`: interfaz `Camera` — `connect()`, `close()`, `list_config() -> dict`, `set_config(clave, valor)`, `capture(carpeta) -> Path` (NEF descargado), `liveview_frame() -> np.ndarray`. Errores propios (`CameraError`, `NotConnected`, `Unsupported`).
- La implementación elegida en la fase 6, reemplazable sin tocar el resto.
- `fake.py`: cámara simulada que "dispara" NEF de `samples/` y da un Live View con desenfoque variable. Para los tests y para desarrollar sin la cámara.
- Un solo hilo es dueño de la conexión (el USB bloquea); la interfaz le habla por cola. Mantener vivo el Live View y reconectar si se corta.
- Nombre de la toma: el siguiente libre en la carpeta del rollo, con el patrón de los NEF existentes.

## Foco grueso: indicador de pico en el Live View
- La métrica de perforaciones no sirve en el Live View: a m ≈ 0,54× las perforaciones entran apenas en el encuadre (~1 mm de su borde interno) y un Live View de ~640 px es ~9× más chico que el sensor, así que "bien" (5 px) y "fuera de foco" (9 px) quedan por debajo de 1 px.
- Alternativa: nitidez **relativa** (energía de gradiente normalizada por el brillo) sobre el área del film, suavizada en el tiempo, con seguimiento del máximo: "subiendo", "te pasaste del pico (máx. X)", "estable", y botón para reiniciar. La objeción a las métricas relativas (cambian con la imagen) no aplica: mientras se enfoca, la imagen es la misma.
- Si la fase 6 muestra zoom del Live View por USB: vista ampliada de una perforación como ayuda extra.
- `core/camera/peak.py` (sin Qt), con tests sobre secuencias sintéticas.

## Foco fino: toma de verificación
- Disparo → NEF en la carpeta del rollo → `focus_map` (la métrica actual) → resultado por zonas y veredicto.
- Meta: 1–2 s. Si el half_size no alcanza en precisión (su piso es ~4 px y el umbral de "bien" es 5), medir sobre el verde crudo del sensor alrededor de las perforaciones, sin demosaico, a resolución completa.
- La toma entra a la grilla con un reanálisis rápido (`analyze_frames`, sin revelar el resto). Decisión abierta: sumar fotos cambia las estadísticas del rollo; mientras se captura no hay nada exportado, así que se acepta.

## Pantalla Captura
Sin diseño de referencia: sigue `docs/design/spec.md`. **Maqueta antes de programarla.**
- Live View grande a la izquierda, con la barra de pico.
- Panel derecho: conexión, parámetros disponibles (solo los que la cámara expone; los de solo lectura, deshabilitados) y botón Disparar.
- Abajo: tira con las últimas tomas y el foco de cada una (bien / aceptable / fuera de foco, desparejo izquierda/derecha).
- Sin cámara: estado claro ("Conectá la cámara por USB, en modo M") y la app sigue funcionando.

## Tests
- `FakeCamera` en todo lo de la interfaz y el núcleo; nada de tests que pidan la cámara real (se marcan aparte si hacen falta).
