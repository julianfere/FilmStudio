"""Puente entre la sesión del rollo (núcleo) y las pantallas.

Todo lo que tarda corre fuera del hilo de la interfaz:
- miniaturas del JPEG embebido y vistas previas: QThreadPool `light`;
- análisis (revelado half_size en procesos + base/recortes/estadísticas): `heavy`, de a uno;
- exportación: `ExportRunner` (procesos, ver export_dialog).
Los resultados vuelven por `Dispatcher` y se aplican acá, en el hilo de la interfaz.
"""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QObject, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage

from ..core import review as RV
from ..core.frame import Crop, fit_aspect, FRAME_ASPECT
from ..core.geometry import orient, orient_rect, oriented_angle, oriented_size, unorient_rect
from ..core.preview import PreviewCache, embedded_thumbnail, negative_to_srgb8, render_negative, render_positive, render_thumbnail
from ..core.roll import DONE, CancelToken, CancelledError
from ..core.session import FrameInfo, RollSession
from .tasks import Dispatcher, run_task

DISPLAY_CACHE = 10
NEG, POS = "neg", "pos"


def to_qimage(rgb: np.ndarray) -> QImage:
    rgb = np.ascontiguousarray(rgb)
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, rgb.strides[0], QImage.Format.Format_RGB888).copy()


class Controller(QObject):
    opened = Signal()
    closed = Signal()
    thumbs_changed = Signal(list)  # nombres cuya miniatura cambió
    analysis_progress = Signal(int, int)  # hechas, total
    busy_changed = Signal(bool)
    state_changed = Signal()  # decisiones del rollo, resumen de recortes, selección
    frame_changed = Signal(str)  # recorte, aprobación o selección de una foto
    display_ready = Signal(str, str)  # nombre, NEG | POS
    error = Signal(str)

    def __init__(self, cache: PreviewCache | None = None, workers: int | None = None) -> None:
        super().__init__()
        self.cache = cache or PreviewCache()
        self.workers = workers
        self.dispatch = Dispatcher()
        self.light = QThreadPool(self)
        self.light.setMaxThreadCount(4)
        self.heavy = QThreadPool(self)
        self.heavy.setMaxThreadCount(1)
        self.session: RollSession | None = None
        self.busy = False
        self._gen = 0  # cambia al abrir otro rollo: descarta resultados viejos
        self._version = 0  # cambia con película, base u orientación
        self._cancel: CancelToken | None = None
        self._neg: dict[str, np.ndarray] = {}  # miniatura del JPEG embebido (RGB, orientación del sensor)
        self._pos: dict[str, np.ndarray] = {}  # positivo recortado (RGB, orientación del sensor)
        self._qthumbs: dict[tuple, QImage] = {}
        self._display: OrderedDict[tuple, QImage] = OrderedDict()
        self._pending: set[tuple] = set()
        self._progress = (0, 0)
        self._pending_film: str | None = None
        self._pos_req: dict[str, int] = {}  # último pedido de miniatura positiva por foto
        run_task(self.light, self.dispatch, self.cache.prune)  # la caché en disco no pasa del límite (4 GB)

    # ------------------------------------------------------------------ rollo

    def open(self, folder: str | Path) -> None:
        if self._cancel:
            self._cancel.cancel()
        try:
            session = RollSession(folder, self.cache)
        except (ValueError, OSError) as e:
            self.error.emit(str(e))
            return
        self._gen += 1
        self._version += 1
        self.session = session
        for d in (self._neg, self._pos, self._qthumbs, self._display, self._pending, self._pos_req):
            d.clear()
        self._pending_film = None
        self.opened.emit()
        gen = self._gen
        for p in session.files:
            run_task(self.light, self.dispatch, lambda p=p: embedded_thumbnail(p, 400),
                     lambda img, n=p.name: self._on_neg_thumb(gen, n, img), priority=1)
        self._start_develop()

    @property
    def names(self) -> list[str]:
        return self.session.names if self.session else []

    @property
    def state(self):
        return self.session.state if self.session else None

    def _set_busy(self, busy: bool) -> None:
        if busy != self.busy:
            self.busy = busy
            self.busy_changed.emit(busy)

    def _start_develop(self) -> None:
        s, gen = self.session, self._gen
        self._cancel = cancel = CancelToken()
        total = len(s.files)
        self._progress = (0, total)
        self.analysis_progress.emit(0, total)
        self._set_busy(True)

        def on_event(e):
            if e.stage == DONE:
                self.dispatch.call(self._on_develop_event, gen)

        def work():
            frames = s.develop(workers=self.workers, on_event=on_event, cancel=cancel)
            res = None if s.analyzed else s.analyze(frames)
            return frames, res

        run_task(self.heavy, self.dispatch, work, lambda r: self._on_developed(gen, r),
                 lambda e: self._on_heavy_failed(gen, e))

    def _on_develop_event(self, gen: int) -> None:
        if gen != self._gen:
            return
        done, total = self._progress
        self._progress = (done + 1, total)
        self.analysis_progress.emit(done + 1, total)

    def _on_developed(self, gen: int, result) -> None:
        if gen != self._gen:
            return
        frames, res = result
        s = self.session
        if res is not None:
            film, analysis = res
            s.apply_analysis(frames, film, analysis)
        else:
            s.frames = frames
        self._conversion_changed()
        self._set_busy(False)
        if self._pending_film and self._pending_film != s.state.film:
            film, self._pending_film = self._pending_film, None
            self.set_film(film)

    def _on_heavy_failed(self, gen: int, e: Exception) -> None:
        if gen != self._gen:
            return
        self._set_busy(False)
        if not isinstance(e, CancelledError):
            self.error.emit(str(e) or type(e).__name__)
        self.state_changed.emit()

    def _reanalyze(self, **kw) -> None:
        """Repite la parte rápida del análisis (sin revelar) en segundo plano."""
        s, gen = self.session, self._gen
        if s is None or s.frames is None:
            return
        self._set_busy(True)
        pick = kw.pop("pick", None)

        def work():
            if pick is not None:
                name, x, y = pick
                pv = s.cache.load(s.path(name), s.wb)
                kw["base_rgb"] = s.base_at(name, x, y, pv)
                kw["base_note"] = f"zona de {name}"
            return s.analyze(s.frames, **kw)

        def done(r):
            if gen != self._gen:
                return
            s.apply_analysis(s.frames, *r)
            self._conversion_changed()
            self._set_busy(False)

        run_task(self.heavy, self.dispatch, work, done, lambda e: self._on_heavy_failed(gen, e))

    def _conversion_changed(self) -> None:
        self._version += 1
        self._display.clear()
        self._render_positives(self.names)
        self.state_changed.emit()

    # ------------------------------------------------------------------ decisiones del rollo

    def set_film(self, film: str) -> None:
        s = self.session
        if s is None or (s.state and s.state.film == film):
            return
        if s.frames is None or self.busy:
            self._pending_film = film
            return
        self._reanalyze(film=film)

    def pick_base(self, name: str, x: float, y: float) -> None:
        """Base manual desde un clic en la imagen mostrada (coordenadas normalizadas)."""
        self._reanalyze(pick=(name, x, y))

    def reset_base(self) -> None:
        self._reanalyze(auto_base=True)

    def set_orientation(self, rotate: int, flip: bool) -> None:
        s = self.session
        if s is None or s.state is None:
            return
        s.set_orientation(rotate % 360, flip)
        self._version += 1
        self._display.clear()
        self._qthumbs.clear()
        self.state_changed.emit()
        self.thumbs_changed.emit(self.names)

    def set_compensation(self, ev: float) -> None:
        s = self.session
        if s is None or s.state is None or abs(s.state.compensation - ev) < 1e-6:
            return
        s.set_compensation(ev)
        self._conversion_changed()

    def rotate_photo(self, name: str, degrees: int) -> None:
        s = self.session
        if s is None or s.state is None:
            return
        s.rotate_frame(name, degrees)
        self._version += 1
        for k in [k for k in self._display if k[0] == name]:
            del self._display[k]
        for k in [k for k in self._qthumbs if k[0] == name]:
            del self._qthumbs[k]
        self.frame_changed.emit(name)
        self.thumbs_changed.emit([name])

    # ------------------------------------------------------------------ fotos

    def info(self, name: str) -> FrameInfo:
        return self.session.frame_info(name)

    def toggle_selected(self, name: str) -> None:
        if not self.state:
            return
        RV.set_selected(self.state, [name], not self.info(name).selected)
        self.session.save()
        self.frame_changed.emit(name)
        self.state_changed.emit()

    def select_all(self, selected: bool) -> None:
        if not self.state:
            return
        RV.set_selected(self.state, None, selected)
        self.session.save()
        self.state_changed.emit()
        self.thumbs_changed.emit(self.names)

    # Recortes. La interfaz trabaja en la orientación del rollo; el estado, en la del sensor.

    def orientation(self, name: str | None = None) -> tuple[int, bool]:
        st = self.state
        if st is None:
            return 0, False
        return st.orientation(name) if name else (st.rotate, st.flip)

    def display_canvas(self, name: str | None = None) -> tuple[int, int]:
        st = self.state
        w, h = (st.canvas or (3, 2)) if st else (3, 2)
        return oriented_size(w, h, self.orientation(name)[0])

    def display_crop(self, name: str) -> tuple[list[float], float, str] | None:
        """(rect, ángulo, proporción) en la orientación del rollo."""
        c = self.info(name).crop
        if c is None:
            return None
        rot, flip = self.orientation(name)
        return orient_rect(c.rect, rot, flip), oriented_angle(c.angle, flip), c.aspect

    def display_detected_angle(self, name: str) -> float:
        c = self.info(name).crop
        return oriented_angle(c.detected_angle, self.state.flip) if c else 0.0

    def set_crop(self, name: str, rect: list[float], angle: float, aspect: str) -> None:
        st = self.state
        rot, flip = st.orientation(name)
        RV.set_manual_crop(st, name, unorient_rect(rect, rot, flip), oriented_angle(angle, flip), aspect)
        self._crop_edited([name])

    def set_aspect(self, name: str, aspect: str) -> None:
        cur = self.display_crop(name)
        if cur is None:
            return
        rect, angle, _ = cur
        if aspect == "3:2":
            w, h = self.display_canvas()
            rect = fit_aspect(rect, FRAME_ASPECT, w, h)
        self.set_crop(name, rect, angle, aspect)

    def approve(self, name: str) -> None:
        RV.approve(self.state, name)
        self.session.save()
        self.frame_changed.emit(name)
        self.state_changed.emit()

    def reset_crop(self, name: str) -> None:
        RV.reset_crop(self.state, name)
        self._crop_edited([name])

    def copy_crop_to_all(self, name: str) -> int:
        n = RV.copy_crop_to_all(self.state, name)
        self._crop_edited(self.names)
        return n

    def _crop_edited(self, names: list[str]) -> None:
        self.session.save()
        self._render_positives(names)
        for n in names:
            self.frame_changed.emit(n)
        self.state_changed.emit()

    # ------------------------------------------------------------------ miniaturas

    def _on_neg_thumb(self, gen: int, name: str, bgr) -> None:
        if gen != self._gen or bgr is None:
            return
        self._neg[name] = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        if name not in self._pos:
            self.thumbs_changed.emit([name])

    def _render_positives(self, names: list[str]) -> None:
        s = self.session
        if s is None or s.frames is None or s.state is None:
            return
        frames = {f.name: f for f in s.frames}
        st, stats, gen = s.state, s.stats(), self._gen
        base, film, ev = list(st.base["rgb"]), st.film, float(st.compensation)
        for n in names:
            f = frames.get(n)
            if f is None:
                continue
            info = s.frame_info(n)
            req = self._pos_req[n] = self._pos_req.get(n, 0) + 1

            def work(f=f, crop=info.crop, gain=info.gain):
                return render_thumbnail(f.small, crop, base, stats, film, gain, long_side=480, ev=ev)

            run_task(self.light, self.dispatch, work, lambda rgb, n=n, req=req: self._on_pos_thumb(gen, req, n, rgb))

    def _on_pos_thumb(self, gen: int, req: int, name: str, rgb: np.ndarray) -> None:
        if gen != self._gen or req != self._pos_req.get(name):
            return
        self._pos[name] = rgb
        for k in [k for k in self._qthumbs if k[0] == name]:
            del self._qthumbs[k]
        self.thumbs_changed.emit([name])

    def thumbnail(self, name: str) -> QImage | None:
        """Positivo recortado si ya está; si no, el negativo del JPEG embebido. En la orientación del rollo."""
        rot, flip = self.orientation(name)
        kind = "pos" if name in self._pos else "neg"
        key = (name, kind, rot, flip)
        q = self._qthumbs.get(key)
        if q is None:
            src = self._pos.get(name) if kind == "pos" else self._neg.get(name)
            if src is None:
                return None
            q = self._qthumbs[key] = to_qimage(orient(src, rot, flip))
        return q

    def has_positive(self, name: str) -> bool:
        return name in self._pos

    def base_color(self) -> QColor | None:
        st = self.state
        if not st or not st.base:
            return None
        rgb = np.asarray(st.base["rgb"], np.float32)
        px = negative_to_srgb8((rgb * (0.85 / rgb.max()))[None, None, :])[0, 0]
        return QColor(int(px[0]), int(px[1]), int(px[2]))

    # ------------------------------------------------------------------ vistas previas

    def display_image(self, name: str, mode: str) -> QImage | None:
        """Imagen del visor (lienzo completo, sin enderezar, en la orientación del rollo).
        Si no está lista la pide y avisa con `display_ready`."""
        key = (name, mode, self._version)
        q = self._display.get(key)
        if q is not None:
            self._display.move_to_end(key)
            return q
        self._request_display(name, mode)
        return None

    def _request_display(self, name: str, mode: str, priority: int = 2) -> None:
        s = self.session
        key = (name, mode, self._version)
        if s is None or key in self._pending or key in self._display:
            return
        st = s.state
        if mode == POS and (st is None or not st.stats):
            return
        self._pending.add(key)
        path, wb, gen = s.path(name), s.wb, self._gen
        info = s.frame_info(name) if st else None
        gain = info.gain if info else 1.0
        rot, flip = self.orientation(name)
        ev = float(st.compensation) if st else 0.0
        base = list(st.base["rgb"]) if st and st.base else None
        stats, film = (s.stats(), st.film) if st else (None, None)

        def work():
            pv = s.cache.load(path, wb)
            if mode == POS:
                rgb = render_positive(pv.image, base, stats, film, gain, ev)
            else:
                rgb = render_negative(pv.image, base, gain)
            return to_qimage(orient(rgb, rot, flip))

        def done(q):
            self._pending.discard(key)
            if gen != self._gen:
                return
            self._display[key] = q
            while len(self._display) > DISPLAY_CACHE:
                self._display.popitem(last=False)
            if key[2] == self._version:
                self.display_ready.emit(name, mode)

        def fail(e):
            self._pending.discard(key)
            self.error.emit(f"{name}: {e}")

        run_task(self.light, self.dispatch, work, done, fail, priority)

    def preload(self, names: list[str], mode: str) -> None:
        for n in names:
            self._request_display(n, mode, priority=0)

    def cached_previews(self) -> int:
        s = self.session
        if s is None:
            return 0
        n = 0
        for p in s.files:
            try:
                n += s.cache.on_disk(p, s.wb)
            except OSError:
                pass
        return n

    def shutdown(self) -> None:
        if self._cancel:
            self._cancel.cancel()
        self.light.clear()
        self.heavy.clear()
        self.light.waitForDone(3000)
        self.heavy.waitForDone(10000)
