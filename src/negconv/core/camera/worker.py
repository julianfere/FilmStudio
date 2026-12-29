"""Hilo dueño de la cámara (sin Qt): recibe órdenes por cola y avisa por un callback.

Todas las llamadas a la cámara pasan por este hilo (el USB bloquea y la conexión no es segura
entre hilos). El Live View corre en el mismo hilo, entre orden y orden.

Avisos (`emit(kind, data)`), llamados desde el hilo de la cámara:
- "connected"  {"info": CameraInfo, "settings": {clave: Setting}, "can_focus": bool}
- "disconnected" {"reason": str | None}
- "settings"   {clave: Setting}
- "frame"      {"seq": int} — hay un cuadro nuevo: pedirlo con `take_frame()` (se guarda solo el último,
               así la interfaz nunca se atrasa)
- "liveview"   {"on": bool}
- "capturing"  {}
- "captured"   {"path": Path, "seconds": float}
- "focusing"   {"op": str, "text": str, "done": int, "total": int} — autofoco o serie en marcha
- "focused"    {"op": "autofocus" | "focus_to", ...} — el lente quedó en foco
- "series"     {"steps": [int], "paths": [Path]} — serie completa, para medir
- "focus_cancelled" {"op": str}
- "notice"     {"message": str}
- "error"      {"op": str, "message": str}
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from .base import Camera, CameraError
from .focusing import Cancelled, FocusDriver, require_focus
from .peak import PeakState, PeakTracker, sharpness

Emit = Callable[[str, dict], None]


class CameraWorker:
    def __init__(self, emit: Emit, roi: tuple[float, float, float, float] | None = (0.2, 0.2, 0.8, 0.8)):
        self.emit = emit
        self.roi = roi
        self.camera: Camera | None = None
        self.tracker = PeakTracker()
        self._q: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._frame: tuple[np.ndarray, PeakState] | None = None
        self._seq = 0
        self._want_live = False
        self._cancel = threading.Event()
        self._driver: FocusDriver | None = None
        self._thread = threading.Thread(target=self._run, name="camara", daemon=True)
        self._thread.start()

    # ------------------------------------------------------------ desde cualquier hilo

    def connect(self, open_camera: Callable[[], Camera]) -> None:
        self._q.put(("connect", open_camera))

    def disconnect(self) -> None:
        self._q.put(("disconnect", None))

    def set(self, key: str, value) -> None:
        self._q.put(("set", (key, value)))

    def capture(self, folder: Path, delete_from_card: bool = False) -> None:
        self._q.put(("capture", (Path(folder), delete_from_card)))

    def liveview(self, on: bool) -> None:
        self._q.put(("liveview", on))

    def autofocus(self) -> None:
        self._cancel.clear()
        self._q.put(("autofocus", None))

    def series(self, folder: Path, delete_from_card: bool = False) -> None:
        """Autofoco y serie de foco alrededor. Las tomas quedan en `folder`."""
        self._cancel.clear()
        self._q.put(("series", (Path(folder), delete_from_card)))

    def focus_to(self, step: float) -> None:
        """Lleva el lente a un paso de la última serie."""
        self._cancel.clear()
        self._q.put(("focus_to", float(step)))

    def cancel_focus(self) -> None:
        self._cancel.set()

    def reset_peak(self) -> None:
        self._q.put(("reset_peak", None))

    def set_roi(self, roi: tuple[float, float, float, float] | None) -> None:
        self._q.put(("roi", roi))

    def take_frame(self) -> tuple[np.ndarray, PeakState] | None:
        with self._lock:
            f, self._frame = self._frame, None
        return f

    def stop(self, timeout: float = 5.0) -> None:
        self._cancel.set()
        self._q.put(("stop", None))
        self._thread.join(timeout)

    @property
    def connected(self) -> bool:
        return self.camera is not None

    # ------------------------------------------------------------ hilo de la cámara

    def _run(self) -> None:
        while True:
            live = self.camera is not None and self._want_live
            try:
                cmd, arg = self._q.get(timeout=0.005 if live else 0.25)
            except queue.Empty:
                if live:
                    self._grab()
                continue
            if cmd == "stop":
                self._close(None)
                return
            try:
                getattr(self, "_do_" + cmd)(arg)
            except Cancelled:
                self.emit("focus_cancelled", {"op": cmd})
            except CameraError as e:
                self.emit("error", {"op": cmd, "message": str(e)})
            except Exception as e:  # noqa: BLE001 - la conexión puede haber caído
                self.emit("error", {"op": cmd, "message": f"{type(e).__name__}: {e}"})
                if cmd == "connect":
                    self._close(str(e))

    def _do_connect(self, open_camera) -> None:
        self._close(None)
        cam = open_camera()
        info = cam.connect()
        self.camera = cam
        self._driver = FocusDriver(cam, self._publish, self._cancel.is_set)
        self.emit("connected", {"info": info, "settings": cam.settings(),
                                "can_focus": bool(getattr(cam, "can_focus", False))})

    def _do_disconnect(self, _) -> None:
        self._want_live = False
        self._close(None)

    def _close(self, reason: str | None) -> None:
        if self.camera is not None:
            try:
                self.camera.close()
            except Exception:  # noqa: BLE001
                pass
            self.camera = self._driver = None
            self.emit("disconnected", {"reason": reason})

    def _need(self) -> Camera:
        if self.camera is None:
            raise CameraError("La cámara no está conectada")
        return self.camera

    def _do_set(self, arg) -> None:
        key, value = arg
        cam = self._need()
        cam.set(key, value)
        self.emit("settings", cam.settings())

    def _do_liveview(self, on: bool) -> None:
        cam = self._need()
        self._want_live = on
        if on:
            cam.liveview_start()
            self.tracker.reset()
        else:
            cam.liveview_stop()
        self.emit("liveview", {"on": on})

    def _do_reset_peak(self, _) -> None:
        self.tracker.reset()

    def _do_roi(self, roi) -> None:
        self.roi = roi
        self.tracker.reset()

    def _do_capture(self, arg) -> None:
        folder, delete = arg
        cam = self._need()
        self.emit("capturing", {})
        t = time.perf_counter()
        # Con el Live View apagado y el lente en M/A, la D3400 reenfoca al disparar (fase 9): se prende para la toma.
        started = False
        if not self._want_live:
            try:
                cam.liveview_start()
                started = True
            except CameraError as e:  # p. ej. batería baja: se dispara igual
                self.emit("notice", {"message": f"Sin Live View ({e}): si el lente está en M/A, puede haber reenfocado"})
        try:
            path = cam.capture(folder, delete)
        finally:
            if started:
                cam.liveview_stop()
        self.emit("captured", {"path": path, "seconds": time.perf_counter() - t})

    # ------------------------------------------------------------ foco

    def _focus_live(self, op: str, work) -> None:
        """Corre `work(driver)` con el Live View prendido y lo deja como estaba."""
        cam = self._need()
        require_focus(cam)
        started = not self._want_live
        if started:
            cam.liveview_start()
        try:
            work(self._driver)
        finally:
            if self.camera is not None:
                if started:
                    cam.liveview_stop()
                else:
                    cam.liveview_zoom(0)  # el Live View del usuario es para encuadrar

    def _progress(self, op: str, text: str, done: int = 0, total: int = 0) -> None:
        self.emit("focusing", {"op": op, "text": text, "done": done, "total": total})

    def _do_autofocus(self, _) -> None:
        def work(d: FocusDriver) -> None:
            r = d.autofocus(lambda t: self._progress("autofocus", t))
            self.emit("focused", {"op": "autofocus", **r})

        self._focus_live("autofocus", work)

    def _do_series(self, arg) -> None:
        folder, delete = arg

        def work(d: FocusDriver) -> None:
            d.autofocus(lambda t: self._progress("series", t))
            self._progress("series", "Preparando la serie…")
            steps, paths = d.series(folder, delete, lambda i, n: self._progress(
                "series", f"Toma {min(i + 1, n)} de {n}", i, n))
            self.emit("series", {"steps": steps, "paths": paths})

        self._focus_live("series", work)

    def _do_focus_to(self, step: float) -> None:
        def work(d: FocusDriver) -> None:
            self._progress("focus_to", "Llevando el lente al mejor foco…")
            d.go_to(step)
            self.emit("focused", {"op": "focus_to", "step": step})

        self._focus_live("focus_to", work)

    def _grab(self) -> None:
        cam = self.camera
        try:
            img = cam.liveview_frame()
        except CameraError:
            # se cortó (tiempo de la cámara): un intento de rearrancarlo
            try:
                cam.liveview_start()
                return
            except CameraError as e:
                self._want_live = False
                self.emit("liveview", {"on": False})
                self.emit("error", {"op": "liveview", "message": f"El Live View se cortó y no volvió: {e}"})
                return
        except Exception as e:  # noqa: BLE001 - la cámara se desconectó
            self._want_live = False
            self._close(f"{type(e).__name__}: {e}")
            return
        if img is None:
            return
        self._publish(img)

    def _publish(self, img: np.ndarray) -> None:
        state = self.tracker.update(sharpness(img, self.roi))
        with self._lock:
            pending = self._frame is not None
            self._frame = (img, state)
            self._seq += 1
            seq = self._seq
        if not pending:
            self.emit("frame", {"seq": seq})
