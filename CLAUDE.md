# Negconv

Conversor de negativos de 35 mm (NEF de Nikon D3400 → PNG 16 bits o JPG) para Windows. Convierte a positivo de forma neutra y pareja **por rollo**, recorta y endereza, y desde la fase 5 también edita (copia del rollo tipo negadoctor + módulos tipo darktable por foto), para no depender de Lightroom. La conversión del rollo sigue siendo neutra; la edición va encima, por foto. Además ayuda a capturar: foco del escaneo y, desde la fase 7, control de la D3400 por USB.

- Alcance completo: `docs/scope.md`
- Plan por fase: `docs/plan/fase-N.md` (comando `/start-phase N`)
- Diseño de la interfaz: `docs/design/` (`spec.md` + 3 pantallas). Se usa en la fase 3.
- Estado: fases 1–3 validadas. Fase 4 hecha (exportación por lote, .exe, benchmark). **Fase 5 hecha (deshacer, copia del rollo, edición por foto), esperando validación.** Fase 8 hecha (filtro "revisar foco"; el experimento de grano espera una serie de foco). **Fase 6 hecha: WPD + PTP directo alcanza, ver `docs/plan/fase-6-informe.md`; esperando validación.** **Fase 7 hecha (pantalla Captura y toma de verificación), esperando validación.** **Fase 9 programada (50 mm con tubos: recorte, base, foco por grano y autofoco; `docs/plan/fase-9.md`), sin validar con la cámara ni con un rollo real.**

## Reglas de arquitectura
- `src/negconv/core/` es el núcleo: numpy/rawpy/opencv/tifffile. **Nunca importa Qt.** La interfaz (fase 3) va en `src/negconv/ui/` y usa el núcleo a través de `core.roll` (eventos de progreso + `CancelToken`).
- Las estadísticas de normalización (base, puntos de negro/blanco) se calculan **una vez por rollo**, nunca por foto.
- Balance de blancos fijo para todo el rollo (`daylight_whitebalance` del primer NEF). Nada de auto-WB ni auto-brillo.
- Cada foto se iguala a la exposición de referencia del rollo con t·ISO/N² (con objetivos manuales FNumber = 0, se usa t·ISO).
- Copia del rollo (como negadoctor): `invert.Print` (dmax, grade, black, gloss, balance de luces hi_red/hi_blue y de sombras lo_red/lo_blue). Se guarda en `state.print` (valores absolutos) y cada foto suma su delta (`frames[n]["edit"]["print"]`). Exposición de copia = `state.compensation` (EV del rollo, `--ev`) + la de la foto; va entre el pie y el hombro (`positive_from_density`), así no mueve el negro y las luces se comprimen con el brillo del papel. Todo va en la LUT: igual en pantalla y en la exportación.
- Edición por foto (`core/edit.py`, módulos de darktable reescritos sin copiar código): `Edit` (exposición, temperatura/tinte → ganancias en la LUT; contraste, luces/sombras con máscara guiada, saturación, vibrance, virado, contraste local, enfoque, ruido de luminancia y de color → `apply_edit` sobre luz lineal ProPhoto después de la LUT). `Look`/`look_for(state, nombre)` junta rollo + foto; lo usan vista previa, miniaturas y exportación. Radios en px de resolución completa × `scale`, así la vista previa coincide con lo exportado.
- Deshacer (`RollSession.checkpoint/undo/redo`): copias del estado antes de cada cambio; un arrastre de deslizador (misma clave en < 2 s) es un solo paso. No se deshacen el destino, el formato ni las anotaciones de exportación. El controlador pone el punto antes de cada mutación y lo descarta si el reanálisis falla.
- Inversión (`core/invert.py`): mismo modelo que negadoctor de darktable, **reimplementado sin copiar código** (darktable es GPL; Negconv no). Densidad sobre la base → balance por canal anclado en los negros y blancos del rollo (percentiles 0,5/99,5; no igualar distribuciones enteras: con pasto o pileta se tiñe, probado) → un solo rango para los tres canales → pie y hombro suaves (`paper`). Todo se reduce a `lo/hi` por canal en el estado. Gris con un clic (`invert.apply_neutral`, como los selectores de negadoctor): zona clara → balance de luces (los negros quedan), oscura → de sombras; verde no cambia. Se guarda en `state.neutral` (RGB lineal en unidades del rollo, como la base manual) y se reaplica en cada análisis, también desde la CLI. `STATS_METHOD` marca el método: un estado con estadísticas viejas se reanaliza solo, conservando las ediciones.
- Lo pesado corre en procesos (`ProcessPoolExecutor`). Los procesos devuelven poco: imágenes reducidas en el análisis y solo tiempos en la exportación.
- Los procesos hijos importan el módulo principal al arrancar (spawn de Windows): todo script que use el núcleo con procesos va con `if __name__ == "__main__"`, y el arranque de la interfaz (`ui/launch.py`) no importa Qt hasta `main()`.

## Pipeline
1. Análisis (procesos): `develop(half_size=True)` → reducción a 800 px → detección libre del frame (`frame.detect_frame`: ángulo por nitidez de perfiles de bordes + par de bordes con prior 3:2).
2. Análisis (principal): grupos planos del borde (`base.find_clusters`) → luz directa del rollo (`estimate_backlight`) → base por foto (`pick_base`) → base del rollo (`combine_bases`) → tamaño de frame del rollo (`frame.roll_frame_size`) → segunda pasada por foto con ese tamaño y la base (`frame.refine_with_roll`: bordes a ±3 % del tamaño del rollo, penaliza perforaciones adentro, permite bordes fuera de la foto) → recorte (`FrameDetection.to_crop`: pasa la sombra fuera de foco, margen, 3:2) → estadísticas de densidad sobre el área de cada frame (`invert.compute_roll_stats`).
3. Exportación (procesos): `develop_u16` completo → `frame.apply_crop` (endereza y recorta sobre datos lineales, solo los píxeles del recorte) → LUT por canal (`Look.luts`: inversión, copia, exposición, temperatura/tinte) → `edit.apply_edit` → `geometry.orient` → `export.write_image`: PNG 16 bits ProPhoto/gris gamma 1,8 (para editar; compresión 1: más no achica, el grano no comprime) o JPG 95 8 bits sRGB/gris curva sRGB (para ver). ICC generados en `core/icc.py` y XMP con la fecha, insertados a mano en lo que codifica OpenCV (iCCP + iTXt en PNG, APP2 + APP1 en JPG). Formato por rollo: `state.export_format`, `--format` en la CLI. TIFF ya no se exporta.
4. Estado en `<rollo>/.negconv.json` (`core/state.py`, esquema v1). Las salidas van a `<rollo>/convertidos/` o a la carpeta elegida para el rollo (`output_dir` en el estado; `--out` en la CLI).
5. Después de exportar: `roll.record_exports` anota por foto la huella (`ExportJob.signature`: todo lo que define el archivo, formato incluido, + tamaño y fecha del NEF + `EXPORT_VERSION`) y `roll.export_status` dice nueva / cambió / al día (`--changed` en la CLI, "Saltear las que no cambiaron" en la interfaz). Las que fallan se reintentan una vez con la mitad de procesos; los errores quedan en `<salida>/negconv-errores.txt`. **Subir `EXPORT_VERSION` si cambia el procesamiento de la exportación.**

**Cuadro que casi llena la toma** (50 mm con tubos, ≥ 0,575×): `core/tight.py` reemplaza los pasos de detección, tamaño y base (`roll.tight_edges` decide por rollo). Un borde es del cuadro si afuera tiene film sin exponer (lo más claro del film, y parejo); la escala sale del paso entre perforaciones aunque estén cortadas; la base es el promedio de los lados, porque la luz no es pareja. Lo que no se ve queda dudoso. Toma de base: `core/base_shot.py`, NEF en `<rollo>/.base/`, entra como base manual.

El análisis está partido: `roll.develop_frames` (procesos, revelado + detección libre) y `roll.analyze_frames` (rápido, repetible sin revelar: cambiar película o base). `core/session.py` (`RollSession`) lo junta para la interfaz.

## Foco del escaneo
- `core/focus.py`: por cada lado de cada perforación se **promedian** los perfiles a lo largo del borde y se mide el borde principal (ancho a media altura de la derivada, px del sensor). Promediar es clave: sobre perfiles sueltos el ruido da bordes falsos de 2 px. No usar bordes de la escena: no es confiable (probado).
- Zonas: perforaciones del medio (arriba/abajo) = medio del borde largo del cuadro; las de las puntas = esquinas. Dos direcciones: `v` (bordes verticales, desenfoque horizontal) y `h` (bordes horizontales, desenfoque vertical). Bien ≤ 5 px, fuera de foco > 9. La magnificación sale del paso entre perforaciones (4,75 mm).
- **Foco ≠ rinde del lente.** El foco (`FocusResult.width`, `FocusMap.focus()`) es el lado más nítido de cada perforación del medio. El desenfoque agranda igual los dos lados de una perforación. Lo que no es parejo es aberración fuera del eje:
  - lados opuestos distintos (`asym`): coma;
  - sentido vertical ≠ horizontal en el medio, y en las puntas se degradan los dos: astigmatismo.
  
  Movimiento sería el mismo sentido borroso en todo el campo, con el otro igual de nítido en el medio y en las puntas. `field` = mediana de todos los bordes.
- Filtro "revisar foco" (grilla y `negconv focus`): `focus.needs_review` = fuera de foco (> 9 px) o desparejo (un lado 1,5× el otro), sobre el foco del half_size guardado por foto. Sin perforaciones = "sin medir", no entra.
- **Sin perforaciones a la vista** (o apenas asomadas, `MIN_VISIBLE`): sin veredicto ni filtro. `core/grain.py` mide la energía del grano por zona; es **relativa**: solo compara tomas del mismo negativo (`compare`) o de una serie (`analyze_series`). Validada en B/N; sin validar en color ni entre fotos.
- El grano por FFT sobre `samples/` es solo un experimento (`tools/grain_fft.py`, fase 8b): no reemplaza la métrica de perforaciones hasta validarlo. Sobre `samples/` no discrimina: a 7 px de borde el grano de 15–30 c/mm ya no llega al sensor (ver `docs/plan/fase-8.md`).
- La vista previa guarda el resumen (`method=3`; los de métodos viejos se ignoran). `negconv focus --detalle` da el mapa y el diagnóstico a resolución completa.
- `samples/` (siempre a f/8, m = 0,54×): foco 6–7 px en el lado nítido; puntas 18–20 px. B/N: lados 1,7× distintos. Color: lados parejos, pero en el medio el desenfoque vertical es ~3× el horizontal. Las dos cosas son el 35 mm f/2D con tubo fuera del eje, no el foco ni movimiento. No cerrar más que f/8: el diafragma efectivo ya es ~f/12 por la magnificación.

## Captura (fase 7)
- `core/camera/`: interfaz `Camera` (`base.py`), D3400 por PTP sobre WPD (`nikon.py`, `wpd.py`, `ptp.py`), `fake.py` y `worker.py` (un solo hilo dueño de la conexión). D3400: disparar con 0x9207 (a la tarjeta) y bajar recién con `CaptureComplete`; **nunca 0x90C0** (traba la cámara hasta apagarla).
- Foco por USB (lente en M/A): `core/camera/focusing.py`. El autofoco responde OK aunque quede lejos: siempre se confirma con un barrido. La D3400 reenfoca al disparar con el Live View apagado: se dispara con el Live View prendido. Tiempo ≤ 1/160 s (la sacudida borra detalle).
- La herramienta de control es la toma de verificación (`core/capture.py`: `check_shot` a resolución completa, demosaico rápido; el half_size da ~2 px de más). El Live View es solo para encuadrar: medir foco ahí no siguió al NEF (fase 7, `lvfocus.py`/`peak.py` quedan sin usar).
- Las tomas bajan a `<rollo>/.captura/` (no es parte del rollo); dejarla = moverla a la carpeta con `free_name`, y `Controller.roll_files_changed` revela solo lo nuevo y reanaliza.
- Pantalla: `ui/capture_page.py` + `ui/camera_ctl.py`. `NEGCONV_FAKE_CAMERA=<carpeta>` usa la cámara simulada.

## Vistas previas e interfaz
- `core/preview.py`: caché de vistas previas (half_size reducido a 2400 px uint16 + imagen de análisis + foco; `CACHE_VERSION` invalida lo viejo) en `%LOCALAPPDATA%\negconv\cache`, indexada por ruta, tamaño, fecha y WB; el análisis de la interfaz la llena de paso. Miniatura rápida desde el JPEG embebido (se devuelve a la orientación del sensor). Render para pantalla: positivo con las mismas LUT que la exportación; negativo sin matriz de gama (solo para mirar).
- `src/negconv/ui/`: `app.py` (ventana, navegación, Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y, avisos), `edit_panel.py` (pestaña Revelado del visor y copia del rollo en la pantalla Rollo; deslizadores con espera y doble clic a cero), `controller.py` (puente sesión ↔ Qt: QThreadPool `light` para miniaturas y vistas previas, `heavy` para el análisis; resultados vía `tasks.Dispatcher`), `roll_page.py`, `viewer_page.py` (lienzo de recorte, tira, modo revisión, base con un clic sobre el negativo, gris con un clic sobre el positivo), `export_dialog.py` (exportación en un hilo con procesos), `cropmath.py` (geometría del arrastre, sin Qt), `theme.py` (paleta de `docs/design/spec.md`; Inter y JetBrains Mono incluidas en `ui/fonts`, OFL).
- Orientación: la del rollo (`state.rotate/flip`) más un giro propio por foto (`frames[n].rotate`, `review.rotate_frame`); siempre se lee con `state.orientation(nombre)`. En la interfaz: clic derecho en la miniatura, botones del visor o tecla R (Shift+R al revés).
- La interfaz trabaja en la orientación de cada foto y el estado en la del sensor: `geometry.orient_rect/unorient_rect/oriented_angle`. El deslizador muestra la corrección con positivo = horario (`cropmath.slider_from_angle`).

## Recortes
- Coordenadas normalizadas (0–1) sobre la imagen **enderezada** (rotada alrededor del centro, mismo lienzo), en la orientación del sensor (antes de rotar/espejar el rollo). Valen igual para half_size y resolución completa. `angle` en grados, convención de OpenCV (positivo = antihorario).
- Por foto en el estado: `auto_crop` (lo detectado) y `crop` (lo vigente: auto o manual, `doubtful`, `reasons`, `approved`). Reanalizar conserva los manuales y las aprobaciones cuyo recorte automático no cambió.
- Operaciones de revisión (para la CLI y el modo revisión de la fase 3): `core/review.py` (aprobar, manual, volver al automático, copiar al resto, selección del lote).

## Comandos
```powershell
py -3.12 -m venv .venv; .venv\Scripts\pip install -e .[dev]
.venv\Scripts\python -m pytest                 # tests (los marcados `samples` usan samples/ y se saltean si no está; los de interfaz corren sin ventana)
.venv\Scripts\negconv convert <carpeta> --film c41|ecn2|bw [--rotate 90] [--flip] [--demosaic fast|quality]
    [--aspect 3:2|libre] [--margin 0.012] [--no-crop] [--base-rect FOTO:x,y,w,h | --base-file f.json]
    [--workers N] [--reanalyze] [--debug] [--only FOTO ...] [--out CARPETA] [--changed] [--format png|jpg]
.venv\Scripts\negconv review <carpeta> [--all]          # fotos con recorte dudoso
.venv\Scripts\negconv crop <carpeta> FOTO [--rect x0,y0,x1,y1] [--angle A] [--aspect 3:2|libre] [--auto] [--approve] [--copy-to-all]
.venv\Scripts\negconv bench <carpeta> --film bw --limit 4
.venv\Scripts\negconv-gui [carpeta]                   # interfaz (también: python -m negconv.ui)
.venv\Scripts\negconv focus <carpeta|NEF ...>          # foco del escaneo
.venv\Scripts\negconv camera [--disparar CARPETA] [--borrar]   # cámara por USB; con --disparar mide el foco
.venv\Scripts\pip install -e .[build]; .venv\Scripts\pyinstaller packaging\negconv.spec --noconfirm
    # -> dist\Negconv\Negconv.exe (interfaz) + negconv-cli.exe. Prueba: dist\Negconv\Negconv.exe <rollo> --smoke (sale 0 si analiza); --camera-smoke (0 si conecta la cámara)
.venv\Scripts\python tools\contact_sheet.py <rollo>\convertidos hoja.jpg   # revisión visual de PNG/JPG (dev)
```

## Convenciones
- Código e identificadores en inglés. Docs, mensajes de la CLI y la interfaz en español rioplatense.
- `samples/` (NEF reales, varios rollos mezclados) está en `.gitignore`. Los rollos son: 7580–7584 (pruebas de exposición B/N), 7585–7587 + 7600–7603 (color A), 7588–7599 (color B) y 7604–7636 (B/N).
- Cada PNG de color pesa ~70–80 MB (B/N ~25 MB) y tarda ~3,5 s en codificarse; un JPG de color ~5–7 MB. El disco C: (SSD SATA sin DRAM) baja a ~16 MB/s sostenidos con lotes grandes: con PNG conviene exportar a E:.
