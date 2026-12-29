"""Captura (sin Qt): toma de verificación del foco y tomas de una sesión de captura.

Las tomas bajan a `<rollo>/.captura/` (los NEF de una subcarpeta no son parte del rollo). Cada una se
mide (`check_shot`) y después se deja en el rollo (se mueve a la carpeta del rollo, sin pisar nada) o se
descarta (se borra). Lo que quede en `.captura/` al cerrar aparece de nuevo la próxima vez, sin decidir.

La medición va a resolución completa con demosaico rápido: ~1–2 s por toma. La media resolución tarda la
mitad pero da ~2 px de más (mide 9,4 lo que a resolución completa es 7,3) y cambiaría el veredicto justo
entre "aceptable" y "fuera de foco".

Sin perforaciones enteras a la vista no hay medida absoluta: se mide el grano (`grain.py`), que solo compara tomas
del mismo negativo.
"""

from __future__ import annotations

import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .base_shot import FOLDER as BASE_FOLDER
from .base_shot import BaseShot, measure_base_shot
from .camera.base import free_name
from .develop import develop_u16, read_daylight_wb
from .focus import COLS, ROWS, FocusMap, FocusResult, focus_map, summarize
from .grain import GrainShot, compare, measure_shot

INBOX = ".captura"
SERIES = "serie-"  # carpetas con las tomas de una serie de foco, adentro de INBOX: se borran al medirlas
PENDING, KEPT, DISCARDED, BASE = "sin decidir", "en el rollo", "descartada", "base del rollo"


@dataclass
class ShotCheck:
    """Foco de una toma de verificación."""

    map: FocusMap
    result: FocusResult
    notes: list[str]
    seconds: float
    grain: GrainShot | None = None  # sin perforaciones enteras: solo sirve para comparar
    relative: float | None = None  # grano respecto de la mejor toma del mismo negativo (1 = la mejor)

    def cell(self, row: str, col: str) -> tuple[float | None, float | None]:
        """(horiz, vert) de una zona: desenfoque en sentido horizontal (bordes verticales) y vertical."""
        z = f"{row}-{col}"
        return self.map.get(z, "v"), self.map.get(z, "h")

    def zones(self) -> dict[str, tuple[float | None, float | None]]:
        return {f"{r}-{c}": self.cell(r, c) for r in ROWS for c in COLS}


def check_shot(path: str | Path, wb: list[float] | None = None) -> ShotCheck:
    path = Path(path)
    t = time.perf_counter()
    img = develop_u16(path, wb or read_daylight_wb(path), demosaic="fast")
    m = focus_map(img, 1.0)
    r = summarize(m)
    grain = measure_shot(path) if r.width is None else None
    return ShotCheck(m, r, m.diagnosis() if grain is None else [], time.perf_counter() - t, grain)


@dataclass
class Shot:
    path: Path
    status: str = PENDING
    check: ShotCheck | None = None
    error: str | None = None
    download: float | None = None  # segundos entre disparar y tener el NEF
    kept_as: Path | None = None

    @property
    def name(self) -> str:
        return (self.kept_as or self.path).name


@dataclass
class CaptureSession:
    folder: Path
    shots: list[Shot] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.folder = Path(self.folder)
        if self.inbox.is_dir():  # lo que quedó de otra vez
            for d in self.inbox.glob(SERIES + "*"):  # series que no llegaron a medirse
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)
            for p in sorted(self.inbox.iterdir()):
                if p.is_file() and p.suffix.lower() == ".nef":
                    self.shots.append(Shot(p))

    @property
    def inbox(self) -> Path:
        return self.folder / INBOX

    def ensure_inbox(self) -> Path:
        self.inbox.mkdir(parents=True, exist_ok=True)
        return self.inbox

    def add(self, path: str | Path, download: float | None = None) -> Shot:
        shot = Shot(Path(path), download=download)
        self.shots.append(shot)
        return shot

    def find(self, path: str | Path) -> Shot | None:
        p = Path(path)
        return next((s for s in self.shots if s.path == p or s.kept_as == p), None)

    def keep(self, shot: Shot) -> Path:
        """La toma pasa al rollo (con el nombre de la cámara, o -2, -3… si ya hay uno igual)."""
        if shot.status != PENDING:
            raise ValueError(f"{shot.name} ya está {shot.status}")
        dest = free_name(self.folder, shot.path.name)
        shot.path.replace(dest)
        shot.kept_as, shot.status = dest, KEPT
        self._tidy()
        return dest

    def use_as_base(self, shot: Shot, wb: list[float] | None = None) -> BaseShot:
        """La toma es film sin exponer: se mide y pasa a `.base/`. ValueError si no sirve (queda sin decidir)."""
        if shot.status != PENDING:
            raise ValueError(f"{shot.name} ya está {shot.status}")
        measured = measure_base_shot(shot.path, wb or read_daylight_wb(shot.path))
        d = self.folder / BASE_FOLDER
        d.mkdir(parents=True, exist_ok=True)
        dest = free_name(d, shot.path.name)
        shot.path.replace(dest)
        shot.kept_as, shot.status = dest, BASE
        self._tidy()
        return measured

    def compare(self, shot: Shot, chk: ShotCheck | None = None) -> None:
        """Compara el grano de una toma con las otras del mismo negativo y encuadre. `chk`: medición todavía sin
        publicar en `shot` (otro hilo no debe ver una a medias)."""
        chk = chk or shot.check
        if chk is None or chk.grain is None:
            return
        relative, notes = None, []
        others = [s for s in self.shots if s is not shot and s.status != DISCARDED and s.check and s.check.grain]
        ratios = [(r, s) for s in others if (r := compare(chk.grain, s.check.grain)) is not None]
        if ratios:
            best, other = min(ratios, key=lambda x: x[0])  # contra la que más grano tiene
            relative = best
            pct = f"{100 * best:.0f} %"
            notes.append(f"Tiene el {pct} del grano de {other.name}, la más nítida de este negativo." if best < 0.97 else
                         f"Es la más nítida de este negativo (o igual a {other.name}).")
        else:
            notes.append("No se ven perforaciones enteras, así que no hay una medida absoluta. Para saber si está "
                         "en foco, usá el autofoco o la serie de foco, o compará con otra toma de este negativo.")
        if chk.grain.color:
            notes.append("La medición por grano no está validada en color.")
        chk.relative, chk.notes = relative, notes

    def series_dir(self) -> Path:
        """Carpeta nueva para las tomas de una serie."""
        return Path(tempfile.mkdtemp(prefix=SERIES, dir=self.ensure_inbox()))

    def clear_series(self, folder: Path) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        self._tidy()

    def discard(self, shot: Shot) -> None:
        if shot.status != PENDING:
            raise ValueError(f"{shot.name} ya está {shot.status}")
        shot.path.unlink(missing_ok=True)
        shot.status = DISCARDED
        self._tidy()

    def pending(self) -> list[Shot]:
        return [s for s in self.shots if s.status == PENDING]

    def counts(self) -> dict[str, int]:
        out = {PENDING: 0, KEPT: 0, DISCARDED: 0, BASE: 0}
        for s in self.shots:
            out[s.status] += 1
        return out

    def _tidy(self) -> None:
        """Sin tomas pendientes, la bandeja vacía no queda en la carpeta del rollo."""
        try:
            if self.inbox.is_dir() and not any(self.inbox.iterdir()):
                self.inbox.rmdir()
        except OSError:
            pass
