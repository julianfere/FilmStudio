"""Foco grueso en el Live View: nitidez relativa y seguimiento del pico.

La nitidez absoluta cambia con la imagen (densidad, contenido); acá no importa porque mientras
se gira el anillo la imagen es la misma: solo se compara cada cuadro con los anteriores.
Qué métrica usar con zoom (perforaciones o esta) se decide midiendo sobre un negativo (fase 7, punto 1).
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


def sharpness(img: np.ndarray, roi: tuple[float, float, float, float] | None = None) -> float:
    """Energía de gradiente normalizada por el brillo (sin unidades; solo sirve para comparar)."""
    g = img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = g.astype(np.float32)
    if roi is not None:
        h, w = g.shape
        x0, y0, x1, y1 = roi
        g = g[int(y0 * h):max(int(y1 * h), int(y0 * h) + 8), int(x0 * w):max(int(x1 * w), int(x0 * w) + 8)]
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    return float(np.mean(gx * gx + gy * gy) / (np.mean(g) ** 2 + 1.0))


RISING, FALLING, PASSED, AT_PEAK, STEADY = "subiendo", "bajando", "pasaste", "en el pico", "estable"
TEXT = {
    RISING: "Subiendo: seguí girando",
    FALLING: "Bajando: girá para el otro lado",
    PASSED: "Te pasaste del pico: volvé un poco",
    AT_PEAK: "En el pico",
    STEADY: "Estable",
}


@dataclass
class PeakState:
    value: float  # nitidez suavizada
    best: float  # la mejor desde el último reinicio
    ratio: float  # value / best (1 = en el pico)
    trend: str

    @property
    def text(self) -> str:
        return TEXT[self.trend]


class PeakTracker:
    """EMA de la nitidez + máximo visto + tendencia sobre una ventana corta.

    `passed`: hubo una subida hasta el máximo y ahora se está más de `drop` por debajo.
    """

    def __init__(self, alpha: float = 0.35, window: int = 4, change: float = 0.02, drop: float = 0.06):
        self.alpha, self.window, self.change, self.drop = alpha, window, change, drop
        self.reset()

    def reset(self) -> None:
        self.ema: float | None = None
        self.best = 0.0
        self.history: list[float] = []
        self.rose = False  # hubo una subida (para distinguir "te pasaste" de "empezaste para el lado malo")

    def update(self, value: float) -> PeakState:
        self.ema = value if self.ema is None else self.alpha * value + (1 - self.alpha) * self.ema
        self.history = (self.history + [self.ema])[-self.window:]
        self.best = max(self.best, self.ema)
        ref = self.history[0]
        ratio = self.ema / self.best if self.best > 0 else 1.0
        if self.ema > ref * (1 + self.change):
            trend = RISING
            self.rose = True
        elif ratio >= 1 - self.drop / 2:
            trend = AT_PEAK if self.rose else STEADY
        elif self.ema < ref * (1 - self.change) or ratio < 1 - self.drop:
            trend = PASSED if self.rose and ratio < 1 - self.drop else FALLING
        else:
            trend = STEADY
        return PeakState(self.ema, self.best, ratio, trend)
