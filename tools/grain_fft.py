"""Experimento (fase 8b): ¿se resuelve el grano? Espectro del verde crudo vs foco de perforaciones.

No es parte del producto: no cambia el estado ni la app. Necesita el rollo analizado
(`<rollo>/.negconv.json`, para saber dónde está el frame de cada foto).

Por foto y zona (centro y cuatro esquinas, metidas hacia adentro del recorte):
- Lee el NEF sin demosaico y toma solo los verdes del Bayer. Los verdes forman un
  tresbolillo; mirado a 45° es una grilla cuadrada de paso √2 px, así que se arma el
  recorte en esa grilla girada: nada interpolado y frecuencias hasta ~0,35 ciclos/px.
- Entre varios candidatos cerca de la zona elige el más liso (menos contenido de la
  foto a baja frecuencia) con densidad media (ni base ni negro).
- Espectro de potencia radial del contraste relativo (patch/media − 1), con ventana de Hann.
- Escalares:
    banda   potencia media en la banda del grano (BAND, ciclos/mm sobre el film)
    piso    potencia en lo más alto que se puede medir (FLOOR): ruido del sensor
            más lo que quede de grano ahí
    ratio   banda / piso. Desenfocado → ~1 (solo queda ruido blanco del sensor).
    corte   frecuencia más alta (ciclos/mm) en que la potencia supera 2× el piso
Junto al foco de perforaciones de la misma foto (half_size, como la app).

Uso:
    python tools/grain_fft.py <rollo> [--only FOTO ...] [--csv salida.csv] [--spectra espectros.csv]
"""

from __future__ import annotations

import argparse
import csv
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import rawpy

from negconv.core.develop import develop_u16
from negconv.core.focus import PIXEL_UM, focus_map, summarize
from negconv.core.frame import Crop, unrotate_point
from negconv.core.state import load_state

N = 256  # lado del recorte en la grilla girada (≈ 362 px del sensor de lado, ~2,6 mm de film)
ZONES = {"centro": (0.5, 0.5), "sup-izq": (0.18, 0.18), "sup-der": (0.82, 0.18),
         "inf-izq": (0.18, 0.82), "inf-der": (0.82, 0.82)}
CANDIDATES = [(dx, dy) for dx in (-0.06, 0.0, 0.06) for dy in (-0.06, 0.0, 0.06)]  # fracción del recorte
LEVEL = (0.10, 0.85)  # señal aceptada, fracción del percentil 99,5 del verde (≈ base / luz directa)
BAND = (15.0, 30.0)  # ciclos/mm sobre el film
FLOOR_FRAC = 0.9  # piso: de 0,9 × Nyquist de la grilla girada para arriba
DEFAULT_MAG = 0.54
BINS = 32


def _green_parity(raw) -> tuple[int, int]:
    desc = raw.color_desc.decode()
    pat = raw.raw_pattern
    for dr in range(2):
        for dc in range(2):
            if desc[pat[dr, dc]] == "G":
                return (dr + dc) % 2, int(raw.black_level_per_channel[pat[dr, dc]])
    raise ValueError("el patrón no tiene verde")


def _patch(img: np.ndarray, rc: int, cc: int, parity: int) -> np.ndarray | None:
    """Recorte N×N de verdes en la grilla girada 45°, centrado cerca de (rc, cc)."""
    if (rc + cc - N) % 2 != parity:
        cc += 1
    i, j = np.mgrid[0:N, 0:N]
    r = rc + i - j
    c = cc + i + j - N
    h, w = img.shape
    if r.min() < 0 or c.min() < 0 or r.max() >= h or c.max() >= w:
        return None
    return img[r, c]


def _psd(p: np.ndarray) -> np.ndarray:
    p = p / p.mean() - 1.0
    yy, xx = np.mgrid[0:N, 0:N].astype(np.float32)
    a = np.c_[xx.ravel(), yy.ravel(), np.ones(N * N)]
    p = p - (a @ np.linalg.lstsq(a, p.ravel(), rcond=None)[0]).reshape(N, N)  # saca el gradiente
    win = np.outer(np.hanning(N), np.hanning(N))
    f = np.fft.fftshift(np.fft.fft2(p * win))
    return (np.abs(f) ** 2 / (win ** 2).sum()).astype(np.float64)


def _radial(psd: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Promedio radial; frecuencia en ciclos por paso de la grilla girada (hasta 0,5)."""
    yy, xx = np.mgrid[0:N, 0:N]
    rad = np.hypot(xx - N // 2, yy - N // 2) / N
    edges = np.linspace(0.02, 0.5, BINS + 1)
    idx = np.digitize(rad.ravel(), edges) - 1
    ok = (idx >= 0) & (idx < BINS)
    sums = np.bincount(idx[ok], psd.ravel()[ok], BINS)
    counts = np.bincount(idx[ok], minlength=BINS)
    return (edges[:-1] + edges[1:]) / 2, sums / np.maximum(counts, 1)


def _smoothness(p: np.ndarray) -> float:
    """Contenido de la foto a baja frecuencia (desvío relativo de una versión 16×16)."""
    small = cv2.resize(p.astype(np.float32), (16, 16), interpolation=cv2.INTER_AREA)
    return float(small.std() / max(small.mean(), 1e-6))


def measure(args) -> dict:
    path, crop_d, wb = args
    crop = Crop.from_dict(crop_d)
    half = develop_u16(path, wb, half_size=True)
    fm = focus_map(half, 2.0)
    fr = summarize(fm)
    mag = fm.magnification or DEFAULT_MAG
    step_mm = np.sqrt(2) * PIXEL_UM / mag / 1000.0  # paso de la grilla girada, en mm de film

    with rawpy.imread(path) as raw:
        parity, black = _green_parity(raw)
        img = raw.raw_image_visible.astype(np.float32) - black
    h, w = img.shape
    top = float(np.percentile(img[::4, ::4], 99.5))
    x0, y0, x1, y1 = crop.rect
    zones = {}
    for zone, (zx, zy) in ZONES.items():
        best = None
        for dx, dy in CANDIDATES:
            sx, sy = x0 + (zx + dx) * (x1 - x0), y0 + (zy + dy) * (y1 - y0)
            ox, oy = unrotate_point(sx, sy, crop.angle, w, h)
            p = _patch(img, int(oy * h), int(ox * w), parity)
            if p is None:
                continue
            level = float(p.mean()) / top
            if not LEVEL[0] <= level <= LEVEL[1]:
                continue
            s = _smoothness(p)
            if best is None or s < best[0]:
                best = (s, level, p)
        if best is None:
            zones[zone] = None
            continue
        s, level, p = best
        f_lat, spec = _radial(_psd(p))
        f_mm = f_lat / step_mm
        band = spec[(f_mm >= BAND[0]) & (f_mm <= BAND[1])].mean()
        floor = spec[f_lat >= FLOOR_FRAC * 0.5].mean()
        above = np.nonzero(spec > 2 * floor)[0]
        zones[zone] = {"level": level, "smooth": s, "band": band, "floor": floor, "ratio": band / floor,
                       "cutoff": float(f_mm[above.max()]) if above.size else 0.0,
                       "f_mm": f_mm.tolist(), "spec": spec.tolist()}
    return {"name": Path(path).name, "focus": fr.width, "field": fr.field, "left": fr.left, "right": fr.right,
            "verdict": fr.verdict, "mag": mag, "nyquist": 0.5 / step_mm, "zones": zones}


def _spearman(a, b) -> float | None:
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 4:
        return None
    x, y = np.array(pairs).T
    rx, ry = np.argsort(np.argsort(x)), np.argsort(np.argsort(y))
    return float(np.corrcoef(rx, ry)[0, 1])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("roll", type=Path)
    ap.add_argument("--only", nargs="+", default=None)
    ap.add_argument("--csv", type=Path, default=None, help="por foto y zona (por defecto <rollo>/grano.csv)")
    ap.add_argument("--spectra", type=Path, default=None, help="espectros radiales completos (opcional)")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    st = load_state(a.roll)
    if st is None:
        print(f"{a.roll} no está analizado: abrilo en la app o corré negconv convert primero.")
        return 1
    names = [n for n in sorted(st.frames) if (a.roll / n).exists() and st.frames[n].get("crop")]
    if a.only:
        names = [n for n in names if n in set(a.only)]
    jobs = [(str(a.roll / n), st.frames[n]["crop"], st.wb) for n in names]
    with ProcessPoolExecutor(max_workers=a.workers) as ex:
        res = list(ex.map(measure, jobs))

    out = a.csv or a.roll / "grano.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["foto", "foco_px", "campo_px", "izq_px", "der_px", "veredicto", "magnif", "zona",
                     "nivel", "liso", "banda", "piso", "ratio", "corte_cmm"])
        for r in res:
            for zone, z in r["zones"].items():
                base = [r["name"], r["focus"], r["field"], r["left"], r["right"], r["verdict"], r["mag"], zone]
                if z is None:
                    wr.writerow(base + [""] * 6)
                else:
                    wr.writerow(base + [f"{z['level']:.3f}", f"{z['smooth']:.4f}", f"{z['band']:.4g}",
                                        f"{z['floor']:.4g}", f"{z['ratio']:.3f}", f"{z['cutoff']:.1f}"])
    if a.spectra:
        with open(a.spectra, "w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(["foto", "zona", "f_cmm", "potencia"])
            for r in res:
                for zone, z in r["zones"].items():
                    if z:
                        for f, p in zip(z["f_mm"], z["spec"]):
                            wr.writerow([r["name"], zone, f"{f:.2f}", f"{p:.5g}"])

    print(f"Banda del grano {BAND[0]:.0f}–{BAND[1]:.0f} ciclos/mm · Nyquist de la medición "
          f"~{np.median([r['nyquist'] for r in res]):.0f} ciclos/mm sobre el film")
    print(f"{'foto':<14}{'foco':>6}{'campo':>7}   ratio centro / esquinas (mediana)   corte centro")
    for r in res:
        c = r["zones"]["centro"]
        corners = [r["zones"][k]["ratio"] for k in ZONES if k != "centro" and r["zones"][k]]
        fmt = lambda v: f"{v:5.1f}" if v is not None else "    –"  # noqa: E731
        print(f"{r['name']:<14}{fmt(r['focus'])} {fmt(r['field'])}   "
              f"{fmt(c['ratio'] if c else None)} / {fmt(float(np.median(corners)) if corners else None)}"
              f"{'':22}{fmt(c['cutoff'] if c else None)}")
    rc = _spearman([r["focus"] for r in res], [r["zones"]["centro"]["ratio"] if r["zones"]["centro"] else None
                                              for r in res])
    rf = _spearman([r["field"] for r in res],
                   [float(np.median([z["ratio"] for k, z in r["zones"].items() if k != "centro" and z]))
                    if any(z for k, z in r["zones"].items() if k != "centro") else None for r in res])
    print(f"Spearman foco ↔ ratio del centro: {rc:+.2f}" if rc is not None else "Spearman: pocas fotos")
    if rf is not None:
        print(f"Spearman borde del campo ↔ ratio de las esquinas: {rf:+.2f}")
    print("(Negativo = más desenfoque, menos grano: lo esperado si la métrica sirve.)")
    print(f"Detalle: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
