"""Lectura de metadatos del NEF y armado del paquete XMP para el TIFF."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from xml.sax.saxutils import escape

import tifffile


@dataclass(frozen=True)
class CameraMeta:
    make: str = ""
    model: str = ""
    datetime_original: str = ""  # "YYYY:MM:DD HH:MM:SS" (formato EXIF)
    exposure_time: float = 0.0  # segundos
    f_number: float = 0.0
    iso: float = 0.0

    @property
    def exposure_value(self) -> float:
        """Exposición relativa (t·ISO/N²); 0 si falta tiempo o ISO.

        Con objetivos manuales (sin CPU) el NEF trae FNumber = 0: se asume el
        diafragma fijo durante el rollo y se usa t·ISO.
        """
        if self.exposure_time <= 0 or self.iso <= 0:
            return 0.0
        n2 = self.f_number**2 if self.f_number > 0 else 1.0
        return self.exposure_time * self.iso / n2

    def to_dict(self) -> dict:
        return asdict(self)


def _rational(v) -> float:
    if isinstance(v, tuple) and len(v) == 2:
        return v[0] / v[1] if v[1] else 0.0
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def read_camera_meta(path: str | Path) -> CameraMeta:
    """Lee marca, modelo, fecha y exposición del NEF (que es un TIFF)."""
    try:
        with tifffile.TiffFile(str(path)) as tf:
            tags = tf.pages[0].tags
            make = str(tags["Make"].value).strip() if "Make" in tags else ""
            model = str(tags["Model"].value).strip() if "Model" in tags else ""
            dt = str(tags["DateTime"].value).strip() if "DateTime" in tags else ""
            exif = tags["ExifTag"].value if "ExifTag" in tags else {}
    except Exception:
        return CameraMeta()
    iso = exif.get("ISOSpeedRatings", 0)
    if isinstance(iso, tuple):
        iso = iso[0] if iso else 0
    return CameraMeta(
        make=make,
        model=model,
        datetime_original=str(exif.get("DateTimeOriginal", dt) or dt).strip(),
        exposure_time=_rational(exif.get("ExposureTime", 0)),
        f_number=_rational(exif.get("FNumber", 0)),
        iso=float(iso or 0),
    )


def _xmp_date(exif_dt: str) -> str:
    """'2026:12:05 14:25:50' -> '2026-12-05T14:25:50'."""
    if len(exif_dt) < 19:
        return ""
    return exif_dt[:10].replace(":", "-") + "T" + exif_dt[11:19]


def build_xmp(meta: CameraMeta, software: str) -> bytes:
    """Paquete XMP mínimo con fecha de captura y cámara (Lightroom lo lee)."""
    date = _xmp_date(meta.datetime_original)
    fields = []
    if date:
        fields += [
            f"<exif:DateTimeOriginal>{date}</exif:DateTimeOriginal>",
            f"<xmp:CreateDate>{date}</xmp:CreateDate>",
        ]
    if meta.make:
        fields.append(f"<tiff:Make>{escape(meta.make)}</tiff:Make>")
    if meta.model:
        fields.append(f"<tiff:Model>{escape(meta.model)}</tiff:Model>")
    fields.append(f"<xmp:CreatorTool>{escape(software)}</xmp:CreatorTool>")
    body = "\n   ".join(fields)
    xml = f"""<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:exif="http://ns.adobe.com/exif/1.0/"
    xmlns:tiff="http://ns.adobe.com/tiff/1.0/">
   {body}
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""
    return xml.encode("utf-8")
