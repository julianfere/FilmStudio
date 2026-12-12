"""Escritura de TIFF de 16 bits sin compresión con perfil ICC y metadatos."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import tifffile

from .icc import gray_icc, prophoto_icc
from .metadata import CameraMeta, build_xmp

SOFTWARE = "negconv"


def write_tiff(path: str | Path, img: np.ndarray, meta: CameraMeta | None = None) -> None:
    """Escribe (H, W, 3) como RGB ProPhoto o (H, W)/(H, W, 1) como gris, uint16.

    Se escribe a un archivo temporal y se renombra, para no dejar TIFF a medias.
    """
    if img.dtype != np.uint16:
        raise TypeError("se esperaba uint16")
    if img.ndim == 3 and img.shape[2] == 1:
        img = img[..., 0]
    mono = img.ndim == 2
    extratags = []
    datetime = None
    if meta is not None:
        if meta.make:
            extratags.append((271, "s", 0, meta.make, True))
        if meta.model:
            extratags.append((272, "s", 0, meta.model, True))
        if meta.datetime_original:
            datetime = meta.datetime_original
        xmp = build_xmp(meta, SOFTWARE)
        extratags.append((700, "B", len(xmp), xmp, True))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    try:
        _imwrite(tmp, img, mono, datetime, extratags)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)  # un error (disco lleno, cancelación) no deja archivos a medias
        raise


def _imwrite(tmp, img, mono, datetime, extratags) -> None:
    tifffile.imwrite(
        tmp,
        img,
        photometric="minisblack" if mono else "rgb",
        compression=None,
        iccprofile=gray_icc() if mono else prophoto_icc(),
        software=SOFTWARE,
        datetime=datetime,
        metadata=None,
        extratags=extratags,
    )
