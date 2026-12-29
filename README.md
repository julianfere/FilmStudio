# Negconv

Conversor de negativos de 35 mm para Windows. Toma los NEF de una Nikon D3400, los pasa a positivo de forma neutra y pareja **por rollo**, recorta y endereza cada foto, y exporta PNG de 16 bits o JPG. También edita foto por foto y maneja la cámara por USB para digitalizar.

![Pantalla Rollo: grilla de fotos y copia del rollo](docs/img/rollo.jpg)

## Qué hace

- **Película:** color C-41, cine ECN-2 y blanco y negro.
- **Conversión por rollo:** la base del film y los puntos de negro y blanco se calculan una sola vez para todo el rollo, así las fotos quedan parejas entre sí.
- **Recorte automático:** encuentra el cuadro, lo endereza y marca las fotos en las que no está seguro para que las revises.
- **Edición:** copia del rollo (densidad, grado, negro y brillo del papel) y ajustes por foto, con deshacer y rehacer. El NEF original nunca se modifica.
- **Control de foco:** mide el foco del escaneo en el borde de las perforaciones y señala las fotos desenfocadas.
- **Captura por USB:** cambia los parámetros de la D3400, dispara y mide el foco de cada toma.

### Del negativo al positivo

| Negativo, con el recorte detectado | Positivo |
|---|---|
| ![Visor con el negativo](docs/img/visor-negativo.jpg) | ![Visor con el positivo](docs/img/visor-positivo.jpg) |

### Revelado por foto

Exposición, tono, color, contraste local, enfoque y ruido. Se suma a la conversión del rollo.

![Pestaña Revelado del visor](docs/img/revelado.jpg)

### Captura con la cámara

Autofoco confirmado y serie de foco: mide el grano de la película en varias tomas, avisa si la cámara no está paralela al film y deja el lente en el mejor punto.

![Pantalla Captura con el resultado de una serie de foco](docs/img/captura.jpg)

*Captura hecha con la cámara simulada y tomas reales. El autofoco y la serie desde la app todavía no están validados con la D3400, y la medición por grano solo está validada en blanco y negro.*

### Exportación

PNG de 16 bits (ProPhoto o escala de grises) para seguir editando, o JPG sRGB para ver y compartir. Incluye perfil de color, fecha y datos de cámara. Puede saltear las fotos que no cambiaron.

<img src="docs/img/exportar.jpg" alt="Ventana de exportación" width="480">

## Instalación

Hace falta Windows y Python 3.12 o más nuevo.

```powershell
git clone https://github.com/julianfere/FilmStudio.git
cd FilmStudio
py -3.12 -m venv .venv
.venv\Scripts\pip install -e ".[gui]"
.venv\Scripts\negconv-gui
```

Para armar el programa como `.exe` (queda en `dist\Negconv\`; se copia la carpeta entera):

```powershell
.venv\Scripts\pip install -e ".[gui,build]"
.venv\Scripts\pyinstaller packaging\negconv.spec --noconfirm
```

## Uso

1. Abrí la carpeta con los NEF de un rollo.
2. Elegí el tipo de película.
3. Revisá los recortes marcados en "Revisar recorte".
4. Ajustá la copia del rollo o cada foto, si hace falta.
5. Exportá. Las fotos van a `<rollo>\convertidos\` o a la carpeta que elijas.

El trabajo queda guardado en `<rollo>\.negconv.json`, así que podés cerrar y seguir después.

### Por consola

```powershell
.venv\Scripts\negconv convert <carpeta> --film bw --format jpg   # convertir un rollo (c41, ecn2 o bw)
.venv\Scripts\negconv review <carpeta>                           # fotos con recorte dudoso
.venv\Scripts\negconv focus <carpeta>                            # foco del escaneo
.venv\Scripts\negconv camera                                     # estado de la cámara por USB
```

Cada comando tiene su ayuda con `--help`.

### Cámara

Conectá la D3400 directo a la PC, sin hub, con el dial en M. Para el autofoco y la serie, el lente va en M/A. Es la única cámara con la que se probó.

## Desarrollo

```powershell
.venv\Scripts\pip install -e ".[dev]"
.venv\Scripts\python -m pytest
```

Los tests que usan NEF reales se saltean si no está la carpeta `samples/`. El núcleo (`src/negconv/core/`) no depende de la interfaz (`src/negconv/ui/`).

- [Alcance completo](docs/scope.md)
- [Plan por fases](docs/plan/)
- [Diseño de la interfaz](docs/design/spec.md)

La interfaz usa las tipografías Inter y JetBrains Mono, con licencia OFL.
