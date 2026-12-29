"""Cámara simulada: para los tests y para desarrollar la pantalla Captura sin la D3400.

"Dispara" copiando NEF de una lista (por ejemplo `samples/`) y da un Live View sintético
(un trozo de film con perforaciones) cuyo desenfoque depende de `focus`: 0 = en foco.
"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import cv2
import numpy as np

from .base import SETTINGS, CameraError, CameraInfo, NotConnected, Setting, Unsupported, free_name


class FakeCamera:
    def __init__(self, sources: list[Path] | None = None, size: tuple[int, int] = (640, 424),
                 capture_delay: float = 0.0, frame_interval: float = 1 / 30):
        self.sources = [Path(p) for p in (sources or [])]
        self.size = size
        self.capture_delay = capture_delay
        self.frame_interval = frame_interval
        self.info: CameraInfo | None = None
        self.focus = 0.0  # distancia al foco, en "vueltas" arbitrarias: el desenfoque crece con |focus|
        self.can_focus = True
        self.sensor = (6000, 4000)
        self.room = 3.0  # del foco al tope de infinito, en las mismas vueltas
        self.af_error = 0.8  # el autofoco simulado queda a esta distancia del máximo, como a veces la D3400
        self.focus_at_shot: list[float] = []
        self.live = False
        self.fail_next: str | None = None  # "capture" | "liveview": la próxima llamada falla
        self.shots = 0
        self._values = {"mode": 1, "shutter": 62, "aperture": 800, "iso": 100, "ev": 0, "wb": 4, "quality": 4, "lv_zoom": 0}
        self._choices = {"mode": [1], "shutter": [40, 50, 62, 80, 100, 125, 166, 200, 250], "iso": [100, 200, 400, 800],
                         "aperture": [180, 280, 400, 560, 800, 1100], "ev": [-1000, 0, 1000], "wb": [2, 4, 32784], "quality": [2, 4, 7], "lv_zoom": list(range(6))}
        self._last_frame = 0.0
        rng = np.random.default_rng(7)
        w, h = size
        base = 0.45 + 0.08 * cv2.GaussianBlur(rng.standard_normal((h, w)).astype(np.float32), (0, 0), 6)
        for x in range(20, w, 70):  # perforaciones arriba y abajo
            base[8:40, x:x + 34] = 0.95
            base[h - 40:h - 8, x:x + 34] = 0.95
        base[60:h - 60, 30:w - 30] += 0.15 * rng.standard_normal((h - 120, w - 60)).astype(np.float32)  # "grano"
        self._scene = np.clip(base, 0, 1)

    def _need(self) -> None:
        if self.info is None:
            raise NotConnected("la cámara simulada no está conectada")

    def connect(self) -> CameraInfo:
        self.info = CameraInfo("Cámara simulada", "1.0", "0")
        return self.info

    def close(self) -> None:
        self.info, self.live = None, False

    def settings(self) -> dict[str, Setting]:
        self._need()
        return {k: Setting(k, SETTINGS[k][1], v, self._choices[k], k != "mode") for k, v in self._values.items()}

    def set(self, key: str, value) -> Setting:
        self._need()
        if key not in self._values:
            raise Unsupported(f"no hay «{key}»")
        if value not in self._choices[key]:
            raise CameraError(f"valor inválido para {key}: {value}")
        self._values[key] = value
        return self.settings()[key]

    def capture(self, folder: Path, delete_from_card: bool = False) -> Path:
        self._need()
        if self.fail_next == "capture":
            self.fail_next = None
            raise CameraError("falla simulada al disparar")
        if not self.sources:
            raise CameraError("la cámara simulada no tiene NEF para devolver")
        time.sleep(self.capture_delay)
        if not self.live and self.focus:  # como la D3400: sin Live View reenfoca al disparar
            self.focus = self.af_error
        self.focus_at_shot.append(self.focus)
        src = self.sources[self.shots % len(self.sources)]
        self.shots += 1
        path = free_name(Path(folder), src.name)
        shutil.copyfile(src, path)
        return path

    def liveview_start(self) -> None:
        self._need()
        if self.fail_next == "liveview":
            self.fail_next = None
            raise CameraError("falla simulada del Live View")
        self.live = True

    def liveview_frame(self) -> np.ndarray | None:
        self._need()
        if not self.live:
            raise CameraError("El Live View se cortó")
        now = time.perf_counter()
        if now - self._last_frame < self.frame_interval:
            return None
        self._last_frame = now
        sigma = 0.4 + 2.5 * abs(self.focus)
        img = cv2.GaussianBlur(self._scene, (0, 0), sigma)
        img = img + np.random.default_rng().normal(0, 0.01, img.shape).astype(np.float32)
        g = (np.clip(img, 0, 1) * 255).astype(np.uint8)
        return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)

    def liveview_zoom(self, level: int) -> None:
        self._values["lv_zoom"] = level

    def liveview_area(self, x: float, y: float) -> None:
        self._need()

    def autofocus(self) -> None:
        self._need()
        if self.fail_next == "autofocus":
            self.fail_next = None
            raise CameraError("falla simulada del autofoco")
        self.focus = self.af_error

    def focus_move(self, amount: int) -> bool:
        """240 unidades = 1 vuelta."""
        self._need()
        if not self.live:
            raise CameraError("el foco solo se mueve con el Live View prendido")
        new = self.focus + amount / 240
        self.focus = max(new, -self.room)
        return new >= -self.room

    def liveview_stop(self) -> None:
        self.live = False
