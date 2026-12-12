"""Detección del frame: ángulo de inclinación y rectángulo de la imagen.

Se trabaja sobre la imagen lineal reducida del análisis (~800 px). Los bordes
del frame los marca la ventanilla de la cámara: son líneas rectas que cruzan
todo el lado del frame. El contenido de la foto rara vez tiene bordes así de
largos y rectos.

1. Ángulo: se prueba un rango de ángulos y se elige el que hace más
   "picudos" los perfiles de bordes por fila y por columna (los bordes rectos
   se suman en una sola fila o columna cuando están alineados).
2. Rectángulo: en la imagen enderezada, cada fila/columna recibe un puntaje
   según qué fracción de su largo es borde. Se eligen arriba/abajo e
   izquierda/derecha con ese puntaje y con la proporción esperada (36×24 mm).

Coordenadas: el recorte se expresa normalizado (0–1) sobre la imagen
enderezada, que se rota alrededor del centro y conserva el tamaño del lienzo.
Así vale igual para half_size y resolución completa.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

MAX_ANGLE = 5.0  # grados (el deslizador de la interfaz va de −5° a +5°)
FRAME_ASPECT = 1.5  # 36 × 24 mm
WORK_LONG_SIDE = 800
EDGE_SIGMA = 1.0
EDGE_T = 0.012  # log10/px: escalón mínimo para contar como borde
MARGIN = 0.012  # margen hacia adentro, fracción del lado corto
# Umbrales de "dudosa"
MIN_EDGE = 0.45  # cobertura mínima de cada borde
ASPECT_TOL = 0.08  # ± sobre 1,5
MIN_AREA = 0.30  # fracción del lienzo
SETTLE_MAX = 0.04  # lo máximo que se mete un borde por la sombra fuera de foco (fracción del lado corto)
SETTLE_FRAC = 0.2  # el borde se da por pasado al quedar a menos del 20 % del escalón
SETTLE_MIN_STEP = 0.02  # escalones menores (log10) no se corrigen
VIRTUAL_EDGE = 0.15  # puntaje de un borde fuera del lienzo
PEN_W = 2.0  # peso de la penalización por film sin imagen del lado de adentro
NONIMG_OVER = 0.1  # log10: bastante más claro que la base (perforaciones, fugas) no es imagen; la luz despareja mueve la base ~0,08
BASE_FLAT_TOL = 0.05  # log10: plano y a esta distancia de la base = margen sin exponer
BASE_FLAT_W = 0.1  # solo desempata: una sombra muy subexpuesta también es plana y cercana a la base
INNER_A, INNER_B = 3, 40  # franja de adentro que se mira (px a ~800 px): llega a las perforaciones
SIZE_TOL = 0.03  # el frame del rollo varía ±3 % entre fotos
DISAGREE = 0.04  # diferencia entre la detección libre y la del rollo
OK_EDGE = 0.7  # si las dos detecciones difieren, se confía en la del rollo solo con bordes así de claros


@dataclass
class Crop:
    """Recorte de una foto, en coordenadas normalizadas de la imagen enderezada."""

    angle: float = 0.0  # grados, positivo = antihorario (convención de OpenCV)
    rect: list[float] = field(default_factory=lambda: [0.0, 0.0, 1.0, 1.0])  # x0, y0, x1, y1
    aspect: str = "3:2"  # "3:2" | "libre"
    source: str = "auto"  # "auto" | "manual"
    doubtful: bool = False
    reasons: list[str] = field(default_factory=list)
    detected_angle: float = 0.0
    approved: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Crop":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def margins(self) -> tuple[float, float, float, float]:
        """Márgenes (sup, der, inf, izq) en fracción del lienzo, como en el panel del visor."""
        x0, y0, x1, y1 = self.rect
        return y0, 1 - x1, 1 - y1, x0


@dataclass
class FrameDetection:
    angle: float
    rect: list[float]  # frame útil (bordes ya pasados la sombra), sin margen ni proporción, normalizado
    edge_scores: list[float]  # cobertura de borde: arriba, derecha, abajo, izquierda
    doubtful: bool
    reasons: list[str]
    edges: list[float] | None = None  # posición de los bordes rectos (antes de pasar la sombra)

    def to_crop(self, aspect: str = "3:2", margin: float = MARGIN, width: int = 3, height: int = 2) -> Crop:
        rect = shrink(self.rect, margin, width, height)
        if aspect == "3:2":
            rect = fit_aspect(rect, FRAME_ASPECT, width, height)
        return Crop(
            angle=self.angle, rect=rect, aspect=aspect, source="auto", doubtful=self.doubtful,
            reasons=list(self.reasons), detected_angle=self.angle,
        )


# ------------------------------------------------------------------ geometría


def rotate_canvas(img: np.ndarray, angle: float, interp=cv2.INTER_LINEAR) -> np.ndarray:
    """Rota alrededor del centro conservando el tamaño del lienzo."""
    if abs(angle) < 1e-6:
        return img
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    return cv2.warpAffine(img, m, (w, h), flags=interp, borderMode=cv2.BORDER_REPLICATE)


def shrink(rect, margin: float, width: int, height: int) -> list[float]:
    """Achica el rectángulo `margin` (fracción del lado corto del lienzo) por lado."""
    x0, y0, x1, y1 = rect
    px = margin * min(width, height)
    mx, my = px / width, px / height
    return [x0 + mx, y0 + my, x1 - mx, y1 - my]


def fit_aspect(rect, aspect: float, width: int, height: int) -> list[float]:
    """Mayor rectángulo de proporción `aspect` (lado largo/corto) centrado dentro de `rect`.

    La orientación (apaisado o vertical) es la del rectángulo de entrada.
    """
    x0, y0, x1, y1 = rect
    w, h = (x1 - x0) * width, (y1 - y0) * height
    if w <= 0 or h <= 0:
        return list(rect)
    target = aspect if w >= h else 1 / aspect
    if w / h > target:
        nw, nh = h * target, h
    else:
        nw, nh = w, w / target
    cx, cy = (x0 + x1) / 2 * width, (y0 + y1) / 2 * height
    return [(cx - nw / 2) / width, (cy - nh / 2) / height, (cx + nw / 2) / width, (cy + nh / 2) / height]


def crop_pixels(crop: Crop, width: int, height: int) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = crop.rect
    return (round(x0 * width), round(y0 * height), round(x1 * width), round(y1 * height))


def apply_crop(img: np.ndarray, crop: Crop | None, interp=cv2.INTER_LINEAR) -> np.ndarray:
    """Endereza y recorta. Solo calcula los píxeles del recorte (no rota todo el lienzo)."""
    if crop is None:
        return img
    h, w = img.shape[:2]
    x0, y0, x1, y1 = crop_pixels(crop, w, h)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(w, x1), min(h, y1)
    if x1 <= x0 or y1 <= y0:
        raise ValueError("recorte vacío")
    if abs(crop.angle) < 1e-6:
        return np.ascontiguousarray(img[y0:y1, x0:x1])
    # Matriz lienzo original -> lienzo enderezado, desplazada al origen del recorte.
    m = cv2.getRotationMatrix2D((w / 2, h / 2), crop.angle, 1.0)
    m[:, 2] -= (x0, y0)
    out = cv2.warpAffine(img, m, (x1 - x0, y1 - y0), flags=interp, borderMode=cv2.BORDER_REPLICATE)
    return out if out.ndim == img.ndim else out[..., None]


# ------------------------------------------------------------------ detección


def _log_lum(small: np.ndarray) -> np.ndarray:
    lum = small.mean(axis=2) if small.ndim == 3 else small
    s = WORK_LONG_SIDE / max(lum.shape)
    if s < 1:
        lum = cv2.resize(lum, (round(lum.shape[1] * s), round(lum.shape[0] * s)), interpolation=cv2.INTER_AREA)
    lg = np.log10(np.maximum(lum, 1e-4)).astype(np.float32)
    return cv2.GaussianBlur(lg, (0, 0), EDGE_SIGMA)


def _gradients(lg: np.ndarray):
    gx = cv2.Sobel(lg, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(lg, cv2.CV_32F, 0, 1, ksize=3) / 8
    return gx, gy


def _sharpness(lg: np.ndarray, angle: float) -> float:
    r = rotate_canvas(lg, angle)
    gx, gy = _gradients(r)
    h, w = r.shape
    my, mx = int(h * 0.06), int(w * 0.06)  # evitar las esquinas rellenadas al rotar
    ex = (np.abs(gx[my:-my, mx:-mx]) > EDGE_T).mean(axis=0)
    ey = (np.abs(gy[my:-my, mx:-mx]) > EDGE_T).mean(axis=1)
    return float((ex**4).sum() + (ey**4).sum())


def estimate_angle(lg: np.ndarray, max_angle: float = MAX_ANGLE) -> float:
    """Ángulo (grados) que endereza la imagen.

    Búsqueda gruesa cada 0,25° a media resolución y después fina (0,05° y 0,01°)
    a la resolución de trabajo.
    """
    half = cv2.resize(lg, (lg.shape[1] // 2, lg.shape[0] // 2), interpolation=cv2.INTER_AREA)
    coarse = np.arange(-max_angle - 0.5, max_angle + 0.5 + 1e-9, 0.25)
    best = max(coarse, key=lambda a: _sharpness(half, a))
    for span, step in ((0.25, 0.05), (0.05, 0.01)):
        fine = np.arange(best - span, best + span + 1e-9, step)
        best = max(fine, key=lambda a: _sharpness(lg, a))
    return float(best)


def _coverage(g: np.ndarray, axis: int) -> np.ndarray:
    """Fracción de cada fila/columna que es borde (con ±1 px de tolerancia)."""
    e = (np.abs(g) > EDGE_T).astype(np.uint8)
    k = np.ones((3, 1) if axis == 1 else (1, 3), np.uint8)
    e = cv2.dilate(e, k)
    return e.mean(axis=axis)


def _peaks(profile: np.ndarray, lo: int, hi: int, min_val: float, n: int = 8) -> list[int]:
    seg = profile[lo:hi]
    idx = [i for i in range(1, len(seg) - 1) if seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1] and seg[i] >= min_val]
    idx.sort(key=lambda i: -seg[i])
    out: list[int] = []
    for i in idx:
        if all(abs(i - j) > 3 for j in out):
            out.append(i)
        if len(out) == n:
            break
    return [lo + i for i in out]


def _best_pair(profile, length, other_span=None, want_long: bool | None = None):
    """Mejor par (inicio, fin) de bordes en un eje, sin conocer el tamaño del frame."""
    cands_a = _peaks(profile, int(length * 0.01), int(length * 0.45), 0.15)
    cands_b = _peaks(profile, int(length * 0.55), int(length * 0.99), 0.15)
    best, best_s = None, -1e9
    for a in cands_a or [0]:
        for b in cands_b or [length - 1]:
            span = b - a
            if span < length * 0.4:
                continue
            s = profile[a] + profile[b]
            if other_span is not None and want_long is not None:
                ratio = span / other_span if want_long else other_span / span
                s -= 2.0 * abs(ratio - FRAME_ASPECT) / FRAME_ASPECT
            if s > best_s:
                best, best_s = (a, b), s
    return best or (0, length - 1)


def _pair_with_span(
    profile: np.ndarray, span: float, pen_start=None, pen_end=None, tol: float = SIZE_TOL
) -> tuple[int, int, bool]:
    """Mejor par (inicio, fin) a ±tol del tamaño del frame del rollo.

    `pen_start`/`pen_end`: penalización por fila/columna si del lado de adentro
    hay film sin imagen (base o luz directa). Un borde puede quedar fuera del
    lienzo (frame cortado por el borde de la foto): vale VIRTUAL_EDGE.
    Devuelve (inicio, fin, cortado).
    """
    n = len(profile)
    pad = int(np.ceil(span * 0.5))
    zeros = np.zeros(n, np.float32)
    ps = np.asarray(pen_start if pen_start is not None else zeros, np.float32)
    pe = np.asarray(pen_end if pen_end is not None else zeros, np.float32)
    score_a = np.concatenate([np.full(pad, VIRTUAL_EDGE), profile - PEN_W * ps, np.full(pad, VIRTUAL_EDGE)])
    score_b = np.concatenate([np.full(pad, VIRTUAL_EDGE), profile - PEN_W * pe, np.full(pad, VIRTUAL_EDGE)])
    m = len(score_a)
    lo, hi = int(np.floor(span * (1 - tol))), int(np.ceil(span * (1 + tol)))
    best, best_s = None, -1e9
    for a in range(0, m - lo):
        b0, b1 = a + lo, min(m - 1, a + hi)
        if b0 > b1:
            break
        if a < pad and b1 >= pad + n:  # los dos bordes afuera: no
            continue
        b = b0 + int(np.argmax(score_b[b0 : b1 + 1]))
        if a < pad and b >= pad + n:
            continue
        sc = score_a[a] + score_b[b]
        if sc > best_s:
            best, best_s = (a, b), sc
    if best is None:
        c = n // 2
        return max(0, c - round(span / 2)), min(n - 1, c + round(span / 2)), False
    a, b = best[0] - pad, best[1] - pad
    cut = a < 0 or b > n - 1
    return max(0, a), min(n - 1, b), cut


def _inner_penalty(mask: np.ndarray, axis: int, lo: int, hi: int, reduce: str = "mean"):
    """Film sin imagen del lado de adentro de cada posible borde.

    Para cada fila (axis=0) o columna (axis=1) se mide qué fracción es `mask`
    y se resume sobre la franja de adentro: "mean" (promedio) o "max" (la peor
    fila: una sola fila de perforaciones adentro ya descarta el borde).
    Devuelve (para bordes de inicio, para bordes de fin).
    """
    prof = (mask[:, lo:hi].mean(axis=1) if axis == 0 else mask[lo:hi, :].mean(axis=0)).astype(np.float64)
    n, win = len(prof), INNER_B - INNER_A
    pad = np.full(INNER_B, np.nan)
    # after[i] resume prof[i+A : i+B]; before[i] resume prof[i-B+1 : i-A+1] (recortados a la foto)
    w_after = np.lib.stride_tricks.sliding_window_view(np.concatenate([prof, pad]), win)[INNER_A : INNER_A + n]
    w_before = np.lib.stride_tricks.sliding_window_view(np.concatenate([pad, prof]), win)[1 : n + 1]

    def summarize(w: np.ndarray) -> np.ndarray:
        valid = ~np.isnan(w)
        if reduce == "max":
            out = np.where(valid, w, -np.inf).max(axis=1)
        else:
            cnt = valid.sum(axis=1)
            out = np.where(valid, w, 0.0).sum(axis=1) / np.maximum(cnt, 1)
            out[cnt == 0] = 0.0
        out[~np.isfinite(out)] = 0.0
        return out.astype(np.float32)

    return summarize(w_after), summarize(w_before)


def _settle(lg: np.ndarray, top: int, bottom: int, left: int, right: int) -> tuple[int, int, int, int]:
    """Mete cada borde hacia adentro hasta pasar la transición.

    La sombra del portanegativos está fuera de foco: deja una franja de
    transición de varios píxeles que en el positivo se ve como un borde
    claro u oscuro. Se promedia el perfil a lo largo del borde y se avanza
    hasta que se estabiliza cerca del nivel interior.
    """
    h, w = lg.shape
    cap = int(SETTLE_MAX * min(h, w))
    ref_a, ref_b = cap, cap + max(4, cap // 3)

    def inset(profile: np.ndarray) -> int:
        if len(profile) <= ref_b:
            return 0
        ref = float(np.median(profile[ref_a:ref_b]))
        step = float(profile[0]) - ref
        if abs(step) < SETTLE_MIN_STEP:
            return 0
        for d in range(cap):
            if abs(profile[d] - ref) < SETTLE_FRAC * abs(step):
                return d
        return cap

    fy0, fy1 = top + (bottom - top) // 6, bottom - (bottom - top) // 6
    fx0, fx1 = left + (right - left) // 6, right - (right - left) // 6
    n = ref_b + 1
    p_top = lg[top : top + n, fx0:fx1].mean(axis=1)
    p_bot = lg[max(0, bottom - n + 1) : bottom + 1, fx0:fx1].mean(axis=1)[::-1]
    p_left = lg[fy0:fy1, left : left + n].mean(axis=0)
    p_right = lg[fy0:fy1, max(0, right - n + 1) : right + 1].mean(axis=0)[::-1]
    return top + inset(p_top), bottom - inset(p_bot), left + inset(p_left), right - inset(p_right)


def detect_frame(
    small: np.ndarray,
    max_angle: float = MAX_ANGLE,
    *,
    angle: float | None = None,
    size_hint: tuple[float, float] | None = None,
    base_lum: float | None = None,
) -> FrameDetection:
    """Detecta ángulo y rectángulo del frame en una imagen lineal reducida.

    `angle`: reutiliza un ángulo ya estimado (la parte cara).
    `size_hint`: (ancho, alto) normalizados del frame típico del rollo; los
    bordes se buscan a esa distancia (la ventanilla y la distancia de copia
    no cambian dentro de un rollo).
    `base_lum`: luminancia lineal de la base en esta foto; lo que es igual o
    más claro no es imagen, y un borde de frame tiene imagen del lado de adentro.
    """
    lg = _log_lum(small)
    if angle is None:
        angle = estimate_angle(lg, max_angle)
    r = rotate_canvas(lg, angle)
    h, w = r.shape
    gx, gy = _gradients(r)

    def profiles(y0, y1, x0, x1):
        return _coverage(gy[:, x0:x1], axis=1), _coverage(gx[y0:y1, :], axis=0)

    cut = False
    if size_hint is not None:
        sw, sh = size_hint[0] * w, size_hint[1] * h
        bright = rebate = None
        if base_lum is not None and base_lum > 0:
            blog = np.log10(base_lum)
            flat = np.hypot(gx, gy) < EDGE_T / 2
            bright = (r >= blog + NONIMG_OVER).astype(np.float32)  # perforaciones, fugas: seguro no es imagen
            rebate = (flat & (np.abs(r - blog) < BASE_FLAT_TOL)).astype(np.float32)  # film sin exponer: probablemente

        def pairs(y0, y1, x0, x1):
            cy, cx = profiles(y0, y1, x0, x1)
            pa_y = pb_y = pa_x = pb_x = None
            if bright is not None:
                by = _inner_penalty(bright, 0, x0, x1, "max")
                bx = _inner_penalty(bright, 1, y0, y1, "max")
                ry = _inner_penalty(rebate, 0, x0, x1)
                rx = _inner_penalty(rebate, 1, y0, y1)
                pa_y, pb_y = by[0] + BASE_FLAT_W * ry[0], by[1] + BASE_FLAT_W * ry[1]
                pa_x, pb_x = bx[0] + BASE_FLAT_W * rx[0], bx[1] + BASE_FLAT_W * rx[1]
            t, b, cut_y = _pair_with_span(cy, sh, pa_y, pb_y)
            l, rr, cut_x = _pair_with_span(cx, sw, pa_x, pb_x)
            return cy, cx, t, b, l, rr, cut_y or cut_x

        cy, cx, top, bottom, left, right, cut = pairs(int(h * 0.2), int(h * 0.8), int(w * 0.2), int(w * 0.8))
        for _ in range(2):  # perfiles restringidos al frame hallado
            pad_y, pad_x = int((bottom - top) * 0.08), int((right - left) * 0.08)
            cy, cx, top, bottom, left, right, cut = pairs(top + pad_y, bottom - pad_y, left + pad_x, right - pad_x)
    else:
        cy, cx = profiles(int(h * 0.2), int(h * 0.8), int(w * 0.2), int(w * 0.8))
        top, bottom = _best_pair(cy, h)
        left, right = _best_pair(cx, w)
        for _ in range(2):
            pad_y, pad_x = int((bottom - top) * 0.08), int((right - left) * 0.08)
            cy, cx = profiles(top + pad_y, bottom - pad_y, left + pad_x, right - pad_x)
            landscape = (right - left) >= (bottom - top)
            top, bottom = _best_pair(cy, h, right - left, not landscape)
            left, right = _best_pair(cx, w, bottom - top, landscape)

    scores = [float(cy[top]), float(cx[right]), float(cy[bottom]), float(cx[left])]
    edges = [left / w, top / h, right / w, bottom / h]
    top, bottom, left, right = _settle(r, top, bottom, left, right)
    rect = [left / w, top / h, right / w, bottom / h]
    reasons = []
    if min(scores) < MIN_EDGE:
        names = ["superior", "derecho", "inferior", "izquierdo"]
        weak = [n for n, s in zip(names, scores) if s < MIN_EDGE]
        reasons.append("borde poco claro: " + ", ".join(weak))
    fw, fh = (right - left), (bottom - top)
    ratio = max(fw, fh) / max(1, min(fw, fh))
    if size_hint is None and abs(ratio - FRAME_ASPECT) > ASPECT_TOL * FRAME_ASPECT:
        reasons.append(f"proporción rara ({ratio:.2f})")
    if fw * fh < MIN_AREA * w * h:
        reasons.append("frame chico")
    if cut:
        reasons.append("frame cortado por el borde de la foto")
    if abs(angle) > max_angle:
        reasons.append(f"ángulo fuera de rango ({angle:.1f}°)")
    return FrameDetection(
        angle=round(float(angle), 2), rect=rect, edge_scores=scores, doubtful=bool(reasons), reasons=reasons,
        edges=edges,
    )


def roll_frame_size(detections: list[FrameDetection]) -> tuple[float, float] | None:
    """Tamaño típico (ancho, alto normalizados) del frame en el rollo, de las detecciones seguras."""
    good = [d for d in detections if not d.doubtful]
    if len(good) < max(3, len(detections) // 4):
        return None
    w = np.array([d.edges[2] - d.edges[0] for d in good])
    h = np.array([d.edges[3] - d.edges[1] for d in good])
    landscape = np.median(w) >= np.median(h)
    keep = (w >= h) == landscape  # descartar las de orientación contraria
    return float(np.median(w[keep])), float(np.median(h[keep]))


def refine_with_roll(
    small: np.ndarray, free: FrameDetection, size: tuple[float, float] | None, base_lum: float | None = None
) -> FrameDetection:
    """Segunda pasada con el tamaño del rollo. Marca dudosa si no coincide con la primera."""
    if size is None:
        return free
    d = detect_frame(small, angle=free.angle, size_hint=size, base_lum=base_lum)
    off = max(abs(a - b) for a, b in zip(d.edges, free.edges))
    if off > DISAGREE and not d.doubtful and min(d.edge_scores) < OK_EDGE:
        d.reasons.append("bordes dudosos y distintos de la detección libre")
        d.doubtful = True
    return d


def unrotate_point(x: float, y: float, angle: float, width: int, height: int) -> tuple[float, float]:
    """Punto normalizado de la imagen enderezada -> punto normalizado del lienzo original."""
    m = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    inv = cv2.invertAffineTransform(m)
    px, py = x * width, y * height
    return (
        float((inv[0, 0] * px + inv[0, 1] * py + inv[0, 2]) / width),
        float((inv[1, 0] * px + inv[1, 1] * py + inv[1, 2]) / height),
    )
