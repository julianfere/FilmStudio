"""Generador mínimo de perfiles ICC v2 (sin dependencias).

- ProPhoto RGB (ROMM): primarios y blanco D50, TRC gamma 1,8.
- Gris con TRC gamma 1,8 (mismo tono que ProPhoto, para que color y B/N coincidan).
"""

from __future__ import annotations

import struct
from functools import lru_cache

GAMMA = 1.8
D50 = (0.9642, 1.0, 0.8249)
# Columnas de la matriz ProPhoto RGB -> XYZ (D50), como en el perfil de Adobe.
PROPHOTO_XYZ = {
    b"rXYZ": (0.7977, 0.2880, 0.0000),
    b"gXYZ": (0.1352, 0.7119, 0.0000),
    b"bXYZ": (0.0313, 0.0001, 0.8249),
}


def _s15f16(v: float) -> bytes:
    return struct.pack(">i", round(v * 65536))


def _xyz(xyz) -> bytes:
    return b"XYZ " + b"\0" * 4 + b"".join(_s15f16(v) for v in xyz)


def _curv(gamma: float) -> bytes:
    return b"curv" + b"\0" * 4 + struct.pack(">IH", 1, round(gamma * 256)) + b"\0\0"


def _desc(text: str) -> bytes:
    a = text.encode("ascii") + b"\0"
    return (
        b"desc" + b"\0" * 4 + struct.pack(">I", len(a)) + a
        + struct.pack(">II", 0, 0)  # Unicode: idioma, cantidad
        + struct.pack(">HB", 0, 0) + b"\0" * 67  # ScriptCode
    )


def _text(text: str) -> bytes:
    return b"text" + b"\0" * 4 + text.encode("ascii") + b"\0"


def _build(colorspace: bytes, tags: list[tuple[bytes, bytes]]) -> bytes:
    # Datos de tags alineados a 4 bytes; tags con datos idénticos los comparten.
    table_size = 4 + 12 * len(tags)
    offset = 128 + table_size
    blobs: list[bytes] = []
    seen: dict[bytes, tuple[int, int]] = {}
    entries = []
    for sig, data in tags:
        if data not in seen:
            seen[data] = (offset, len(data))
            pad = (-len(data)) % 4
            blobs.append(data + b"\0" * pad)
            offset += len(data) + pad
        off, size = seen[data]
        entries.append(struct.pack(">4sII", sig, off, size))
    body = struct.pack(">I", len(tags)) + b"".join(entries) + b"".join(blobs)
    size = 128 + len(body)
    header = (
        struct.pack(">I", size)
        + b"\0" * 4  # CMM
        + struct.pack(">I", 0x02100000)  # versión 2.1
        + b"mntr" + colorspace + b"XYZ "
        + struct.pack(">6H", 2026, 1, 1, 0, 0, 0)
        + b"acsp" + b"\0" * 4  # plataforma
        + b"\0" * 4  # flags
        + b"\0" * 8  # fabricante, modelo
        + b"\0" * 8  # atributos
        + struct.pack(">I", 0)  # intención perceptual
        + b"".join(_s15f16(v) for v in D50)
        + b"\0" * 4  # creador
    )
    header += b"\0" * (128 - len(header))
    return header + body


@lru_cache(maxsize=None)
def prophoto_icc() -> bytes:
    trc = _curv(GAMMA)
    return _build(
        b"RGB ",
        [
            (b"desc", _desc("ProPhoto RGB (negconv)")),
            (b"cprt", _text("No copyright, use freely")),
            (b"wtpt", _xyz(D50)),
            *[(sig, _xyz(v)) for sig, v in PROPHOTO_XYZ.items()],
            (b"rTRC", trc),
            (b"gTRC", trc),
            (b"bTRC", trc),
        ],
    )


@lru_cache(maxsize=None)
def gray_icc() -> bytes:
    return _build(
        b"GRAY",
        [
            (b"desc", _desc("Gray Gamma 1.8 (negconv)")),
            (b"cprt", _text("No copyright, use freely")),
            (b"wtpt", _xyz(D50)),
            (b"kTRC", _curv(GAMMA)),
        ],
    )
