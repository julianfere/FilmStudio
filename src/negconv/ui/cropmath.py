"""Geometría de la edición del recorte en el visor (sin Qt, testeable).

Rectángulos normalizados [x0, y0, x1, y1] sobre el lienzo mostrado de
`W`×`H` píxeles (la proporción 3:2 se mide en píxeles, no en coordenadas
normalizadas). Esquinas: 0 = sup-izq, 1 = sup-der, 2 = inf-der, 3 = inf-izq.
"""

from __future__ import annotations

RATIO = 1.5
MIN_SIZE = 0.05  # fracción del lienzo
HANDLE_TOL = 12  # px de pantalla para agarrar una esquina


def corners(rect) -> list[tuple[float, float]]:
    x0, y0, x1, y1 = rect
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def drag_corner(rect, corner: int, mx: float, my: float, W: float, H: float, aspect: str) -> list[float]:
    """Mueve una esquina hasta el mouse (normalizado) con la opuesta fija.

    Con 3:2 se conserva la proporción y la orientación (apaisado o vertical):
    manda el lado que más se estiró. Nunca sale del lienzo ni baja del tamaño mínimo.
    """
    x0, y0, x1, y1 = rect
    ax, ay = corners(rect)[(corner + 2) % 4]
    ax, ay, mx, my = ax * W, ay * H, min(max(mx, 0.0), 1.0) * W, min(max(my, 0.0), 1.0) * H
    sx = 1 if corner in (1, 2) else -1
    sy = 1 if corner in (2, 3) else -1
    w = max(sx * (mx - ax), MIN_SIZE * W)
    h = max(sy * (my - ay), MIN_SIZE * H)
    wmax = (W - ax) if sx > 0 else ax
    hmax = (H - ay) if sy > 0 else ay
    if aspect == "3:2":
        r = RATIO if (x1 - x0) * W >= (y1 - y0) * H else 1 / RATIO
        if w / h > r:
            h = w / r
        else:
            w = h * r
        if w > wmax:
            w, h = wmax, wmax / r
        if h > hmax:
            h, w = hmax, hmax * r
    else:
        w, h = min(w, wmax), min(h, hmax)
    nx, ny = ax + sx * w, ay + sy * h
    return [min(ax, nx) / W, min(ay, ny) / H, max(ax, nx) / W, max(ay, ny) / H]


def move_rect(rect, dx: float, dy: float) -> list[float]:
    """Desplaza sin cambiar el tamaño, sin salir del lienzo."""
    x0, y0, x1, y1 = rect
    dx = min(max(dx, -x0), 1.0 - x1)
    dy = min(max(dy, -y0), 1.0 - y1)
    return [x0 + dx, y0 + dy, x1 + dx, y1 + dy]


def margins(rect) -> tuple[float, float, float, float]:
    """(sup, der, inf, izq) como fracción del lienzo."""
    x0, y0, x1, y1 = rect
    return y0, 1.0 - x1, 1.0 - y1, x0


def slider_from_angle(angle: float) -> float:
    """El deslizador muestra la corrección con positivo = sentido horario en pantalla;
    el recorte guarda el ángulo de OpenCV (positivo = antihorario)."""
    return -angle


def angle_from_slider(value: float) -> float:
    return -value
