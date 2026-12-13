"""Hilo dueño de la cámara (sin Qt): recibe órdenes por cola y avisa por un callback.

Todas las llamadas a la cámara pasan por este hilo (el USB bloquea y la conexión no es segura
entre hilos). El Live View corre en el mismo hilo, entre orden y orden.

Avisos (`emit(kind, data)`), llamados desde el hilo de la cámara:
- "connected"  {"info": CameraInfo, "settings": {clave: Setting}}
- "disconnected" {"reason": str | None}
- "settings"   {clave: Setting}
- "frame"      {"seq": int} — hay un cuadro nuevo: pedirlo con `take_frame()` (se guarda solo el último,
               así la interfaz nunca se atrasa)
- "liveview"   {"on": bool}
- "capturing"  {}
- "captured"   {"path": Path, "seconds": float}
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

    def reset_peak(self) -> None:
        self._q.put(("reset_peak", None))

    def set_roi(self, roi: tuple[float, float, float, float] | None) -> None:
        self._q.put(("roi", roi))

    def take_frame(self) -> tuple[np.ndarray, PeakState] | None:
        with self._lock:
            f, self._frame = self._frame, None
        return f

    def stop(self, timeout: float = 5.0) -> None:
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
        self.emit("connected", {"info": info, "settings": cam.settings()})

    def _do_disconnect(self, _) -> None:
        self._want_live = False
        self._close(None)

    def _close(self, reason: str | None) -> None:
        if self.camera is not None:
            try:
                self.camera.close()
            except Exception:  # noqa: BLE001
                pass
            self.camera = None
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
        was_live = self._want_live
        if was_live:  # no se probó disparar con el Live View prendido: se apaga y se vuelve a prender
            cam.liveview_stop()
        self.emit("capturing", {})
        t = time.perf_counter()
        try:
            path = cam.capture(folder, delete)
        finally:
            if was_live:
                try:
                    cam.liveview_start()
                except CameraError as e:
                    self._want_live = False
                    self.emit("liveview", {"on": False})
                    self.emit("error", {"op": "liveview", "message": str(e)})
        self.emit("captured", {"path": path, "seconds": time.perf_counter() - t})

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
        state = self.tracker.update(sharpness(img, self.roi))
        with self._lock:
            pending = self._frame is not None
            self._frame = (img, state)
            self._seq += 1
            seq = self._seq
        if not pending:
            self.emit("frame", {"seq": seq})
