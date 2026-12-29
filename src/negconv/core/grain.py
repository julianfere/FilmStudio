"""Foco por el grano de la película, para tomas sin perforaciones enteras a la vista (fase 9).

Mide la energía del grano (15–30 ciclos/mm sobre el film, menos el piso de ruido) en el verde crudo, sin demosaico, en
varias zonas. **Es relativo**: el valor depende de la película y de la densidad del lugar, así que solo dice algo al
comparar tomas del mismo negativo. Con una serie de foco da la mejor posición y si la cámara está paralela.

Validado con una serie B/N (docs/plan/fase-9.md). Sin validar en color ni entre fotos distintas.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
import rawpy

from .base import looks_bw
from .focus import PIXEL_UM
from .tight import pitch_magnification

N = 256  # lado del recorte en la grilla girada (≈ 362 px del sensor, ~2,3 mm de film)
BAND = (15.0, 30.0)  # ciclos/mm sobre el film
FLOOR_FRAC = 0.9  # piso: de 0,9 × Nyquist de la grilla girada para arriba
BINS = 32
LEVEL = (0.10, 0.85)  # señal aceptada, fracción del percentil 99,5 del verde
DEFAULT_MAG = 0.63
DARK = 0.12  # verde más claro por debajo de esto: el ruido tapa el grano
ZONES = {"sup-izq": (0.2, 0.2), "sup-centro": (0.5, 0.15), "sup-der": (0.8, 0.2), "centro": (0.5, 0.5),
         "inf-izq": (0.2, 0.8), "inf-centro": (0.5, 0.85), "inf-der": (0.8, 0.8)}
CORNERS = ("sup-izq", "sup-der", "inf-izq", "inf-der")
OFFSETS = [(dx, dy) for dx in (-0.07, 0.0, 0.07) for dy in (-0.09, 0.0, 0.09)]

MM_PER_STEP = 0.3  # distancia cámara–film por paso de la serie (120 unidades de MfDrive), estimado en 9a
MIN_DROP = 0.2  # lo que tiene que caer la curva a dos pasos del máximo para creerle
TILT_STEPS = 1.0  # diferencia entre lados opuestos que se avisa
CURVE_STEPS = 1.5  # ídem entre el centro y las esquinas
SAME_CC = 0.95  # correlación mínima para decir que es el mismo negativo, y corrimiento máximo (fracción del ancho)
SAME_SHIFT = 0.01


@dataclass
class GrainShot:
    """Lo que se mide de una toma."""

    values: dict[str, float]  # zona/n -> energía del grano
    level: float  # verde más claro, fracción de la escala
    color: bool
    magnification: float | None
    centers: dict[str, tuple[int, int]] = field(repr=False, default_factory=dict)
    thumb: np.ndarray | None = field(repr=False, default=None)
    match: float = 1.0  # correlación con la toma de referencia de la serie

    def zone(self, name: str) -> float | None:
        v = [x for k, x in self.values.items() if k.split("/")[0] == name]
        return float(np.median(v)) if v else None


# ------------------------------------------------------------------ medición


def _load(path) -> tuple[np.ndarray, int, float, bool]:
    """(crudo sin negro, paridad del verde, escala máxima, ¿es color?)."""
    with rawpy.imread(str(path)) as raw:
        desc, pat = raw.color_desc.decode(), raw.raw_pattern
        greens = [(r, c) for r in range(2) for c in range(2) if desc[pat[r, c]] == "G"]
        if not greens:
            raise ValueError("el sensor no tiene patrón de Bayer")
        r, c = greens[0]
        black = int(raw.black_level_per_channel[pat[r, c]])
        img = raw.raw_image_visible.astype(np.float32) - black
        wb = raw.daylight_whitebalance
        rgb = {}
        for rr in range(2):
            for cc in range(2):
                rgb[desc[pat[rr, cc]]] = float(np.median(img[rr::16, cc::16])) * wb[pat[rr, cc]]
        color = not looks_bw((max(rgb.get("R", 1), 1), max(rgb.get("G", 1), 1), max(rgb.get("B", 1), 1)))
        return img, (r + c) % 2, float(raw.white_level - black), color


_I, _J = np.mgrid[0:N, 0:N]
_WIN = np.outer(np.hanning(N), np.hanning(N))
_EDGES = np.linspace(0.02, 0.5, BINS + 1)
_FREQ = (_EDGES[:-1] + _EDGES[1:]) / 2
_IDX = np.digitize(np.hypot(_J - N // 2, _I - N // 2).ravel() / N, _EDGES) - 1
_OK = (_IDX >= 0) & (_IDX < BINS)
_COUNTS = np.maximum(np.bincount(_IDX[_OK], minlength=BINS), 1)
_X = (_J - (N - 1) / 2) / np.sqrt(((_J - (N - 1) / 2) ** 2).sum())
_Y = (_I - (N - 1) / 2) / np.sqrt(((_I - (N - 1) / 2) ** 2).sum())


def _patch(img: np.ndarray, y: int, x: int, parity: int) -> np.ndarray | None:
    """Verdes N×N en la grilla girada 45°: nada interpolado, frecuencias hasta ~0,35 ciclos/px."""
    if (y + x - N) % 2 != parity:
        x += 1
    r, c = y + _I - _J, x + _I + _J - N
    if r.min() < 0 or c.min() < 0 or r.max() >= img.shape[0] or c.max() >= img.shape[1]:
        return None
    return img[r, c]


def _grain(p: np.ndarray, step_mm: float) -> float:
    p = p.astype(np.float64) / max(float(p.mean()), 1e-6) - 1.0
    p = p - p.mean()
    p = p - (p * _X).sum() * _X - (p * _Y).sum() * _Y  # saca el gradiente
    f = np.fft.fftshift(np.fft.fft2(p * _WIN))
    psd = np.abs(f) ** 2 / (_WIN**2).sum()
    spec = np.bincount(_IDX[_OK], psd.ravel()[_OK], BINS) / _COUNTS
    mm = _FREQ / step_mm
    return float(spec[(mm >= BAND[0]) & (mm <= BAND[1])].mean() - spec[_FREQ >= FLOOR_FRAC * 0.5].mean())


def _thumb(green: np.ndarray) -> np.ndarray:
    """Miniatura 1/8 normalizada, sin el detalle fino: para alinear tomas con distinto foco."""
    lg = cv2.GaussianBlur(np.log(np.maximum(green, 1.0)), (0, 0), 3)
    return ((lg - lg.mean()) / max(float(lg.std()), 1e-6)).astype(np.float32)


def register(ref: np.ndarray, cur: np.ndarray) -> tuple[np.ndarray, float]:
    """Transformación de px de `ref` a px de `cur` (miniaturas) y correlación; 0 si no se parecen."""
    w = np.eye(2, 3, dtype=np.float32)
    if ref.shape != cur.shape:
        return w, 0.0
    try:
        cc, w = cv2.findTransformECC(ref, cur, w, cv2.MOTION_AFFINE,
                                     (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6), None, 5)
    except cv2.error:  # no converge: son imágenes distintas
        return np.eye(2, 3, dtype=np.float32), 0.0
    return w, float(cc)


def measure_shot(path: str | Path, ref: GrainShot | None = None) -> GrainShot:
    """Grano por zona. Con `ref`, mide en los mismos lugares del film (el foco cambia un poco la escala)."""
    img, parity, white, color = _load(path)
    h, w = img.shape
    small = cv2.resize(img[0::2, parity::2], None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    level = float(np.percentile(img[0::2, parity::2][::2, ::2], 99.9)) / white
    if ref is None:
        view = cv2.resize(small, (800, round(800 * h / w)), interpolation=cv2.INTER_AREA)
        mag = pitch_magnification(np.log10(np.maximum(view, 1.0) / white).astype(np.float32))
        top = float(np.percentile(img[::4, ::4], 99.5))
        centers = {}
        for zone, (zx, zy) in ZONES.items():
            for i, (dx, dy) in enumerate(OFFSETS):
                cx, cy = int((zx + dx) * w), int((zy + dy) * h)
                p = _patch(img, cy, cx, parity)
                if p is not None and LEVEL[0] <= float(p.mean()) / max(top, 1.0) <= LEVEL[1]:
                    centers[f"{zone}/{i}"] = (cx, cy)
    else:
        mag, centers = ref.magnification, ref.centers
    thumb = _thumb(small)
    warp, cc = (np.eye(2, 3), 1.0) if ref is None else register(ref.thumb, thumb)
    step_mm = np.sqrt(2) * PIXEL_UM / (mag or DEFAULT_MAG) / 1000.0
    values = {}
    for key, (cx, cy) in centers.items():
        x, y = warp @ np.array([cx / 8, cy / 8, 1.0])
        p = _patch(img, int(round(y * 8)), int(round(x * 8)), parity)
        if p is not None:
            values[key] = _grain(p, step_mm)
    return GrainShot(values, level, color, None if mag is None else float(mag), centers, thumb, cc)


def compare(shot: GrainShot, other: GrainShot) -> float | None:
    """Cuánto grano tiene `shot` respecto de `other` (1 = igual), o None si no son del mismo negativo y encuadre."""
    if shot.thumb is None or other.thumb is None:
        return None
    warp, cc = register(other.thumb, shot.thumb)
    h, w = shot.thumb.shape
    p = warp @ np.array([[0, w, 0, w], [0, 0, h, h], [1, 1, 1, 1]], float)
    if cc < SAME_CC or np.abs(p - np.array([[0, w, 0, w], [0, 0, h, h]])).max() > SAME_SHIFT * w:
        return None
    r = []
    for zone in ZONES:
        a, b = shot.zone(zone), other.zone(zone)
        if a is not None and b is not None and max(a, b) > 0:
            r.append((max(a, 0.0), max(b, 0.0)))
    if not r:
        return None
    a, b = np.array(r).T
    scale = np.maximum(a, b)
    return float((a / scale).mean() / max(float((b / scale).mean()), 1e-6))


# ------------------------------------------------------------------ serie de foco


@dataclass
class SeriesResult:
    steps: list[int]
    curves: dict[str, list[float]]  # zona -> grano por paso, 1 = su máximo
    peaks: dict[str, float]  # zona -> paso de mejor foco (solo las que tienen un máximo claro)
    best: float | None  # paso que reparte mejor el foco en todo el cuadro
    notes: list[str]
    color: bool = False
    magnification: float | None = None

    @property
    def ok(self) -> bool:
        return self.best is not None


def _peak(steps: list[int], v: np.ndarray) -> tuple[float, bool]:
    """Paso del máximo (interpolado) y si es claro: adentro de la serie y con caída a los dos lados."""
    k = int(np.argmax(v))
    peak, inside = float(steps[k]), 0 < k < len(v) - 1
    if inside:
        den = v[k - 1] - 2 * v[k] + v[k + 1]
        if den < 0:
            peak += 0.5 * float((v[k - 1] - v[k + 1]) / den)
    drops = [v[k] - v[j] for j in (max(k - 2, 0), min(k + 2, len(v) - 1))]
    return peak, bool(inside and v[k] > 0 and min(drops) >= MIN_DROP * v[k])


def analyze_series(steps: list[int], shots: list[GrainShot]) -> SeriesResult:
    """`shots` en el mismo orden que `steps`, medidas contra una misma referencia."""
    if len(steps) < 5:
        raise ValueError("la serie quedó corta: hacen falta al menos 5 tomas")
    moved = [s for s, g in zip(steps, shots) if g.match < 0.8]
    if moved:
        raise ValueError("el negativo o la cámara se movieron durante la serie (o cambió la luz): repetila")
    keep = set.intersection(*(set(g.values) for g in shots))
    curves, peaks = {}, {}
    for zone in ZONES:
        keys = [k for k in keep if k.split("/")[0] == zone]
        if len(keys) < 2:
            continue
        v = np.array([np.median([g.values[k] for k in keys]) for g in shots])
        if v.max() <= 0:
            continue
        peak, clear = _peak(steps, v)
        curves[zone] = [float(x) for x in np.clip(v / v.max(), 0, 1)]
        if clear:
            peaks[zone] = peak
    best = None
    if "centro" in peaks or len(peaks) >= 3:
        mean = np.mean([curves[z] for z in peaks], axis=0)
        best, inside = _peak(steps, mean)[0], 0 < int(np.argmax(mean)) < len(steps) - 1
        if not inside:
            best = None
    color = shots[0].color
    return SeriesResult(list(steps), curves, peaks, best, _notes(peaks, curves, best, shots), color,
                        shots[0].magnification)


def _num(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def _notes(peaks: dict, curves: dict, best: float | None, shots: list[GrainShot]) -> list[str]:
    notes = []
    if best is None:
        why = ("La toma es muy oscura: subí el ISO o la luz." if shots[0].level < DARK else
               "Puede que el foco esté lejos (probá el autofoco antes) o que el cuadro tenga poco grano a la vista.")
        notes.append("No hay un máximo claro en la serie. " + why)
    else:
        missing = [z for z in ZONES if z not in peaks]
        if missing:
            notes.append(f"Sin máximo claro en {len(missing)} de {len(ZONES)} zonas: no se cuentan.")
    tilted = False
    vert = [(f"sup-{c}", f"inf-{c}") for c in ("izq", "centro", "der")]
    horiz = [(f"{r}-izq", f"{r}-der") for r in ("sup", "inf")]
    for pairs, names in ((vert, "de arriba y el de abajo"), (horiz, "de la izquierda y el de la derecha")):
        d = [peaks[a] - peaks[b] for a, b in pairs if a in peaks and b in peaks]
        if len(d) >= 2 and abs(float(np.mean(d))) > TILT_STEPS:
            tilted = True
            gap = abs(float(np.mean(d)))
            notes.append(f"El mejor foco {names} están a {_num(gap)} pasos (~{_num(gap * MM_PER_STEP)} mm, estimado): "
                         "la cámara y el film no están paralelos.")
    corners = [peaks[z] for z in CORNERS if z in peaks]
    if "centro" in peaks and len(corners) >= 3:
        d = abs(peaks["centro"] - float(np.mean(corners)))
        if d > CURVE_STEPS:
            notes.append(f"El centro y las esquinas enfocan a {_num(d)} pasos de distancia: film combado o curvatura "
                         "del lente. El foco recomendado reparte la diferencia; aplanar el film ayuda más.")
    if best is not None and not tilted and len(notes) == 0:
        notes.append("Todas las zonas enfocan casi en la misma posición: la cámara está paralela al film.")
    if shots[0].color:
        notes.append("La medición por grano no está validada en color: confirmá el foco a ojo, ampliando la toma.")
    return notes


def measure_series(paths: list[Path], steps: list[int], workers: int = 3, on_progress=None) -> SeriesResult:
    """Mide las tomas de una serie (~1 s cada una) y busca el mejor foco."""
    if len(paths) != len(steps) or not paths:
        raise ValueError("la serie está vacía")
    k = min(range(len(steps)), key=lambda i: abs(steps[i]))
    ref = measure_shot(paths[k])
    if not ref.values:
        raise ValueError("no hay zonas medibles: la toma está muy oscura o casi no hay imagen")
    done = 1
    if on_progress:
        on_progress(done, len(paths))
    out: list[GrainShot | None] = [None] * len(paths)
    out[k] = ref
    with ThreadPoolExecutor(max_workers=workers) as ex:  # rawpy, numpy y OpenCV sueltan el GIL
        futs = {i: ex.submit(measure_shot, p, ref) for i, p in enumerate(paths) if i != k}
        for i, f in futs.items():
            out[i] = f.result()
            done += 1
            if on_progress:
                on_progress(done, len(paths))
    return analyze_series(steps, out)
