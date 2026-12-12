# Fase 3: interfaz (PySide6) (VALIDADA)

## Objetivo
Interfaz de escritorio sobre el núcleo, siguiendo el diseño de `docs/design/` (pantallas Rollo, Visor con modo revisión y Exportar).

## Alcance
- Tema oscuro neutro (gris sin tinte) con un solo color de acento.
- Rollo: grilla de miniaturas desde el JPEG embebido (carga en segundo plano); selección todas / ninguna / una por una; filtros todas / seleccionadas / revisar recorte; tipo de película; rotación y espejado del rollo.
- Visor: vista previa half_size con caché en memoria y en disco y precarga de las siguientes; alternar entre negativo y positivo; base manual con un clic en una zona sin imagen.
- Modo revisión: Anterior / Aprobar y seguir; esquinas para cambiar el tamaño, arrastre para mover, 3:2 fijo mientras se arrastra, deslizador de ángulo, volver al recorte automático y copiar el recorte al resto del rollo.
- Exportar: progreso por foto con los eventos de `core.roll`, cancelable, sin bloquear la interfaz.
- Todo lo pesado en hilos o procesos. `negconv.core` sigue sin importar Qt.

## Entregado
- Núcleo: `core/preview.py` (caché de vistas previas con límite de 4 GB, miniatura del JPEG embebido, render para pantalla), `core/session.py` (sesión del rollo), análisis partido en `develop_frames` + `analyze_frames` (cambiar película o base no revela de nuevo), helpers de orientación en `core/geometry.py`, estado con los avisos del análisis.
- Interfaz en `src/negconv/ui/` (`negconv-gui` o `python -m negconv.ui`):
  - Rollo: miniaturas del JPEG embebido al instante; al terminar el análisis se cambian por el positivo recortado. Etiqueta "Revisar N°", selección con borde ámbar, filtros con aviso y "Empezar revisión", panel de película / orientación / base (muestra, RGB, elegir a mano, volver a la detectada), avisos del análisis, barra de estado.
  - Visor: foto enderezada con recuadro punteado, tercios y exterior oscurecido; esquinas (3:2 fijo o libre), arrastre, deslizador ±5° en pasos de 0,1° (se ve al instante: la rotación la hace el pintor de Qt), márgenes en %, volver al automático, copiar al resto (con confirmación), Negativo/Positivo (tecla N), tira con puntos ámbar/verde, flechas para navegar, Enter para aprobar, Esc para salir.
  - Modo revisión: "Revisión de recorte · N de M", Anterior, "Aprobar y seguir" / "Aprobar y terminar". Fuera del modo revisión, una foto dudosa muestra la barra con "Aprobar".
  - Base manual: "Elegir zona" pasa a la vista del negativo; un clic toma la mediana de una zona chica y recalcula el rollo (sin revelar).
  - Exportar: diálogo con destino, formato, color, demosaico (Rápido por defecto) y metadatos; al confirmar, progreso por foto y cancelación. No es modal: el botón del encabezado muestra "Exportando N de M…" y vuelve a abrirlo.
- Tests: `tests/test_session.py`, `tests/test_cropmath.py`, `tests/test_ui.py` (pytest-qt sin ventana; incluye un flujo completo con NEF reales).

## Tiempos medidos (i7-12700F, rollo B/N de 33 fotos)
- Miniaturas del JPEG embebido: 0,2–0,5 s para todo el rollo.
- Primera apertura (sin caché): revelado 10,6 s + análisis 3,6 s; positivos en la grilla a los 14,7 s.
- Reabrir (con caché): 2,5 s hasta los positivos.
- Cambiar película: solo recalcula estadísticas (los recortes se reutilizan).

## Pendiente para la fase 4
- Empaquetado con PyInstaller (`multiprocessing.freeze_support` ya está en `ui/launch.py`; incluir `ui/fonts`).
