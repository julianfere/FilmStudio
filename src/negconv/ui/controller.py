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
from ..core.edit import Edit
from ..core.frame import Crop, fit_aspect, FRAME_ASPECT
from ..core.invert import Print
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
    history_changed = Signal()  # cambió lo que se puede deshacer / rehacer
    notice = Signal(str)  # aviso breve (p. ej. "Deshecho: recorte")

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
        self._pending_base: tuple | None = None  # toma de base que llegó con el rollo ocupado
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
        self._edit_ver: dict[str, int] = {}  # cambia con la edición de cada foto
        self._reanalyzing = False  # un reanálisis pedido por un cambio (con su paso de deshacer)
        self._files_pending = False  # llegaron tomas al rollo mientras se analizaba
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
        for d in (self._neg, self._pos, self._qthumbs, self._display, self._pending, self._pos_req, self._edit_ver):
            d.clear()
        self._pending_film = None
        self._pending_base = None
        self.opened.emit()
        self.history_changed.emit()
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
        if not busy and self._files_pending:
            self._files_pending = False
            self.dispatch.call(lambda _: self.roll_files_changed())

    def roll_files_changed(self, folder: str | Path | None = None) -> None:
        """Llegaron NEF a la carpeta (una toma que se dejó en el rollo): se revela solo lo nuevo
        (el resto sale de la caché) y se repite la parte rápida del análisis."""
        s = self.session
        if s is None or (folder is not None and Path(folder).resolve() != s.folder.resolve()):
            if folder is not None:
                self.open(folder)
            return
        if self.busy:
            self._files_pending = True
            return
        new = s.refresh_files()
        if not new:
            return
        gen = self._gen
        for n in new:
            run_task(self.light, self.dispatch, lambda p=s.path(n): embedded_thumbnail(p, 400),
                     lambda img, n=n: self._on_neg_thumb(gen, n, img), priority=1)
        self.state_changed.emit()
        self._start_develop()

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
            res = None if s.analyzed and s.complete else s.analyze(frames)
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
        self._apply_pending_base()

    def _on_heavy_failed(self, gen: int, e: Exception) -> None:
        if gen != self._gen:
            return
        if self._reanalyzing and self.session is not None:
            self.session.discard_checkpoint()  # no cambió nada: no hay nada que deshacer
            self.history_changed.emit()
        self._reanalyzing = False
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
        self._reanalyzing = True
        pick = kw.pop("pick", None)
        neutral_pick = kw.pop("neutral_pick", None)

        def work():
            if pick is not None:
                name, x, y = pick
                pv = s.cache.load(s.path(name), s.wb)
                kw["base_rgb"] = s.base_at(name, x, y, pv)
                kw["base_note"] = f"zona de {name}"
            if neutral_pick is not None:
                name, x, y = neutral_pick
                kw["neutral"] = s.neutral_at(name, x, y, s.cache.load(s.path(name), s.wb))
            return s.analyze(s.frames, **kw)

        def done(r):
            if gen != self._gen:
                return
            s.apply_analysis(s.frames, *r)
            self._reanalyzing = False
            self._conversion_changed()
            self._set_busy(False)
            self._apply_pending_base()

        run_task(self.heavy, self.dispatch, work, done, lambda e: self._on_heavy_failed(gen, e))

    def _conversion_changed(self) -> None:
        self._version += 1
        self._display.clear()
        self._render_positives(self.names)
        self.state_changed.emit()

    # ------------------------------------------------------------------ deshacer

    def _checkpoint(self, label: str, merge=None) -> None:
        if self.session is not None:
            self.session.checkpoint(label, merge)
            self.history_changed.emit()

    def undo(self) -> None:
        self._history(self.session.undo if self.session else None, "Deshecho")

    def redo(self) -> None:
        self._history(self.session.redo if self.session else None, "Rehecho")

    def _history(self, step, verb: str) -> None:
        if step is None or self.busy:
            return
        label = step()
        if label is None:
            return
        self._version += 1
        self._display.clear()
        self._qthumbs.clear()
        self._edit_ver.clear()
        self._render_positives(self.names)
        self.state_changed.emit()
        for n in self.names:
            self.frame_changed.emit(n)
        self.thumbs_changed.emit(self.names)
        self.history_changed.emit()
        self.notice.emit(f"{verb}: {label}")

    # ------------------------------------------------------------------ decisiones del rollo

    def set_film(self, film: str) -> None:
        s = self.session
        if s is None or (s.state and s.state.film == film):
            return
        if s.frames is None or self.busy:
            self._pending_film = film
            return
        self._checkpoint("tipo de película")
        self._reanalyze(film=film)

    def pick_base(self, name: str, x: float, y: float) -> None:
        """Base manual desde un clic en la imagen mostrada (coordenadas normalizadas)."""
        self._checkpoint("base del film")
        self._reanalyze(pick=(name, x, y))

    def use_base_shot(self, folder: str, shot) -> None:
        """Toma de base sacada desde Captura. Si el rollo todavía no se analizó, la usa el primer análisis."""
        s = self.session
        if s is None or s.state is None or Path(folder).resolve() != s.folder.resolve():
            return
        if self.busy or s.frames is None:
            self._pending_base = (folder, shot)  # se aplica al terminar el análisis en curso
            return
        self._checkpoint("base del film")
        self._reanalyze(base_rgb=shot.roll_rgb(s.state.ref_exposure or 0.0), base_note=shot.note)

    def _apply_pending_base(self) -> None:
        if self._pending_base and not self.busy:
            pending, self._pending_base = self._pending_base, None
            self.use_base_shot(*pending)

    def reset_base(self) -> None:
        self._checkpoint("base del film")
        self._reanalyze(auto_base=True)

    def pick_neutral(self, name: str, x: float, y: float) -> None:
        """Gris elegido a mano desde un clic en el positivo (coordenadas normalizadas).
        El balance de luces y sombras del rollo vuelve a cero: el gris elegido manda."""
        self._checkpoint("gris del balance")
        s = self.session
        pr = s.roll_print()
        if pr.hi_red or pr.hi_blue or pr.lo_red or pr.lo_blue:
            s.set_roll_print(Print(**{**pr.__dict__, "hi_red": 0.0, "hi_blue": 0.0, "lo_red": 0.0, "lo_blue": 0.0}))
        self._reanalyze(neutral_pick=(name, x, y))

    def reset_neutral(self) -> None:
        self._checkpoint("gris del balance")
        self._reanalyze(auto_neutral=True)

    def set_orientation(self, rotate: int, flip: bool) -> None:
        s = self.session
        if s is None or s.state is None:
            return
        self._checkpoint("orientación del rollo")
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
        self._checkpoint("exposición del rollo", merge="roll-ev")
        s.set_compensation(ev)
        self._conversion_changed()

    def set_roll_print(self, pr: Print, field: str = "") -> None:
        """Copia del rollo (como negadoctor): cambia la conversión de todas las fotos."""
        s = self.session
        if s is None or s.state is None or s.roll_print() == pr:
            return
        self._checkpoint("conversión del rollo", merge=("roll-print", field))
        s.set_roll_print(pr)
        self._conversion_changed()

    # ------------------------------------------------------------------ edición por foto

    def edit(self, name: str) -> Edit:
        return self.session.edit(name)

    def set_edit(self, name: str, edit: Edit, field: str = "") -> None:
        s = self.session
        if s is None or s.state is None or s.edit(name) == edit:
            return
        self._checkpoint("edición de la foto", merge=("edit", name, field))
        s.set_edit(name, edit)
        self._edit_changed([name])

    def reset_edit(self, name: str) -> None:
        if self.session is None or self.session.edit(name).empty:
            return
        self._checkpoint("edición de la foto")
        self.session.set_edit(name, Edit())
        self._edit_changed([name])

    def copy_edit(self, name: str, targets: list[str]) -> int:
        if self.session is None:
            return 0
        self._checkpoint("copiar edición")
        n = self.session.copy_edit(name, targets)
        self._edit_changed([t for t in targets if t != name])
        return n

    def _edit_changed(self, names: list[str]) -> None:
        for n in names:
            self._edit_ver[n] = self._edit_ver.get(n, 0) + 1
            for k in [k for k in self._display if k[0] == n]:
                del self._display[k]
        self._render_positives(names)
        for n in names:
            self.frame_changed.emit(n)
            if self.state is not None:
                self.display_ready.emit(n, POS)  # el visor pide la nueva

    def rotate_photo(self, name: str, degrees: int) -> None:
        s = self.session
        if s is None or s.state is None:
            return
        self._checkpoint("giro de la foto")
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
        self._checkpoint("selección")
        RV.set_selected(self.state, [name], not self.info(name).selected)
        self.session.save()
        self.frame_changed.emit(name)
        self.state_changed.emit()

    def select_all(self, selected: bool) -> None:
        if not self.state:
            return
        self._checkpoint("selección")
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
        self._checkpoint("recorte", merge=("crop", name))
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
        self._checkpoint("aprobación")
        RV.approve(self.state, name)
        self.session.save()
        self.frame_changed.emit(name)
        self.state_changed.emit()

    def reset_crop(self, name: str) -> None:
        self._checkpoint("recorte")
        RV.reset_crop(self.state, name)
        self._crop_edited([name])

    def copy_crop_to_all(self, name: str) -> int:
        self._checkpoint("copiar recorte")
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
        base, film = list(st.base["rgb"]), st.film
        full_long = max(st.canvas) if st.canvas else 6000
        for n in names:
            f = frames.get(n)
            if f is None:
                continue
            info = s.frame_info(n)
            req = self._pos_req[n] = self._pos_req.get(n, 0) + 1

            def work(f=f, crop=info.crop, gain=info.gain, look=s.look(n)):
                return render_thumbnail(f.small, crop, base, stats, film, gain, long_side=480, look=look,
                                        full_long=full_long)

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
        key = self._display_key(name, mode)
        q = self._display.get(key)
        if q is not None:
            self._display.move_to_end(key)
            return q
        self._request_display(name, mode)
        return None

    def _display_key(self, name: str, mode: str) -> tuple:
        return (name, mode, self._version, self._edit_ver.get(name, 0) if mode == POS else 0)

    def _request_display(self, name: str, mode: str, priority: int = 2) -> None:
        s = self.session
        key = self._display_key(name, mode)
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
        look = s.look(name) if st and st.stats else None
        full_long = max(st.canvas) if st and st.canvas else 6000
        base = list(st.base["rgb"]) if st and st.base else None
        stats, film = (s.stats(), st.film) if st else (None, None)

        def work():
            pv = s.cache.load(path, wb)
            if mode == POS:
                rgb = render_positive(pv.image, base, stats, film, gain, look, scale=max(pv.image.shape[:2]) / full_long)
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
            if key == self._display_key(name, mode):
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
