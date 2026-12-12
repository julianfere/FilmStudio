# Negconv

Conversor de negativos de 35 mm (NEF de Nikon D3400 → TIFF 16 bits) para Windows. Convierte a positivo de forma neutra y pareja **por rollo**, recorta y endereza, y exporta para editar en Lightroom Classic. **No edita** (ni exposición, ni contraste, ni color creativo).

- Alcance completo: `docs/scope.md`
- Plan por fase: `docs/plan/fase-N.md` (comando `/start-phase N`)
- Diseño de la interfaz: `docs/design/` (`spec.md` + 3 pantallas). Se usa en la fase 3.
- Estado: fases 1–3 validadas. **Fase 4 hecha (exportación por lote, .exe, benchmark), esperando validación.** Es la última fase del plan.

## Reglas de arquitectura
- `src/negconv/core/` es el núcleo: numpy/rawpy/opencv/tifffile. **Nunca importa Qt.** La interfaz (fase 3) va en `src/negconv/ui/` y usa el núcleo a través de `core.roll` (eventos de progreso + `CancelToken`).
- Las estadísticas de normalización (base, puntos de negro/blanco) se calculan **una vez por rollo**, nunca por foto.
- Balance de blancos fijo para todo el rollo (`daylight_whitebalance` del primer NEF). Nada de auto-WB ni auto-brillo.
- Cada foto se iguala a la exposición de referencia del rollo con t·ISO/N² (con objetivos manuales FNumber = 0, se usa t·ISO).
- Compensación de exposición **del rollo** (`state.compensation`, EV, −2 a +2; `--ev` en la CLI): `invert.compensate` multiplica la luz lineal del positivo y con EV > 0 comprime las luces sobre 0,8 (Reinhard extendido) para que el blanco de antes siga en blanco. No mueve el negro. Va en la LUT, así que vale igual en pantalla y en la exportación.
- Lo pesado corre en procesos (`ProcessPoolExecutor`). Los procesos devuelven poco: imágenes reducidas en el análisis y solo tiempos en la exportación.
- Los procesos hijos importan el módulo principal al arrancar (spawn de Windows): todo script que use el núcleo con procesos va con `if __name__ == "__main__"`, y el arranque de la interfaz (`ui/launch.py`) no importa Qt hasta `main()`.

## Pipeline
1. Análisis (procesos): `develop(half_size=True)` → reducción a 800 px → detección libre del frame (`frame.detect_frame`: ángulo por nitidez de perfiles de bordes + par de bordes con prior 3:2).
2. Análisis (principal): grupos planos del borde (`base.find_clusters`) → luz directa del rollo (`estimate_backlight`) → base por foto (`pick_base`) → base del rollo (`combine_bases`) → tamaño de frame del rollo (`frame.roll_frame_size`) → segunda pasada por foto con ese tamaño y la base (`frame.refine_with_roll`: bordes a ±3 % del tamaño del rollo, penaliza perforaciones adentro, permite bordes fuera de la foto) → recorte (`FrameDetection.to_crop`: pasa la sombra fuera de foco, margen, 3:2) → percentiles de densidad sobre el área de cada frame (`invert.compute_roll_stats`).
3. Exportación (procesos): `develop_u16` completo → `frame.apply_crop` (endereza y recorta sobre datos lineales, solo los píxeles del recorte) → LUT por canal (`invert.build_luts`, incluye la ganancia de exposición) → `geometry.orient` → `export.write_tiff` (ICC ProPhoto/Gris gamma 1,8 generado en `core/icc.py`, XMP con la fecha).
4. Estado en `<rollo>/.negconv.json` (`core/state.py`, esquema v1). Las salidas van a `<rollo>/convertidos/` o a la carpeta elegida para el rollo (`output_dir` en el estado; `--out` en la CLI).
5. Después de exportar: `roll.record_exports` anota por foto la huella (`ExportJob.signature`: todo lo que define el TIFF + tamaño y fecha del NEF + `EXPORT_VERSION`) y `roll.export_status` dice nueva / cambió / al día (`--changed` en la CLI, "Saltear las que no cambiaron" en la interfaz). Las que fallan se reintentan una vez con la mitad de procesos; los errores quedan en `<salida>/negconv-errores.txt`. **Subir `EXPORT_VERSION` si cambia el procesamiento de la exportación.**

El análisis está partido: `roll.develop_frames` (procesos, revelado + detección libre) y `roll.analyze_frames` (rápido, repetible sin revelar: cambiar película o base). `core/session.py` (`RollSession`) lo junta para la interfaz.

## Foco del escaneo
- `core/focus.py`: por cada lado de cada perforación se **promedian** los perfiles a lo largo del borde y se mide el borde principal (ancho a media altura de la derivada, px del sensor). Promediar es clave: sobre perfiles sueltos el ruido da bordes falsos de 2 px. No usar bordes de la escena: no es confiable (probado).
- Zonas: perforaciones del medio (arriba/abajo) = medio del borde largo del cuadro; las de las puntas = esquinas. Dos direcciones: `v` (bordes verticales, desenfoque horizontal) y `h` (bordes horizontales, desenfoque vertical). Bien ≤ 5 px, fuera de foco > 9. La magnificación sale del paso entre perforaciones (4,75 mm).
- **Foco ≠ rinde del lente.** El foco (`FocusResult.width`, `FocusMap.focus()`) es el lado más nítido de cada perforación del medio. El desenfoque agranda igual los dos lados de una perforación. Lo que no es parejo es aberración fuera del eje:
  - lados opuestos distintos (`asym`): coma;
  - sentido vertical ≠ horizontal en el medio, y en las puntas se degradan los dos: astigmatismo.
  
  Movimiento sería el mismo sentido borroso en todo el campo, con el otro igual de nítido en el medio y en las puntas. `field` = mediana de todos los bordes.
- La vista previa guarda el resumen (`method=3`; los de métodos viejos se ignoran). `negconv focus --detalle` da el mapa y el diagnóstico a resolución completa.
- `samples/` (siempre a f/8, m = 0,54×): foco 6–7 px en el lado nítido; puntas 18–20 px. B/N: lados 1,7× distintos. Color: lados parejos, pero en el medio el desenfoque vertical es ~3× el horizontal. Las dos cosas son el 35 mm f/2D con tubo fuera del eje, no el foco ni movimiento. No cerrar más que f/8: el diafragma efectivo ya es ~f/12 por la magnificación.

## Vistas previas e interfaz
- `core/preview.py`: caché de vistas previas (half_size reducido a 2400 px uint16 + imagen de análisis + foco; `CACHE_VERSION` invalida lo viejo) en `%LOCALAPPDATA%\negconv\cache`, indexada por ruta, tamaño, fecha y WB; el análisis de la interfaz la llena de paso. Miniatura rápida desde el JPEG embebido (se devuelve a la orientación del sensor). Render para pantalla: positivo con las mismas LUT que la exportación; negativo sin matriz de gama (solo para mirar).
- `src/negconv/ui/`: `app.py` (ventana, navegación), `controller.py` (puente sesión ↔ Qt: QThreadPool `light` para miniaturas y vistas previas, `heavy` para el análisis; resultados vía `tasks.Dispatcher`), `roll_page.py`, `viewer_page.py` (lienzo de recorte, tira, modo revisión, base con un clic), `export_dialog.py` (exportación en un hilo con procesos), `cropmath.py` (geometría del arrastre, sin Qt), `theme.py` (paleta de `docs/design/spec.md`; Inter y JetBrains Mono incluidas en `ui/fonts`, OFL).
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
    [--workers N] [--reanalyze] [--debug] [--only FOTO ...] [--out CARPETA] [--changed]
.venv\Scripts\negconv review <carpeta> [--all]          # fotos con recorte dudoso
.venv\Scripts\negconv crop <carpeta> FOTO [--rect x0,y0,x1,y1] [--angle A] [--aspect 3:2|libre] [--auto] [--approve] [--copy-to-all]
.venv\Scripts\negconv bench <carpeta> --film bw --limit 4
.venv\Scripts\negconv-gui [carpeta]                   # interfaz (también: python -m negconv.ui)
.venv\Scripts\negconv focus <carpeta|NEF ...>          # foco del escaneo
.venv\Scripts\pip install -e .[build]; .venv\Scripts\pyinstaller packaging\negconv.spec --noconfirm
    # -> dist\Negconv\Negconv.exe (interfaz) + negconv-cli.exe. Prueba: dist\Negconv\Negconv.exe <rollo> --smoke (sale 0 si analiza)
.venv\Scripts\python tools\contact_sheet.py <rollo>\convertidos hoja.jpg   # revisión visual (dev)
```

## Convenciones
- Código e identificadores en inglés. Docs, mensajes de la CLI y la interfaz en español rioplatense.
- `samples/` (NEF reales, varios rollos mezclados) está en `.gitignore`. Los rollos son: 7580–7584 (pruebas de exposición B/N), 7585–7587 + 7600–7603 (color A), 7588–7599 (color B) y 7604–7636 (B/N).
- Cada TIFF de color sin comprimir pesa ~80–140 MB según el recorte. El disco C: (SSD SATA sin DRAM) baja a ~16 MB/s sostenidos con lotes grandes: un rollo de color de 36 tarda ~3 min en C: y ~20 s en E:.
