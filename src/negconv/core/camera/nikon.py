"""Cámara Nikon por PTP (probada con la D3400 sobre WPD en la fase 6).

Lo aprendido en la fase 6 (docs/plan/fase-6-informe.md):
- Disparo con InitiateCaptureRecInMedia (0x9207): la toma va a la tarjeta. NO usar
  InitiateCaptureRecInSdram (0x90C0): la D3400 lo acepta, no genera archivo y repetido traba la cámara.
- El archivo aparece en la lista a los ~0,2 s pero se termina de escribir con CaptureComplete (~1 s).
  Pedirlo antes traba la conexión WPD hasta reabrirla. Si el aviso no llega, 3 s de margen.
- El Live View repite el último cuadro si se le pide antes de tiempo: se descartan los repetidos.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from . import ptp
from .base import SETTINGS, CameraError, CameraInfo, NotConnected, Setting, Unsupported, free_name


class PtpLink(Protocol):
    def ptp(self, op: int, params=(), read: bool = False, write: bytes | None = None
            ) -> tuple[int, list[int], bytes]: ...
    def close(self) -> None: ...


NOT_LIVEVIEW = 0xA00B
OUT_OF_FOCUS = 0xA002
MF_STOPS = (0xA00C, 0xA00E)  # llegó al tope
MF_MIN = 10  # la D3400 rechaza pasos más chicos


class NikonCamera:
    def __init__(self, open_link: Callable[[], PtpLink]):
        self._open_link = open_link
        self.link: PtpLink | None = None
        self.info: CameraInfo | None = None
        self.device: ptp.DeviceInfo | None = None
        self._props: set[int] = set()
        self._last_jpeg: bytes | None = None
        self.live = False
        self.lv_header: ptp.LiveViewHeader | None = None  # del último cuadro

    # ------------------------------------------------------------ conexión

    def connect(self) -> CameraInfo:
        self.link = self._open_link()
        code, _, data = self._call(ptp.GET_DEVICE_INFO, read=True)
        self._ok(code, "leer los datos de la cámara")
        self.device = d = ptp.parse_device_info(data)
        self._props = set(d.properties)
        if ptp.NIKON_GET_VENDOR_PROP_CODES in d.operations:
            code, _, data = self._call(ptp.NIKON_GET_VENDOR_PROP_CODES, read=True)
            if code == ptp.OK:
                self._props |= set(ptp.Reader(data).array("<H"))
        self.info = CameraInfo(f"{d.manufacturer.split()[0]} {d.model}".strip(), d.version, d.serial.lstrip("0"))
        return self.info

    def close(self) -> None:
        if self.link is not None:
            if self.live:
                try:
                    self.liveview_stop()
                except Exception:  # noqa: BLE001 - se está cerrando igual
                    pass
            self.link.close()
        self.link = None

    def reopen(self) -> None:
        """La conexión WPD queda trabada después de ciertos errores; reabrirla la destraba."""
        if self.link is not None:
            self.link.close()
        time.sleep(0.5)
        self.link = self._open_link()

    def _call(self, op, params=(), read=False, write=None):
        if self.link is None:
            raise NotConnected("la cámara no está conectada")
        return self.link.ptp(op, list(params), read=read, write=write)

    @staticmethod
    def _ok(code: int, what: str) -> None:
        if code != ptp.OK:
            raise CameraError(f"No se pudo {what}: la cámara respondió {ptp.response_name(code)}")

    def _has(self, op: int) -> bool:
        return bool(self.device and op in self.device.operations)

    def _wait_ready(self, timeout: float = 15.0) -> None:
        if not self._has(ptp.NIKON_DEVICE_READY):
            time.sleep(0.5)
            return
        t = time.perf_counter()
        while time.perf_counter() - t < timeout:
            code, _, _ = self._call(ptp.NIKON_DEVICE_READY)
            if code == ptp.OK:
                return
            if code != ptp.BUSY:
                raise CameraError(f"La cámara no está lista: {ptp.response_name(code)}")
            time.sleep(0.05)
        raise CameraError("La cámara sigue ocupada")

    def _events(self) -> list[tuple[int, int]]:
        if not self._has(ptp.NIKON_CHECK_EVENT):
            return []
        code, _, data = self._call(ptp.NIKON_CHECK_EVENT, read=True)
        return ptp.parse_events(data) if code == ptp.OK else []

    # ------------------------------------------------------------ parámetros

    def _desc(self, code: int) -> ptp.PropDesc:
        c, _, data = self._call(ptp.GET_DEVICE_PROP_DESC, [code], read=True)
        self._ok(c, f"leer la propiedad 0x{code:04X}")
        return ptp.parse_prop_desc(data)

    def settings(self) -> dict[str, Setting]:
        out = {}
        for key, (code, label) in SETTINGS.items():
            if code not in self._props:
                continue
            d = self._desc(code)
            choices = d.values if d.form == "enum" else (
                list(range(d.values[0], d.values[1] + 1, d.values[2] or 1)) if d.form == "range" else [])
            out[key] = Setting(key, label, d.current, choices, d.writable)
        return out

    def set(self, key: str, value) -> Setting:
        code, label = SETTINGS[key]
        if code not in self._props:
            raise Unsupported(f"La cámara no expone «{label}»")
        d = self._desc(code)
        if not d.writable:
            raise Unsupported(f"«{label}» es de solo lectura (¿el dial está en M?)")
        c, _, _ = self._call(ptp.SET_DEVICE_PROP_VALUE, [code], write=ptp.pack_value(d.dtype, value))
        self._ok(c, f"cambiar «{label}»")
        return self.settings()[key]

    # ------------------------------------------------------------ disparo

    def _handles(self) -> list[int]:
        code, _, data = self._call(ptp.GET_OBJECT_HANDLES, [0xFFFFFFFF, 0, 0], read=True)
        self._ok(code, "leer la tarjeta")
        return ptp.Reader(data).array("<I")

    def capture(self, folder: Path, delete_from_card: bool = False) -> Path:
        if not self._has(ptp.NIKON_CAPTURE_MEDIA) and not self._has(ptp.INITIATE_CAPTURE):
            raise Unsupported("La cámara no permite disparar por USB")
        self._events()  # descarta avisos viejos
        self._wait_ready()
        before = set(self._handles())
        t = time.perf_counter()
        if self._has(ptp.NIKON_CAPTURE_MEDIA):
            code, _, _ = self._call(ptp.NIKON_CAPTURE_MEDIA, [0xFFFFFFFF, 0])
        else:
            code, _, _ = self._call(ptp.INITIATE_CAPTURE, [0, 0])
        if code == 0x200C:
            raise CameraError("La cámara dice que no hay lugar. Si la tarjeta tiene lugar, apagala y prendela")
        self._ok(code, "disparar")
        handle, listed_at, done = None, None, False
        while not done:
            now = time.perf_counter() - t
            if now > 30:
                raise CameraError("Disparó, pero la foto no terminó de grabarse en 30 s")
            for ev, param in self._events():
                if ev in ptp.OBJECT_ADDED:
                    handle = param
                if ev in ptp.CAPTURE_DONE and handle is not None:
                    done = True
            if handle is None:
                new = [h for h in self._handles() if h not in before]
                if new:
                    handle, listed_at = new[-1], now
            elif listed_at is None:
                listed_at = now
            if not done and handle is not None and now > 5 and now - listed_at > 3:
                done = True  # el aviso no llegó (pasó una vez en la fase 6)
            time.sleep(0.05)
        self._wait_ready()
        info, blob = self._download(handle)
        if not info.filename.upper().endswith(".NEF"):
            raise CameraError(f"La cámara grabó {info.filename}: poné la calidad en RAW (NEF)")
        path = free_name(Path(folder), info.filename)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(blob)
        tmp.replace(path)  # la grilla no ve archivos a medias
        if delete_from_card:
            self._call(ptp.DELETE_OBJECT, [handle, 0])
        return path

    def _download(self, handle: int) -> tuple[ptp.ObjectInfo, bytes]:
        t0, last = time.perf_counter(), None
        while time.perf_counter() - t0 < 30:
            try:
                code, _, data = self._call(ptp.GET_OBJECT_INFO, [handle], read=True)
                self._ok(code, "leer la foto")
                info = ptp.parse_object_info(data)
                code, _, blob = self._call(ptp.GET_OBJECT, [handle], read=True)
                self._ok(code, "bajar la foto")
                return info, blob
            except NotConnected:
                raise
            except Exception as e:  # noqa: BLE001 - una lectura fallida traba la conexión: reabrir y reintentar
                last = e
                self.reopen()
        raise CameraError(f"No se pudo bajar la foto: {last}")

    # ------------------------------------------------------------ Live View

    def liveview_start(self) -> None:
        if not self._has(ptp.NIKON_START_LIVEVIEW):
            raise Unsupported("La cámara no da Live View por USB")
        t = time.perf_counter()
        while True:
            code, _, _ = self._call(ptp.NIKON_START_LIVEVIEW)
            if code != ptp.BUSY or time.perf_counter() - t > 30:
                break
            time.sleep(0.2)
        self._ok(code, "prender el Live View")
        self._wait_ready(5)
        self.live, self._last_jpeg = True, None

    def liveview_frame(self) -> np.ndarray | None:
        import cv2
        code, _, data = self._call(ptp.NIKON_GET_LIVEVIEW_IMAGE, read=True)
        if code == NOT_LIVEVIEW:  # se cortó (tiempo o la cámara): se avisa para rearrancarlo
            self.live = False
            raise CameraError("El Live View se cortó")
        if code != ptp.OK:
            return None
        jp = ptp.liveview_jpeg(data)
        if not jp or jp[0] == self._last_jpeg:
            return None
        self._last_jpeg = jp[0]
        self.lv_header = ptp.parse_liveview_header(data[:jp[1]])
        return cv2.imdecode(np.frombuffer(jp[0], np.uint8), cv2.IMREAD_COLOR)

    def liveview_area(self, x: float, y: float) -> None:
        """Centra el área ampliada del Live View (y el punto AF) en (x, y) px del sensor."""
        if not self._has(ptp.NIKON_CHANGE_AF_AREA):
            raise Unsupported("La cámara no permite mover el área del Live View")
        code, _, _ = self._call(ptp.NIKON_CHANGE_AF_AREA, [int(x), int(y)])
        self._ok(code, "mover el área del Live View")
        self._last_jpeg = None

    def liveview_zoom(self, level: int) -> None:
        d = self._desc(ptp.LIVEVIEW_ZOOM)
        if d.current == level:
            return
        code, _, _ = self._call(ptp.SET_DEVICE_PROP_VALUE, [ptp.LIVEVIEW_ZOOM], write=ptp.pack_value(d.dtype, level))
        self._ok(code, "cambiar el zoom del Live View")
        self._last_jpeg = None
        time.sleep(0.3)

    # ------------------------------------------------------------ foco (fase 9, lente en M/A)

    @property
    def can_focus(self) -> bool:
        return self._has(ptp.NIKON_AF_DRIVE) and self._has(ptp.NIKON_MF_DRIVE)

    @property
    def sensor(self) -> tuple[int, int]:
        return self.lv_header.whole if self.lv_header else (6000, 4000)

    def _drive(self, op: int, params=(), timeout: float = 15.0) -> int:
        """Manda una orden que mueve el lente y espera a que termine. Devuelve el código final."""
        t = time.perf_counter()
        code = self._call(op, params)[0]
        while code == ptp.BUSY and time.perf_counter() - t < timeout:
            time.sleep(0.05)
            code = self._call(op, params)[0]
        if code != ptp.OK:
            return code
        while time.perf_counter() - t < timeout:
            code = self._call(ptp.NIKON_DEVICE_READY)[0]
            if code != ptp.BUSY:
                return code
            time.sleep(0.03)
        raise CameraError("El lente no terminó de moverse")

    def autofocus(self) -> None:
        code = self._drive(ptp.NIKON_AF_DRIVE)
        if code == OUT_OF_FOCUS:
            raise CameraError("La cámara no pudo enfocar: revisá que el lente esté en M/A, la distancia y la luz")
        self._ok(code, "enfocar")

    def focus_move(self, amount: int) -> bool:
        if not amount:
            return True
        code = self._drive(ptp.NIKON_MF_DRIVE, [1 if amount > 0 else 2, max(MF_MIN, abs(int(amount)))])
        if code in MF_STOPS:
            return False
        self._ok(code, "mover el foco (¿el lente está en M/A?)")
        return True

    def liveview_stop(self) -> None:
        self.live = False
        if self.link is not None and self._has(ptp.NIKON_END_LIVEVIEW):
            self._call(ptp.NIKON_END_LIVEVIEW)


def find_cameras() -> list[dict]:
    """Cámaras que ve Windows (WPD). Lista vacía si no hay comtypes o no es Windows."""
    try:
        from .wpd import list_devices
    except Exception:  # noqa: BLE001
        return []
    return [d for d in list_devices() if "nikon" in (d["manufacturer"] + d["name"]).lower()]


def open_nikon(device_id: str | None = None) -> NikonCamera:
    """Cámara Nikon por WPD (sin conectar todavía)."""
    from .wpd import WpdDevice
    if device_id is None:
        found = find_cameras()
        if not found:
            raise NotConnected("No encuentro la cámara: conectala por USB, directo a la PC, y prendela")
        device_id = found[0]["id"]
    return NikonCamera(lambda: WpdDevice(device_id))
