"""Interfaz de cámara del núcleo (sin Qt): lo que la app le pide a una cámara, sea real o simulada.

Una sola implementación por cámara, usada desde un solo hilo (`worker.CameraWorker`): las
llamadas bloquean (USB) y no son seguras entre hilos.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np


class CameraError(RuntimeError):
    """Error de la cámara, con un mensaje para mostrar."""


class NotConnected(CameraError):
    pass


class Unsupported(CameraError):
    pass


@dataclass
class Setting:
    """Un parámetro de la cámara, ya traducido para mostrar."""

    key: str  # "iso", "shutter", ...
    label: str
    value: object
    choices: list = field(default_factory=list)
    writable: bool = False

    def text(self, value=None) -> str:
        return format_value(self.key, self.value if value is None else value)


# Parámetros que la pantalla Captura muestra, en orden: clave -> (código PTP, rótulo)
SETTINGS = {
    "mode": (0x500E, "Modo"),
    "shutter": (0x500D, "Tiempo"),
    "aperture": (0x5007, "Diafragma"),
    "iso": (0x500F, "ISO"),
    "ev": (0x5010, "Compensación"),
    "wb": (0x5005, "Balance de blancos"),
    "quality": (0x5004, "Calidad"),
    "lv_zoom": (0xD1A3, "Zoom del Live View"),
}
QUALITY = {0: "JPEG básica", 1: "JPEG normal", 2: "JPEG fina", 4: "RAW (NEF)", 7: "RAW + JPEG fina"}
MAX_SHAKE_FREE = 62  # 1/160 s: más lento, la sacudida del obturador borra detalle (medido en la fase 9)
RAW_QUALITIES = (4, 7)
MODES = {1: "M", 2: "P", 3: "A", 4: "S", 0x8010: "Auto", 0x8011: "Retrato", 0x8012: "Paisaje", 0x8013: "Macro",
         0x8014: "Deportes", 0x8016: "Sin flash"}
WB = {1: "Manual", 2: "Automático", 4: "Luz de día", 5: "Fluorescente", 6: "Incandescente", 7: "Flash",
      32784: "Nublado", 32785: "Sombra", 32786: "Temperatura de color", 32787: "Preajuste"}


NOMINAL = [4000, 3200, 2500, 2000, 1600, 1250, 1000, 800, 640, 500, 400, 320, 250, 200, 160, 125, 100, 80, 60, 50,
           40, 30, 25, 20, 15, 13, 10, 8, 6, 5, 4]


def format_value(key: str, v) -> str:
    if v is None:
        return "–"
    if key == "shutter":  # 1/10000 s
        s = v / 10000
        if s < 0.3:  # la cámara guarda 1/160 como 62: se muestra el valor nominal más cercano
            return f"1/{min(NOMINAL, key=lambda d: abs(d * s - 1))}"
        return f"{s:.1f}″".replace(".0″", "″")
    if key == "aperture":  # centésimas; 0 con un objetivo sin contactos
        return f"f/{v / 100:g}".replace(".", ",") if v else "–"
    if key == "iso":
        return f"ISO {v}"
    if key == "ev":  # milésimas de EV
        return "0 EV" if v == 0 else f"{v / 1000:+.1f} EV".replace(".", ",")
    if key == "quality":
        return QUALITY.get(v, str(v))
    if key == "wb":
        return WB.get(v, str(v))
    if key == "mode":
        return MODES.get(v, f"0x{v:04X}" if isinstance(v, int) else str(v))
    if key == "lv_zoom":
        return "sin zoom" if v == 0 else f"zoom {v}"
    return str(v)


@dataclass
class CameraInfo:
    model: str
    version: str = ""
    serial: str = ""


class Camera(Protocol):
    info: CameraInfo | None

    def connect(self) -> CameraInfo: ...
    def close(self) -> None: ...
    def settings(self) -> dict[str, Setting]: ...
    def set(self, key: str, value) -> Setting: ...
    def capture(self, folder: Path, delete_from_card: bool = False) -> Path: ...
    def liveview_start(self) -> None: ...
    def liveview_frame(self) -> np.ndarray | None: ...  # BGR uint8, o None si no hay cuadro nuevo
    def liveview_stop(self) -> None: ...

    # Foco por USB (lente en M/A). Necesita el Live View prendido.
    can_focus: bool
    sensor: tuple[int, int]  # px, para `liveview_area`
    def liveview_zoom(self, level: int) -> None: ...  # 0 = cuadro entero, 5 = 1:1
    def liveview_area(self, x: float, y: float) -> None: ...
    def autofocus(self) -> None: ...  # CameraError si no enfoca
    def focus_move(self, amount: int) -> bool: ...  # + acerca, − hacia infinito; False = llegó al tope


def free_name(folder: Path, name: str) -> Path:
    """Nombre libre en `folder`: el de la cámara si no existe; si existe, `_DSC0001-2.NEF`, `-3`…"""
    path = Path(folder) / name
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    n = 2
    while (Path(folder) / f"{stem}-{n}{suffix}").exists():
        n += 1
    return Path(folder) / f"{stem}-{n}{suffix}"
