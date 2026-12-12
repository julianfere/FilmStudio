"""Sesión de trabajo sobre un rollo (lo que usa la interfaz, sin Qt).

Junta el estado guardado, el análisis, la caché de vistas previas y las
operaciones del panel del rollo: abrir, analizar, cambiar el tipo de película,
elegir la base a mano y orientar. Ninguna operación vuelve a revelar si las
imágenes de análisis ya están en memoria o en la caché.

Los métodos que tardan (`develop`, `analyze`) se llaman desde un hilo de
fondo; devuelven resultados y quien llama los aplica con `apply_analysis`
en el hilo de la interfaz, así una edición hecha mientras tanto no se pierde.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import review as RV
from .base import looks_bw
from .develop import read_daylight_wb
from .focus import FocusResult
from .frame import Crop, unrotate_point
from .geometry import VALID_ROTATIONS, unorient_point
from .invert import PROFILES, RollStats
from .preview import Preview, PreviewCache
from .roll import (
    OUTPUT_DIR, AnalysisResult, export_status, record_exports, write_error_report, CancelToken, EventCallback, FrameAnalysis, analyze_frames, develop_frames,
    estimate_roll_base,
    list_nefs, make_jobs,
)
from .review import rotate_frame
from .state import RollState, load_state, save_state

BASE_PICK_SIZE = 0.015  # lado de la zona de base manual, fracción del lado corto


@dataclass
class FrameInfo:
    """Lo que la interfaz necesita de una foto para dibujarla."""

    name: str
    index: int
    crop: Crop | None
    selected: bool
    pending_review: bool
    approved: bool
    gain: float
    focus: FocusResult | None = None


class RollSession:
    def __init__(self, folder: str | Path, cache: PreviewCache | None = None):
        self.folder = Path(folder)
        self.files = list_nefs(self.folder)
        if not self.files:
            raise ValueError(f"no hay NEF en {self.folder}")
        self.cache = cache or PreviewCache()
        self.frames: list[FrameAnalysis] | None = None
        self.state = self._load_matching_state()
        self.wb = self.state.wb if self.state and self.state.wb else read_daylight_wb(self.files[0])
        self.warnings: list[str] = list(self.state.warnings) if self.state else []

    # ------------------------------------------------------------ estado

    def _load_matching_state(self) -> RollState | None:
        try:
            st = load_state(self.folder)
        except (ValueError, OSError):
            return None
        if st is None or not st.stats or not st.base:
            return None
        if set(st.frames) != {p.name for p in self.files}:
            return None  # hay fotos nuevas o borradas: reanalizar (se conservan recortes manuales)
        return st

    @property
    def names(self) -> list[str]:
        return [p.name for p in self.files]

    @property
    def analyzed(self) -> bool:
        return self.state is not None

    def path(self, name: str) -> Path:
        return self.folder / name

    def save(self) -> None:
        if self.state is not None:
            save_state(self.folder, self.state)

    def frame_info(self, name: str) -> FrameInfo:
        i = self.names.index(name)
        fr = self.state.frames.get(name, {}) if self.state else {}
        c = fr.get("crop")
        crop = Crop.from_dict(c) if c else None
        return FrameInfo(
            name=name, index=i, crop=crop, selected=fr.get("selected", True),
            pending_review=bool(crop and crop.doubtful and not crop.approved),
            approved=bool(crop and crop.approved), gain=float(fr.get("exposure_gain", 1.0)),
            focus=FocusResult.from_dict(fr.get("focus")) or self._measured_focus(name),
        )

    def _measured_focus(self, name: str) -> FocusResult | None:
        """Foco medido al revelar, para estados guardados antes de que existiera la medición."""
        for f in self.frames or []:
            if f.name == name:
                return f.focus
        return None

    def stats(self) -> RollStats | None:
        return RollStats.from_dict(self.state.stats) if self.state and self.state.stats else None

    # ------------------------------------------------------------ análisis (hilo de fondo)

    def develop(self, *, workers: int | None = None, on_event: EventCallback | None = None,
                cancel: CancelToken | None = None) -> list[FrameAnalysis]:
        """Imágenes de análisis de todo el rollo (de la caché si están). Llena la caché de vistas previas."""
        return develop_frames(self.files, self.wb, workers=workers, cache_dir=self.cache.dir,
                              on_event=on_event, cancel=cancel)

    def analyze(self, frames: list[FrameAnalysis], film: str | None = None, base_rgb=None,
                base_note: str = "manual", auto_base: bool = False) -> tuple[str, AnalysisResult]:
        """Base, recortes y estadísticas sobre `frames`. Sin `film` usa el del estado o lo adivina.

        Una base elegida a mano antes se conserva, salvo con `auto_base`.
        """
        st = self.state
        if base_rgb is None and not auto_base and st and st.base and st.base.get("source") == "manual":
            base_rgb, base_note = st.base["rgb"], st.base.get("note", "manual")
        if film is None and st is not None:
            film = st.film
        elif film is None:  # primera vez: adivinar por el color de la base
            base = estimate_roll_base(frames, base_rgb, base_note)[1]
            film = "bw" if looks_bw(base.rgb) else "c41"
        res = analyze_frames(
            frames, film, self.wb, base_rgb=base_rgb, base_note=base_note,
            aspect=st.aspect if st else "3:2", margin=st.margin if st else 0.012,
        )
        return film, res

    def apply_analysis(self, frames: list[FrameAnalysis], film: str, res: AnalysisResult) -> None:
        """En el hilo de la interfaz: adopta el análisis conservando ediciones, selección y orientación."""
        self.frames = frames
        prev = self.state
        rotate, flip = (prev.rotate, prev.flip) if prev else (0, False)
        self.state = res.to_state(film, rotate, flip, previous=prev)
        self.warnings = list(res.warnings)
        self.save()

    # ------------------------------------------------------------ decisiones del rollo

    def set_orientation(self, rotate: int, flip: bool) -> None:
        if rotate not in VALID_ROTATIONS:
            raise ValueError(f"rotación inválida: {rotate}")
        self.state.rotate, self.state.flip = rotate, bool(flip)
        self.save()

    def rotate_frame(self, name: str, degrees: int) -> None:
        rotate_frame(self.state, name, degrees)
        self.save()

    def set_compensation(self, ev: float) -> None:
        self.state.compensation = round(float(min(max(ev, -2.0), 2.0)), 2)
        self.save()

    def base_at(self, name: str, x: float, y: float, preview: Preview) -> list[float]:
        """Base manual: mediana de una zona chica alrededor de (x, y), normalizados en la imagen
        mostrada (enderezada y orientada). Devuelve el RGB en las unidades del rollo."""
        info = self.frame_info(name)
        st = self.state
        sx, sy = unorient_point(x, y, *st.orientation(name))
        if info.crop:
            w, h = preview.canvas
            sx, sy = unrotate_point(sx, sy, info.crop.angle, w, h)
        img = preview.image
        H, W = img.shape[:2]
        r = max(2, round(BASE_PICK_SIZE * min(W, H) / 2))
        cx, cy = round(sx * W), round(sy * H)
        if not (0 <= cx < W and 0 <= cy < H):
            raise ValueError("la zona queda fuera de la foto")
        patch = img[max(0, cy - r) : cy + r + 1, max(0, cx - r) : cx + r + 1].reshape(-1, 3).astype(np.float64)
        rgb = np.median(patch, axis=0) / 65535.0 * info.gain
        if rgb.min() <= 0.002:
            raise ValueError("esa zona es casi negra: elegí film sin imagen (el margen entre fotos o al lado de las perforaciones)")
        if rgb.max() >= 0.97:
            raise ValueError("esa zona está saturada: es luz directa, no film")
        return [float(v) for v in rgb]

    # ------------------------------------------------------------ revisión y lote

    def summary(self) -> tuple[int, int]:
        return RV.summary(self.state) if self.state else (0, 0)

    def review_list(self) -> list[str]:
        return RV.needs_review(self.state) if self.state else []

    def selected(self) -> list[str]:
        return RV.selected(self.state) if self.state else []

    @property
    def default_output_dir(self) -> Path:
        return self.folder / OUTPUT_DIR

    @property
    def output_dir(self) -> Path:
        if self.state and self.state.output_dir:
            return Path(self.state.output_dir)
        return self.default_output_dir

    def set_output_dir(self, path: str | Path | None) -> None:
        """Destino de la exportación de este rollo (None vuelve a <rollo>/convertidos)."""
        if path is not None and Path(path).resolve() == self.default_output_dir.resolve():
            path = None
        self.state.output_dir = None if path is None else str(Path(path))
        self.save()

    def estimated_export_bytes(self, names: list[str]) -> int:
        """Tamaño aproximado de los TIFF (16 bits sin compresión, con el recorte de cada foto)."""
        st = self.state
        w, h = st.canvas or (6000, 4000)
        ch = 1 if PROFILES[st.film].mono else 3
        total = 0
        for n in names:
            c = self.frame_info(n).crop
            fx, fy = ((c.rect[2] - c.rect[0]), (c.rect[3] - c.rect[1])) if c else (1.0, 1.0)
            total += int(fx * w * fy * h * ch * 2) + 64 * 1024
        return total

    def export_jobs(self, demosaic: str = "fast", metadata: bool = True, names: list[str] | None = None):
        chosen = set(names if names is not None else self.selected())
        files = [p for p in self.files if p.name in chosen]
        return make_jobs(files, self.output_dir, self.state, demosaic, metadata=metadata)

    def export_statuses(self, jobs) -> dict[str, str]:
        """Por foto: "nueva", "cambió" o "al día" (el TIFF del destino ya sale de esta configuración)."""
        return {j.name: export_status(self.state, j) for j in jobs}

    def finish_export(self, jobs, results) -> Path | None:
        """Anota lo exportado y deja el informe de errores. Devuelve la ruta del informe, si hubo errores."""
        record_exports(self.state, jobs, results)
        self.save()
        return write_error_report(self.output_dir, results)
