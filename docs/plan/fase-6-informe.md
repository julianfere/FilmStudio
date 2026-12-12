# Fase 6: informe de la prueba de conexión con la D3400

Fecha: 2026-12-12. Cámara: Nikon D3400, firmware V1.12, USB directo a la PC, dial en M, calidad RAW, tarjeta de 128 GB.
Windows 11 (MTP class driver 10.0.26100). Herramienta: `tools/camera_probe/` (`probe.py wpd`).

## Resultado: WPD alcanza

Las seis operaciones funcionan con el driver que Windows ya usa para la cámara (WPD), mandando comandos PTP
directos a través de él. No hace falta gphoto2, WSL/usbipd, Zadig ni digiCamControl: **no se probaron** porque no
hacen falta, y ninguno se instaló. La única dependencia nueva es `comtypes` (extra `camera` en `pyproject.toml`).

| Operación | Resultado | Tiempo | Detalle |
|---|---|---|---|
| Detectar | funciona | 0,01 s | Modelo, firmware y serie por `GetDeviceInfo`. Anuncia 50 operaciones, entre ellas las de disparo, Live View y propiedades. |
| Listar la configuración | funciona | 0,1 s | 58 propiedades (22 estándar + 36 de Nikon por `GetVendorPropCodes`), 34 escribibles. |
| Cambiar un parámetro | funciona | 0,5 s | ISO 100 → 200 → 100, leído de vuelta. |
| Disparar | con límites | ~1,0 s | Solo a la tarjeta (ver abajo). Archivo en la lista a los ~0,2 s, terminado de escribir a ~1,0 s (aviso `CaptureComplete`). |
| Bajar el NEF | funciona | ~0,8 s | 16 MB (NEF comprimido de 12 bits) a ~36 MB/s; rawpy lo abre (6016×4016). |
| Live View | funciona | — | 640×424 JPEG a 30 cuadros/s, 60 s sin cortes. Zoom por USB en 5 niveles (cuadros de 640×480). |

Disparo + descarga: **~2 s** por toma, sin contar el análisis de foco.

## Límites encontrados

- **No hay disparo directo a la PC.** La D3400 acepta `InitiateCaptureRecInSdram` (0x90C0), que en otras Nikon
  deja la toma en la memoria de la cámara para bajarla sin tarjeta, pero no genera ningún archivo, con el destino
  (0xD10B) en tarjeta, PC o ambos. Además, repetirlo deja la cámara trabada (`StoreFull` al disparar aunque la
  tarjeta esté vacía, `DeviceBusy` en el Live View) hasta apagarla y prenderla. **No usarlo.**
  Consecuencia: hace falta la tarjeta puesta y cada toma queda también en ella (se puede borrar por PTP después
  de bajarla, si se quiere: `DeleteObject` está anunciada, no se probó).
- **El archivo aparece en la lista antes de estar escrito.** Si se lo pide en ese momento, la conexión WPD se traba
  (0x8007001F y después 0x800700AA en todo) hasta cerrarla y abrirla de nuevo; la cámara en sí sigue bien. Hay que
  esperar `CaptureComplete` (por `Nikon CheckEvent`, consultado seguido). Una vez, en una corrida anterior, el aviso
  no llegó: margen de 3 s como respaldo y reabrir la conexión si una lectura falla.
- **El disparo PTP estándar (0x100E) también funciona**, pero no avisa: hay que buscar el archivo en la lista.
  Se usa `InitiateCaptureRecInMedia` (0x9207), que sí avisa.
- **El Live View repite el último cuadro** si se lo pide más rápido de lo que lo genera (13.790 pedidos → 1.798
  cuadros distintos en 60 s). Hay que descartar repetidos.
- **Diafragma y modo de exposición son de solo lectura**: el lente es manual (f = 0) y el modo lo fija el dial.
  Tiempo, ISO, calidad, balance de blancos, compensación y zoom del Live View sí se cambian.
- **Corte del Live View por tiempo**: en 60 s no se cortó; no se probó más tiempo. La fase 7 tiene que detectar el
  corte (respuesta `NotLiveView`, 0xA00B) y rearrancarlo.
- **Una sola app a la vez**: mientras Negconv tiene la cámara abierta, otra app que la abra (Fotos, importación de
  Windows) puede trabar los comandos.

## Pendiente para la fase 7 (necesita la cámara apuntando a un negativo)

En esta prueba la cámara no estaba sobre el portanegativos (los cuadros de Live View muestran el cuarto,
desenfocado), así que no se pudo evaluar el foco en el Live View. Antes de diseñar el indicador de pico hay que:
1. Medir cuánto recorta cada nivel de zoom (0xD1A3, 0–5). Si el nivel 5 se acerca a 1 px de sensor por px de
   Live View, **la métrica de perforaciones podría servir en vivo** (5 y 9 px del sensor serían ~5 y ~9 px del
   Live View), en vez de una nitidez relativa. Sin zoom no sirve (640 px para 6000: ~9 veces más chico).
2. Ver si con zoom se puede elegir la zona (para centrarla en una perforación); no se buscó la propiedad.
3. Probar el Live View más de 60 s y qué pasa al disparar con el Live View prendido.

## Recomendación para la fase 7

- Implementación de `core/camera/` sobre **WPD + PTP directo** (lo de `tools/camera_probe/wpd.py` y `ptp.py`,
  pasado al núcleo y sin Qt), con un hilo dueño de la conexión.
- Disparo: `0x9207` → esperar `CaptureComplete` → `GetObject` → escribir el NEF en la carpeta del rollo con el
  próximo nombre libre → análisis de foco. Opcional: borrar la toma de la tarjeta.
- No usar `0x90C0`. Reabrir la conexión ante 0x8007001F / 0x800700AA.
- Requisitos para el usuario: tarjeta puesta, dial en M, calidad RAW, ninguna otra app con la cámara abierta.

## Efectos de la prueba

- Quedaron 10 tomas de prueba en la tarjeta (`_DSC7735`–`_DSC7744`) y copias de algunas en
  `tools/camera_probe/resultados/` (en `.gitignore`).
- ISO y destino de la toma quedaron como estaban (100 y tarjeta).
