"""Cuadro y base cuando el cuadro casi llena la toma (50 mm con tubos, ~0,62×: márgenes de 0,2–1 mm).

Ahí no sirven los supuestos de `frame.py` y `base.py`: las perforaciones no se ven o están cortadas, el margen es
más angosto que los bloques con que se busca la base y los bordes caen en la franja que la detección normal ignora.

Un borde del cuadro se reconoce por lo que tiene del lado de AFUERA: film sin exponer. Es lo más claro que puede ser
el film (ninguna parte de la imagen es más clara), y es parejo a todo lo largo. Una línea de la escena casi nunca
cumple las dos cosas. Los cuatro bordes comparten el ángulo, y el tamaño del cuadro (36 × 24 mm) se conoce por la
magnificación: con un borde a la vista se ubica el opuesto.

Medidas en px de la imagen de análisis (~800 px de lado largo). Coordenadas y ángulo, como en `frame.py`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .base import BaseEstimate
from .frame import FrameDetection, _log_lum, rotate_canvas

SENSOR_MM = 23.5  # lado largo del sensor
FRAME_MM = (36.4, 24.4)  # ventanilla típica; la norma es 36 × 24, las medidas dan 24,5 de alto
PITCH_MM = 4.75  # paso entre perforaciones
MIN_MAG = 0.575  # desde acá las perforaciones ya no entran enteras arriba y abajo
MAX_MAG = 0.80
DEFAULT_MAG = 0.64  # sin nada que la mida
MAX_TILT = 3.0
SPAN_TOL = 0.03  # cuánto difiere la ventanilla de cada cámara
GOOD = 0.30  # puntaje de un borde confiable
SIDE_DROP = 0.10  # densidad: un lado así de más oscuro que el mismo lado en el rollo no es film sin exponer
ANY_DROP = 0.20  # ídem contra el lado más claro del rollo (la luz despareja llega a 0,15)
CUT_MM = 0.3  # falta más que esto: cuadro cortado
SIDES = ("superior", "derecho", "inferior", "izquierdo")


@dataclass
class TightEdges:
    """Lo que se ve en una foto, antes de combinarla con el rollo."""

    angle: float
    pos: list[float]  # arriba, derecha, abajo, izquierda; px sobre la imagen enderezada
    score: list[float]
    valid: list[float]  # x0, y0, x1, y1: film a la vista (sin el portanegativos), px
    shape: tuple[int, int]  # alto, ancho
    pitch_mag: float | None = None
    margin: list[list[float] | None] = field(default_factory=lambda: [None] * 4)  # RGB del film pegado a cada borde


def px_per_mm(mag: float, width: int) -> float:
    return mag * width / SENSOR_MM


def pitch_magnification(lg: np.ndarray) -> float | None:
    """Magnificación por el paso entre perforaciones, aunque estén cortadas por el borde de la foto."""
    h, w = lg.shape
    long_side = max(h, w)
    if h > w:
        lg, (h, w) = lg.T, (w, h)
    lo, hi = int(PITCH_MM * px_per_mm(0.45, long_side)), int(np.ceil(PITCH_MM * px_per_mm(MAX_MAG, long_side)))
    best = (0.0, None)
    for rows in (slice(0, 3), slice(4, 10), slice(12, 20), slice(h - 3, h), slice(h - 10, h - 4), slice(h - 20, h - 12)):
        p = lg[rows].mean(axis=0)
        p = np.clip(p - np.median(p), -0.15, 0.6)
        p = p - cv2.blur(p[None], (2 * hi + 1, 1), borderType=cv2.BORDER_REFLECT)[0]
        e = float((p**2).mean())
        if e < 4e-4:
            continue
        ac = np.array([(p[k:] * p[:-k]).mean() / e for k in range(lo - 1, hi + 2)])
        i = 1 + int(np.argmax(ac[1:-1]))
        if ac[i] <= best[0] or not (ac[i] >= ac[i - 1] and ac[i] >= ac[i + 1]):
            continue
        den = ac[i - 1] - 2 * ac[i] + ac[i + 1]
        best = (float(ac[i]), lo - 1 + i + (0.5 * (ac[i - 1] - ac[i + 1]) / den if den < 0 else 0.0))
    if best[1] is None or best[0] < 0.6:
        return None
    return best[1] / PITCH_MM * SENSOR_MM / long_side


def _valid_area(lg: np.ndarray) -> list[int]:
    """Recorta el portanegativos: filas y columnas del borde casi negras en todo su largo."""
    h, w = lg.shape
    dark = float(np.percentile(lg, 95)) - 1.35
    mid_y, mid_x = slice(h // 6, h - h // 6), slice(w // 6, w - w // 6)
    cols = np.percentile(lg[mid_y], 85, axis=0) < dark
    rows = np.percentile(lg[:, mid_x], 85, axis=1) < dark

    def run(flags: np.ndarray) -> int:
        n = int(np.argmin(flags)) if not flags.all() else 0
        return n if n < len(flags) // 4 else 0

    return [run(cols), run(rows), w - run(cols[::-1]), h - run(rows[::-1])]


def _side_bands(lg: np.ndarray, valid, depth: int) -> list[np.ndarray]:
    """Franja de cada lado como (profundidad, largo), con la fila 0 en el borde de la foto o del portanegativos."""
    x0, y0, x1, y1 = valid
    return [lg[y0 : y0 + depth, :], lg[:, x1 - depth : x1][:, ::-1].T, lg[y1 - depth : y1, :][::-1], lg[:, x0 : x0 + depth].T]


def _score_side(band: np.ndarray, spans: tuple[int, int], tan: float, level: float) -> np.ndarray:
    """Puntaje de borde de cada profundidad, con el film sin exponer del lado de afuera (menor profundidad)."""
    d, n = band.shape
    x = np.arange(*spans)
    shift = (x - (n - 1) / 2) * tan
    dd = np.arange(d)[:, None] + shift[None]
    lo = np.floor(dd).astype(int)
    f = (dd - lo).astype(np.float32)
    ok = (lo >= 0) & (lo + 1 < d)
    s = band[np.clip(lo, 0, d - 1), x] * (1 - f) + band[np.clip(lo + 1, 0, d - 1), x] * f
    out = np.zeros(d, np.float32)
    o, i = s[:-4], s[4:]  # 2 px afuera y 2 px adentro
    seen = ok[:-4] & ok[4:]
    cnt = seen.sum(axis=1)
    use = cnt > 0.6 * len(x)
    step = o - i
    smooth = cv2.blur(o.astype(np.float32), (61, 1))
    frac = lambda m: (m & seen).sum(axis=1) / np.maximum(cnt, 1)  # noqa: E731
    cov = frac(step > 0.02)
    never_darker = frac(step > -0.015)
    flat = frac(np.abs(o - smooth) < 0.02)
    bright = frac(o > level - 0.12)
    out[2:-2] = np.where(use, cov * never_darker**2 * flat**2 * bright, 0) * (cnt / len(x))
    return out


def _slope(band: np.ndarray, spans: tuple[int, int], tan: float, d0: int, half: int = 6, seg: int = 12) -> float:
    """Pendiente que le falta a `tan` para seguir el borde hallado a `d0` de profundidad (mediana de pendientes)."""
    d, n = band.shape
    xs, ys = [], []
    for x in range(spans[0], spans[1] - seg, seg):
        c = d0 + (x + seg / 2 - (n - 1) / 2) * tan
        lo = int(round(c)) - half
        if lo < 0 or lo + 2 * half + 1 > d:
            continue
        g = -np.diff(np.median(band[lo : lo + 2 * half + 1, x : x + seg], axis=1))  # de claro a oscuro hacia adentro
        g = np.clip(g, 0, None)
        if g.max() < 0.02:
            continue
        g = np.where(g > 0.4 * g.max(), g, 0)
        xs.append(x + seg / 2)
        ys.append(lo + 0.5 + float((g * np.arange(len(g))).sum() / g.sum()) - c)
    if len(xs) < 12:
        return 0.0
    x, y = np.array(xs), np.array(ys)
    i, j = np.triu_indices(len(x), k=len(x) // 4)
    return float(np.median((y[j] - y[i]) / (x[j] - x[i])))


def examine(small: np.ndarray) -> TightEdges:
    """Para el análisis de cada foto: si las perforaciones dicen que hay margen de sobra, no busca los bordes."""
    lg = _log_lum(small)
    mag = pitch_magnification(lg)
    if mag is not None and mag < MIN_MAG:
        h, w = lg.shape
        return TightEdges(0.0, [0.0, float(w), float(h), 0.0], [0.0] * 4, [0.0, 0.0, float(w), float(h)], (h, w), mag)
    return find_edges(small)


def find_edges(small: np.ndarray, max_tilt: float = MAX_TILT) -> TightEdges:
    """Bordes de una foto y base en el margen que se ve. Rápido (~0,3 s): no usa la magnificación."""
    lg = _log_lum(small)
    h, w = lg.shape
    valid = _valid_area(lg)
    depth = int(0.2 * min(h, w))
    x0, y0, x1, y1 = valid
    inner = lg[y0 + depth // 2 : y1 - depth // 2, x0 + depth // 2 : x1 - depth // 2]
    level = float(np.percentile(inner, 98))  # lo más claro de la imagen: a lo sumo, la base
    bands = _side_bands(lg, valid, depth)
    pad_x, pad_y = int(0.05 * (x1 - x0)), int(0.05 * (y1 - y0))
    spans = [(x0 + pad_x, x1 - pad_x), (y0 + pad_y, y1 - pad_y)] * 2
    # Signo del corrimiento de cada franja al enderezar con `angle` (positivo = antihorario)
    signs = (1.0, 1.0, -1.0, -1.0)

    def total(a: float):
        t = np.tan(np.radians(a))
        prof = [_score_side(b, sp, sg * t, level) for b, sp, sg in zip(bands, spans, signs)]
        return sum(float(p.max()) * (1.5 if k % 2 == 0 else 1.0) for k, p in enumerate(prof)), prof

    coarse = np.arange(-max_tilt, max_tilt + 1e-9, 0.2)
    best = max(coarse, key=lambda a: total(a)[0])
    fine = np.arange(best - 0.2, best + 0.2 + 1e-9, 0.05)
    val = np.array([total(a)[0] for a in fine])
    near = val >= val.max() - 0.02  # meseta: el medio
    angle = float(fine[near].mean())
    prof = total(angle)[1]
    slopes = [sg * _slope(b, sp, sg * float(np.tan(np.radians(angle))), int(np.argmax(p)))
              for b, sp, sg, p in zip(bands, spans, signs, prof) if p.max() >= GOOD]
    if slopes:  # el puntaje casi no cambia en ±0,2°: el ángulo fino sale de la recta de cada borde
        angle += float(np.clip(np.degrees(np.arctan(np.median(slopes))), -0.4, 0.4))
        prof = total(angle)[1]
    d = [int(np.argmax(p)) for p in prof]
    score = [float(p[k]) for p, k in zip(prof, d)]
    # El corrimiento se midió en el medio de cada lado; al rotar alrededor del centro, el lado queda a esa altura
    # medida sobre la vertical (horizontal) del centro, por el coseno (despreciable).
    pos = [y0 + d[0], x1 - 1 - d[1], y1 - 1 - d[2], x0 + d[3]]
    e = TightEdges(angle, [float(v) for v in pos], score, [float(v) for v in valid], (h, w), pitch_magnification(lg))
    e.margin = _margins(small, e)
    return e


def _margins(small: np.ndarray, e: TightEdges) -> list[list[float] | None]:
    """Color del film pegado a cada borde: entre 3 y 8 px (0,15–0,4 mm), después del desenfoque del borde y antes de
    las perforaciones, que empiezan a ~0,45 mm."""
    if small.shape[:2] != e.shape:
        small = cv2.resize(small, (e.shape[1], e.shape[0]), interpolation=cv2.INTER_AREA)
    r = rotate_canvas(small, e.angle)
    vx0, vy0, vx1, vy1 = (int(v) for v in e.valid)
    top, right, bottom, left = (int(round(v)) for v in e.pos)
    ax, ay = slice(max(left, vx0) + 20, min(right, vx1) - 20), slice(max(top, vy0) + 20, min(bottom, vy1) - 20)
    strips = [r[max(vy0, top - 7) : max(0, top - 2), ax], r[ay, right + 3 : min(vx1, right + 8)],
              r[bottom + 3 : min(vy1, bottom + 8), ax], r[ay, max(vx0, left - 7) : max(0, left - 2)]]
    out: list[list[float] | None] = []
    for s, sc in zip(strips, e.score):
        px = s.reshape(-1, 3)
        if sc < GOOD or len(px) < 300:
            out.append(None)
            continue
        out.append([float(v) for v in np.median(px, axis=0)])
    return out


def _lum(rgb, gain: float) -> float:
    return float(np.log10(max(float(np.mean(rgb)) * gain, 1e-6)))


def reject_false_edges(edges: list[TightEdges], gains: list[float]) -> None:
    """Descarta los bordes cuyo lado de afuera es más oscuro que el film sin exponer del rollo: son líneas de la
    escena. Compara cada lado con el mismo lado de las otras fotos, porque la luz no es igual en todo el cuadro."""
    lum = [[None if m is None else _lum(m, g) for m in e.margin] for e, g in zip(edges, gains)]
    every = [v for row in lum for v in row if v is not None]
    if not every:
        return
    top = float(np.percentile(every, 80))
    for k in range(4):
        same = [row[k] for row in lum if row[k] is not None]
        ref = float(np.median(same)) - SIDE_DROP if len(same) >= 4 else -np.inf
        for e, row in zip(edges, lum):
            if row[k] is not None and row[k] < max(ref, top - ANY_DROP):
                e.score[k], e.margin[k] = 0.0, None


def margin_base(e: TightEdges) -> BaseEstimate | None:
    """Base de una foto: el promedio de los lados con film a la vista. Ninguno solo sirve de referencia: con luz
    despareja, el film limpio de un lado y del otro difieren."""
    seen = [(m, s) for m, s in zip(e.margin, e.score) if m is not None and max(m) < 0.97]
    if not seen:
        return None
    lg = np.log10(np.maximum(np.array([m for m, _ in seen]), 1e-6))
    rgb = 10 ** lg.mean(axis=0)
    conf = min(1.0, max(s for _, s in seen) * (0.8 if len(seen) == 1 else 1.0))
    return BaseEstimate(rgb=[float(x) for x in rgb], confidence=float(conf), note="margen del cuadro")


def light_spread(edges: list[TightEdges], gains: list[float]) -> float:
    """Diferencia de luz entre lados del cuadro, en EV, vista en el film sin exponer (0 si no hay dos lados)."""
    d = [max(v) - min(v) for e, g in zip(edges, gains)
         if len(v := [_lum(m, g) for m in e.margin if m is not None]) >= 2]
    return float(np.median(d)) / 0.30103 if d else 0.0


@dataclass
class TightRoll:
    """Geometría común del rollo: lo que no cambia es la cámara; el film se corre a lo largo y se inclina algo."""

    mag: float
    measured: bool  # la magnificación se midió (si no, es la supuesta)
    size: tuple[float, float]  # ancho, alto del cuadro, px
    center_y: float | None
    angle: float


def roll_geometry(edges: list[TightEdges]) -> TightRoll:
    h, w = edges[0].shape
    mags = [e.pitch_mag for e in edges if e.pitch_mag]
    spans = np.array([e.pos[2] - e.pos[0] for e in edges if min(e.score[0], e.score[2]) >= GOOD])
    if mags:
        mag, measured = float(np.median(mags)), True
    elif len(spans):
        mag, measured = float(np.median(spans)) / FRAME_MM[1] * SENSOR_MM / w, True
        measured = MIN_MAG * 0.97 <= mag <= MAX_MAG
        mag = mag if measured else DEFAULT_MAG
    else:
        mag, measured = DEFAULT_MAG, False
    k = px_per_mm(mag, w)
    size = [FRAME_MM[0] * k, FRAME_MM[1] * k]
    for axis, (a, b) in enumerate(((3, 1), (0, 2))):  # tamaño real de la ventanilla, si se ve en varias fotos
        s = np.array([e.pos[b] - e.pos[a] for e in edges if min(e.score[a], e.score[b]) >= GOOD])
        s = s[np.abs(s / size[axis] - 1) < SPAN_TOL]
        if len(s):
            size[axis] = float(np.median(s))
    cy = []
    for e in edges:
        if e.score[0] >= GOOD:
            cy.append(e.pos[0] + size[1] / 2)
        if e.score[2] >= GOOD:
            cy.append(e.pos[2] - size[1] / 2)
    sure = [e.angle for e in edges if max(e.score[0], e.score[2]) >= GOOD]
    return TightRoll(mag, measured, (size[0], size[1]), float(np.median(cy)) if cy else None,
                     float(np.median(sure)) if sure else 0.0)


def is_tight(edges: list[TightEdges], holes: list[int | None]) -> bool:
    """El rollo se escaneó con el cuadro casi lleno. `holes`: perforaciones enteras vistas en cada foto."""
    mags = [e.pitch_mag for e in edges if e.pitch_mag]
    if len(mags) >= max(1, len(edges) // 4):
        return MIN_MAG <= float(np.median(mags)) <= MAX_MAG
    spans = [e.pos[2] - e.pos[0] for e in edges if min(e.score[0], e.score[2]) >= GOOD]
    if spans and float(np.median(spans)) < 0.98 * FRAME_MM[1] * px_per_mm(MIN_MAG, edges[0].shape[1]):
        return False  # el cuadro entra con margen de sobra
    known = [n for n in holes if n is not None]
    return bool(known) and float(np.median(known)) == 0


def _axis(a: float, b: float, sa: float, sb: float, size: float, lo: float, hi: float, center: float | None):
    """Bordes de un eje. Devuelve (inicio, fin, visto) con lo que se ve y el tamaño conocido."""
    ga, gb = sa >= GOOD, sb >= GOOD
    if ga and gb:
        if abs((b - a) / size - 1) <= SPAN_TOL:
            return a, b, True
        ga, gb = sa >= sb, sb > sa  # se contradicen: vale el más claro
    if ga:
        return a, a + size, True
    if gb:
        return b - size, b, True
    c = center if center is not None else (lo + hi) / 2
    return c - size / 2, c + size / 2, False


def resolve(e: TightEdges, roll: TightRoll) -> FrameDetection:
    """Cuadro de una foto con lo que se ve en ella y la geometría del rollo."""
    h, w = e.shape
    vx0, vy0, vx1, vy1 = e.valid
    seen_angle = max(e.score[0], e.score[2]) >= GOOD or max(e.score) >= 0.6
    angle = e.angle if seen_angle else roll.angle
    left, right, ok_x = _axis(e.pos[3], e.pos[1], e.score[3], e.score[1], roll.size[0], vx0, vx1, None)
    top, bottom, ok_y = _axis(e.pos[0], e.pos[2], e.score[0], e.score[2], roll.size[1], vy0, vy1, roll.center_y)
    edges = [left / w, top / h, right / w, bottom / h]
    k = px_per_mm(roll.mag, w)
    lost = {"arriba": vy0 - top, "a la derecha": right - vx1, "abajo": bottom - vy1, "a la izquierda": vx0 - left}
    cut = [side for side, v in lost.items() if v > CUT_MM * k]
    reasons = []
    if not ok_x:
        reasons.append("no se ven los bordes izquierdo ni derecho")
    if not ok_y:
        reasons.append("no se ven los bordes de arriba ni de abajo" + (": altura del rollo" if roll.center_y else ""))
    if cut and (ok_x or ok_y):
        reasons.append(f"cuadro cortado en la toma: falta film {' y '.join(cut)}")
    rect = [max(left, vx0) / w, max(top, vy0) / h, min(right, vx1) / w, min(bottom, vy1) / h]
    return FrameDetection(angle=round(float(angle), 2), rect=[float(v) for v in rect], edge_scores=list(e.score),
                          doubtful=bool(reasons), reasons=reasons, edges=[float(v) for v in edges])
