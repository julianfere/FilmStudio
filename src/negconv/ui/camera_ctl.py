"""Puente entre la cámara (núcleo: `CameraWorker`, `CaptureSession`) y la pantalla Captura.

El hilo de la cámara avisa por callback; los avisos llegan al hilo de la interfaz por `Dispatcher`.
La medición del foco de cada toma (~1–2 s) corre en un QThreadPool propio, de a una.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PySide6.QtCore import QObject, QThreadPool, Signal
from PySide6.QtGui import QImage

from ..core.camera.base import Camera, CameraInfo, Setting
from ..core.camera.worker import CameraWorker
from ..core.capture import CaptureSession, Shot, check_shot
from ..core.grain import SeriesResult, measure_series
from ..core.preview import embedded_thumbnail
from .tasks import Dispatcher, run_task

FAKE_ENV = "NEGCONV_FAKE_CAMERA"  # carpeta con NEF: usa la cámara simulada (desarrollo y pruebas)


def default_camera_factory() -> Callable[[], Camera]:
    fake = os.environ.get(FAKE_ENV)
    if fake:
        from ..core.camera.fake import FakeCamera
        from ..core.roll import list_nefs

        return lambda: FakeCamera(list_nefs(fake), capture_delay=1.0)
    from ..core.camera.nikon import open_nikon

    return open_nikon


def bgr_to_qimage(bgr: np.ndarray) -> QImage:
    rgb = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class CameraController(QObject):
    status_changed = Signal()  # conexión, carpeta, disparo en curso
    settings_changed = Signal()
    shots_changed = Signal()  # se agregó, midió, dejó o descartó una toma
    shot_selected = Signal(object)  # Shot
    liveview_frame = Signal(QImage)
    liveview_changed = Signal(bool)
    focus_changed = Signal()  # autofoco o serie: avance, resultado o fin
    message = Signal(str)  # aviso breve
    error = Signal(str)
    kept = Signal(str)  # carpeta del rollo: llegó una toma
    base_shot = Signal(str, object)  # carpeta del rollo, BaseShot: hay toma de base nueva

    def __init__(self, open_camera: Callable[[], Camera] | None = None):
        super().__init__()
        self.open_camera = open_camera or default_camera_factory()
        self.dispatch = Dispatcher()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.worker = CameraWorker(lambda kind, data: self.dispatch.call(self._on_event, (kind, data)), roi=None)
        self.info: CameraInfo | None = None
        self.settings: dict[str, Setting] = {}
        self.session: CaptureSession | None = None
        self.current: Shot | None = None
        self.images: dict[Path, QImage] = {}  # vista de cada toma (JPEG embebido)
        self.connecting = False
        self.capturing = False
        self.live = False
        self.can_focus = False
        self.focusing: str | None = None  # "autofocus" | "series" | "measure" | "focus_to"
        self.focus_text, self.focus_done, self.focus_total = "", 0, 0
        self.series: SeriesResult | None = None
        self.showing_series = False  # el panel muestra la serie y no la última toma
        self._series_dir: tuple[CaptureSession, Path] | None = None
        self._focus_gen = 0  # una serie cancelada no muestra su resultado
        self.last_error: str | None = None
        self.delete_from_card = True

    # ------------------------------------------------------------ órdenes

    @property
    def connected(self) -> bool:
        return self.info is not None

    def connect_camera(self) -> None:
        if self.connecting or self.connected:
            return
        self.connecting = True
        self.last_error = None
        self.status_changed.emit()
        self.worker.connect(self.open_camera)

    def disconnect_camera(self) -> None:
        self.worker.disconnect()

    def set_folder(self, folder: str | Path | None) -> None:
        folder = Path(folder) if folder else None
        if self.session and folder and self.session.folder.resolve() == folder.resolve():
            return
        self.session = CaptureSession(folder) if folder else None
        self.current = self.session.shots[-1] if self.session and self.session.shots else None
        self.images.clear()
        self.series, self.showing_series = None, False
        for s in self.session.shots if self.session else []:
            self._load(s)
        self.status_changed.emit()
        self.shots_changed.emit()
        self.shot_selected.emit(self.current)

    def shoot(self) -> None:
        if not self.connected or self.capturing or self.focusing or self.session is None:
            return
        self.capturing = True
        self.status_changed.emit()
        self.worker.capture(self.session.ensure_inbox(), self.delete_from_card)

    def set_setting(self, key: str, value) -> None:
        self.worker.set(key, value)

    def set_liveview(self, on: bool) -> None:
        if self.connected and on != self.live:
            self.worker.liveview(on)

    def select(self, shot: Shot | None) -> None:
        self.current = shot
        self.showing_series = False
        self.focus_changed.emit()
        self.shot_selected.emit(shot)
        if shot is not None and shot.check is not None and shot.check.grain is not None:
            session = self.session  # pudo llegar otra toma más nítida del mismo negativo
            run_task(self.pool, self.dispatch, lambda: session.compare(shot),
                     lambda _: shot is self.current and self.shot_selected.emit(shot))

    # ------------------------------------------------------------ foco por USB

    @property
    def focus_ready(self) -> bool:
        return self.connected and self.can_focus and not self.capturing and not self.focusing

    def autofocus(self) -> None:
        if self.focus_ready:
            self._focus_state("autofocus", "Enfocando…")
            self.worker.autofocus()

    def start_series(self) -> None:
        if not self.focus_ready or self.session is None:
            return
        try:
            folder = self.session.series_dir()
        except OSError as e:
            self.error.emit(f"No pude preparar la serie: {e}")
            return
        self._series_dir = (self.session, folder)
        self.series, self.showing_series = None, False
        self._focus_state("series", "Enfocando…")
        self.worker.series(folder, self.delete_from_card)

    def cancel_focus(self) -> None:
        if self.focusing == "measure":
            self._end_focus()
            self.message.emit("Serie cancelada")
        elif self.focusing:
            self.focus_text = "Cancelando…"
            self.focus_changed.emit()
            self.worker.cancel_focus()

    def _focus_state(self, op: str, text: str, done: int = 0, total: int = 0) -> None:
        self.focusing, self.focus_text, self.focus_done, self.focus_total = op, text, done, total
        self.focus_changed.emit()
        self.status_changed.emit()

    def _end_focus(self) -> None:
        self._focus_gen += 1
        self.focusing, self.focus_text, self.focus_done, self.focus_total = None, "", 0, 0
        self.focus_changed.emit()
        self.status_changed.emit()

    def _measure_series(self, steps: list[int], paths: list[Path]) -> None:
        (session, folder), self._series_dir = self._series_dir, None
        gen = self._focus_gen
        self._focus_state("measure", "Midiendo la serie…", 0, len(paths))

        def progress(done, total):
            self.dispatch.call(show, (done, total))

        def show(v):
            if gen == self._focus_gen and self.focusing == "measure":
                self._focus_state("measure", "Midiendo la serie…", *v)

        def work():
            try:
                return measure_series(paths, steps, on_progress=progress)
            finally:
                session.clear_series(folder)  # son ~25 MB por toma y ya no hacen falta

        def done(result):
            if gen != self._focus_gen or session is not self.session:
                return
            self.series, self.showing_series = result, True
            if result.ok:
                self._focus_state("focus_to", "Llevando el lente al mejor foco…")
                self.worker.focus_to(result.best)
            else:
                self._end_focus()

        def fail(e):
            if gen == self._focus_gen:
                self._end_focus()
                self.error.emit(f"No pude medir la serie: {e}")

        run_task(self.pool, self.dispatch, work, done, fail)

    def keep(self, shot: Shot) -> None:
        try:
            dest = self.session.keep(shot)
        except (OSError, ValueError) as e:
            self.error.emit(f"No pude dejar {shot.name} en el rollo: {e}")
            return
        if shot.path in self.images:
            self.images[dest] = self.images[shot.path]
        self.shots_changed.emit()
        self.message.emit(f"{dest.name} quedó en el rollo")
        self.kept.emit(str(self.session.folder))

    def use_as_base(self, shot: Shot) -> None:
        """Mide la toma (~1 s, en segundo plano) y la guarda como base del rollo."""
        session = self.session

        def done(measured):
            self.shots_changed.emit()
            self.message.emit(f"{shot.name}: base del rollo")
            self.base_shot.emit(str(session.folder), measured)

        run_task(self.pool, self.dispatch, lambda: session.use_as_base(shot), done,
                 lambda e: self.error.emit(f"No sirve como base: {e}"))

    def discard(self, shot: Shot) -> None:
        try:
            self.session.discard(shot)
        except (OSError, ValueError) as e:
            self.error.emit(f"No pude descartar {shot.name}: {e}")
            return
        self.shots_changed.emit()
        self.message.emit(f"{shot.name} descartada")

    def shutdown(self) -> None:
        self._focus_gen += 1
        self.worker.stop()
        self.pool.waitForDone(5000)

    # ------------------------------------------------------------ avisos del hilo de la cámara

    def _on_event(self, ev) -> None:
        kind, data = ev
        if kind == "connected":
            self.connecting, self.info, self.settings = False, data["info"], data["settings"]
            self.can_focus = bool(data.get("can_focus"))
            self.status_changed.emit()
            self.settings_changed.emit()
        elif kind == "disconnected":
            was = self.connected
            self.connecting, self.info, self.settings = False, None, {}
            self.capturing = self.live = self.can_focus = False
            if self.focusing and self.focusing != "measure":
                self._drop_series()
                self._end_focus()
            if data.get("reason"):
                self.last_error = data["reason"]
            self.status_changed.emit()
            self.settings_changed.emit()
            self.liveview_changed.emit(False)
            if was:
                self.message.emit("Se desconectó la cámara")
        elif kind == "settings":
            self.settings = data
            self.settings_changed.emit()
        elif kind == "frame":
            f = self.worker.take_frame()
            if f is not None:
                self.liveview_frame.emit(bgr_to_qimage(f[0]))
        elif kind == "liveview":
            self.live = data["on"]
            self.liveview_changed.emit(self.live)
        elif kind == "focusing":
            if self.focusing and self.focus_text != "Cancelando…":
                self._focus_state(data["op"], data["text"], data["done"], data["total"])
        elif kind == "focused":
            self._end_focus()
            self.message.emit("Foco confirmado en el máximo" if data["op"] == "autofocus" else
                              "El lente quedó en el mejor foco de la serie")
        elif kind == "series":
            if self.focusing == "series" and self._series_dir is not None:
                self._measure_series(data["steps"], data["paths"])
        elif kind == "focus_cancelled":
            self._drop_series()
            self._end_focus()
            self.message.emit("Cancelado: conviene enfocar de nuevo")
        elif kind == "notice":
            self.message.emit(data["message"])
        elif kind == "capturing":
            pass
        elif kind == "captured":
            self.capturing = False
            self.status_changed.emit()
            if self.session is None:
                return
            shot = self.session.add(data["path"], data.get("seconds"))
            self.current = shot
            self.showing_series = False
            self.focus_changed.emit()
            self._load(shot)
            self.shots_changed.emit()
            self.shot_selected.emit(shot)
        elif kind == "error":
            op, msg = data.get("op"), data.get("message", "")
            if op == "connect":
                self.connecting = False
                self.last_error = msg
                self.status_changed.emit()
                return
            if op == "capture":
                self.capturing = False
                self.status_changed.emit()
            if op in ("autofocus", "series", "focus_to"):
                self._drop_series()
                self._end_focus()
            self.error.emit(msg)

    def _drop_series(self) -> None:
        if self._series_dir is not None:
            (session, folder), self._series_dir = self._series_dir, None
            session.clear_series(folder)

    # ------------------------------------------------------------ medición

    def _load(self, shot: Shot) -> None:
        """Vista (JPEG embebido) y medición del foco, en segundo plano."""
        path, session = shot.path, self.session

        def work():
            img = embedded_thumbnail(path, 1600)
            check = shot.check
            if check is None:
                check = check_shot(path)
                session.compare(shot, check)
            return img, check

        def done(r):
            img, shot.check = r
            if img is not None:
                self.images[path] = bgr_to_qimage(img)
            self.shots_changed.emit()
            if shot is self.current:
                self.shot_selected.emit(shot)

        def fail(e):
            shot.error = str(e) or type(e).__name__
            self.shots_changed.emit()
            if shot is self.current:
                self.shot_selected.emit(shot)

        run_task(self.pool, self.dispatch, work, done, fail)

    def image(self, shot: Shot | None) -> QImage | None:
        if shot is None:
            return None
        return self.images.get(shot.path) or (self.images.get(shot.kept_as) if shot.kept_as else None)
