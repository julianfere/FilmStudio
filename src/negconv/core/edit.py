"""Edición por foto: módulos al estilo de darktable, reimplementados de cero (sin su código).

Dos etapas:
- En la LUT de la conversión (gratis): exposición, temperatura y tinte, y los ajustes de copia
  de la foto (`Edit.print`, que se suman a los del rollo; ver `invert.Print`).
- Sobre la imagen (`apply_edit`), en luz lineal ProPhoto float32, después de la LUT:
  1. reducción de ruido (luminancia: filtro guiado; color: suavizado de la cromaticidad),
  2. ecualizador de tono (luces / sombras con una máscara suave que respeta los bordes),
  3. contraste local (detalle de la luminancia en escala grande, en log),
  4. color (saturación, vibrance, virado de sombras y de luces),
  5. contraste (curva sobre la luminancia alrededor del gris medio, sin correr el tono),
  6. enfoque (máscara de enfoque sobre la luminancia).
  Todo se aplica a la luminancia o como ganancia común a los tres canales: el tono no cambia
  salvo en los módulos de color.

Escala: todos los radios están en px de resolución completa (24 MP); `scale` (resolución
de la imagen procesada / resolución completa) los ajusta. Así la vista previa se parece a la
exportación, y el recorte no cambia cuánto actúa cada módulo.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields

import cv2
import numpy as np

from .icc import GAMMA
from .invert import PHOTO_PRINT, PROPHOTO_Y, Print, shoulder

# Rangos de los deslizadores (la interfaz los toma de acá).
RANGES = {
    "exposure": (-3.0, 3.0), "temperature": (-1.0, 1.0), "tint": (-1.0, 1.0),
    "contrast": (-1.0, 1.0), "highlights": (-1.0, 1.0), "shadows": (-1.0, 1.0),
    "saturation": (-1.0, 1.0), "vibrance": (-1.0, 1.0),
    "split_shadow_hue": (0.0, 360.0), "split_shadow": (0.0, 1.0),
    "split_highlight_hue": (0.0, 360.0), "split_highlight": (0.0, 1.0),
    "local_contrast": (-1.0, 1.0), "sharpen": (0.0, 1.0), "denoise": (0.0, 1.0), "denoise_color": (0.0, 1.0),
}

TEMP_STOPS = 0.35  # temperatura ±1 = ±0,35 pasos entre rojo y azul
TINT_STOPS = 0.25  # tinte ±1 = ±0,25 pasos de verde
TONE_STOPS = 1.5  # luces/sombras ±1 = ±1,5 pasos en esa zona
SHADOW_EV, HIGHLIGHT_EV = -3.0, -0.8  # centro de cada zona del ecualizador, en pasos bajo el blanco
TONE_MASK_RADIUS = 72.0  # máscara del ecualizador (px de resolución completa)
LOCAL_RADIUS = 120.0  # contraste local (px de resolución completa)
SHARPEN_SIGMA = 1.2  # px de resolución completa
DENOISE_RADIUS = 2.5  # px de resolución completa (luminancia)
CHROMA_SIGMA = 6.0  # px de resolución completa (color)
GRAY = 0.18
CONTRAST_GAIN = 1.8  # contraste ±1 = pendiente ×1,8 o ÷1,8 alrededor del gris medio
SPLIT_STRENGTH = 0.6  # virado al máximo: 60 % de croma agregado en su zona
LOCAL_GAIN = 1.6  # contraste local ±1
EPS = 1e-5


@dataclass
class Edit:
    """Edición de una foto. Todo en 0 = sin edición."""

    # Exposición y color (en la LUT)
    exposure: float = 0.0  # pasos
    temperature: float = 0.0  # + más cálido
    tint: float = 0.0  # + más magenta
    print: Print = field(default_factory=lambda: Print(**{k: 0.0 for k in PRINT_KEYS}))
    # Tono
    contrast: float = 0.0
    highlights: float = 0.0
    shadows: float = 0.0
    # Color
    saturation: float = 0.0
    vibrance: float = 0.0
    split_shadow_hue: float = 220.0
    split_shadow: float = 0.0
    split_highlight_hue: float = 45.0
    split_highlight: float = 0.0
    # Detalle
    local_contrast: float = 0.0
    sharpen: float = 0.0
    denoise: float = 0.0
    denoise_color: float = 0.0

    def to_dict(self) -> dict:
        """Solo lo que cambió (los tonos del virado, solo si el virado está en uso)."""
        out = {}
        for f in fields(self):
            if f.name == "print":
                pr = self.print.to_dict(PHOTO_PRINT)
                if pr:
                    out["print"] = pr
                continue
            v = getattr(self, f.name)
            if f.name == "split_shadow_hue" and not self.split_shadow:
                continue
            if f.name == "split_highlight_hue" and not self.split_highlight:
                continue
            if abs(v - DEFAULTS[f.name]) > 1e-6:
                out[f.name] = round(float(v), 4)
        return out

    @classmethod
    def from_dict(cls, d: dict | None) -> "Edit":
        d = d or {}
        kw = {k: float(v) for k, v in d.items() if k in DEFAULTS}
        return cls(**kw, print=Print.from_dict(d.get("print"), PHOTO_PRINT))

    @property
    def empty(self) -> bool:
        return not self.to_dict()

    def wb_gains(self) -> list[float]:
        """Ganancias por canal de temperatura y tinte, con la luminancia constante."""
        t, g = self.temperature * TEMP_STOPS, self.tint * TINT_STOPS
        gains = np.array([2.0 ** (t / 2), 2.0 ** (-g), 2.0 ** (-t / 2)])
        return (gains / float(gains @ PROPHOTO_Y)).tolist()

    @property
    def needs_pixels(self) -> bool:
        """¿Hay módulos que trabajan sobre la imagen (no solo en la LUT)?"""
        return any(getattr(self, k) for k in PIXEL_KEYS)


PRINT_KEYS = ("dmax", "grade", "black", "gloss", "hi_red", "hi_blue", "lo_red", "lo_blue")
DEFAULTS = {f.name: f.default for f in fields(Edit) if f.name != "print"}
PIXEL_KEYS = ("contrast", "highlights", "shadows", "saturation", "vibrance", "split_shadow", "split_highlight",
              "local_contrast", "sharpen", "denoise", "denoise_color")


# ------------------------------------------------------------------ filtros


def _box(img: np.ndarray, r: int) -> np.ndarray:
    return cv2.boxFilter(img, -1, (2 * r + 1, 2 * r + 1), borderType=cv2.BORDER_REFLECT)


def guided(p: np.ndarray, r: int, eps: float) -> np.ndarray:
    """Filtro guiado por sí mismo (He et al.): suaviza sin cruzar bordes fuertes."""
    r = max(1, int(round(r)))
    if r > 24:  # radios grandes: se calcula a menor resolución (es una máscara suave)
        f = r / 24
        h, w = p.shape
        small = cv2.resize(p, (max(1, round(w / f)), max(1, round(h / f))), interpolation=cv2.INTER_AREA)
        q = guided(small, 24, eps)
        return cv2.resize(q, (w, h), interpolation=cv2.INTER_LINEAR)
    m = _box(p, r)
    var = _box(p * p, r) - m * m
    a = var / (var + eps)
    b = m - a * m
    return _box(a, r) * p + _box(b, r)


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + cv2.exp(-x.astype(np.float32)))


def shadow_weight(log_y: np.ndarray) -> np.ndarray:
    """Cuánto pertenece a las sombras (1 bien abajo, 0,5 a SHADOW_EV pasos, 0 en los medios)."""
    return _sigmoid((SHADOW_EV - log_y) / 0.7)


def highlight_weight(log_y: np.ndarray) -> np.ndarray:
    return _sigmoid((log_y - HIGHLIGHT_EV) / 0.4)


def _hue_vector(deg: float) -> np.ndarray:
    """Dirección de color (suma cero) para un tono en grados: 0 rojo, 120 verde, 240 azul."""
    h = np.deg2rad(deg)
    v = np.array([np.cos(h), np.cos(h - 2 * np.pi / 3), np.cos(h - 4 * np.pi / 3)], np.float32)
    return v / np.abs(v).max()


# ------------------------------------------------------------------ módulos


# Gamma 1,8 por tablas: decodificar es indexar; para codificar se indexa por la raíz cuadrada
# (resolución fina en las sombras) con una tabla de (x²)^(1/1,8).
_DECODE = np.power(np.arange(65536, dtype=np.float64) / 65535.0, GAMMA).astype(np.float32)
_ENCODE_SQRT = np.round(np.power(np.arange(65536, dtype=np.float64) / 65535.0, 2.0 / GAMMA) * 65535.0).astype(np.uint16)
LN2 = float(np.log(2.0))


def _encode(lin: np.ndarray) -> np.ndarray:
    s = cv2.sqrt(np.clip(lin, 0.0, 1.0))
    return _ENCODE_SQRT[(s * 65535.0 + 0.5).astype(np.uint16)]


def _log2(x: np.ndarray) -> np.ndarray:
    return cv2.log(np.maximum(x, EPS)) * np.float32(1.0 / LN2)


def _exp2(x: np.ndarray) -> np.ndarray:
    return cv2.exp(x * np.float32(LN2))


def apply_edit(enc16: np.ndarray, edit: Edit, scale: float = 1.0) -> np.ndarray:
    """Aplica los módulos sobre imagen a la salida de la LUT (uint16 gamma 1,8, color o gris).

    Devuelve lo mismo (uint16 gamma 1,8). Sin módulos de imagen, la devuelve tal cual.
    """
    if not edit.needs_pixels:
        return enc16
    mono = enc16.ndim == 2 or enc16.shape[-1] == 1
    shape = enc16.shape
    lin = _DECODE[enc16.reshape(shape[0], shape[1], -1)]
    out = process(lin, edit, scale, mono)
    return _encode(out).reshape(shape)


def process(rgb: np.ndarray, e: Edit, scale: float, mono: bool) -> np.ndarray:
    """Los módulos en orden, sobre (H, W, 3) o (H, W, 1) lineal float32.

    El color trabaja sobre las proporciones entre canales; los de luminancia acumulan su
    ganancia (en pasos) y se aplica una sola vez al final, con el hombro si se pasa de blanco.
    """
    if mono:
        y = np.maximum(rgb[..., 0], 0.0)
        chans = None
    else:
        chans = [c for c in cv2.split(rgb)]
        y = np.maximum(chans[0] * PROPHOTO_Y[0] + chans[1] * PROPHOTO_Y[1] + chans[2] * PROPHOTO_Y[2], 0.0)
    y = y.astype(np.float32)
    inv_y = 1.0 / np.maximum(y, EPS)

    # --- Color (proporciones r/y, g/y, b/y)
    if chans is not None and (e.denoise_color or e.saturation or e.vibrance or e.split_shadow or e.split_highlight):
        ratio = [c * inv_y for c in chans]
        if e.denoise_color:
            sig = CHROMA_SIGMA * scale * (0.5 + e.denoise_color)
            if sig >= 0.5:
                ratio = [r + e.denoise_color * (cv2.GaussianBlur(r, (0, 0), sig) - r) for r in ratio]
        chroma = [r - 1.0 for r in ratio]
        if e.saturation or e.vibrance:
            k = 1.0 + e.saturation
            if e.vibrance:
                sat = np.maximum(np.maximum(np.abs(chroma[0]), np.abs(chroma[1])), np.abs(chroma[2]))
                k = k + e.vibrance * np.clip(1.0 - sat * (1 / 0.6), 0.0, 1.0)
            k = np.maximum(k, 0.0)
            chroma = [c * k for c in chroma]
        if e.split_shadow or e.split_highlight:
            ly0 = _log2(y)
            for amount, hue, weight in ((e.split_shadow, e.split_shadow_hue, shadow_weight),
                                        (e.split_highlight, e.split_highlight_hue, highlight_weight)):
                if amount:
                    wgt = weight(ly0) * np.float32(amount * SPLIT_STRENGTH)
                    vec = _hue_vector(hue)
                    chroma = [c + wgt * vec[i] for i, c in enumerate(chroma)]
        chans = [(c + 1.0) * y for c in chroma]

    # --- Luminancia, en pasos (log2)
    ly = _log2(y)
    ly_new = ly
    if e.denoise:
        r = DENOISE_RADIUS * scale
        if r >= 0.5:
            sm = guided(ly, max(1, round(r)), (0.15 + 1.5 * e.denoise) ** 2)
            ly_new = ly_new + e.denoise * (sm - ly)
    if e.highlights or e.shadows:
        mask = guided(ly, max(1, round(TONE_MASK_RADIUS * scale)), 0.25)
        ly_new = ly_new + (e.shadows * TONE_STOPS) * shadow_weight(mask) + (e.highlights * TONE_STOPS) * highlight_weight(mask)
    if e.local_contrast:
        base = guided(ly, max(1, round(LOCAL_RADIUS * scale)), 0.1)
        ly_new = ly_new + (e.local_contrast * LOCAL_GAIN) * np.clip(ly - base, -2.0, 2.0)
    if e.contrast:
        pivot = np.float32(np.log2(GRAY))
        ly_new = pivot + (ly_new - pivot) * np.float32(CONTRAST_GAIN ** e.contrast)
    if e.sharpen:
        sig = SHARPEN_SIGMA * scale
        if sig >= 0.3:
            ly_new = ly_new + (1.5 * e.sharpen) * (ly - cv2.GaussianBlur(ly, (0, 0), sig))
    y_new = _exp2(ly_new) if ly_new is not ly else y
    rolled = shoulder(y_new, 0.9).astype(np.float32)  # lo que se pasa de blanco entra con el hombro
    gain = rolled * inv_y
    if chans is None:
        return np.maximum(rolled, 0.0)[..., None]
    out = cv2.merge([np.maximum(c * gain, 0.0) for c in chans])
    # algún canal pasado de 1 (colores saturados en las luces): bajarlo con el mismo hombro
    peak = np.maximum(np.maximum(out[..., 0], out[..., 1]), out[..., 2])
    over = peak > 0.9
    if over.any():
        f = shoulder(peak, 0.9) / np.maximum(peak, EPS)
        out *= np.where(over, f, 1.0).astype(np.float32)[..., None]
    return out


# ------------------------------------------------------------------ lo que define cada foto


@dataclass(frozen=True)
class Look:
    """Todo lo que define el aspecto de una foto sobre la conversión del rollo (stats + base)."""

    ev: float = 0.0  # exposición de copia: la del rollo + la de la foto
    pr: Print = field(default_factory=Print)  # copia: la del rollo + el ajuste de la foto
    wb: tuple[float, ...] | None = None  # temperatura y tinte de la foto
    edit: Edit = field(default_factory=Edit)

    def luts(self, base_rgb, stats, profile, gain: float = 1.0):
        from .invert import build_luts

        return build_luts(base_rgb, stats, profile, gain=gain, ev=self.ev, pr=self.pr, wb=self.wb)


def look_for(state, name: str) -> Look:
    """El aspecto de una foto según el estado del rollo (`RollState`)."""
    edit = Edit.from_dict((state.frames.get(name) or {}).get("edit"))
    pr = Print.from_dict(getattr(state, "print", None)) + edit.print
    wb = tuple(edit.wb_gains()) if (edit.temperature or edit.tint) else None
    return Look(ev=float(state.compensation) + edit.exposure, pr=pr, wb=wb, edit=edit)
