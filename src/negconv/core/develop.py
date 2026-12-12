"""Revelado lineal de NEF con rawpy (LibRaw).

Sin curva, sin auto-brillo y con un balance de blancos FIJO para todo el rollo.
La salida es float32 lineal en ProPhoto RGB, escala 0–1.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import rawpy

DEMOSAIC = {
    "fast": rawpy.DemosaicAlgorithm.LINEAR,
    "quality": rawpy.DemosaicAlgorithm.AHD,
}


def read_daylight_wb(path: str | Path) -> list[float]:
    """Multiplicadores de luz de día del sensor (fijos para el modelo de cámara)."""
    with rawpy.imread(str(path)) as raw:
        wb = [float(v) for v in raw.daylight_whitebalance]
    if wb[3] == 0:
        wb[3] = wb[1]
    return wb


def develop_u16(
    path: str | Path,
    wb: list[float],
    *,
    half_size: bool = False,
    demosaic: str = "quality",
) -> np.ndarray:
    """Revela el NEF a uint16 lineal ProPhoto (H, W, 3).

    half_size=True usa un píxel por cada bloque Bayer 2×2 (sin demosaico): rápido,
    a la mitad de resolución y con los mismos niveles que el revelado completo.
    """
    if demosaic not in DEMOSAIC:
        raise ValueError(f"demosaico desconocido: {demosaic!r} (fast|quality)")
    with rawpy.imread(str(path)) as raw:
        rgb = raw.postprocess(
            gamma=(1, 1),
            no_auto_bright=True,
            output_bps=16,
            use_camera_wb=False,
            use_auto_wb=False,
            user_wb=list(wb),
            output_color=rawpy.ColorSpace.ProPhoto,
            user_flip=0,
            half_size=half_size,
            demosaic_algorithm=DEMOSAIC[demosaic],
        )
    return rgb


def develop(
    path: str | Path,
    wb: list[float],
    *,
    half_size: bool = False,
    demosaic: str = "quality",
) -> np.ndarray:
    """Como `develop_u16`, pero en float32 0–1."""
    out = develop_u16(path, wb, half_size=half_size, demosaic=demosaic).astype(np.float32)
    out *= 1.0 / 65535.0
    return out
