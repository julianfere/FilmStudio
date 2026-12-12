# Fase 5: edición en Negconv (para no depender de Lightroom)

Cambio de alcance pedido el 2026-12-09: Negconv pasa de "convierte y no edita" a ser también el editor final. Se mantiene la idea central: la conversión del rollo es pareja y neutra; la edición va por encima, por foto.

## Alcance
- **Deshacer / rehacer** (Ctrl+Z, Ctrl+Shift+Z / Ctrl+Y) de todo lo que cambia el estado del rollo: recortes, aprobaciones, selección, orientación, película, base, gris, conversión y edición. Un arrastre de deslizador = un paso.
- **Controles de copia (como negadoctor)**, por rollo y con ajuste por foto que se suma:
  - Dmax (rango de densidad del negativo), negro del papel, grado del papel (contraste), brillo del papel (hombro), exposición de copia.
  - Balance de luces y de sombras: rojo ↔ cian y azul ↔ amarillo, con verde de referencia.
- **Módulos reimplementados de darktable** (escritos de cero a partir de lo que hacen, sin copiar código: darktable es GPL), por foto:
  - Exposición y color: exposición, temperatura y tinte.
  - Tono: contraste (curva sobre la luminancia, sin correr el tono), luces y sombras (ecualizador de tono con máscara suave que respeta los bordes).
  - Color: saturación, vibrance y virado de sombras y de luces (tono + intensidad).
  - Detalle: contraste local, enfoque, reducción de ruido de luminancia y de color.
- Copiar la edición de una foto a las seleccionadas, volver a cero por foto.
- Salida: PNG 16 bits y JPG, como hasta ahora.

## Diseño
- Lo que es función de cada canal (inversión, copia, exposición, temperatura/tinte) sigue en la LUT: no cuesta tiempo.
- Tono, color y detalle van en `core/edit.py`, sobre luz lineal ProPhoto en float32, después de la LUT. Los radios están en px de resolución completa y se escalan a la vista previa: coincide con la exportación.
- Estado: `state.print` (copia del rollo) y `frames[n]["edit"]` (edición de la foto, solo lo distinto de cero).
- Deshacer: la sesión guarda copias del estado antes de cada cambio (`RollSession.checkpoint/undo/redo`). Las anotaciones de exportación, el destino y el formato no se deshacen.

## Fuera de alcance (por ahora)
- Máscaras y pinceles locales, retoque (clonar/curar), corrección de lente, catálogo.

## Entregado (2026-12-09)
- Deshacer / rehacer en toda la interfaz, con aviso abajo ("Deshecho: recorte").
- Pantalla Rollo: sección "Copia del rollo" (exposición + los controles de negadoctor; en B/N se ocultan los de color). Elegir un gris vuelve a cero el balance de luces/sombras del rollo.
- Visor: pestañas Recorte y Revelado. Revelado muestra solo la foto recortada en positivo, con Exposición y color, Copia de esta foto, Tono, Color y Detalle; Restablecer y Copiar a las seleccionadas.
- Tiempos: vista previa ~0,9 s con todo activado; exportación +~3 s por foto de 24 MP con todo activado (sin edición, igual que antes).
- `EXPORT_VERSION = 4`: la edición entra en la huella, así "Saltear las que no cambiaron" reexporta lo editado.
