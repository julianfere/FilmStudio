"""Detección de la base del film (zona sin imagen: máscara + velo).

Se trabaja sobre una versión reducida y lineal de cada foto. En la franja del
borde (donde están el margen del film, las perforaciones y el portanegativos)
se buscan zonas planas, se agrupan por color y se elige el grupo que
corresponde a la base: el más claro que NO sea luz directa del LED (que pasa
por las perforaciones o por huecos del portanegativos).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import json

import cv2
import numpy as np

ANALYSIS_LONG_SIDE = 800
BLOCK = 8
BAND = 0.22  # fracción exterior de cada lado considerada "borde"
FLAT_TOL = 0.04  # desvío relativo máximo de un bloque plano
MERGE_TOL = 0.035  # distancia máx. (log10, por canal) dentro de un grupo
CLIP_LEVEL = 0.97
DARK_LEVEL = 0.01
MIN_CLUSTER_FRAC = 0.01
CHROMA_TOL = 0.025  # log10: mismo color que la luz directa
BACKLIGHT_SPAN = 1.8  # bordes de perforación: hasta 1,8× más oscuros que la luz directa
LEAK_RATIO = 1.15  # cualquier cosa casi tan clara como la luz directa no es film
BIG_FRAC = 0.3


class BaseNotFound(RuntimeError):
    pass


@dataclass
class Cluster:
    rgb: np.ndarray  # mediana lineal (3,)
    count: int
    mask: np.ndarray = field(repr=False)  # bloques que lo forman (gh, gw)

    @property
    def lum(self) -> float:
        return float(self.rgb.mean())

    @property
    def chroma(self) -> np.ndarray:
        """Color en log10 relativo a su media (independiente del brillo)."""
        return _chroma(self.rgb)


@dataclass
class BaseEstimate:
    rgb: list[float]
    confidence: float  # 0–1
    note: str = ""
    leak_rgb: list[float] | None = None
    mask: np.ndarray | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        d = {"rgb": [float(v) for v in self.rgb], "confidence": float(self.confidence), "note": self.note}
        if self.leak_rgb is not None:
            d["leak_rgb"] = [float(v) for v in self.leak_rgb]
        return d


def downscale(img: np.ndarray, long_side: int = ANALYSIS_LONG_SIDE) -> np.ndarray:
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    if s >= 1:
        return img
    return cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)


def _block_stats(img: np.ndarray, bs: int = BLOCK):
    h, w = img.shape[:2]
    gh, gw = h // bs, w // bs
    b = img[: gh * bs, : gw * bs].reshape(gh, bs, gw, bs, 3)
    mean = b.mean(axis=(1, 3))
    lum = b.mean(axis=4)
    rel = lum.std(axis=(1, 3)) / np.maximum(lum.mean(axis=(1, 3)), 1e-6)
    return mean, rel


def _band_mask(gh: int, gw: int, band: float) -> np.ndarray:
    yy, xx = np.mgrid[0:gh, 0:gw]
    cy, cx = (yy + 0.5) / gh, (xx + 0.5) / gw
    return (cy < band) | (cy > 1 - band) | (cx < band) | (cx > 1 - band)


def find_clusters(small: np.ndarray, gain: float = 1.0, band: float = BAND) -> list[Cluster]:
    """Grupos de bloques planos del borde, ordenados de más claro a más oscuro.

    La saturación se evalúa sobre los valores originales; `gain` (normalización
    de exposición del rollo) se aplica después a los colores de los grupos.
    """
    mean, rel = _block_stats(small)
    gh, gw = rel.shape
    ok = _band_mask(gh, gw, band) & (rel < FLAT_TOL)
    ok &= mean.max(axis=2) < CLIP_LEVEL
    ok &= mean.min(axis=2) > DARK_LEVEL
    mean = mean * gain
    idx = np.flatnonzero(ok)
    if idx.size == 0:
        return []
    cols = np.log10(mean.reshape(-1, 3)[idx])
    order = np.argsort(-cols.mean(axis=1))
    unassigned = np.ones(idx.size, bool)
    clusters: list[Cluster] = []
    min_count = max(3, int(MIN_CLUSTER_FRAC * idx.size))
    for i in order:
        if not unassigned[i]:
            continue
        near = unassigned & (np.abs(cols - cols[i]).max(axis=1) <= MERGE_TOL)
        # Recentrar una vez en la mediana para no depender del bloque semilla.
        center = np.median(cols[near], axis=0)
        near = unassigned & (np.abs(cols - center).max(axis=1) <= MERGE_TOL)
        unassigned &= ~near
        if near.sum() < min_count:
            continue
        m = np.zeros(gh * gw, bool)
        m[idx[near]] = True
        clusters.append(
            Cluster(rgb=10 ** np.median(cols[near], axis=0), count=int(near.sum()), mask=m.reshape(gh, gw))
        )
    clusters.sort(key=lambda c: -c.lum)
    return clusters


def _chroma(rgb) -> np.ndarray:
    lg = np.log10(np.maximum(np.asarray(rgb, dtype=np.float64), 1e-6))
    return lg - lg.mean()


def is_backlight_like(c: Cluster, backlight: np.ndarray) -> bool:
    """Luz directa del LED o borde difuso de una perforación.

    Tiene el mismo color que la luz directa (solo cambia el brillo) y está
    cerca de su nivel. La base del film siempre tiñe la luz: en C-41/ECN-2 la
    máscara naranja quita azul; en B/N el soporte suele dar un tinte leve, y
    además la base+velo queda bastante más oscura que la luz directa.
    """
    same_color = np.abs(c.chroma - _chroma(backlight)).max() < CHROMA_TOL
    near_level = c.lum >= float(np.mean(backlight)) / BACKLIGHT_SPAN
    too_bright = c.lum >= float(np.mean(backlight)) / LEAK_RATIO
    return (same_color and near_level) or too_bright


def estimate_backlight(frames: list[list[Cluster]]) -> np.ndarray | None:
    """Nivel de la luz directa en el rollo: el grupo más claro típico de las fotos.

    En un portanegativos de 35 mm las perforaciones casi siempre se ven, así que
    el grupo más claro de cada foto suele ser luz directa. Se toman los que
    están cerca del más alto para ignorar fotos donde quedó saturada.
    """
    tops = np.array([fr[0].rgb for fr in frames if fr])
    if len(tops) == 0:
        return None
    lum = tops.mean(axis=1)
    ref = np.percentile(lum, 75)
    sel = tops[lum >= ref / 1.2]
    return np.median(sel, axis=0)


def pick_base(clusters: list[Cluster], backlight: np.ndarray | None) -> BaseEstimate:
    """Elige la base entre los grupos de una foto."""
    if not clusters:
        raise BaseNotFound("no hay zonas planas en el borde")
    if backlight is None:
        backlight = clusters[0].rgb
    leaks = [c for c in clusters if is_backlight_like(c, backlight)]
    rest = [c for c in clusters if not is_backlight_like(c, backlight)]
    if not rest:
        raise BaseNotFound("solo se ve luz directa en el borde")
    # La base puede quedar partida en varios grupos por luz despareja: se toma
    # el más claro que tenga un tamaño comparable al mayor.
    big = max(c.count for c in rest)
    base = next(c for c in rest if c.count >= BIG_FRAC * big)
    total = sum(c.count for c in rest)
    film_share = sum(c.count for c in rest if c.lum >= base.lum / 1.3) / total
    conf = float(np.clip(film_share * 2, 0, 1))
    if not leaks:
        conf *= 0.6  # sin luz directa de referencia, menos seguro
    return BaseEstimate(
        rgb=[float(v) for v in base.rgb],
        confidence=conf,
        leak_rgb=None if not leaks else [float(v) for v in leaks[0].rgb],
        mask=base.mask,
    )


def detect_base(small: np.ndarray, backlight: np.ndarray | None = None) -> BaseEstimate:
    """Estima la base en una sola foto (imagen lineal reducida)."""
    return pick_base(find_clusters(small), backlight)


def base_from_rect(img: np.ndarray, rect: tuple[int, int, int, int], scale: float = 1.0) -> list[float]:
    """Base manual: mediana de una zona (x, y, w, h) en píxeles de resolución completa.

    `scale` convierte de resolución completa a la de `img` (0.5 para half_size).
    """
    x, y, w, h = (round(v * scale) for v in rect)
    H, W = img.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + max(1, w)), min(H, y + max(1, h))
    if x1 <= x0 or y1 <= y0:
        raise ValueError(f"la zona {rect} queda fuera de la imagen")
    return [float(v) for v in np.median(img[y0:y1, x0:x1].reshape(-1, 3), axis=0)]


def load_base_file(path: str | Path) -> list[float]:
    """Lee una base de `{"rgb": [...]}` o de un `.negconv.json` previo."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if "base" in data and isinstance(data["base"], dict):
        data = data["base"]
    rgb = data.get("rgb")
    if not (isinstance(rgb, list) and len(rgb) == 3 and all(float(v) > 0 for v in rgb)):
        raise ValueError(f"{path}: se esperaba {{'rgb': [r, g, b]}} con valores > 0")
    return [float(v) for v in rgb]


def combine_bases(estimates: list[BaseEstimate]) -> BaseEstimate:
    """Base del rollo: mediana ponderada por confianza de las bases de cada foto."""
    good = [e for e in estimates if e.confidence > 0]
    if not good:
        raise BaseNotFound("ninguna foto del rollo tiene una base reconocible")
    lg = np.log10(np.array([e.rgb for e in good]))
    w = np.array([e.confidence for e in good])
    med = np.array([_weighted_median(lg[:, c], w) for c in range(3)])
    spread = np.abs(lg - med).max(axis=1)
    agree = float(w[spread < 0.05].sum() / w.sum())
    return BaseEstimate(rgb=[float(v) for v in 10**med], confidence=agree, note=f"{len(good)} fotos")


def _weighted_median(v: np.ndarray, w: np.ndarray) -> float:
    o = np.argsort(v)
    cw = np.cumsum(w[o])
    return float(v[o][np.searchsorted(cw, cw[-1] / 2)])


def looks_bw(rgb) -> bool:
    """La base de B/N es casi neutra; la de color tiene la máscara naranja (mucho menos azul que rojo)."""
    r, _, b = (float(v) for v in rgb)
    return b / max(r, 1e-6) > 0.7
