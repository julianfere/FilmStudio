"""Vistas previas: revelado half_size reducido, con caché en memoria y en disco.

Cada vista previa guarda la imagen lineal (uint16, ProPhoto, lado largo
`PREVIEW_LONG_SIDE`) para el visor y la versión de análisis (float32, ~800 px)
que usan la detección de base y de frame. La caché en disco se indexa por
ruta, tamaño, fecha de modificación y balance de blancos, así que un NEF que
cambia se vuelve a revelar solo.

También hay lo necesario para mostrar en pantalla (sRGB 8 bits) el negativo
y el positivo, y la miniatura rápida desde el JPEG embebido del NEF.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import rawpy

from .base import downscale
from .develop import develop_u16
from .focus import measure_focus
from .frame import Crop, apply_crop
from .geometry import orient
from .edit import Look, apply_edit
from .invert import PROFILES, RollStats, apply_luts
from .metadata import read_camera_meta

PREVIEW_LONG_SIDE = 2400  # nítida en pantallas con escalado (el visor ocupa ~2000 px físicos)
CACHE_VERSION = 6  # 6: sin veredicto de foco con perforaciones cortadas
DISK_LIMIT = 4 * 1024**3

# ProPhoto (D50) lineal -> sRGB (D65) lineal, adaptación Bradford.
PROPHOTO_TO_SRGB = np.array(
    [[2.0343, -0.7276, -0.3067], [-0.2288, 1.2317, -0.0029], [-0.0085, -0.1533, 1.1618]], dtype=np.float32
)


@dataclass
class Preview:
    image: np.ndarray  # uint16 (H, W, 3) lineal, lienzo completo reducido
    small: np.ndarray  # float32 (h, w, 3) lineal 0–1, para análisis (~800 px)
    canvas: tuple[int, int]  # tamaño a resolución completa (ancho, alto)
    exposure: float  # t·ISO/N² (0 si no se conoce)
    focus: dict | None = None  # focus.FocusResult medido en el half_size


def default_cache_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(root) / "negconv" / "cache"


def cache_key(path: str | Path, wb) -> str:
    p = Path(path).resolve()
    st = p.stat()
    raw = f"{CACHE_VERSION}|{str(p).lower()}|{st.st_size}|{st.st_mtime_ns}|{','.join(f'{v:.6f}' for v in wb)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def make_preview(path: str | Path, wb) -> Preview:
    half = develop_u16(path, list(wb), half_size=True)
    canvas = (half.shape[1] * 2, half.shape[0] * 2)
    small = downscale(half.astype(np.float32) * (1.0 / 65535.0))
    h, w = half.shape[:2]
    s = PREVIEW_LONG_SIDE / max(h, w)
    image = cv2.resize(half, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA) if s < 1 else half
    return Preview(image=image, small=small, canvas=canvas, exposure=read_camera_meta(path).exposure_value,
                   focus=measure_focus(half, 2.0).to_dict())


class PreviewCache:
    """Caché de vistas previas. Segura para usar desde varios hilos.

    Varios procesos pueden escribir en el mismo directorio: cada archivo se
    escribe aparte y se renombra al terminar.
    """

    def __init__(self, cache_dir: str | Path | None = None, mem_items: int = 8, disk_limit: int = DISK_LIMIT):
        self.dir = Path(cache_dir) if cache_dir else default_cache_dir()
        self.mem_items = mem_items
        self.disk_limit = disk_limit
        self._mem: OrderedDict[str, Preview] = OrderedDict()
        self._lock = threading.Lock()

    def _file(self, key: str) -> Path:
        return self.dir / f"{key}.npz"

    def _remember(self, key: str, pv: Preview) -> None:
        with self._lock:
            self._mem[key] = pv
            self._mem.move_to_end(key)
            while len(self._mem) > self.mem_items:
                self._mem.popitem(last=False)

    def in_memory(self, path, wb) -> bool:
        with self._lock:
            return cache_key(path, wb) in self._mem

    def on_disk(self, path, wb) -> bool:
        return self._file(cache_key(path, wb)).exists()

    def get(self, path, wb) -> Preview | None:
        key = cache_key(path, wb)
        with self._lock:
            pv = self._mem.get(key)
            if pv is not None:
                self._mem.move_to_end(key)
                return pv
        f = self._file(key)
        try:
            with np.load(f) as z:
                pv = Preview(
                    image=z["image"], small=z["small"], canvas=(int(z["canvas"][0]), int(z["canvas"][1])),
                    exposure=float(z["exposure"]),
                    focus=json.loads(str(z["focus"])) if "focus" in z.files else None,
                )
        except (OSError, KeyError, ValueError):
            return None
        try:
            os.utime(f)  # para la limpieza por antigüedad
        except OSError:
            pass
        self._remember(key, pv)
        return pv

    def put(self, path, wb, pv: Preview, memory: bool = True) -> None:
        key = cache_key(path, wb)
        if memory:
            self._remember(key, pv)
        self.dir.mkdir(parents=True, exist_ok=True)
        f = self._file(key)
        tmp = f.with_name(f"{key}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            with open(tmp, "wb") as fh:
                np.savez(fh, image=pv.image, small=pv.small, canvas=np.array(pv.canvas), exposure=pv.exposure,
                         focus=np.array(json.dumps(pv.focus)))
            os.replace(tmp, f)
        except OSError:
            tmp.unlink(missing_ok=True)

    def load(self, path, wb) -> Preview:
        """La vista previa de la caché, o la revela y la guarda."""
        pv = self.get(path, wb)
        if pv is None:
            pv = make_preview(path, wb)
            self.put(path, wb, pv)
        return pv

    def prune(self) -> int:
        """Borra las entradas más viejas hasta quedar bajo el límite. Devuelve cuántas borró."""
        if not self.dir.exists():
            return 0
        files = sorted(self.dir.glob("*.npz"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        n = 0
        for p in files:
            if total <= self.disk_limit:
                break
            total -= p.stat().st_size
            p.unlink(missing_ok=True)
            n += 1
        return n


# ------------------------------------------------------------- miniaturas


def embedded_thumbnail(path: str | Path, long_side: int = 400) -> np.ndarray | None:
    """Miniatura BGR 8 bits desde el JPEG embebido del NEF (rápido, en la orientación del sensor)."""
    try:
        with rawpy.imread(str(path)) as raw:
            th = raw.extract_thumb()
            flip = raw.sizes.flip
    except (rawpy.LibRawError, OSError):
        return None
    if th.format == rawpy.ThumbFormat.JPEG:
        buf = np.frombuffer(th.data, np.uint8)
        img = None
        for flag in (cv2.IMREAD_REDUCED_COLOR_8, cv2.IMREAD_REDUCED_COLOR_4, cv2.IMREAD_REDUCED_COLOR_2, cv2.IMREAD_COLOR):
            img = cv2.imdecode(buf, flag)
            if img is not None and max(img.shape[:2]) >= long_side:
                break
    else:
        img = cv2.cvtColor(np.asarray(th.data), cv2.COLOR_RGB2BGR)
    if img is None:
        return None
    # La cámara gira el JPEG según cómo se sostuvo; se vuelve a la orientación del sensor
    # (LibRaw: 5 = la foto pide 90° antihorario, 6 = 90° horario, 3 = 180°).
    undo = {5: cv2.ROTATE_90_CLOCKWISE, 6: cv2.ROTATE_90_COUNTERCLOCKWISE, 3: cv2.ROTATE_180}.get(flip)
    if undo is not None and (flip == 3 or img.shape[0] > img.shape[1]):
        img = cv2.rotate(img, undo)
    h, w = img.shape[:2]
    s = long_side / max(h, w)
    if s < 1:
        img = cv2.resize(img, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    return img


# ------------------------------------------------------------- pantalla


def _srgb_encode(lin: np.ndarray) -> np.ndarray:
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


# Tablas para la pantalla (las imágenes del visor tienen millones de píxeles).
_SRGB_STEPS = 4096
_SRGB_LUT = (_srgb_encode(np.linspace(0, 1, _SRGB_STEPS)) * 255 + 0.5).astype(np.uint8)
_DECODE_18 = np.power(np.arange(65536, dtype=np.float64) / 65535.0, 1.8).astype(np.float32)


def _srgb8(lin: np.ndarray) -> np.ndarray:
    """Lineal 0–1 (float32) -> sRGB 8 bits por tabla."""
    idx = np.clip(lin * (_SRGB_STEPS - 1) + 0.5, 0, _SRGB_STEPS - 1).astype(np.uint16)
    return _SRGB_LUT[idx]


def prophoto16_to_srgb8(enc16: np.ndarray) -> np.ndarray:
    """ProPhoto uint16 codificado con gamma 1,8 (3 canales o 1) -> RGB 8 bits sRGB."""
    lin = _DECODE_18[enc16]
    if lin.ndim == 2 or lin.shape[-1] == 1:
        g = _srgb8(lin.reshape(lin.shape[0], lin.shape[1]))
        return np.repeat(g[..., None], 3, axis=2)
    return _srgb8(lin @ PROPHOTO_TO_SRGB.T)


def prophoto_to_srgb8(enc: np.ndarray) -> np.ndarray:
    """Imagen ProPhoto codificada con gamma 1,8 (0–1, 3 canales o 1) -> RGB 8 bits sRGB."""
    return prophoto16_to_srgb8(np.clip(enc * 65535.0 + 0.5, 0, 65535).astype(np.uint16))


def linear_prophoto_to_srgb8(lin: np.ndarray) -> np.ndarray:
    return _srgb8(lin.astype(np.float32) @ PROPHOTO_TO_SRGB.T)


def negative_to_srgb8(lin: np.ndarray) -> np.ndarray:
    """Vista del negativo: los valores ProPhoto lineales se muestran como si fueran sRGB.

    Es solo para mirar (elegir la base, ver el escaneo): pasar la máscara naranja
    de ProPhoto a sRGB la satura hasta verse rosa.
    """
    return _srgb8(lin.astype(np.float32))


def render_negative(image16: np.ndarray, base_rgb, gain: float = 1.0) -> np.ndarray:
    """El negativo tal como se escaneó, a escala pareja para todo el rollo (la base queda clara)."""
    scale = gain * 0.85 / (max(base_rgb) * 65535.0) if base_rgb else 1.0 / max(1, float(image16.max()))
    return negative_to_srgb8(image16.astype(np.float32) * scale)


def render_positive(image16: np.ndarray, base_rgb, stats: RollStats, film: str, gain: float = 1.0,
                    look: Look | None = None, scale: float = 1.0) -> np.ndarray:
    """El positivo con la conversión del rollo y la edición de la foto (lo mismo que la exportación).

    `scale`: resolución de `image16` respecto de la completa (para los radios de la edición).
    """
    profile = PROFILES[film]
    look = look or Look()
    out = apply_luts(image16, look.luts(base_rgb, stats, profile, gain), profile.mono)
    return prophoto16_to_srgb8(apply_edit(out, look.edit, scale))


def render_thumbnail(
    small: np.ndarray,
    crop: Crop | None,
    base_rgb,
    stats: RollStats,
    film: str,
    gain: float = 1.0,
    rotate: int = 0,
    flip: bool = False,
    long_side: int = 480,
    look: Look | None = None,
    full_long: int = 6000,
) -> np.ndarray:
    """Miniatura del positivo recortado y orientado (RGB 8 bits), desde la imagen de análisis."""
    img = apply_crop(small, crop) if crop else small
    px_full = full_long / max(small.shape[:2])  # px de resolución completa por px de `small`
    s0 = long_side / max(img.shape[:2])
    if s0 < 1:  # la edición se aplica al tamaño de la miniatura (más rápido)
        h0, w0 = img.shape[:2]
        img = cv2.resize(img, (round(w0 * s0), round(h0 * s0)), interpolation=cv2.INTER_AREA)
        px_full /= s0
    img16 = np.clip(img * 65535.0 + 0.5, 0, 65535).astype(np.uint16)
    rgb = render_positive(img16, base_rgb, stats, film, gain, look, scale=1.0 / px_full)
    h, w = rgb.shape[:2]
    s = long_side / max(h, w)
    if s < 1:
        rgb = cv2.resize(rgb, (round(w * s), round(h * s)), interpolation=cv2.INTER_AREA)
    return orient(rgb, rotate, flip)
