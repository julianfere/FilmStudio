"""Rotación y espejado del rollo (sobre arrays, sin pérdida)."""

from __future__ import annotations

import numpy as np

VALID_ROTATIONS = (0, 90, 180, 270)


def orient(img: np.ndarray, rotate: int = 0, flip: bool = False) -> np.ndarray:
    """Espeja horizontalmente (si `flip`) y después rota `rotate` grados en sentido horario."""
    if rotate not in VALID_ROTATIONS:
        raise ValueError(f"rotación inválida: {rotate} (0, 90, 180 o 270)")
    if flip:
        img = img[:, ::-1]
    if rotate:
        img = np.rot90(img, k=-(rotate // 90))
    return np.ascontiguousarray(img)


# Coordenadas normalizadas (0–1) entre la orientación del sensor y la del rollo
# (la que se ve en pantalla y en el archivo exportado): primero espejado, después rotación horaria.


def orient_point(x: float, y: float, rotate: int = 0, flip: bool = False) -> tuple[float, float]:
    if flip:
        x = 1.0 - x
    for _ in range((rotate // 90) % 4):
        x, y = 1.0 - y, x
    return x, y


def unorient_point(x: float, y: float, rotate: int = 0, flip: bool = False) -> tuple[float, float]:
    for _ in range((rotate // 90) % 4):
        x, y = y, 1.0 - x
    if flip:
        x = 1.0 - x
    return x, y


def _rect(fn, rect, rotate, flip) -> list[float]:
    x0, y0, x1, y1 = rect
    ax, ay = fn(x0, y0, rotate, flip)
    bx, by = fn(x1, y1, rotate, flip)
    return [min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)]


def orient_rect(rect, rotate: int = 0, flip: bool = False) -> list[float]:
    return _rect(orient_point, rect, rotate, flip)


def unorient_rect(rect, rotate: int = 0, flip: bool = False) -> list[float]:
    return _rect(unorient_point, rect, rotate, flip)


def oriented_size(width: int, height: int, rotate: int = 0) -> tuple[int, int]:
    return (height, width) if (rotate // 90) % 2 else (width, height)


def oriented_angle(angle: float, flip: bool = False) -> float:
    """Un ángulo del sensor visto en la orientación del rollo (el espejado invierte el sentido)."""
    return -angle if flip else angle
