# Fase 6: prueba de conexión con la D3400 en Windows

Prueba aislada del resto de la app: no toca `src/`. Objetivo: saber qué se puede hacer con la D3400 por USB desde Windows, con qué opción y con qué límites, antes de diseñar la captura (fase 7).

## Operaciones a probar (con cada opción)
1. Detectar la cámara (modelo, número de serie, versión de firmware).
2. Listar la configuración: qué parámetros hay y cuáles se pueden escribir (ISO, tiempo, diafragma, calidad de imagen, destino de la toma: tarjeta o PC).
3. Cambiar un parámetro (ISO o tiempo) y leerlo de vuelta.
4. Disparar.
5. Bajar el NEF a una carpeta (directo a la PC sin pasar por la tarjeta, si se puede).
6. Obtener un frame de Live View: tamaño, formato, frecuencia, si se corta por timeout y cada cuánto. Si se puede, zoom del Live View por USB.

Por cada operación: funciona / no funciona / funciona con límites, tiempo medido y error exacto si falla.

## Opciones, en este orden
1. **WPD** (driver de Windows, nada que instalar). Detectar, listar y bajar archivos es lo estándar. Para disparar y para el Live View hay que mandar comandos PTP propios de Nikon por WPD (comando MTP extendido). Si anda, es lo más limpio para el .exe.
2. **libusb + PTP en Python.** Necesita reemplazar el driver de la cámara por WinUSB con Zadig: mientras tanto Windows no la ve como cámara. Se puede volver atrás desde el Administrador de dispositivos.
3. **gphoto2 vía WSL2 + usbipd-win.** La implementación de PTP más completa, pero complica la distribución (pide WSL y pasar el USB a mano).
4. **digiCamControl** (Windows, con control remoto), como referencia de lo que la cámara permite.

No se da por hecho que la D3400 permita disparar ni dar Live View por USB: Nikon no la soporta oficialmente para tethering. Es lo primero que se confirma.

## Reglas
- Scripts en `tools/camera_probe/`, uno por opción, con la misma salida (tabla de operaciones).
- Antes de cualquier cambio en el sistema (instalar WSL o usbipd, cambiar el driver con Zadig, instalar digiCamControl) se pide permiso, uno por uno, y se anota cómo volver atrás.
- Cámara en modo M, conectada directo a la PC, sin hubs.

## Entregable
`docs/plan/fase-6-informe.md`: tabla opción × operación, tiempos, limitaciones, y una recomendación de qué implementación usar en la fase 7 (y si alguna parte del alcance de captura no es posible). **Al terminar se frena y se espera validación.**
