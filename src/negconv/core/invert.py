"""Inversión basada en densidad, con estadísticas por ROLLO.

    T = lineal / base          (transmitancia relativa a la base, por canal)
    D = -log10(T)              (densidad por encima de la base)
    t = (D - lo) / (hi - lo)   (lo/hi: percentiles por canal sobre todo el rollo)
    L = (10^(k(t-1)) - 10^-k) / (1 - 10^-k)   (t ~ log-exposición -> luz lineal)
    salida = L^(1/1.8)         (TRC de ProPhoto)

Como cada canal es una función de su propio valor lineal, la conversión de
resolución completa se aplica con una tabla (LUT) de 65536 entradas por canal.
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
    p_hi: float  # percentil de blanco (densidad alta = luces)
    k: float  # rango de log-exposición representado (en décadas)


PROFILES = {
    "c41": FilmProfile("c41", mono=False, p_lo=0.1, p_hi=99.9, k=1.5),
    "ecn2": FilmProfile("ecn2", mono=False, p_lo=0.1, p_hi=99.9, k=1.5),
    "bw": FilmProfile("bw", mono=True, p_lo=0.1, p_hi=99.9, k=1.5),
}


@dataclass
class RollStats:
    lo: list[float]
    hi: list[float]

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "RollStats":
        return cls(lo=[float(v) for v in d["lo"]], hi=[float(v) for v in d["hi"]])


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


def compute_roll_stats(samples: list[np.ndarray], profile: FilmProfile) -> RollStats:
    allv = np.concatenate(samples, axis=0)
    lo = np.percentile(allv, profile.p_lo, axis=0)
    hi = np.percentile(allv, profile.p_hi, axis=0)
    lo = np.maximum(lo, 0.0)  # nunca por debajo de la base
    hi = np.maximum(hi, lo + 0.05)
    return RollStats(lo=[float(v) for v in lo], hi=[float(v) for v in hi])


def positive_from_density(d: np.ndarray, stats: RollStats, profile: FilmProfile, ev: float = 0.0) -> np.ndarray:
    """Densidad -> valor de salida codificado (0–1, TRC gamma 1,8)."""
    lo = np.asarray(stats.lo, dtype=np.float32)
    hi = np.asarray(stats.hi, dtype=np.float32)
    t = (d - lo) / (hi - lo)
    k = profile.k
    floor = 10.0 ** (-k)
    lin = (np.power(10.0, k * (t - 1.0)) - floor) / (1.0 - floor)
    lin = compensate(np.maximum(lin, 0.0), ev)
    return np.power(np.clip(lin, 0.0, 1.0), 1.0 / GAMMA)


def invert_float(lin: np.ndarray, base_rgb, stats: RollStats, profile: FilmProfile) -> np.ndarray:
    """Versión directa en float (vistas previas y tests)."""
    if profile.mono:
        lin = to_mono(lin)
    return positive_from_density(density(lin, base_for(profile, base_rgb)), stats, profile).astype(np.float32)


SHOULDER = 0.8  # con compensación positiva, las luces por encima de esto se comprimen en vez de quemarse


def compensate(lin: np.ndarray, ev: float) -> np.ndarray:
    """Compensación de exposición sobre la luz lineal del positivo (como un paso de diafragma).

    Con EV > 0, las luces por encima de SHOULDER se comprimen (Reinhard extendido sobre el
    exceso) para que lo que antes era blanco siga llegando justo a blanco en vez de quemarse
    todo lo que queda arriba. El punto negro no se mueve; con 0 EV no cambia nada.
    """
    if ev == 0:
        return lin
    m = 2.0**ev
    x = lin * m
    if ev < 0:
        return x
    s = SHOULDER
    y = np.maximum(x - s, 0.0) / (1 - s)
    big = (m - s) / (1 - s)  # el blanco de antes (lin = 1) cae acá
    shoulder = s + (1 - s) * y * (1 + y / big**2) / (1 + y)
    return np.where(x > s, np.minimum(shoulder, 1.0), x)


def build_luts(base_rgb, stats: RollStats, profile: FilmProfile, gain: float = 1.0, ev: float = 0.0) -> np.ndarray:
    """LUT (canales, 65536) uint16: valor revelado de 16 bits -> salida de 16 bits.

    `gain` es la normalización de exposición de la foto respecto del rollo; `ev`, la
    compensación de exposición del rollo.
    """
    base = base_for(profile, base_rgb)
    x = np.arange(65536, dtype=np.float64) / 65535.0 * gain
    luts = []
    for c in range(len(base)):
        d = -np.log10(np.maximum(x / base[c], EPS_T))
        one = RollStats(lo=[stats.lo[c]], hi=[stats.hi[c]])
        v = positive_from_density(d[:, None], one, profile, ev)[:, 0]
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
