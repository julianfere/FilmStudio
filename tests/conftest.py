from pathlib import Path

import numpy as np
import pytest

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

BACKLIGHT = np.array([0.42, 0.30, 0.45], np.float32)
COLOR_MASK_T = np.array([0.45, 0.22, 0.14], np.float32)  # transmitancia base C-41 (naranja)
BW_BASE_T = np.array([0.46, 0.45, 0.54], np.float32)  # soporte B/N con tinte leve


def synthetic_negative(base_t, h=400, w=600, hole_level=1.0, seed=0) -> np.ndarray:
    """Negativo lineal sintético: portanegativos oscuro, margen con perforaciones y una escena."""
    rng = np.random.default_rng(seed)
    img = np.empty((h, w, 3), np.float32)
    img[:] = BACKLIGHT * 0.03  # portanegativos casi opaco
    base = BACKLIGHT * base_t
    y0, y1, x0, x1 = 40, h - 40, 30, w - 30  # tira de film
    img[y0:y1, x0:x1] = base
    for x in range(x0 + 10, x1 - 30, 45):  # perforaciones arriba y abajo
        img[y0 + 8 : y0 + 30, x : x + 24] = BACKLIGHT * hole_level
        img[y1 - 30 : y1 - 8, x : x + 24] = BACKLIGHT * hole_level
    # Escena: densidad que crece de izquierda a derecha (0.1 a 1.2) con textura.
    sy0, sy1, sx0, sx1 = y0 + 45, y1 - 45, x0 + 40, x1 - 40
    dens = np.linspace(0.1, 1.2, sx1 - sx0, dtype=np.float32)[None, :, None]
    dens = dens * np.array([0.9, 1.0, 1.1], np.float32) + rng.normal(0, 0.02, (sy1 - sy0, sx1 - sx0, 1)).astype(np.float32)
    img[sy0:sy1, sx0:sx1] = base * 10 ** (-dens)
    return img


@pytest.fixture
def color_negative():
    return synthetic_negative(COLOR_MASK_T)


@pytest.fixture
def bw_negative():
    return synthetic_negative(BW_BASE_T)


def require_samples(n=1):
    files = sorted(SAMPLES.glob("*.NEF")) if SAMPLES.exists() else []
    if len(files) < n:
        pytest.skip("no están los NEF de samples/")
    return files
