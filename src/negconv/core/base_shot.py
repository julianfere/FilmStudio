"""Toma de base: una foto del film sin exponer (la punta o el espacio entre fotos) con la misma luz que el rollo.

Hace falta cuando ninguna foto muestra film limpio (cuadro que llena la toma). El NEF queda en `<rollo>/.base/`, fuera
de las fotos del rollo, y se vuelve a medir cuando hace falta. Vale la más nueva.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .base import downscale
from .develop import develop_u16
from .metadata import read_camera_meta

FOLDER = ".base"
CENTER = 0.5  # parte de la foto que se mide (lado), en el medio
MAX_SPREAD = 0.10  # densidad entre lo más claro y lo más oscuro (la luz despareja da menos en el medio)
MAX_LEVEL = 0.95
MIN_LEVEL = 0.002


@dataclass
class BaseShot:
    name: str
    rgb: list[float]  # lineal, SIN ganancia de exposición
    exposure: float  # t·ISO/N² (0 si no se conoce)

    def roll_rgb(self, ref_exposure: float) -> list[float]:
        """En las unidades del rollo: como si se hubiera sacado con la exposición de referencia."""
        k = ref_exposure / self.exposure if ref_exposure > 0 and self.exposure > 0 else 1.0
        return [v * k for v in self.rgb]

    @property
    def note(self) -> str:
        return f"toma de base {self.name}"


def base_from_image(small: np.ndarray) -> list[float]:
    """Color del film en el medio de la foto. ValueError si no parece film sin exponer."""
    h, w = small.shape[:2]
    my, mx = int(h * (1 - CENTER) / 2), int(w * (1 - CENTER) / 2)
    px = small[my : h - my, mx : w - mx].reshape(-1, 3)
    rgb = np.median(px, axis=0)
    if rgb.max() >= MAX_LEVEL:
        raise ValueError("la toma de base está saturada: bajá la exposición y repetila")
    if rgb.min() <= MIN_LEVEL:
        raise ValueError("la toma de base es casi negra: subí la exposición y repetila")
    lo, hi = np.percentile(px[:, 1], (2, 98))
    if np.log10(max(hi, 1e-6) / max(lo, 1e-6)) > MAX_SPREAD:
        raise ValueError("en el medio de la toma hay imagen, perforaciones o portanegativos: "
                         "tiene que haber solo film sin exponer")
    return [float(v) for v in rgb]


def measure_base_shot(path: str | Path, wb: list[float]) -> BaseShot:
    path = Path(path)
    small = downscale(develop_u16(path, list(wb), half_size=True).astype(np.float32) / 65535.0)
    return BaseShot(path.name, base_from_image(small), read_camera_meta(path).exposure_value)


def find_base_shot(folder: str | Path) -> Path | None:
    d = Path(folder) / FOLDER
    files = [p for p in d.iterdir() if p.is_file() and p.suffix.lower() == ".nef"] if d.is_dir() else []
    return max(files, key=lambda p: (p.stat().st_mtime_ns, p.name)) if files else None
