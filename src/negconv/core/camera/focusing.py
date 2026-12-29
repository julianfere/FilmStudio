"""Enfocar desde la PC (sin Qt): autofoco confirmado y serie de foco. Corre en el hilo de la cámara.

Lo aprendido en la fase 9 con la D3400 y el AF-S 50 mm f/1.8G:
- El autofoco responde "OK" aunque quede lejos del máximo: siempre se confirma con un barrido de foco manual.
- Con el Live View apagado, la cámara reenfoca al disparar; prendido, no.
- El juego del mecanismo es chico (≤ 30 unidades), pero igual se llega siempre desde infinito.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .base import Camera, CameraError, Unsupported

STEP = 120  # unidades de foco por paso de la serie (≈ 0,3 mm de distancia, estimado)
APPROACH = 60  # último tramo, siempre desde infinito
FIRST, LAST = -5, 4  # pasos de la serie: las esquinas enfocan hacia infinito
MIN_SIDE = 3  # pasos necesarios antes del foco para que la serie sirva
SPAN, SWEEP = 420, 60  # barrido de confirmación: ± unidades y paso
MIN_CONTRAST = 1.3  # nitidez máxima / mínima del barrido


class Cancelled(Exception):
    pass


def lv_sharpness(frame: np.ndarray) -> float:
    g = (frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)).astype(np.float32)
    h, w = g.shape
    g = cv2.GaussianBlur(g[h // 6 : h - h // 6, w // 6 : w - w // 6], (0, 0), 1.0)
    e = np.mean((g[:, 3:] - g[:, :-3]) ** 2) + np.mean((g[3:] - g[:-3]) ** 2)
    return float(1e4 * e / max(float(g.mean()), 1.0) ** 2)


def textured_point(frame: np.ndarray) -> tuple[float, float]:
    """Lugar con más detalle de la mitad central del cuadro (0–1): ahí conviene enfocar."""
    g = (frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)).astype(np.float32)
    lg = np.log(np.maximum(g, 4.0))
    e = cv2.boxFilter(np.hypot(cv2.Sobel(lg, cv2.CV_32F, 1, 0), cv2.Sobel(lg, cv2.CV_32F, 0, 1)), -1, (61, 47))
    h, w = e.shape
    y0, x0 = h // 4, w // 4
    y, x = np.unravel_index(int(np.argmax(e[y0 : h - y0, x0 : w - x0])), (h - 2 * y0, w - 2 * x0))
    return (x + x0 + 0.5) / w, (y + y0 + 0.5) / h


class FocusDriver:
    def __init__(self, cam: Camera, on_frame: Callable[[np.ndarray], None] | None = None,
                 cancelled: Callable[[], bool] | None = None):
        self.cam = cam
        self.on_frame = on_frame or (lambda f: None)
        self.cancelled = cancelled or (lambda: False)
        self.position: float | None = None  # en pasos, respecto del foco con que arrancó la última serie

    # ------------------------------------------------------------ ayudas

    def _check(self) -> None:
        if self.cancelled():
            raise Cancelled()

    def _frame(self, skip: int = 3) -> np.ndarray:
        """Un cuadro sacado después del último movimiento (los primeros pueden ser de antes)."""
        t, n, restarted = time.perf_counter(), 0, False
        while True:
            self._check()
            if time.perf_counter() - t > 8:
                raise CameraError("El Live View no da cuadros nuevos")
            try:
                f = self.cam.liveview_frame()
            except CameraError:
                if restarted:
                    raise
                restarted = True  # se cortó: un intento de rearrancarlo
                self.cam.liveview_start()
                continue
            if f is None:
                time.sleep(0.005)
                continue
            n += 1
            if n > skip:
                self.on_frame(f)
                return f

    def _sharp(self, n: int = 3) -> float:
        vals = [lv_sharpness(self._frame())]
        vals += [lv_sharpness(self._frame(0)) for _ in range(n - 1)]
        return float(np.median(vals))

    def _move(self, amount: int) -> bool:
        self._check()
        return self.cam.focus_move(int(amount))

    def _settle(self, back: int) -> None:
        """Vuelve `back` unidades hacia infinito, terminando siempre en el mismo sentido."""
        self._move(-(back + APPROACH))
        self._move(APPROACH)

    # ------------------------------------------------------------ autofoco

    def _confirm(self) -> tuple[float, float]:
        """Barrido alrededor del foco actual; deja el lente en el máximo. Devuelve (nitidez, contraste)."""
        for _ in range(4):
            self._settle(SPAN)
            vals = [self._sharp(2)]
            for _ in range(2 * SPAN // SWEEP):
                if not self._move(SWEEP):
                    break
                vals.append(self._sharp(2))
            k = int(np.argmax(vals))
            self._settle((len(vals) - 1 - k) * SWEEP)
            if 0 < k < len(vals) - 1:
                return self._sharp(), max(vals) / max(min(vals), 1e-6)
        raise CameraError("No encontré el máximo de foco: puede estar en el tope del lente. Revisá la distancia "
                          "entre la cámara y el negativo")

    def autofocus(self, on_text: Callable[[str], None] = lambda t: None) -> dict:
        """Autofoco en la zona con más detalle, confirmado con un barrido. Deja el lente en el máximo."""
        self.position = None
        on_text("Enfocando…")
        self.cam.liveview_zoom(0)
        x, y = textured_point(self._frame())
        self.cam.liveview_area(x * self.cam.sensor[0], y * self.cam.sensor[1])
        self.cam.autofocus()
        self.cam.liveview_zoom(5)
        af = self._sharp()
        on_text("Confirmando el foco…")
        best, contrast = self._confirm()
        if contrast < MIN_CONTRAST:
            raise CameraError("Casi no hay detalle para enfocar en el centro: probá con otro cuadro o con más luz")
        self.position = 0.0
        return {"point": (x, y), "af": af, "sharp": best}

    # ------------------------------------------------------------ serie

    def series(self, folder: Path, delete_from_card: bool, on_step: Callable[[int, int], None]) -> tuple[list, list]:
        """Una toma por paso alrededor del foco actual. Devuelve (pasos, archivos)."""
        want = (-FIRST * STEP + APPROACH) // APPROACH
        n = 0
        while n < want and self._move(-APPROACH):
            n += 1
        first = -((n - 1) * APPROACH // STEP)
        if first > -MIN_SIDE:
            self._move(n * APPROACH)
            raise CameraError("El foco está muy cerca del tope de infinito y la serie no entra: acercá un poco la "
                              "cámara al negativo")
        self._move(APPROACH + (n - 1) * APPROACH + first * STEP)  # hasta el primer paso justo
        self.position = float(first)
        steps, files = list(range(first, LAST + 1)), []
        try:
            for i, s in enumerate(steps):
                if i:
                    if not self._move(STEP):
                        raise CameraError("El lente llegó al tope en medio de la serie")
                    self.position = float(s)
                self._check()
                on_step(i, len(steps))
                files.append(self.cam.capture(folder, delete_from_card))
        except Cancelled:
            back, self.cancelled = self.cancelled, lambda: False
            try:
                self.go_to(0.0)  # queda donde estaba
            finally:
                self.cancelled = back
            raise
        on_step(len(steps), len(steps))
        return steps, files

    def go_to(self, step: float) -> None:
        """Lleva el foco a un paso de la última serie."""
        if self.position is None:
            raise CameraError("El foco se movió después de la serie: repetila")
        d = round((step - self.position) * STEP)
        if d >= APPROACH:
            self._move(d)
        else:
            self._settle(-d)
        self.position = step


def require_focus(cam: Camera) -> None:
    if not getattr(cam, "can_focus", False):
        raise Unsupported("La cámara no permite mover el foco por USB")
