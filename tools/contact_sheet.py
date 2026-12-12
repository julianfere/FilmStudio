"""Hoja de contactos JPEG (sRGB) de los PNG/JPG convertidos, para revisar resultados.

Uso: python tools/contact_sheet.py <carpeta_convertidos> <salida.jpg> [--cols 6] [--width 320]
Herramienta de desarrollo: no es parte de la app.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

# ProPhoto (D50) lineal -> sRGB (D65) lineal, adaptación Bradford.
PROPHOTO_TO_SRGB = np.array(
    [
        [2.0343, -0.7276, -0.3067],
        [-0.2288, 1.2317, -0.0029],
        [-0.0085, -0.1533, 1.1618],
    ],
    dtype=np.float32,
)


def load(p: Path, width: int) -> np.ndarray:
    """Tesela BGR 8 bits: el PNG de 16 bits es ProPhoto (se pasa a sRGB); el JPG ya es sRGB."""
    img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    if img.dtype == np.uint16:
        return to_srgb8(img if img.ndim == 2 else np.ascontiguousarray(img[..., ::-1]), width)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    h, w = img.shape[:2]
    return cv2.resize(img, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)


def to_srgb8(img16: np.ndarray, width: int) -> np.ndarray:
    """ProPhoto RGB (o gris) uint16 gamma 1,8 -> BGR 8 bits sRGB."""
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
    for p in sorted(q for q in a.folder.iterdir() if q.suffix.lower() in (".png", ".jpg")):
        t = load(p, a.width)
        t = cv2.resize(t, (a.width, a.width * 2 // 3)) if t.shape[0] != a.width * 2 // 3 else t
        cv2.putText(t, p.stem[-4:], (5, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
        tiles.append(t)
    if not tiles:
        raise SystemExit("no hay PNG ni JPG")
    while len(tiles) % a.cols:
        tiles.append(np.zeros_like(tiles[0]))
    rows = [np.hstack(tiles[i : i + a.cols]) for i in range(0, len(tiles), a.cols)]
    cv2.imwrite(str(a.out), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    print(a.out)


if __name__ == "__main__":
    main()
