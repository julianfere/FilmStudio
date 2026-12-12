"""Estado del rollo en `<rollo>/.negconv.json` (esquema v1).

Guarda lo necesario para retomar y reexportar sin reanalizar: película, WB,
exposición de referencia, base, estadísticas, orientación y, por foto,
recorte automático y actual (manual o automático, dudoso, aprobado) y si
está seleccionada para el lote.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path

STATE_NAME = ".negconv.json"
SCHEMA = 1


@dataclass
class RollState:
    film: str = "c41"
    wb: list[float] | None = None
    ref_exposure: float = 0.0
    base: dict | None = None  # {"rgb": [...], "source": "auto"|"manual", "confidence": ...}
    stats: dict | None = None  # {"lo": [...], "hi": [...]}
    rotate: int = 0
    flip: bool = False
    aspect: str = "3:2"  # proporción del recorte automático: "3:2" | "libre"
    margin: float = 0.012  # margen del recorte automático (fracción del lado corto)
    canvas: list[int] | None = None  # tamaño a resolución completa (ancho, alto)
    # Por foto: exposure_gain, base, auto_crop, crop (ver core/frame.Crop), selected,
    # rotate (giro propio sumado al del rollo), focus, export, edit (core/edit.Edit)
    frames: dict[str, dict] = field(default_factory=dict)  # por nombre de archivo
    warnings: list[str] = field(default_factory=list)  # avisos del último análisis
    output_dir: str | None = None  # destino de la exportación; None = <rollo>/convertidos
    compensation: float = 0.0  # compensación de exposición del rollo, en pasos (EV)
    # Gris elegido a mano para el balance de color: {"rgb": lineal en unidades del rollo, "note": ...}
    neutral: dict | None = None
    export_format: str = "png"  # "png" (16 bits, ProPhoto) | "jpg" (8 bits, sRGB)
    print: dict | None = None  # copia del rollo (invert.Print, solo lo distinto del valor por defecto)
    schema: int = SCHEMA

    def orientation(self, name: str) -> tuple[int, bool]:
        """Rotación y espejado de una foto: los del rollo más el giro propio de la foto."""
        extra = int((self.frames.get(name) or {}).get("rotate", 0))
        return (self.rotate + extra) % 360, self.flip

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "RollState":
        if d.get("schema", SCHEMA) > SCHEMA:
            raise ValueError("el estado del rollo es de una versión más nueva de negconv")
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


def state_path(roll_dir: str | Path) -> Path:
    return Path(roll_dir) / STATE_NAME


def load_state(roll_dir: str | Path) -> RollState | None:
    p = state_path(roll_dir)
    if not p.exists():
        return None
    return RollState.from_dict(json.loads(p.read_text(encoding="utf-8")))


def save_state(roll_dir: str | Path, state: RollState) -> Path:
    p = state_path(roll_dir)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(state.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return p
