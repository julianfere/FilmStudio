"""Orquestación de un rollo: análisis (pasada 1) y exportación (pasada 2).

Pasada 1: cada NEF se revela en half_size en un proceso aparte y vuelve solo
una versión reducida. Con eso se calculan la luz directa, la base del rollo y
las estadísticas de normalización (una vez por ROLLO).

Pasada 2: cada proceso revela a resolución completa, invierte con LUT, orienta
y escribe el PNG o JPG. Al proceso principal solo vuelven tiempos y estado.

La API (eventos de progreso + token de cancelación) está pensada para que la
interfaz de la fase 3 la use sin bloquearse.
"""

from __future__ import annotations

import copy
import hashlib
import json
import multiprocessing as mp
import os
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ProcessPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import base as base_mod
from . import tight as tight_mod
from .base import BaseEstimate, BaseNotFound
from .base_shot import find_base_shot, measure_base_shot
from .develop import develop, develop_u16, read_daylight_wb
from .export import DEFAULT_FORMAT, extension, write_image
from .focus import FocusResult, focus_warning, roll_focus
from .frame import MARGIN, Crop, FrameDetection, apply_crop, detect_frame, refine_with_roll, roll_frame_size
from .geometry import orient
from .edit import Edit, Look, apply_edit, look_for
from .invert import PROFILES, NeutralError, Print, RollStats, apply_luts, apply_neutral, compute_roll_stats, frame_samples
from .metadata import read_camera_meta
from .preview import PreviewCache, make_preview
from .state import RollState

OUTPUT_DIR = "convertidos"
UNEVEN_LIGHT_EV = 0.25  # diferencia de luz entre lados del cuadro que se avisa

# Etapas de cada foto
QUEUED, DEVELOPING, INVERTING, WRITING, DONE, ERROR, CANCELLED, ANALYZING = (
    "en cola", "revelando", "invirtiendo", "escribiendo", "listo", "error", "cancelado", "analizando",
)


@dataclass
class ProgressEvent:
    name: str
    stage: str
    message: str = ""


EventCallback = Callable[[ProgressEvent], None]


class CancelToken:
    def __init__(self) -> None:
        self._ev = threading.Event()

    def cancel(self) -> None:
        self._ev.set()

    @property
    def cancelled(self) -> bool:
        return self._ev.is_set()


def list_nefs(folder: str | Path) -> list[Path]:
    return sorted(p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() == ".nef")


def default_workers() -> int:
    """LibRaw ya usa varios hilos (OpenMP) por foto: más de ~4 procesos se pisan.

    Medido en un i7-12700F (20 hilos): 4 procesos 0,45 s/foto de revelado,
    8 procesos 0,70 s/foto.
    """
    return max(1, min(4, (os.cpu_count() or 4) // 4))


def exposure_gains(evs: list[float]) -> tuple[float, list[float]]:
    """Exposición de referencia del rollo y factor por foto para igualarlas."""
    valid = [e for e in evs if e > 0]
    if not valid:
        return 0.0, [1.0] * len(evs)
    ref = float(np.median(valid))
    return ref, [ref / e if e > 0 else 1.0 for e in evs]


# ---------------------------------------------------------------- pasada 1


@dataclass
class FrameAnalysis:
    name: str
    small: np.ndarray  # lineal, reducida, SIN ganancia de exposición
    exposure: float
    gain: float = 1.0
    clusters: list = field(default_factory=list)
    base: BaseEstimate | None = None
    free: FrameDetection | None = None  # detección sin conocer el rollo
    detection: FrameDetection | None = None  # con el tamaño de frame del rollo
    crop: Crop | None = None  # recorte automático (margen + proporción)
    canvas: tuple[int, int] = (0, 0)  # tamaño a resolución completa (ancho, alto)
    refined_for: tuple | None = None  # (tamaño del rollo, base) con que se calculó `detection`
    focus: FocusResult | None = None  # foco del escaneo (borde de las perforaciones)
    tight: tight_mod.TightEdges | None = None  # bordes para el cuadro que casi llena la toma


@dataclass
class AnalysisResult:
    wb: list[float]
    ref_exposure: float
    base: BaseEstimate
    base_source: str  # "auto" | "manual"
    stats: RollStats
    backlight: list[float] | None
    frames: list[FrameAnalysis]
    warnings: list[str]
    canvas: tuple[int, int] = (0, 0)
    aspect: str = "3:2"
    margin: float = MARGIN
    neutral: dict | None = None  # gris elegido a mano (ya aplicado a `stats`)

    def to_state(self, film: str, rotate: int, flip: bool, previous: RollState | None = None) -> RollState:
        """Arma el estado del rollo. De `previous` se conservan los recortes manuales,
        las aprobaciones que siguen valiendo y la selección del lote."""
        b = self.base.to_dict()
        b["source"] = self.base_source
        old = previous.frames if previous else {}
        frames = {}
        for f in self.frames:
            prev = old.get(f.name, {})
            auto = f.crop.to_dict() if f.crop else None
            crop = auto
            pc = prev.get("crop")
            if pc and pc.get("source") == "manual":
                crop = pc
            elif pc and auto and pc.get("approved") and _same_rect(pc, auto):
                crop = dict(auto, approved=True)
            frames[f.name] = {
                "exposure_gain": f.gain,
                "base": None if f.base is None else f.base.to_dict(),
                "auto_crop": auto,
                "crop": crop,
                "selected": prev.get("selected", True),
                "focus": f.focus.to_dict() if f.focus else None,
            }
            for key in ("export", "rotate", "edit"):  # lo que no depende del análisis
                if prev.get(key):
                    frames[f.name][key] = prev[key]
        return RollState(
            film=film, wb=self.wb, ref_exposure=self.ref_exposure, base=b,
            stats=self.stats.to_dict(), rotate=rotate, flip=flip, frames=frames,
            aspect=self.aspect, margin=self.margin, canvas=list(self.canvas), warnings=list(self.warnings),
            output_dir=previous.output_dir if previous else None,
            compensation=previous.compensation if previous else 0.0,
            neutral=self.neutral,
            export_format=previous.export_format if previous else "png",
            print=previous.print if previous else None,
        )


def _same_rect(a: dict, b: dict, tol: float = 0.005) -> bool:
    return abs(a["angle"] - b["angle"]) < 0.05 and all(abs(x - y) < tol for x, y in zip(a["rect"], b["rect"]))


def _analyze_one(args) -> tuple[str, np.ndarray, float, FrameDetection, tuple[int, int]]:
    path, wb, cache_dir = args
    if cache_dir:  # la interfaz guarda de paso la vista previa (el revelado ya está hecho)
        pv = PreviewCache(cache_dir, mem_items=0).load(path, wb)
    else:
        pv = make_preview(path, wb)
    # La estimación del ángulo es lo caro de la detección: se hace en el proceso hijo.
    return (Path(path).name, pv.small, pv.exposure, detect_frame(pv.small), pv.canvas, pv.focus,
            tight_mod.examine(pv.small))


def develop_frames(
    files: list[Path],
    wb: list[float],
    *,
    workers: int | None = None,
    cache_dir: str | Path | None = None,
    on_event: EventCallback | None = None,
    cancel: CancelToken | None = None,
) -> list[FrameAnalysis]:
    """Primera parte del análisis, en procesos: half_size reducido + detección libre del frame."""
    if not files:
        raise ValueError("la carpeta no tiene NEF")
    emit = on_event or (lambda e: None)
    results: dict[str, tuple] = {}
    with ProcessPoolExecutor(max_workers=workers or default_workers()) as ex:
        futs = {ex.submit(_analyze_one, (str(p), wb, str(cache_dir) if cache_dir else None)): p.name for p in files}
        for f in futs.values():
            emit(ProgressEvent(f, ANALYZING))
        for fut in _as_completed_cancellable(futs, cancel):
            if fut.cancelled():
                continue
            name, *rest = fut.result()
            results[name] = rest
            emit(ProgressEvent(name, DONE))
    if cancel and cancel.cancelled:
        raise CancelledError()
    out = []
    for p in files:
        small, ev, free, canvas, focus, tight = results[p.name]
        out.append(FrameAnalysis(p.name, small, ev, free=free, canvas=canvas, focus=FocusResult.from_dict(focus),
                                 tight=tight))
    return out


def analyze_roll(
    files: list[Path],
    film: str,
    *,
    wb: list[float] | None = None,
    base_rect: tuple[str, tuple[int, int, int, int]] | None = None,
    base_rgb: list[float] | None = None,
    workers: int | None = None,
    aspect: str = "3:2",
    margin: float = MARGIN,
    neutral: dict | None = None,
    cache_dir: str | Path | None = None,
    on_event: EventCallback | None = None,
    cancel: CancelToken | None = None,
) -> AnalysisResult:
    if not files:
        raise ValueError("la carpeta no tiene NEF")
    PROFILES[film]  # validar antes de revelar
    wb = wb or read_daylight_wb(files[0])
    frames = develop_frames(files, wb, workers=workers, cache_dir=cache_dir, on_event=on_event, cancel=cancel)
    note = "archivo"
    if base_rgb is None and base_rect is not None:
        name, rect = base_rect
        match = [i for i, f in enumerate(frames)
                 if f.name.lower() == name.lower() or Path(f.name).stem.lower() == name.lower()]
        if not match:
            raise ValueError(f"--base-rect: no encuentro la foto {name!r} en el rollo")
        i = match[0]
        gain = exposure_gains([f.exposure for f in frames])[1][i]
        half = develop(files[i], wb, half_size=True) * gain
        base_rgb, note = base_mod.base_from_rect(half, rect, scale=0.5), f"zona de {frames[i].name}"
    elif base_rgb is None and (shot := find_base_shot(files[0].parent)) is not None:
        bs = measure_base_shot(shot, wb)
        base_rgb, note = bs.roll_rgb(exposure_gains([f.exposure for f in frames])[0]), bs.note
    return analyze_frames(frames, film, wb, base_rgb=base_rgb, base_note=note, aspect=aspect, margin=margin,
                          neutral=neutral)


def analyze_frames(
    frames: list[FrameAnalysis],
    film: str,
    wb: list[float],
    *,
    base_rgb: list[float] | None = None,
    base_note: str = "manual",
    aspect: str = "3:2",
    margin: float = MARGIN,
    neutral: dict | None = None,
) -> AnalysisResult:
    """Segunda parte del análisis (proceso principal, rápida): base, recortes y estadísticas del rollo.

    Se puede repetir sobre los mismos `frames` al cambiar el tipo de película o la base
    sin volver a revelar. `base_rgb` es una base manual en las unidades del rollo
    (con la ganancia de exposición ya aplicada). `neutral` es el gris elegido a mano
    ({"rgb": ..., "note": ...}, mismas unidades): se aplica sobre el balance automático.
    """
    profile = PROFILES[film]
    canvas = frames[0].canvas
    ref, roll_base, source, backlight, warnings = estimate_roll_base(frames, base_rgb, base_note)

    # Recorte: segunda pasada con el tamaño de frame típico del rollo.
    edges = tight_edges(frames)
    size = None if edges else roll_frame_size([f.free for f in frames])
    if edges:
        geo = tight_mod.roll_geometry(edges)
        for f, e in zip(frames, edges):
            f.detection, f.refined_for = tight_mod.resolve(e, geo), None
        spread = tight_mod.light_spread(edges, [f.gain for f in frames])
        if spread > UNEVEN_LIGHT_EV:
            warnings.append(f"la luz no es pareja: el film sin exponer cambia {spread:.1f} EV de un lado a otro del cuadro")
    elif size is None:
        warnings.append("pocas fotos con el frame claro: el recorte de cada foto se detectó por separado")
    fw = focus_warning(roll_focus([f.focus for f in frames]))
    if fw:
        warnings.append(fw)
    for f in frames:
        if not edges:
            # Base en las unidades de esta foto (sin la ganancia de exposición).
            base_lum = float(np.mean(roll_base.rgb)) / f.gain
            key = (size, round(base_lum, 7))
            if f.detection is None or f.refined_for != key:  # al cambiar solo la película no hace falta repetirla
                f.detection = refine_with_roll(f.small, f.free, size, base_lum)
                f.refined_for = key
        f.crop = f.detection.to_crop(aspect, margin, *canvas)

    # Estadísticas sobre el área de cada frame (con un margen extra de seguridad).
    samples = [
        frame_samples(apply_crop(f.small * f.gain, f.crop), roll_base.rgb, profile, center=0.9) for f in frames
    ]
    stats = compute_roll_stats(samples, profile)
    if neutral:
        try:
            stats = apply_neutral(stats, roll_base.rgb, neutral["rgb"], profile)
        except NeutralError as e:  # p. ej. con otra base: queda el balance automático
            warnings.append(f"no se pudo usar el gris elegido ({e}): se usa el balance automático")
            neutral = None
    return AnalysisResult(
        wb=wb, ref_exposure=ref, base=roll_base, base_source=source, stats=stats,
        backlight=None if backlight is None else [float(v) for v in backlight],
        frames=frames, warnings=warnings, canvas=canvas, aspect=aspect, margin=margin, neutral=neutral,
    )


def tight_edges(frames: list[FrameAnalysis]) -> list[tight_mod.TightEdges] | None:
    """Bordes de cada foto (sin los falsos) si el rollo se escaneó con el cuadro casi lleno; si no, None.
    Trabaja sobre copias: con otras fotos en el rollo se vuelve a decidir."""
    if any(f.tight is None for f in frames):
        return None
    edges = [copy.deepcopy(f.tight) for f in frames]
    if not tight_mod.is_tight(edges, [f.focus.holes if f.focus else None for f in frames]):
        return None
    tight_mod.reject_false_edges(edges, exposure_gains([f.exposure for f in frames])[1])
    return edges


def estimate_roll_base(frames: list[FrameAnalysis], base_rgb=None, base_note: str = "manual"):
    """Ganancias de exposición, luz directa y base del rollo (la manual si se da).

    Devuelve (exposición de referencia, base, "auto"|"manual", luz directa, avisos).
    Los grupos del borde quedan guardados en cada foto para la próxima vez.
    """
    ref, gains = exposure_gains([f.exposure for f in frames])
    edges = tight_edges(frames)
    for f, g in zip(frames, gains):
        if edges:
            f.gain = g
            continue
        if not f.clusters or f.gain != g:
            f.clusters = base_mod.find_clusters(f.small, gain=g)
        f.gain = g
    # Con el cuadro casi lleno no hay luz directa a la vista: lo más claro del borde es la base.
    backlight = None if edges else base_mod.estimate_backlight([f.clusters for f in frames])
    warnings: list[str] = []
    for i, f in enumerate(frames):
        if edges:
            f.base = tight_mod.margin_base(edges[i])
            if f.base is not None:
                f.base.rgb = [v * f.gain for v in f.base.rgb]
            continue
        try:
            f.base = base_mod.pick_base(f.clusters, backlight)
        except BaseNotFound:
            f.base = None
    if base_rgb is not None:
        roll_base, source = BaseEstimate(rgb=[float(v) for v in base_rgb], confidence=1.0, note=base_note), "manual"
    else:
        ests = [f.base for f in frames if f.base is not None]
        if not ests:
            raise BaseNotFound(
                "no pude detectar la base del film en ninguna foto. Sacá una toma de film sin exponer (la punta) y "
                "elegí “Usar como base” en Captura, o indicala con --base-rect o --base-file"
            )
        roll_base, source = base_mod.combine_bases(ests), "auto"
        warnings += _base_warnings(frames, roll_base)
    lum = float(np.mean(roll_base.rgb))
    if max(roll_base.rgb) > 0.9:
        warnings.append("la base está casi saturada: las tomas están sobreexpuestas")
    elif lum < 0.03:
        warnings.append("la base es muy oscura: las tomas están subexpuestas (más ruido en las sombras)")
    return ref, roll_base, source, backlight, warnings


def _base_warnings(frames: list[FrameAnalysis], roll_base: BaseEstimate) -> list[str]:
    ref = np.log10(roll_base.rgb)
    off = [f.name for f in frames if f.base is not None and np.abs(np.log10(f.base.rgb) - ref).max() > 0.05]
    missing = [f.name for f in frames if f.base is None]
    out = []
    if off:
        out.append(f"la base difiere del resto en {len(off)} foto(s): {', '.join(off)}"
                   + (" — ¿hay más de un rollo en la carpeta?" if len(off) > len(frames) / 4 else ""))
    if missing:
        out.append(f"sin base visible en: {', '.join(missing)}")
    return out


# ---------------------------------------------------------------- pasada 2


@dataclass(frozen=True)
class ExportJob:
    src: str
    dst: str
    wb: tuple[float, ...]
    gain: float
    base: tuple[float, ...]
    stats_lo: tuple[float, ...]
    stats_hi: tuple[float, ...]
    film: str
    rotate: int
    flip: bool
    demosaic: str
    metadata: bool
    crop: dict | None = None
    ev: float = 0.0  # exposición de copia: la del rollo + la de la foto
    fmt: str = DEFAULT_FORMAT  # "png" (16 bits, ProPhoto) | "jpg" (8 bits, sRGB)
    print: dict | None = None  # copia (rollo + foto), solo lo distinto del valor por defecto
    tint_gains: tuple[float, ...] | None = None  # temperatura y tinte de la foto
    edit: dict | None = None  # edición de la foto (core/edit.Edit)

    def look(self) -> Look:
        return Look(ev=self.ev, pr=Print.from_dict(self.print), wb=self.tint_gains, edit=Edit.from_dict(self.edit))

    @property
    def name(self) -> str:
        return Path(self.src).name

    def signature(self) -> str:
        """Huella de todo lo que define el archivo exportado: si no cambia, sigue valiendo."""
        d = asdict(self)
        d.pop("dst")
        for k in ("ev", "print", "tint_gains", "edit"):  # sin ajustes: no cuentan
            if not d[k]:
                d.pop(k)
        st = Path(self.src).stat()
        d["src"] = [Path(self.src).name, st.st_size, st.st_mtime_ns]
        d["version"] = EXPORT_VERSION
        raw = json.dumps(d, sort_keys=True, default=float)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


# Cambiarlo cuando cambie el procesamiento de la exportación: todo vuelve a contar como "cambió".
EXPORT_VERSION = 4  # 4: exposición antes del hombro, copia y edición
ERROR_REPORT = "negconv-errores.txt"


def export_one(job: ExportJob, queue=None) -> dict:
    """Procesa una foto de punta a punta. Devuelve tiempos por etapa (segundos)."""
    name = Path(job.src).name

    def emit(stage, msg=""):
        if queue is not None:
            queue.put((name, stage, msg))

    profile = PROFILES[job.film]
    t0 = time.perf_counter()
    emit(DEVELOPING)
    rgb16 = develop_u16(job.src, list(job.wb), demosaic=job.demosaic)
    if job.crop:
        # Sobre datos lineales, antes de invertir. Cúbica: la lineal ablanda ~15 % el detalle fino al rotar.
        rgb16 = apply_crop(rgb16, Crop.from_dict(job.crop), cv2.INTER_CUBIC)
    t1 = time.perf_counter()
    emit(INVERTING)
    look = job.look()
    luts = look.luts(job.base, RollStats(list(job.stats_lo), list(job.stats_hi)), profile, gain=job.gain)
    out = apply_luts(rgb16, luts, profile.mono)
    del rgb16
    out = orient(apply_edit(out, look.edit, 1.0), job.rotate, job.flip)
    t2 = time.perf_counter()
    emit(WRITING)
    meta = read_camera_meta(job.src) if job.metadata else None
    write_image(job.dst, out, meta, job.fmt)
    t3 = time.perf_counter()
    emit(DONE, f"{t3 - t0:.1f} s")
    return {"name": name, "file": job.dst, "develop": t1 - t0, "invert": t2 - t1, "write": t3 - t2, "total": t3 - t0}


def make_jobs(
    files: list[Path], out_dir: Path, state: RollState, demosaic: str, metadata: bool, crop: bool = True,
    fmt: str | None = None,
) -> list[ExportJob]:
    """Un trabajo por foto. Sin `fmt` usa el formato guardado para el rollo."""
    fmt = fmt or state.export_format
    ext = extension(fmt)
    jobs = []
    for p in files:
        fr = state.frames.get(p.name) or {}
        gain = fr.get("exposure_gain", 1.0)
        look = look_for(state, p.name)
        jobs.append(ExportJob(
            src=str(p), dst=str(out_dir / (p.stem + ext)), wb=tuple(state.wb), gain=float(gain), fmt=fmt,
            base=tuple(state.base["rgb"]), stats_lo=tuple(state.stats["lo"]), stats_hi=tuple(state.stats["hi"]),
            film=state.film, rotate=state.orientation(p.name)[0], flip=state.flip, demosaic=demosaic, metadata=metadata,
            ev=look.ev, print=look.pr.to_dict() or None, tint_gains=look.wb, edit=look.edit.to_dict() or None,
            crop=fr.get("crop") if crop else None,
        ))
    return jobs


def export_roll(
    jobs: list[ExportJob],
    *,
    workers: int | None = None,
    on_event: EventCallback | None = None,
    cancel: CancelToken | None = None,
    retries: int = 1,
) -> list[dict]:
    """Exporta en paralelo. Emite eventos por foto; con `cancel` no arranca fotos nuevas.

    Las fotos que fallan se reintentan al final con la mitad de procesos (un proceso que
    se cae por memoria arrastra a los demás de la tanda). Los resultados con error traen
    "error" y "attempts".
    """
    emit = on_event or (lambda e: None)
    workers = workers or default_workers()
    attempt = 1
    results = _export_pass(jobs, workers, emit, cancel)
    while retries > 0 and not (cancel and cancel.cancelled):
        failed = {r["name"] for r in results if "error" in r}
        if not failed:
            break
        again = [j for j in jobs if j.name in failed]
        attempt += 1
        retries -= 1
        workers = max(1, workers // 2)
        for j in again:
            emit(ProgressEvent(j.name, QUEUED, f"reintento {attempt - 1}"))
        retried = {r["name"]: r for r in _export_pass(again, workers, emit, cancel)}
        results = [retried.get(r["name"], r) for r in results]
    for r in results:
        if "error" in r:
            r["attempts"] = attempt
    return results


def _export_pass(jobs, workers, emit, cancel) -> list[dict]:
    results: list[dict] = []
    with mp.Manager() as manager:
        queue = manager.Queue()
        stop = threading.Event()

        def pump():
            while not stop.is_set() or not queue.empty():
                try:
                    name, stage, msg = queue.get(timeout=0.1)
                except Exception:
                    continue
                emit(ProgressEvent(name, stage, msg))

        th = threading.Thread(target=pump, daemon=True)
        th.start()
        try:
            with ProcessPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(export_one, j, queue): j for j in jobs}
                for j in futs.values():
                    emit(ProgressEvent(j.name, QUEUED))
                for fut in _as_completed_cancellable(futs, cancel):
                    job = futs[fut]
                    name = job.name
                    if fut.cancelled():
                        emit(ProgressEvent(name, CANCELLED))
                        continue
                    try:
                        r = fut.result()
                    except Exception as e:  # una foto que falla no frena el resto
                        msg = describe_error(e)
                        emit(ProgressEvent(name, ERROR, msg))
                        results.append({"name": name, "file": job.dst, "error": msg})
                        continue
                    results.append(r)  # "listo" llega por la cola, después de las otras etapas
        finally:
            stop.set()
            th.join()
    return results


class CancelledError(RuntimeError):
    pass


def describe_error(e: BaseException) -> str:
    """Motivo de un error de exportación en palabras."""
    import errno
    from concurrent.futures.process import BrokenProcessPool
    if isinstance(e, MemoryError):
        return "sin memoria suficiente"
    if isinstance(e, BrokenProcessPool):
        return "el proceso se cerró de golpe (¿sin memoria?)"
    if isinstance(e, OSError):
        if e.errno == errno.ENOSPC or getattr(e, "winerror", None) in (39, 112):
            return "no queda espacio en el disco de destino"
        if e.errno in (errno.EACCES, errno.EPERM) or getattr(e, "winerror", None) in (5, 32, 33):
            return "no se pudo escribir: el archivo está abierto en otro programa o la carpeta es de solo lectura"
        if e.errno == errno.ENOENT:
            return f"no se encontró el archivo ({e.filename})" if e.filename else "no se encontró el archivo"
    return f"{type(e).__name__}: {e}"


# ------------------------------------------------------------- después de exportar


def record_exports(state: RollState, jobs: list[ExportJob], results: list[dict]) -> None:
    """Anota en el estado qué se exportó y con qué huella, para reexportar solo lo que cambió."""
    by_name = {j.name: j for j in jobs}
    now = datetime.now().isoformat(timespec="seconds")
    for r in results:
        job = by_name.get(r.get("name"))
        if job is None or "error" in r:
            continue
        try:
            size = Path(job.dst).stat().st_size
        except OSError:
            continue
        fr = state.frames.setdefault(job.name, {})
        fr["export"] = {"signature": job.signature(), "file": job.dst, "size": size, "at": now}


NEW, CHANGED, CURRENT = "nueva", "cambió", "al día"


def export_status(state: RollState, job: ExportJob) -> str:
    """"al día" si el archivo del destino sale de exactamente la misma configuración."""
    rec = (state.frames.get(job.name) or {}).get("export")
    try:
        size = Path(job.dst).stat().st_size
    except OSError:
        return NEW
    if not rec or Path(rec.get("file", "")) != Path(job.dst):
        return CHANGED  # hay un archivo, pero no se sabe de qué configuración salió
    if rec.get("size") != size or rec.get("signature") != job.signature():
        return CHANGED
    return CURRENT


def write_error_report(out_dir: str | Path, results: list[dict]) -> Path | None:
    """Escribe (o borra, si no hubo errores) el informe de errores en la carpeta de salida."""
    path = Path(out_dir) / ERROR_REPORT
    errors = [r for r in results if "error" in r]
    if not errors:
        path.unlink(missing_ok=True)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"Negconv: {len(errors)} foto(s) con error · {datetime.now():%Y-%m-%d %H:%M}", ""]
    for r in errors:
        tries = r.get("attempts", 1)
        lines.append(f"{r['name']}: {r['error']}" + (f" ({tries} intentos)" if tries > 1 else ""))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _as_completed_cancellable(futs: dict[Future, str], cancel: CancelToken | None):
    pending = set(futs)
    cancelled_sent = False
    while pending:
        done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
        yield from done
        if cancel and cancel.cancelled and not cancelled_sent:
            for f in pending:
                f.cancel()
            cancelled_sent = True
