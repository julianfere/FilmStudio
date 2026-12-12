"""Inversión basada en densidad, con estadísticas por ROLLO (modelo de copia a papel).

Mismo modelo que el módulo negadoctor de darktable, reimplementado desde su descripción:

    D = -log10(lineal / base)       densidad sobre la base, por canal
    A = a·D + b                     balance de luces (a) y de sombras (b): cada canal llevado
                                    a la escala de verde, anclado en los negros y blancos del rollo
    t = (A - negro) / Dmax          un solo rango de densidad para todos los canales
    L = 10^(k(t-1)) - 10^-k         t ~ log-exposición -> luz lineal (k décadas)
    L -> pie y hombro suaves        lo que pasa del negro o del blanco se comprime, no se corta
    salida = L^(1/1.8)              TRC de ProPhoto

El balance y el rango se juntan en `lo/hi` por canal (t = (D - lo)/(hi - lo)), así que el
estado del rollo guarda solo eso. Como cada canal es una función de su propio valor lineal,
la conversión de resolución completa se aplica con una tabla (LUT) de 65536 entradas por canal.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import numpy as np

from .icc import GAMMA

EPS_T = 1e-5
# Coeficientes de luminancia de ProPhoto RGB (fila Y de la matriz a XYZ D50).
PROPHOTO_Y = np.array([0.2880, 0.7119, 0.0001], dtype=np.float32)
CENTER_FRAC = 0.70  # zona central usada para las estadísticas si no hay recorte
NO_FILM_D = -0.01  # algún canal más claro que la base (± ruido): no es imagen
# Todos los canales a menos de esto de la base: film sin exponer (margen o
# espacio entre fotos que cae dentro del recorte central). Una sombra real
# siempre tiene algo de densidad por flare. Heurística hasta la fase 2.
BASE_LIKE_D = 0.04


@dataclass(frozen=True)
class FilmProfile:
    name: str
    mono: bool
    p_lo: float  # percentil de negro (densidad baja = sombras)
    p_hi: float  # percentil de blanco (densidad alta = luces); más allá actúan pie y hombro
    k: float  # rango de log-exposición representado (en décadas)


PROFILES = {
    "c41": FilmProfile("c41", mono=False, p_lo=0.5, p_hi=99.5, k=1.5),
    "ecn2": FilmProfile("ecn2", mono=False, p_lo=0.5, p_hi=99.5, k=1.5),
    "bw": FilmProfile("bw", mono=True, p_lo=0.5, p_hi=99.5, k=1.5),
}

STATS_METHOD = 2  # 2: balance anclado en negros y blancos + rango compartido + pie/hombro suaves
TOE = 0.008  # pie (luz lineal): debajo, las sombras se apagan de a poco hasta 0
SOFT_CLIP = 0.85  # hombro: sobre esto las luces se acercan al blanco sin cortarse (blanco del rollo -> 0,925)
REF = 1  # canal de referencia del balance (verde)


@dataclass
class RollStats:
    lo: list[float]
    hi: list[float]
    method: int = STATS_METHOD

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "RollStats":
        return cls(lo=[float(v) for v in d["lo"]], hi=[float(v) for v in d["hi"]], method=int(d.get("method", 1)))


def stats_current(d: dict | None) -> bool:
    """¿Las estadísticas guardadas son del método vigente? Las viejas se recalculan al analizar."""
    return bool(d) and d.get("method", 1) == STATS_METHOD


def to_mono(lin: np.ndarray) -> np.ndarray:
    """Imagen (…, 3) -> (…, 1) con la luminancia de ProPhoto."""
    return (lin @ PROPHOTO_Y)[..., None]


def base_for(profile: FilmProfile, base_rgb) -> np.ndarray:
    b = np.asarray(base_rgb, dtype=np.float32)
    return (b @ PROPHOTO_Y)[None] if profile.mono else b


def density(lin: np.ndarray, base: np.ndarray) -> np.ndarray:
    return -np.log10(np.maximum(lin / base, EPS_T))


def center_crop(img: np.ndarray, frac: float = CENTER_FRAC) -> np.ndarray:
    h, w = img.shape[:2]
    dy, dx = round(h * (1 - frac) / 2), round(w * (1 - frac) / 2)
    return img[dy : h - dy, dx : w - dx]


def frame_samples(
    small: np.ndarray, base_rgb, profile: FilmProfile, max_px: int = 60_000, center: float = CENTER_FRAC
) -> np.ndarray:
    """Densidades de una foto (zona central, submuestreada) para las estadísticas del rollo.

    Se le pasa la foto entera (usa el 70 % central) o el frame ya recortado
    con `center` cercano a 1.
    """
    lin = center_crop(small, center)
    if profile.mono:
        lin = to_mono(lin)
    d = density(lin, base_for(profile, base_rgb)).reshape(-1, lin.shape[-1])
    d = d[(d.min(axis=1) > NO_FILM_D) & (d.max(axis=1) > BASE_LIKE_D)]
    if len(d) > max_px:
        d = d[:: len(d) // max_px + 1]
    return d.astype(np.float32)


def channel_balance(allv: np.ndarray, profile: FilmProfile) -> tuple[np.ndarray, np.ndarray]:
    """Balance de luces (pendiente a) y de sombras (offset b) por canal, en la escala del verde.

    Ancla los negros y los blancos del rollo (percentiles p_lo/p_hi de cada canal), que casi
    siempre son neutros. No iguala las distribuciones enteras: un rollo con mucho pasto o mucha
    pileta teñiría el balance (probado: se va a magenta o a rosa).
    """
    ql = np.percentile(allv, profile.p_lo, axis=0)
    qh = np.percentile(allv, profile.p_hi, axis=0)
    a = (qh[REF] - ql[REF]) / np.maximum(qh - ql, 0.05)
    b = ql[REF] - a * ql
    return a, b


def compute_roll_stats(samples: list[np.ndarray], profile: FilmProfile) -> RollStats:
    allv = np.concatenate(samples, axis=0).astype(np.float64)
    n = allv.shape[1]
    a, b = (np.ones(n), np.zeros(n)) if n == 1 else channel_balance(allv, profile)
    # Un solo rango (Dmax) para todos los canales, medido sobre el promedio balanceado.
    al = (allv * a + b).mean(axis=1)
    black = float(np.percentile(al, profile.p_lo))
    white = max(float(np.percentile(al, profile.p_hi)), black + 0.05)
    lo = (black - b) / a
    hi = (white - b) / a
    return RollStats(lo=[float(v) for v in lo], hi=[float(v) for v in hi])


NEUTRAL_LIGHT = 0.35  # gris elegido más claro que esto: se corrige el balance de luces; si no, el de sombras


class NeutralError(ValueError):
    pass


def apply_neutral(stats: RollStats, base_rgb, neutral_rgb, profile: FilmProfile) -> RollStats:
    """Corrige el balance del rollo para que `neutral_rgb` (lineal, unidades del rollo) quede gris.

    Como los dos selectores de negadoctor: con una zona clara se mueve la pendiente de cada canal
    (balance de luces) y los negros quedan anclados; con una zona oscura, el offset (balance de
    sombras) y los blancos quedan anclados. Verde es la referencia y no cambia.
    """
    if profile.mono:
        return stats
    d = density(np.asarray(neutral_rgb, dtype=np.float64)[None], np.asarray(base_rgb, dtype=np.float64))[0]
    lo, hi = np.array(stats.lo, dtype=np.float64), np.array(stats.hi, dtype=np.float64)
    target = (d[REF] - lo[REF]) / (hi[REF] - lo[REF])
    if target < 0.04:
        raise NeutralError("esa zona es casi negra: elegí algo gris o blanco con un poco de luz")
    if target > 1.3:
        raise NeutralError("esa zona está quemada: elegí un gris o un blanco con detalle")
    for c in range(len(lo)):
        if c == REF:
            continue
        if target >= NEUTRAL_LIGHT:
            if d[c] - lo[c] < 0.02:
                raise NeutralError("no se puede igualar esa zona: elegí otra parte gris")
            hi[c] = lo[c] + (d[c] - lo[c]) / target
        else:
            lo[c] = (d[c] - target * hi[c]) / (1.0 - target)
        if hi[c] - lo[c] < 0.05:
            raise NeutralError("no se puede igualar esa zona: elegí otra parte gris")
    return RollStats(lo=[float(v) for v in lo], hi=[float(v) for v in hi], method=stats.method)


def toe(lin: np.ndarray) -> np.ndarray:
    """Pie: bajo TOE la luz baja exponencialmente hacia 0 (pendiente continua). Lo que cae bajo
    el negro del rollo se apaga de a poco en vez de cortarse (el negro queda en TOE/e)."""
    t = TOE
    return np.where(lin < t, t * np.exp((np.minimum(lin, t) - t) / t), lin)


def shoulder(lin: np.ndarray, gloss: float = SOFT_CLIP) -> np.ndarray:
    """Hombro: sobre `gloss` las luces se acercan al blanco sin llegar a cortarse (curva racional,
    gradual: un paso sobre el blanco del rollo todavía se distingue)."""
    s = gloss
    u = (np.maximum(lin, s) - s) / (1.0 - s)
    return np.where(lin > s, s + (1.0 - s) * u / (1.0 + u), lin)


def paper(lin: np.ndarray, gloss: float = SOFT_CLIP) -> np.ndarray:
    """Pie y hombro suaves sobre la luz lineal del positivo (0 = negro del rollo, 1 = blanco).
    Entre los dos, la luz no cambia."""
    return shoulder(toe(lin), gloss)


# ------------------------------------------------------------------ copia (como negadoctor)

COLOR_STEP = 0.1  # balance de luces/sombras: corrimiento por unidad de deslizador, fracción del rango


@dataclass
class Print:
    """Parámetros de copia, como los de negadoctor (reimplementados, sin su código).

    El rollo guarda valores absolutos (`ROLL_PRINT`); cada foto, ajustes que se suman
    (`PHOTO_PRINT`, todo en 0). La exposición de copia del rollo es `state.compensation`.
    """

    dmax: float = 1.0  # rango de densidad del negativo (multiplica el del rollo): más = copia más suave
    grade: float = 1.0  # grado del papel: contraste de la curva
    black: float = 0.0  # negro del papel (luz lineal): > 0 hunde las sombras, < 0 las levanta
    gloss: float = SOFT_CLIP  # brillo del papel: dónde empieza el hombro de las luces
    hi_red: float = 0.0  # balance de luces: + rojo / − cian
    hi_blue: float = 0.0  # balance de luces: + azul / − amarillo
    lo_red: float = 0.0  # balance de sombras
    lo_blue: float = 0.0

    def __add__(self, other: "Print") -> "Print":
        return Print(**{k: getattr(self, k) + getattr(other, k) for k in PRINT_FIELDS})

    def to_dict(self, defaults: "Print | None" = None) -> dict:
        """Solo lo distinto de `defaults` (el estado queda chico y legible)."""
        ref = defaults or ROLL_PRINT
        return {k: round(getattr(self, k), 4) for k in PRINT_FIELDS if abs(getattr(self, k) - getattr(ref, k)) > 1e-6}

    @classmethod
    def from_dict(cls, d: dict | None, defaults: "Print | None" = None) -> "Print":
        ref = defaults or ROLL_PRINT
        return cls(**{k: float((d or {}).get(k, getattr(ref, k))) for k in PRINT_FIELDS})

    def clamped(self) -> "Print":
        return Print(
            dmax=min(max(self.dmax, 0.4), 2.0), grade=min(max(self.grade, 0.3), 2.5),
            black=min(max(self.black, -0.1), 0.2), gloss=min(max(self.gloss, 0.5), 0.98),
            hi_red=self.hi_red, hi_blue=self.hi_blue, lo_red=self.lo_red, lo_blue=self.lo_blue,
        )


PRINT_FIELDS = ("dmax", "grade", "black", "gloss", "hi_red", "hi_blue", "lo_red", "lo_blue")
ROLL_PRINT = Print()
PHOTO_PRINT = Print(dmax=0.0, grade=0.0, gloss=0.0)


def print_points(stats: RollStats, pr: Print, mono: bool) -> tuple[np.ndarray, np.ndarray]:
    """Negro y blanco (densidad) por canal con la Dmax y el balance de luces/sombras aplicados."""
    lo = np.asarray(stats.lo, dtype=np.float64)
    hi = np.asarray(stats.hi, dtype=np.float64)
    span = hi - lo
    hi = lo + span * pr.dmax
    if not mono and len(lo) == 3:
        # Bajar el blanco (o el negro) de un canal lo hace más claro en las luces (o en las sombras).
        hi = hi - np.array([pr.hi_red, 0.0, pr.hi_blue]) * COLOR_STEP * span
        lo = lo - np.array([pr.lo_red, 0.0, pr.lo_blue]) * COLOR_STEP * span
    return lo, np.maximum(hi, lo + 0.02)


def positive_from_density(d: np.ndarray, stats: RollStats, profile: FilmProfile, ev: float = 0.0,
                          pr: Print | None = None, wb=None) -> np.ndarray:
    """Densidad -> valor de salida codificado (0–1, TRC gamma 1,8).

    `ev`: exposición de copia (rollo + foto), antes del hombro: lo que pasa del blanco se
    comprime con el brillo del papel. `wb`: ganancias por canal (temperatura y tinte de la foto).
    """
    pr = (pr or ROLL_PRINT).clamped()
    lo, hi = print_points(stats, pr, profile.mono)
    t = (d - lo.astype(np.float32)) / (hi - lo).astype(np.float32)
    k = profile.k * pr.grade
    floor = 10.0 ** (-k)
    lin = (np.power(10.0, k * (t - 1.0)) - floor) / (1.0 - floor)
    lin = toe((lin - pr.black) / (1.0 - pr.black))
    lin = lin * 2.0**ev  # después del pie: la exposición no oscurece lo que cae bajo el negro
    if wb is not None:
        lin = lin * np.asarray(wb, dtype=np.float32)
    lin = shoulder(lin, pr.gloss)
    return np.power(np.clip(lin, 0.0, 1.0), 1.0 / GAMMA)


def invert_float(lin: np.ndarray, base_rgb, stats: RollStats, profile: FilmProfile, ev: float = 0.0,
                 pr: Print | None = None, wb=None) -> np.ndarray:
    """Versión directa en float (vistas previas y tests)."""
    if profile.mono:
        lin = to_mono(lin)
        wb = None
    d = density(lin, base_for(profile, base_rgb))
    return positive_from_density(d, stats, profile, ev, pr, wb).astype(np.float32)


def build_luts(base_rgb, stats: RollStats, profile: FilmProfile, gain: float = 1.0, ev: float = 0.0,
               pr: Print | None = None, wb=None) -> np.ndarray:
    """LUT (canales, 65536) uint16: valor revelado de 16 bits -> salida de 16 bits.

    `gain` es la normalización de exposición de la foto respecto del rollo; `ev`, la
    exposición de copia (rollo + foto); `pr`, la copia (rollo + foto); `wb`, las ganancias
    de temperatura y tinte de la foto (ignoradas en B/N).
    """
    base = base_for(profile, base_rgb)
    pr = (pr or ROLL_PRINT).clamped()
    lo, hi = print_points(stats, pr, profile.mono)
    x = np.arange(65536, dtype=np.float64) / 65535.0 * gain
    luts = []
    for c in range(len(base)):
        d = -np.log10(np.maximum(x / base[c], EPS_T))
        one = RollStats(lo=[float(lo[c])], hi=[float(hi[c])])
        flat = Print(grade=pr.grade, black=pr.black, gloss=pr.gloss)  # puntos ya calculados
        g = None if (wb is None or profile.mono) else [float(wb[c])]
        v = positive_from_density(d[:, None], one, profile, ev, flat, g)[:, 0]
        luts.append(np.round(v * 65535.0).astype(np.uint16))
    return np.stack(luts)


def apply_luts(rgb16: np.ndarray, luts: np.ndarray, mono: bool) -> np.ndarray:
    """Aplica las LUT a una imagen revelada uint16 (H, W, 3)."""
    if mono:
        y = rgb16.astype(np.float32) @ PROPHOTO_Y
        y = np.clip(y + 0.5, 0, 65535).astype(np.uint16)
        return luts[0][y]
    out = np.empty_like(rgb16)
    for c in range(3):
        out[..., c] = luts[c][rgb16[..., c]]
    return out
