# Fase 4: exportación por lote pulida y .exe (HECHA, pendiente de validación)

## Alcance
- Pulir la exportación por lote: reintentos, informe de errores, reexportar solo lo que cambió, carpeta de salida en otro disco si el usuario lo elige.
- Empaquetado con PyInstaller (un .exe para Windows), comprobando que rawpy/LibRaw, OpenCV y los procesos hijos (`multiprocessing.freeze_support`) funcionen congelados.
- Benchmark final contra las metas de rendimiento de `docs/scope.md`.

## Lo entregado

### Exportación por lote
- **Destino por rollo:** se elige en el diálogo (clic en la ruta o "Cambiar…") y se guarda en `.negconv.json`. "Usar la carpeta convertidos del rollo" vuelve al valor por defecto. En la CLI: `--out`.
- **Espacio en disco:** el diálogo muestra el tamaño estimado del lote y el espacio libre del disco de destino. Si no alcanza, no deja exportar.
- **Reexportar solo lo que cambió:** cada TIFF exportado queda anotado con una huella de todo lo que lo define:
  - NEF (tamaño y fecha), balance de blancos, base, estadísticas, película.
  - Ganancia, recorte, orientación, demosaico, metadatos y versión del procesamiento.
  - El diálogo ofrece "Saltear las N que ya están exportadas y no cambiaron", tildado por defecto. En la CLI: `--changed`.
- **Reintentos:** las fotos que fallan se reintentan una vez al final, con la mitad de procesos (si un proceso se cae por memoria, arrastra a los demás de la tanda).
- **Errores en palabras:** disco lleno, archivo abierto en otro programa, sin memoria, etc. Quedan en `<salida>/negconv-errores.txt`, que se borra cuando una exportación termina sin errores.
- **Sin archivos a medias:** el TIFF temporal (`.part`) se borra si la escritura falla.
- **Exportación más nítida:** el enderezado usa interpolación cúbica en lugar de lineal, sin costo de tiempo. Recupera ~13 % de detalle fino.

### Foco del escaneo (agregado a pedido)
- `core/focus.py` mide el ancho del borde de las perforaciones. Se calcula al hacer la vista previa, sin costo extra.
- El dato aparece en el visor (por foto) y como aviso del rollo; también con `negconv focus`.
- Separa el foco (lado más nítido de las perforaciones del medio: 6–7 px en las muestras) del rinde del lente lejos del centro (18–20 px en las puntas). Ese rinde es aberración del 35 mm con tubo, no foco ni movimiento.

### .exe
- `packaging/negconv.spec` arma `dist/Negconv/`, una carpeta de 240 MB, con:
  - `Negconv.exe`: la interfaz, sin consola, con ícono.
  - `negconv-cli.exe`: la consola, con los mismos comandos.
- Es una carpeta y no un único archivo: así arranca en ~1 s. La versión de un solo archivo se descomprime entera en cada inicio, unos 3–5 s.
- Se dejó afuera el FFmpeg de OpenCV, que no se usa (40 MB).
- Probado congelado:
  - CLI: análisis y exportación de 6 NEF con procesos en paralelo (LibRaw y OpenCV andan).
  - Interfaz: `Negconv.exe <rollo> --smoke` abre un rollo nuevo, lo revela en procesos, lo analiza y sale con 0 (4 fotos en 4 s).

### Benchmark final (i7-12700F)

| Meta (`docs/scope.md`) | Resultado |
|---|---|
| Grilla de un rollo de 36 en 1–2 s | Al instante (0,5 s) en negativo desde el JPEG. Reabrir un rollo ya analizado: 2,3 s hasta los positivos. Primera vez (33 fotos B/N): 13 s de revelado + 3 s de análisis, con la grilla usable desde el principio. |
| Cambio de foto sin espera | 0,11 s desde la caché en disco; inmediato si está precargada. |
| Ajuste de recorte instantáneo | El dibujo es en el momento; el deslizador recalcula a los 250 ms de soltarlo. |
| Exportar un rollo de 36 en un par de minutos | Ver la tabla de exportación. |

Exportación de rollos completos:

| Rollo | Demosaico | Destino | Tiempo |
|---|---|---|---|
| Color, 36 fotos (2,9 GB) | Rápido | E: | 19 s |
| Color, 36 fotos | Calidad | E: | 43 s |
| Color, 36 fotos | Rápido | C: | **3 min 04 s** (el disco C: baja a ~16 MB/s sostenidos) |
| B/N, 33 fotos | Rápido | E: | 18,5 s |
| B/N, 33 fotos | Calidad | E: | 39,5 s |
| B/N, 33 fotos | Rápido | C: | 50 s |

La meta de exportación se cumple con holgura exportando a E: y se pasa en C: con color. El cuello de botella es el disco, no el procesamiento.

## Pendiente / abierto
- Curva de salida (k = 1,5) y percentiles definitivos, con NEF bien enfocados.
- Luz despareja del LED (~20 % hacia los bordes): corrección con una toma de referencia sin film.
- Instalador (por ejemplo, Inno Setup) o un .zip de `dist/Negconv/`, si hace falta repartirlo.
- Firma del .exe: sin firma, Windows SmartScreen puede avisar la primera vez.
