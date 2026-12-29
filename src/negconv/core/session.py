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

import copy
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import review as RV
from .base import looks_bw
from .base_shot import find_base_shot, measure_base_shot
from .develop import read_daylight_wb
from .edit import Edit, Look, look_for
from .export import extension
from .focus import FocusResult, needs_review
from .frame import Crop, unrotate_point
from .geometry import VALID_ROTATIONS, unorient_point
from .invert import PROFILES, Print, RollStats, apply_neutral, stats_current
from .preview import Preview, PreviewCache
from .roll import (
    OUTPUT_DIR, AnalysisResult, export_status, record_exports, write_error_report, CancelToken, EventCallback, FrameAnalysis, analyze_frames, develop_frames,
    estimate_roll_base, exposure_gains,
    list_nefs, make_jobs,
)
from .review import rotate_frame
from .state import RollState, load_state, save_state

# Tamaño de lo exportado, medido con samples/ (rehacer si cambia la compresión o la calidad).
PNG_RATIO = 0.87  # del tamaño sin comprimir: el grano del film comprime poco
JPG_BYTES_PER_PX = {1: 0.21, 3: 0.45}  # por píxel, B/N y color, calidad 95
UNDO_LIMIT = 100
MERGE_SECONDS = 2.0  # cambios seguidos del mismo control (un arrastre) = un solo paso de deshacer
KEEP_ON_UNDO = ("output_dir", "export_format")  # no son ediciones: deshacer no los toca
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
        self._undo: list[tuple[str, dict]] = []
        self._redo: list[tuple[str, dict]] = []
        self._merge: tuple | None = None  # (clave, hora) del último paso, para juntar arrastres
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
        """Hay estado con las estadísticas del método vigente (si son viejas, se recalculan al
        revelar; mientras tanto se muestran con las viejas y se conservan las ediciones)."""
        return self.state is not None and stats_current(self.state.stats)

    def refresh_files(self) -> list[str]:
        """Vuelve a listar la carpeta (p. ej. después de dejar una toma en el rollo). Devuelve las nuevas."""
        before = set(self.names)
        self.files = list_nefs(self.folder)
        return [n for n in self.names if n not in before]

    @property
    def complete(self) -> bool:
        """El estado tiene todas las fotos de la carpeta (si no, hay que analizar de nuevo)."""
        return self.state is not None and set(self.state.frames) >= set(self.names)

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

    # ------------------------------------------------------------ deshacer

    def checkpoint(self, label: str, merge=None) -> None:
        """Guarda el estado antes de un cambio. Con `merge`, los cambios seguidos con la misma
        clave (un deslizador que se arrastra) quedan en un solo paso."""
        if self.state is None:
            return
        now = time.monotonic()
        if merge is not None and self._merge and self._merge[0] == merge and now - self._merge[1] < MERGE_SECONDS:
            self._merge = (merge, now)
            return
        self._merge = (merge, now) if merge is not None else None
        self._undo.append((label, copy.deepcopy(self.state.to_dict())))
        del self._undo[:-UNDO_LIMIT]
        self._redo.clear()

    def discard_checkpoint(self) -> None:
        """El cambio no llegó a hacerse (p. ej. un reanálisis que falló): sacar su paso."""
        if self._undo:
            self._undo.pop()
        self._merge = None

    @property
    def can_undo(self) -> str | None:
        return self._undo[-1][0] if self._undo else None

    @property
    def can_redo(self) -> str | None:
        return self._redo[-1][0] if self._redo else None

    def undo(self) -> str | None:
        """Vuelve al estado anterior al último cambio. Devuelve qué se deshizo."""
        return self._step(self._undo, self._redo)

    def redo(self) -> str | None:
        return self._step(self._redo, self._undo)

    def _step(self, src: list, dst: list) -> str | None:
        if not src or self.state is None:
            return None
        label, snap = src.pop()
        dst.append((label, copy.deepcopy(self.state.to_dict())))
        cur = self.state
        new = RollState.from_dict(snap)
        for k in KEEP_ON_UNDO:
            setattr(new, k, getattr(cur, k))
        for name, fr in new.frames.items():  # lo exportado ya está en el disco
            exp = (cur.frames.get(name) or {}).get("export")
            if exp:
                fr["export"] = exp
            else:
                fr.pop("export", None)
        self.state = new
        self._merge = None
        self.save()
        return label

    # ------------------------------------------------------------ edición

    def look(self, name: str) -> Look:
        return look_for(self.state, name)

    def edit(self, name: str) -> Edit:
        return Edit.from_dict((self.state.frames.get(name) or {}).get("edit"))

    def set_edit(self, name: str, edit: Edit) -> None:
        fr = self.state.frames.setdefault(name, {})
        d = edit.to_dict()
        if d:
            fr["edit"] = d
        else:
            fr.pop("edit", None)
        self.save()

    def copy_edit(self, name: str, targets: list[str]) -> int:
        """Copia la edición de `name` a `targets` (sin contar `name`). Devuelve cuántas cambió."""
        d = (self.state.frames.get(name) or {}).get("edit")
        n = 0
        for t in targets:
            if t == name:
                continue
            fr = self.state.frames.setdefault(t, {})
            if d:
                fr["edit"] = copy.deepcopy(d)
            else:
                fr.pop("edit", None)
            n += 1
        self.save()
        return n

    def roll_print(self) -> Print:
        return Print.from_dict(self.state.print)

    def set_roll_print(self, pr: Print) -> None:
        self.state.print = pr.to_dict() or None
        self.save()

    # ------------------------------------------------------------ análisis (hilo de fondo)

    def develop(self, *, workers: int | None = None, on_event: EventCallback | None = None,
                cancel: CancelToken | None = None) -> list[FrameAnalysis]:
        """Imágenes de análisis de todo el rollo (de la caché si están). Llena la caché de vistas previas."""
        return develop_frames(self.files, self.wb, workers=workers, cache_dir=self.cache.dir,
                              on_event=on_event, cancel=cancel)

    def analyze(self, frames: list[FrameAnalysis], film: str | None = None, base_rgb=None,
                base_note: str = "manual", auto_base: bool = False, neutral: dict | None = None,
                auto_neutral: bool = False) -> tuple[str, AnalysisResult]:
        """Base, recortes y estadísticas sobre `frames`. Sin `film` usa el del estado o lo adivina.

        Una base o un gris elegidos a mano antes se conservan, salvo con `auto_base` / `auto_neutral`.
        """
        st = self.state
        if neutral is None and not auto_neutral and st is not None:
            neutral = st.neutral
        ref = exposure_gains([f.exposure for f in frames])[0]
        # Lo elegido a mano está en las unidades del rollo: si con las fotos nuevas cambió la exposición de
        # referencia, se convierte.
        k = ref / st.ref_exposure if st is not None and st.ref_exposure and ref > 0 else 1.0
        if neutral is not None and st is not None and neutral is st.neutral and k != 1.0:
            neutral = dict(neutral, rgb=[v * k for v in neutral["rgb"]])
        if base_rgb is None and not auto_base:
            if st and st.base:
                if st.base.get("source") == "manual":
                    base_rgb, base_note = [v * k for v in st.base["rgb"]], st.base.get("note", "manual")
            elif (shot := find_base_shot(self.folder)) is not None:
                bs = measure_base_shot(shot, self.wb)
                base_rgb, base_note = bs.roll_rgb(ref), bs.note
        if film is None and st is not None:
            film = st.film
        elif film is None:  # primera vez: adivinar por el color de la base
            base = estimate_roll_base(frames, base_rgb, base_note)[1]
            film = "bw" if looks_bw(base.rgb) else "c41"
        res = analyze_frames(
            frames, film, self.wb, base_rgb=base_rgb, base_note=base_note,
            aspect=st.aspect if st else "3:2", margin=st.margin if st else 0.012, neutral=neutral,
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

    def _sample_at(self, name: str, x: float, y: float, preview: Preview) -> np.ndarray:
        """Mediana de una zona chica alrededor de (x, y), normalizados en la imagen mostrada
        (enderezada y orientada). Lineal, en las unidades del rollo (con la ganancia de la foto)."""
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
        return np.median(patch, axis=0) / 65535.0 * info.gain

    def base_at(self, name: str, x: float, y: float, preview: Preview) -> list[float]:
        """Base manual desde un clic en la imagen mostrada. Devuelve el RGB en las unidades del rollo."""
        rgb = self._sample_at(name, x, y, preview)
        if rgb.min() <= 0.002:
            raise ValueError("esa zona es casi negra: elegí film sin imagen (el margen entre fotos o al lado de las perforaciones)")
        if rgb.max() >= 0.97:
            raise ValueError("esa zona está saturada: es luz directa, no film")
        return [float(v) for v in rgb]

    def neutral_at(self, name: str, x: float, y: float, preview: Preview) -> dict:
        """Gris elegido a mano desde un clic en el positivo. Verifica que se pueda usar con la
        conversión actual (si no, ValueError con el motivo) y lo devuelve listo para `analyze`."""
        st = self.state
        if st is None or not st.stats or not st.base:
            raise ValueError("todavía no hay conversión del rollo")
        if PROFILES[st.film].mono:
            raise ValueError("en blanco y negro no hay balance de color")
        rgb = self._sample_at(name, x, y, preview)
        if rgb.max() >= 0.97:
            raise ValueError("esa zona está saturada en el escaneo: elegí otra")
        apply_neutral(RollStats.from_dict(st.stats), st.base["rgb"], rgb, PROFILES[st.film])
        return {"rgb": [float(v) for v in rgb], "note": f"zona de {name}"}

    # ------------------------------------------------------------ revisión y lote

    def summary(self) -> tuple[int, int]:
        return RV.summary(self.state) if self.state else (0, 0)

    def review_list(self) -> list[str]:
        return RV.needs_review(self.state) if self.state else []

    def focus_review(self) -> tuple[list[str], int]:
        """Fotos para "revisar foco" y cuántas quedaron sin medir (sin perforaciones o sin analizar)."""
        out, unmeasured = [], 0
        for name in self.names:
            f = self.frame_info(name).focus
            if f is None or f.width is None:
                unmeasured += 1
            elif needs_review(f):
                out.append(name)
        return out, unmeasured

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

    def set_export_format(self, fmt: str) -> None:
        extension(fmt)  # valida
        self.state.export_format = fmt
        self.save()

    def estimated_export_bytes(self, names: list[str], fmt: str | None = None) -> int:
        """Tamaño aproximado de los archivos, con el recorte de cada foto."""
        st = self.state
        fmt = fmt or st.export_format
        w, h = st.canvas or (6000, 4000)
        ch = 1 if PROFILES[st.film].mono else 3
        per_px = ch * 2 * PNG_RATIO if fmt == "png" else JPG_BYTES_PER_PX[ch]
        total = 0
        for n in names:
            c = self.frame_info(n).crop
            fx, fy = ((c.rect[2] - c.rect[0]), (c.rect[3] - c.rect[1])) if c else (1.0, 1.0)
            total += int(fx * w * fy * h * per_px) + 64 * 1024
        return total

    def export_jobs(self, demosaic: str = "fast", metadata: bool = True, names: list[str] | None = None):
        chosen = set(names if names is not None else self.selected())
        files = [p for p in self.files if p.name in chosen]
        return make_jobs(files, self.output_dir, self.state, demosaic, metadata=metadata)

    def export_statuses(self, jobs) -> dict[str, str]:
        """Por foto: "nueva", "cambió" o "al día" (el archivo del destino ya sale de esta configuración)."""
        return {j.name: export_status(self.state, j) for j in jobs}

    def finish_export(self, jobs, results) -> Path | None:
        """Anota lo exportado y deja el informe de errores. Devuelve la ruta del informe, si hubo errores."""
        record_exports(self.state, jobs, results)
        self.save()
        return write_error_report(self.output_dir, results)
