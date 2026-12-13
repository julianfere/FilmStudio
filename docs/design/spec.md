# Negconv — especificación de interfaz

Dec 8, 2026 · @Julian

## Resumen

Negconv es una app de escritorio para Windows que convierte escaneos de negativos (NEF de la Nikon D3400) en positivos neutros, recorta y endereza cada frame y exporta PNG de 16 bits para editar en Lightroom Classic (o JPG para ver). La interfaz tiene tres pantallas: **Rollo**, **Visor** y **Exportar**.

- La app no edita la imagen: exposición, contraste y color se ajustan después en Lightroom.
- Las decisiones de conversión (tipo de película, orientación, base del film) se toman una vez por rollo, no por foto.
- El trabajo manual se concentra en las fotos con recorte dudoso, que se revisan una por una.

## Pantalla 1: Rollo

Es la pantalla de entrada: muestra todas las fotos de la carpeta del rollo y reúne las decisiones que valen para el rollo entero.

### Encabezado

- Logo y nombre **Negconv**.
- Ruta de la carpeta abierta, en fuente monoespaciada (ejemplo: `D:\Fotos\Analogico\2026-11 Portra 400 · Rollo 07`).
- Botón **Abrir carpeta**.
- Botón principal **Exportar N fotos**, donde N es la cantidad seleccionada. Lleva a la pantalla Exportar.

### Panel lateral del rollo

| Sección | Contenido |
| --- | --- |
| Tipo de película | Tres opciones excluyentes con ejemplos: **Color C-41** (Portra, Gold, Superia), **Cine ECN-2** (Vision3, CineStill), **Blanco y negro** (HP5, Tri-X, Fomapan). |
| Orientación del rollo | Botones **Rotar 90°** y **Espejar**, aplicados a todas las fotos. |
| Base del film | Muestra de color y valores RGB de la base detectada, con la leyenda "Detectada automáticamente". Botón **Elegir zona manualmente** como plan B. |
| Pie del panel | Aviso fijo: la normalización se calcula sobre todo el rollo y el color se ajusta después en Lightroom. |

### Barra de filtros y selección

- Filtros tipo píldora: **Todas (36)**, **Seleccionadas** y **Revisar recorte (3)**.
- Contador "N de 36 seleccionadas" y acciones rápidas **Todas** / **Ninguna**.
- Con el filtro Revisar recorte activo aparece un aviso: "En estas 3 fotos el recorte automático no está seguro", con el botón **Empezar revisión**, que abre el Visor en modo revisión.

### Grilla de miniaturas

- Miniaturas en proporción 3:2, columnas que se adaptan al ancho (mínimo 150 px).
- Clic en la miniatura: la agrega o la saca del lote. Seleccionada lleva borde ámbar y una tilde; sin seleccionar queda atenuada.
- Las fotos con recorte dudoso muestran la etiqueta **Revisar** con el ángulo detectado (por ejemplo, "Revisar 2.4°").
- Debajo de cada miniatura van el nombre del archivo y el número de frame; clic en el nombre abre el Visor.
- Los colores de las miniaturas cambian según el tipo de película (máscara naranja para C-41 y ECN-2, gris para blanco y negro).

### Barra de estado

Indica cuántas vistas previas hay en caché ("36/36"), el resultado de la detección de recorte ("33 ok · 3 para revisar") y una ayuda: hacer clic en el nombre abre el visor.

## Pantalla 2: Visor

El Visor muestra una foto en grande y es donde se corrige a mano el recorte y el ángulo. En el diseño abre en modo revisión, recorriendo las fotos marcadas como dudosas.

### Encabezado

- Botón **Rollo** para volver a la grilla.
- Nombre del archivo y posición en el rollo (por ejemplo, "DSC\_4408.NEF · 08 de 36").
- Selector **Negativo / Positivo** para ver la foto antes o después de la conversión.

### Barra de revisión

- Título "Revisión de recorte · N de 3" y la instrucción: arrastrar las esquinas o el recuadro, y corregir el ángulo si hace falta.
- **Anterior**: vuelve a la foto dudosa previa.
- **Aprobar y seguir**: marca la foto como aprobada y pasa a la siguiente. En la última foto el botón dice **Aprobar y terminar**.

### Área de recorte

- La foto se muestra rotada según la inclinación que queda sin corregir.
- El recorte es un recuadro con borde ámbar punteado, guía de tercios y el área de afuera oscurecida.
- Las cuatro esquinas son manijas que se arrastran para cambiar el tamaño. Arrastrar el interior del recuadro lo mueve sin cambiar su tamaño.
- Con proporción 3:2, el recuadro mantiene esa forma mientras se arrastra una esquina.

### Panel de recorte y enderezado

| Control | Comportamiento |
| --- | --- |
| Inclinación detectada | Aviso con el ángulo que detectó la app (por ejemplo, 2.4°). |
| Corrección de ángulo | Deslizador de −5° a +5° en pasos de 0.1°, con el valor visible. |
| Proporción | Opciones **3:2** (por defecto) y **Libre**. |
| Bordes del recorte | Lectura de los cuatro márgenes en porcentaje: superior, derecho, inferior, izquierdo. |
| Volver al recorte automático | Descarta los ajustes manuales de esa foto. |
| Copiar recorte al resto del rollo | Aplica el recorte de esta foto a las demás. |

### Base del film

Texto de ayuda ("si la conversión sale rara, marcá una zona sin imagen del borde") y botón **Elegir zona en esta foto**.

### Tira del rollo

- Fila de miniaturas debajo de la foto, con la actual resaltada.
- Un punto ámbar marca las fotos que falta revisar; uno verde, las aprobadas.
- El pie del panel recuerda ese código de colores y que la vista previa es de media resolución y lineal.

## Pantalla 3: Exportar

Exportar es un diálogo centrado con dos estados: primero la configuración y, al confirmar, el progreso. El título indica cuántas fotos se exportan ("Exportar 24 fotos") y debajo resume el rollo: "Rollo 07 · Color C-41 · recorte y orientación aplicados".

### Configuración

| Campo | Valor en el diseño |
| --- | --- |
| Destino | Subcarpeta `convertidos\` dentro de la carpeta del rollo. |
| Formato | A elegir: PNG 16 bits (ProPhoto, sin pérdida, para editar) o JPG 8 bits (sRGB, para ver). Se guarda por rollo. |
| Color | PNG: ProPhoto RGB (gris en B/N) con perfil ICC. JPG: sRGB con perfil ICC. |
| Demosaico | **Rápido** (para lotes grandes, por defecto) o **Calidad** (más lento, más detalle). |
| Metadatos | Casilla "Copiar fecha y datos de cámara desde el NEF", marcada por defecto. |

Acciones: **Cancelar** vuelve al Rollo; **Exportar** inicia el proceso.

### Progreso

- Encabezado "Procesando N de 24" y la cantidad de procesos en paralelo.
- Barra de progreso.
- Lista de archivos con su estado: **listo**, **revelando**, **invirtiendo** o **en cola**.
- Aviso de que se puede seguir revisando otras fotos mientras exporta.
- Botón **Cancelar exportación**.

## Pantalla 4: Captura

Captura `4 · Captura.png` (fase 7). Maqueta: artifact "Negconv · Pantalla Captura". El foco se ajusta mirando por el visor; esta pantalla dispara desde la PC y dice cómo quedó cada toma.

- **Encabezado:** botón **Rollo**, título, carpeta donde van las tomas y estado de la cámara (modelo y USB, "Buscando la cámara…" o "Sin cámara").
- **Barra:** selector **Última toma / Live View (encuadre)**, nombre de la toma y cuánto tardó en bajar, y la referencia de los valores (horiz · vert, px del sensor; bien ≤ 5, aceptable ≤ 9).
- **Centro:** la última toma (negativo, JPEG embebido) con las seis zonas de las perforaciones marcadas: recuadro y valores en verde (bien), ámbar (aceptable) o rojo (fuera de foco). Con el Live View prendido, la imagen en vivo (solo para encuadrar).
- **Panel derecho:** parámetros de la cámara en desplegables (los que la cámara deja cambiar; el modo se cambia en el dial y queda deshabilitado), botón **Disparar y medir foco** (tecla Espacio), casilla "Borrar de la tarjeta después de bajarla" y el resultado: veredicto con el foco del centro, tabla por zonas, diagnóstico y **Descartar** / **Dejarla en el rollo**.
- **Tira:** las tomas de la sesión con su foco y si quedaron en el rollo, se descartaron o falta decidir.
- **Sin cámara o sin carpeta:** mensaje centrado ("Conectá la cámara por USB…" o "Elegí dónde guardar las tomas") y un botón; el resto de la app sigue funcionando.

## Navegación, estado y sistema visual

### Navegación

| Desde | Acción | Hacia |
| --- | --- | --- |
| Rollo | Clic en el nombre de una foto | Visor |
| Rollo | Empezar revisión (filtro Revisar recorte) | Visor en modo revisión |
| Rollo | Exportar N fotos | Exportar |
| Visor | Botón Rollo | Rollo |
| Rollo | Captura | Captura |
| Captura | Botón Rollo | Rollo |
| Exportar | Cancelar | Rollo |

### Estado que la app tiene que recordar por rollo

Todo esto se guarda en el JSON del rollo para poder retomar y reexportar:

- Tipo de película, orientación (rotación y espejado) y base del film, detectada o elegida a mano.
- Fotos seleccionadas para el lote.
- Recorte y ángulo de cada foto, indicando si son automáticos o manuales.
- Fotos con recorte dudoso y cuáles ya se aprobaron.

### Sistema visual

La interfaz es oscura y de gris neutro, sin tinte, para no influir en cómo se percibe el color de las fotos. Un solo color de acento, ámbar, marca la acción principal, la selección y el recorte.

| Uso | Color |
| --- | --- |
| Fondo de la app | `#18181A` |
| Fondo del área de foto y del diálogo | `#121214` |
| Paneles y barras | `#1F1F22` |
| Controles | `#26262A` |
| Bordes | `#303034` / `#3A3A40` |
| Texto principal | `#E6E6E8` |
| Texto secundario | `#A6A6AE` |
| Acento (acción principal, selección, recorte) | `#E5A443` |
| Acento claro (texto sobre fondos de aviso) | `#F2C27A` |
| Fondo de aviso / opción activa | `#2C2620` |
| Estado aprobado / listo | `#8FC79A` |

- Tipografía: Inter para la interfaz (13 px de base; títulos de sección de 11 px en mayúsculas). JetBrains Mono para rutas, nombres de archivo y valores numéricos.
- Íconos de trazo simple, sin emojis.
- Botones de al menos 40 px de alto (44 px en las opciones del panel).
