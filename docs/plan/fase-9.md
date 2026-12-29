# Fase 9: lente nuevo (50 mm f/1.8G + tubos 12 + 20 mm)

**Estado: aprobado el 2026-12-29. 9a y 9b hechas (9b solo en B/N). 9c y 9d hechas, falta validarlas con la cámara y un rollo real. Montaje: 0,625–0,64×.**

Cambia el foco (ya no hay perforaciones enteras), el recorte (márgenes mínimos), **la base del film** (no estaba en
el pedido, pero se rompe por lo mismo) y lo que la cámara permite por USB (diafragma y foco).

## Lo que ya se midió
Con las seis tomas de hoy en `Desktop\neg` (8532, 8533, 8535–8538), solo leídas.

**Magnificación** (paso entre perforaciones, 4,75 mm):

| Toma | Magnif. | Campo | Margen por lado, cuadro centrado |
|---|---|---|---|
| 8535, 8536 | 0,61× | 38,5 × 25,7 mm | 1,2 / 0,8 mm |
| 8537 | 0,61× | 38,8 × 25,9 mm | 1,4 / 0,9 mm |
| 8538 | **0,64×** | 36,5 × 24,3 mm | **0,25 / 0,15 mm** |

La 8538 es la única con la geometría descrita en el pedido. Entre los bordes internos de las dos filas de
perforaciones hay ~25,4 mm: a 0,64× no entran con el film centrado; a 0,61× asoma apenas el borde interno.

**Recorte a 0,64×.** Se probó la 8538 y 9 recortes simulados de las 8535–8537 llevados a ese campo:
- La detección libre se equivoca por más de 1 mm **sin marcar la foto como dudosa** en la 8538 y en 3 de las 9
  simulaciones: toma líneas de la escena como bordes. De esas detecciones "seguras" sale el tamaño del rollo.
- Con el tamaño fijado en 36 × 24 mm se acerca más, pero 9 de 10 quedan dudosas: habría que revisar casi todo.
- Dos causas en `core/frame.py`: `_best_pair` no busca bordes en el 1 % exterior (0,36 mm a lo ancho, 0,24 mm a lo
  alto: más que el margen), y el ángulo se estima ignorando el 6 % exterior, o sea, solo con la escena.
- Límite físico: 0,5° de inclinación consumen 0,16 mm en cada esquina, todo el margen vertical. Con más, el cuadro
  sale cortado en la toma y ningún algoritmo lo recupera.

**Lo fijo es la cámara respecto del portanegativos, no el film adentro.** Entre la 8535 y la 8536 el cuadro se corrió
~1,4 mm a lo largo de la tira, y los recortes manuales de las tres fotos tienen ángulos de −0,9°, 1,7° y 0°. Un
rectángulo totalmente fijo por rollo no alcanza.

**Base.** `estimate_backlight` supone que lo más claro del borde es la luz directa de las perforaciones. Sin ellas,
descarta como luz directa la zona más clara del film. En `neg` la base automática dio 0,016–0,017 (rojo) y la elegida a
mano, 0,026; en la 8538 sola no encuentra ninguna. Además, los bloques de análisis miden 0,36 mm: más que el margen.

**Exposición.** Las tomas a 1/250 s, ISO 200, f/8 usan muy poco del rango: el verde crudo llega a ~4–6 % de la escala
en el percentil 99,9. Hay lugar para ~4 pasos más (alrededor de 1/15 s a ISO 200). Importa para la calidad en general
y para el grano, que así queda tapado por el ruido del sensor.

**Foco.** La 8537, que mostraba perforaciones enteras, da 9,1 px (fuera de foco): 9,6 / 10,1 px en el medio y ~13 /
12,5 px en las puntas. Los dos sentidos son casi iguales, sin el astigmatismo del 35 mm. La banda del grano
(15–30 c/mm) da 1,15–1,28 veces el piso, casi lo mismo que en `samples/`; con ese foco y esa exposición **no valida ni
descarta** la métrica.

**USB.** La D3400 ya anuncia `AfDrive` (0x90C1) y `MfDrive` (0x9204) en los resultados de la fase 6. Falta ver si
funcionan: con el 35 mm manual no había qué mover.

## Decisión de montaje: ~0,625× (corregida después de 9a)
Se había elegido ~0,61×, pero la 9a mostró que ese es el mínimo que el lente puede enfocar con estos tubos: el foco cae
en el tope de infinito, sin recorrido para el otro lado.

| Magnif. | Margen ancho / alto por lado | Foco desde el tope de infinito (estimado) |
|---|---|---|
| 0,61× | 1,2 / 0,8 mm | ~0 unidades: no sirve |
| **0,625×** | **0,8 / 0,5 mm** | **~600 unidades (~1,2 mm)** |
| 0,64× | 0,3 / 0,2 mm | ~1000 unidades (medido: 800–1200) |

La serie de foco necesita ~360 unidades para cada lado. Con 0,625× alcanza, y el margen vertical tolera ~1° de inclinación
con el cuadro bien centrado.

## 9a. Prueba USB: autofoco y foco manual (va primero)
Solo `tools/camera_probe/`, con el mismo formato de resultados. Va primero porque, si `MfDrive` anda, la serie de foco
se saca sola y con pasos parejos.
1. Con el lente en M/A, leer qué propiedades cambian respecto de la fase 6: diafragma (0x5007) y modo de enfoque
   (0x500A), y si ahora se pueden escribir.
2. `AfDrive` con y sin Live View; esperar `DeviceReady`; anotar `OutOfFocus` (0xA002) y tiempos. Repetir 5 veces.
3. `MfDrive` con Live View: sentido, tamaño del paso, fin de recorrido (0xA00C) y juego al invertir el sentido.
4. Confirmar que disparar con 0x9207 no reenfoca y que el foco queda quieto al cortar el Live View.

Herramienta: `tools/camera_probe/focus_drive.py` **Hecha:** autofoco, foco manual y diafragma andan;
el disparo reenfoca salvo que el Live View esté prendido.

**Listo cuando** cada operación dice funciona / no funciona / con límites. Se agrega a `fase-6-informe.md`.

## 9b. Serie de foco y elección de la métrica (experimento)
**Tomas:** el mismo negativo, 7 pasos, f/8, bien expuesto, sin mover el film. Una serie B/N y una color.
- Con `MfDrive`: pasos de ~120 unidades, disparando con el Live View prendido para que no reenfoque.
- Paso de ~0,25 mm de distancia, de −0,75 a +0,75 mm. Según la cuenta geométrica, cada paso suma ~2 px de desenfoque
  a f/8, contra ~2 px de difracción: pasos más chicos no se distinguirían.
- Dos tomas por paso, para conocer la repetibilidad, y siempre llegando desde el mismo lado.
- **Referencia independiente:** una serie extra con el film corrido hacia un costado, para que entre una fila entera de
  perforaciones. Ahí la métrica actual sigue valiendo y dice dónde está el foco de verdad.
- Si 9a permite el autofoco: 5 tomas con AF, para ver si cae en el máximo de la serie.

**Métricas**, sobre el verde crudo y en las mismas zonas del film (centro y 4 esquinas; se compensa el cambio de
magnificación entre pasos):
- A: energía del grano por FFT (`tools/grain_fft.py`, con la magnificación nueva).
- B: energía de gradiente normalizada por la señal, con el ruido del sensor descontado.

**Se acepta una métrica si** tiene un solo máximo, a no más de un paso del de las perforaciones, y a dos pasos la caída
supera 3 veces la diferencia entre tomas repetidas; en B/N y en color. Si pasan las dos, queda la más simple (B).

**Segunda pregunta, aparte:** ¿sirve para comparar fotos distintas? La nitidez relativa solo compara tomas del mismo
negativo. El grano podría ser comparable dentro de un rollo; se prueba con ~8 cuadros enfocados y 3 desenfocados.

**Herramienta:** `tools/focus_series.py` (`mount`, `shoot`, `measure`), probada con datos simulados. **Pendiente: las
tomas.** Al 2026-12-29 la cámara estaba a 0,58×, con el lente en el tope de infinito: no enfoca.

**Pilotos del 2026-12-29** (B/N, a ~0,67×, sin perforaciones a la vista; no alcanzan para elegir):
- A 1/160 s, las métricas A y B dan un máximo claro y repetible en 5 de 6 zonas, a menos de un paso entre sí. El del
  centro quedó en la punta del rango (+3): falta ampliarlo.
- El centro y las esquinas enfocan en lugares distintos, por 1 a 3 pasos o más: curvatura de campo o film combado, y
  arriba distinto de abajo. El foco hay que juzgarlo por zona.
- A 1/5–1/40 s la vibración al disparar borra detalle; a 1/160 s, no. Usar 1/160 s o menos y subir ISO o luz.
- El autofoco a veces responde OK lejos del máximo, y a veces falla: hay que verificarlo con un barrido.
- Se cortó con la batería al 5 %. La serie B/N con perforaciones está abajo.

**Serie B/N del 2026-12-29** (0,64×, 1/160 s, ISO 1600, f/8; 10 pasos × 2 tomas; `resultados/serie-bn`):

| | A: grano | B: gradiente |
|---|---|---|
| Zonas que cumplen (máximo único, adentro del rango, caída ≥ 3× el ruido) | **7 de 7** | 6 de 7 |
| Mejor paso donde están las perforaciones (medido en ellas: −3,1) | −3,8 | −3,6 |
| Caída a 2 pasos en el centro | 68 % | 65 % |

- La comparación directa con la zona vecina (centrada en el 85 % de la altura) daba 1,2 pasos: no cumplía. No es el mismo
  lugar que las perforaciones (98 %), así que se ajustó una superficie de foco con todos los recortes y se la evaluó ahí:
  0,5–0,6 pasos, cumple. Este ajuste se agregó después de ver el dato.
- Las perforaciones bajan a 4,3 px en su mejor paso ("bien"), y a 8,1 px con el foco puesto en el centro.
- **El plano de foco no es parejo:** contra el centro, las esquinas enfocan 3 a 6 pasos antes (~0,7–1,4 mm estimados): curvatura (del lente
  o del film) más una inclinación de ~2 pasos entre arriba y abajo. Ningún foco deja todo el cuadro en su máximo.

**Cierre de la 9b (2026-12-29).** Se elige **A (grano)**, validada **solo en B/N**, con una serie de un negativo.
- **Color: sin validar.** La serie se salteó a pedido. El color no tiene grano de plata sino nubes de colorante, y puede
  dar otra cosa. En la app se avisa "sin validar en color"; si falla, la alternativa es B.
- **Entre fotos distintas: sin probar.** Hasta probarlo, la métrica solo compara tomas del mismo negativo, y el filtro
  "Revisar foco" dice "sin medir" en los rollos sin perforaciones.
- Un negativo color pide mucha más exposición: a 1/160 s y f/8 hizo falta ISO 6400. Conviene más luz.

**Se frena acá** con un informe y la elección de la métrica.

## 9c. Recorte y base (no depende de 9b)
**Recorte** en `core/frame.py`:
1. Calibración por rollo: magnificación, tamaño del cuadro, altura y ángulo típicos, con su dispersión. Sale de las fotos
   con bordes claros o de una que se ajusta a mano ("usar como referencia del rollo").
2. Por foto, buscar cada borde por separado cerca de lo calibrado, incluido el 1 % exterior. Con el tamaño conocido,
   un borde visible ubica al opuesto. El ángulo sale de los bordes del cuadro, no de la escena.
3. **Plan B:** sin bordes en un eje, usar lo calibrado. A lo largo de la tira no hay posición fija: sin bordes
   izquierdo ni derecho se centra y queda "para revisar".
4. Un cuadro cortado en la toma se avisa como tal ("falta film a la derecha: conviene repetir la toma").
5. El camino actual queda para los rollos con márgenes amplios.

**Base** en `core/base.py` y `core/roll.py`:
1. No suponer luz directa si no se ven perforaciones.
2. Medir la base en la franja entre el cuadro y el portanegativos, a más resolución que la actual.
3. **Plan B:** una toma de referencia del rollo con film sin exponer (la punta o el espacio entre fotos), corregida por
   exposición. Por consola ya existe algo así (`--base-rect`); se suma como acción en Captura.
4. Si la base no es confiable, avisar en vez de elegir una más oscura.

**Listo cuando**, en un rollo real de al menos 10 fotos con el setup elegido: bordes a ≤ 0,2 mm del recorte manual,
ningún error de más de 0,5 mm sin marcar, base a ≤ 5 % de la elegida a mano, y `samples/` sin cambios.

### Resultado de 9c (2026-12-29)
Código: `core/tight.py` (bordes, tamaño y base en el margen), `core/base_shot.py` (toma de base), enganche en `core/roll.py`
y botón "Usar como base del film" en Captura. El camino nuevo se usa solo si la magnificación (paso entre perforaciones,
aunque estén cortadas) es ≥ 0,575×, o si no se ve ninguna perforación.

- **Borde del cuadro** = del lado de afuera hay film sin exponer: lo más claro del film y parejo a todo lo largo. Un
  borde más oscuro que el mismo lado en el resto del rollo se descarta.
- **Base** = promedio de los lados con film limpio, entre 0,15 y 0,4 mm del cuadro.
- **Cambio respecto del plan:** no se calibra con una foto ajustada a mano ("usar como referencia del rollo"). El tamaño
  y la altura salen de los bordes vistos en el rollo.

| Prueba | Resultado |
|---|---|
| `samples/` (52 fotos, 3 rollos) | recortes y bases idénticos a los de antes |
| 8535 y 8536 movidas, giradas ±0,8° y escaladas: 24 por magnificación | ningún error > 0,5 mm ni giro > 0,3° sin marcar |
| ídem, las no dudosas a 0,615–0,625× | hasta 0,09 mm en alto y 0,22 mm en ancho |
| ídem, marcadas para revisar | 14 de 24 a 0,615–0,625×; 19 a 0,635×; las 24 a 0,645× |
| `samples/` simulado a 0,63× (solo alto; los costados los tapa el portanegativos) | mediana 0,14–0,34 mm |

Las simulaciones incluyen a propósito corrimientos que cortan el cuadro (hasta 0,5 mm más que el margen). A 0,645× no
queda margen a la vista: **conviene 0,625×**.

**Luz despareja.** En la 8535 y la 8536 el film limpio cambia 0,18 y 0,36 EV de un lado a otro (más claro abajo). Por
eso la base elegida a mano (lado izquierdo, el más oscuro) da ~20 % menos que la automática (promedio). Se avisa desde
0,25 EV.

**Sin validar (sin batería y sin rollo):** un rollo real de ≥ 10 fotos contra recortes manuales, color, y una toma de base
verdadera (probada con datos sintéticos y con la cámara simulada).

## 9d. Foco en la app (después de elegir la métrica)
- `core/focus.py`: con perforaciones enteras, el método 3 y sus umbrales de 5 / 9 px, igual que hoy. Sin ellas, método
  nuevo, sin veredicto absoluto.
- Captura: modo **Serie de foco**. Cada toma suma un punto a la curva por zona; muestra el máximo y cuánto falta. El
  centro y las esquinas por separado indican si el plano está inclinado.
- Si `MfDrive` anda, la serie corre sola y vuelve al máximo. Si no, se mueve el anillo a mano y la app guía.
- `AfDrive` anda y cae en el máximo: botón "Autofoco", verificando la nitidez (responde OK aunque no enfoque).
- Disparar con el Live View prendido, o el lente en M/A reenfoca en cada toma.
- Filtro "Revisar foco": "sin medir" con el método nuevo (no se probó entre fotos distintas).
- Aviso si el tiempo es más lento que 1/160 s: la vibración al disparar borra detalle.
- Después del autofoco, barrido corto para confirmar el máximo.
- Subir `CACHE_VERSION`. `EXPORT_VERSION` no cambia.
- Textos que hablan de perforaciones (visor, Captura, CLI), `docs/scope.md` y `CLAUDE.md`.

### Resultado de 9d (2026-12-29, solo con la cámara simulada)
Código: `core/grain.py` (grano por zona, comparación, análisis de la serie), `core/camera/focusing.py` (autofoco
confirmado, serie), órdenes de foco en `nikon.py`, y botones "Autofoco" y "Serie de foco" en Captura.

- **Autofoco:** elige la zona con más detalle, enfoca y confirma el máximo con un barrido. Si no lo encuentra, avisa.
- **Serie:** autofoco y hasta 10 tomas (pasos −5 a +4, una por paso). Muestra las curvas del centro y las esquinas, dice
  si la cámara no está paralela y deja el lente en el foco que mejor reparte. Las tomas se borran al medirlas.
- **Toma suelta sin perforaciones a la vista:** se compara el grano con las otras tomas del mismo negativo y encuadre.
- **Disparo:** siempre con el Live View prendido, así no reenfoca. Si la cámara no lo permite, dispara igual y avisa.
- **Perforaciones apenas asomadas** (menos de 0,6 de alto/ancho): sin veredicto. Miden bien su propio borde, pero no el
  cuadro: la 8618 daba "aceptable" (6 px) con el centro a 5 pasos del foco. En `samples/` no cambia ninguna foto.
- **Diafragma** en la pantalla (se cambia por USB) y aviso si el tiempo es más lento que 1/160 s.
- **Cambio respecto del plan:** no hay modo guiado con el anillo a mano; la serie necesita una cámara que mueva el foco.

Con la serie B/N real, una sola toma por paso da el máximo de cada zona a ≤ 0,4 pasos del medido en 9b con dos. El foco
recomendado dio −1,15 y −1,78 con cada mitad de las tomas: ~0,6 pasos de repetibilidad.

**Sin validar:** todo el movimiento del lente desde la app (las órdenes son las que se probaron en 9a y 9b, pero el código
es nuevo), los tiempos reales, la elección de zona sobre el Live View, el color y el .exe.

## Orden
9a → 9b → **informe y validación** → 9d. 9c puede ir en paralelo a 9b, cuando haya tomas con la distancia definitiva.

## Qué necesito de vos
1. Llevar el montaje a ~0,625×.
2. Para 9a: cámara conectada, dial en M, lente en M/A, RAW, tarjeta puesta y un negativo iluminado.
3. Para 9b: un negativo B/N y uno color con textura en todo el cuadro. Si `MfDrive` no anda, girar el anillo a mano.
4. Para 9c: un rollo o tira de al menos 10 fotos, más una toma de film sin exponer.
5. Subir la exposición antes de sacar las series.

## Fuera de alcance
- Volver a medir el foco en el Live View: solo si la serie con NEF resulta lenta. La causa anterior, mover la cámara,
  ya no está, pero no hace falta para esto.
- Comparar diafragmas (f/5,6 contra f/8). Conviene hacerlo después, con la métrica ya elegida.
