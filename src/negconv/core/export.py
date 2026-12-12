"""Escritura de PNG (16 bits, ProPhoto) y JPG (8 bits, sRGB) con perfil ICC y metadatos.

- PNG: sin pérdida, 16 bits en ProPhoto RGB (o gris gamma 1,8), igual que lo que sale de la
  conversión. Es el formato para seguir editando en Lightroom.
- JPG: 8 bits en sRGB (o gris con la curva de sRGB), calidad 95. Para ver y compartir: en
  ProPhoto, 8 bits dan escalones al editar.

El perfil ICC y el XMP (fecha y cámara, Lightroom los lee) se insertan a mano en el archivo
que codifica OpenCV: un chunk iCCP + iTXt en PNG, segmentos APP2 + APP1 en JPG.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import cv2
import numpy as np

from .icc import gray_icc, gray_srgb_icc, prophoto_icc, srgb_icc
from .metadata import CameraMeta, build_xmp
from .preview import _DECODE_18, _srgb8, PROPHOTO_TO_SRGB

SOFTWARE = "negconv"
FORMATS = {"png": ".png", "jpg": ".jpg"}
DEFAULT_FORMAT = "png"
FORMAT_NAMES = {"png": "PNG 16 bits", "jpg": "JPG 8 bits"}
JPEG_QUALITY = 95
PNG_COMPRESSION = 1  # 0–9: con grano de film, de 1 a 6 achica <2 % y tarda casi el doble (medido)
STRIP = 512  # filas por tanda al pasar a sRGB (no duplicar en memoria una foto de 24 MP en float)


def extension(fmt: str) -> str:
    if fmt not in FORMATS:
        raise ValueError(f"formato desconocido: {fmt!r} (png o jpg)")
    return FORMATS[fmt]


def write_image(path: str | Path, img: np.ndarray, meta: CameraMeta | None = None, fmt: str = DEFAULT_FORMAT) -> None:
    """Escribe la salida de la conversión: (H, W, 3) ProPhoto o (H, W)/(H, W, 1) gris, uint16 gamma 1,8.

    Se escribe a un archivo temporal y se renombra, para no dejar archivos a medias.
    """
    if img.dtype != np.uint16:
        raise TypeError("se esperaba uint16")
    if img.ndim == 3 and img.shape[2] == 1:
        img = img[..., 0]
    xmp = build_xmp(meta, SOFTWARE) if meta is not None else None
    data = _encode_png(img, xmp) if extension(fmt) == ".png" else _encode_jpg(img, xmp)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)  # un error (disco lleno, cancelación) no deja archivos a medias
        raise


# ------------------------------------------------------------------ PNG


def _png_chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def _encode_png(img: np.ndarray, xmp: bytes | None) -> bytes:
    mono = img.ndim == 2
    ok, buf = cv2.imencode(".png", img if mono else img[..., ::-1], [cv2.IMWRITE_PNG_COMPRESSION, PNG_COMPRESSION])
    if not ok:
        raise OSError("no se pudo codificar el PNG")
    png = buf.tobytes()
    name = b"Gray Gamma 1.8" if mono else b"ProPhoto RGB"
    extra = _png_chunk(b"iCCP", name + b"\0\0" + zlib.compress(gray_icc() if mono else prophoto_icc()))
    if xmp is not None:
        extra += _png_chunk(b"iTXt", b"XML:com.adobe.xmp\0\0\0\0\0" + xmp)
    end_ihdr = 8 + 8 + 13 + 4  # firma + IHDR (largo, tipo, datos, CRC)
    return png[:end_ihdr] + extra + png[end_ihdr:]


# ------------------------------------------------------------------ JPG


def to_srgb8(img: np.ndarray) -> np.ndarray:
    """ProPhoto/gris uint16 gamma 1,8 -> sRGB/gris 8 bits (RGB o 2D), por tandas de filas."""
    out = np.empty(img.shape, np.uint8)
    for y in range(0, img.shape[0], STRIP):
        lin = _DECODE_18[img[y : y + STRIP]]
        out[y : y + STRIP] = _srgb8(lin if img.ndim == 2 else lin @ PROPHOTO_TO_SRGB.T)
    return out


def _app(marker: int, body: bytes) -> bytes:
    if len(body) + 2 > 0xFFFF:
        raise ValueError("segmento JPG demasiado grande")
    return struct.pack(">BBH", 0xFF, marker, len(body) + 2) + body


def _encode_jpg(img: np.ndarray, xmp: bytes | None) -> bytes:
    mono = img.ndim == 2
    s8 = to_srgb8(img)
    ok, buf = cv2.imencode(".jpg", s8 if mono else s8[..., ::-1], [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise OSError("no se pudo codificar el JPG")
    jpg = buf.tobytes()
    extra = b""
    if xmp is not None:
        extra += _app(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + xmp)
    extra += _app(0xE2, b"ICC_PROFILE\0\x01\x01" + (gray_srgb_icc() if mono else srgb_icc()))
    # Después de SOI y del APP0 (JFIF) que escribe OpenCV.
    pos = 2
    if jpg[2:4] == b"\xff\xe0":
        pos = 4 + struct.unpack(">H", jpg[4:6])[0]
    return jpg[:pos] + extra + jpg[pos:]
