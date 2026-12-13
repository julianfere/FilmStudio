"""Foco en el Live View con la métrica de perforaciones (fase 7).

Con zoom 5 la D3400 muestra 640×480 px del sensor sin reducir (1:1), y el área ampliada se puede
centrar en cualquier punto (`ChangeAfArea`). Así se mide el borde de una perforación en vivo, en las
mismas unidades que la toma de verificación (px del sensor; bien ≤ 5).

El Live View es un JPEG con curva (no luz lineal como el NEF): se linealiza antes de medir.
Si la cámara realza bordes en el Live View, el ancho medido no coincide con el del NEF: eso se
valida con `tools/camera_probe/lv_focus.py` sobre un negativo.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from ..focus import _hole_edges, _holes
from .ptp import LiveViewHeader

HALF = 60  # ventana a cada lado del borde, px del sensor (en el NEF: 2 % del lado corto ≈ 80)


def linear_gray(img: np.ndarray) -> np.ndarray:
    """Cuadro BGR uint8 (curva sRGB) -> luminancia lineal float32 0–1."""
    g = (img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)).astype(np.float32) / 255.0
    return np.where(g <= 0.04045, g / 12.92, ((g + 0.055) / 1.055) ** 2.4).astype(np.float32)


@dataclass
class Target:
    zone: str  # "arriba" | "abajo"
    x: float  # centro de la perforación, px del sensor
    y: float


def find_targets(frame: np.ndarray, header: LiveViewHeader) -> list[Target]:
    """Perforaciones del medio (arriba y abajo) en un cuadro sin zoom, en px del sensor.

    "Del medio" = la más cerca del centro horizontal del sensor: es la que mide el foco del medio
    del borde largo del cuadro (como en `focus.py`).
    """
    lum = linear_gray(frame)
    h, w = lum.shape
    out = []
    for zone, upper in (("arriba", True), ("abajo", False)):
        cands = [(x, y, bw, bh) for x, y, bw, bh in _holes(lum) if (y + bh / 2 < h / 2) == upper
                 and y > 1 and y + bh < h - 1]  # enteras: una cortada por el borde no sirve para medir
        if not cands:
            continue
        x, y, bw, bh = min(cands, key=lambda b: abs(b[0] + b[2] / 2 - w / 2))
        sx, sy = header.to_sensor(x + bw / 2, y + bh / 2)
        out.append(Target(zone, sx, sy))
    return out


@dataclass
class EdgeReading:
    width: float  # lado más nítido de la perforación, px del sensor
    sides: dict[str, float]
    clipped: float = 0.0  # fracción del agujero quemada (255): recorta el borde y lo hace parecer más nítido


def _bright_mask(lum: np.ndarray) -> np.ndarray | None:
    """Agujero (claro) contra film (más oscuro), con un umbral que se adapta al cuadro (Otsu).

    Un umbral fijo (50 % del máximo) falla cuando la base del film sale clara en el Live View:
    se vio en la fase 7 con la base a ~0,54 del agujero. None si no hay dos niveles claros."""
    ref = float(np.percentile(lum, 99.5))
    if ref <= 0.05:
        return None
    u8 = np.clip(lum / ref * 255, 0, 255).astype(np.uint8)
    thr, mask = cv2.threshold(u8, 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    dark = lum[mask == 0]
    if dark.size == 0 or float(np.median(dark)) > 0.8 * ref:
        return None  # sin contraste entre film y agujero
    return mask


def _zoomed_hole(lum: np.ndarray) -> tuple[int, int, int, int] | None:
    """La perforación entera más grande de un cuadro con zoom (ocupa una buena parte: `_holes` la descarta)."""
    h, w = lum.shape
    mask = _bright_mask(lum)
    if mask is None:
        return None
    n, _, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    best = None
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in st[i])
        if x <= 1 or y <= 1 or x + bw >= w - 1 or y + bh >= h - 1:
            continue  # cortada por el borde del cuadro
        if not (0.02 * h * w <= area <= 0.8 * h * w) or not (0.4 <= bw / bh <= 2.5) or area < 0.7 * bw * bh:
            continue
        if best is None or area > best[4]:
            best = (x, y, bw, bh, area)
    return best[:4] if best else None


def measure_edges(frame: np.ndarray, header: LiveViewHeader | None) -> EdgeReading | None:
    """Borde de la perforación que se ve en un cuadro con zoom. None si no hay una perforación entera."""
    if header is None or header.scale > 1.05:
        return None  # sin zoom 1:1 el borde mide menos de 1 px: no sirve
    lum = linear_gray(frame)
    box = _zoomed_hole(lum)
    if box is None:
        return None
    x, y, bw, bh = box
    sides = _hole_edges(lum, x, y, x + bw, y + bh, HALF)
    if not sides:
        return None
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    inner = gray[y + bh // 4:y + bh - bh // 4, x + bw // 4:x + bw - bw // 4]
    return EdgeReading(min(sides.values()) * header.scale, {k: v * header.scale for k, v in sides.items()},
                       float(np.mean(inner >= 254)))


def hole_center(frame: np.ndarray, header: LiveViewHeader | None) -> tuple[float, float] | None:
    """Centro (px del sensor) de la mancha clara más grande del cuadro, aunque esté cortada por el borde:
    sirve para recentrar el área ampliada sobre la perforación cuando se corre al girar el anillo."""
    if header is None:
        return None
    lum = linear_gray(frame)
    mask = _bright_mask(lum)
    if mask is None:
        return None
    n, _, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n < 2:
        return None
    i = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    if st[i, cv2.CC_STAT_AREA] < 0.01 * lum.size:
        return None
    x, y, bw, bh = (int(v) for v in st[i, :4])
    return header.to_sensor(x + bw / 2, y + bh / 2)
