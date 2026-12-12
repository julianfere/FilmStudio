"""Hoja de contactos JPEG (sRGB) de los TIFF convertidos, para revisar resultados.

Uso: python tools/contact_sheet.py <carpeta_convertidos> <salida.jpg> [--cols 6] [--width 320]
Herramienta de desarrollo: no es parte de la app.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np
import tifffile

# ProPhoto (D50) lineal -> sRGB (D65) lineal, adaptación Bradford.
PROPHOTO_TO_SRGB = np.array(
    [
        [2.0343, -0.7276, -0.3067],
        [-0.2288, 1.2317, -0.0029],
        [-0.0085, -0.1533, 1.1618],
    ],
    dtype=np.float32,
)


def to_srgb8(img16: np.ndarray, width: int) -> np.ndarray:
    h, w = img16.shape[:2]
    small = cv2.resize(img16, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)
    lin = (small.astype(np.float32) / 65535.0) ** 1.8
    if lin.ndim == 2:
        lin = np.repeat(lin[..., None], 3, axis=2)
    else:
        lin = np.clip(lin @ PROPHOTO_TO_SRGB.T, 0, 1)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return (np.clip(srgb, 0, 1)[..., ::-1] * 255 + 0.5).astype(np.uint8)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--width", type=int, default=320)
    a = ap.parse_args()
    tiles = []
    for p in sorted(a.folder.glob("*.tif")):
        t = to_srgb8(tifffile.imread(p), a.width)
        t = cv2.resize(t, (a.width, a.width * 2 // 3)) if t.shape[0] != a.width * 2 // 3 else t
        cv2.putText(t, p.stem[-4:], (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        tiles.append(t)
    if not tiles:
        raise SystemExit("no hay TIFF")
    while len(tiles) % a.cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i : i + a.cols]) for i in range(0, len(tiles), a.cols)]
    cv2.imwrite(str(a.out), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    print(a.out)


if __name__ == "__main__":
    main()
