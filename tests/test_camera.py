"""Núcleo de la cámara sin cámara: cámara simulada, pico, hilo y la lógica de disparo de Nikon."""
import struct
import time

import pytest

from negconv.core.camera import ptp
from negconv.core.camera.base import CameraError, format_value, free_name
from negconv.core.camera.fake import FakeCamera
from negconv.core.camera.nikon import NikonCamera
from negconv.core.camera.peak import AT_PEAK, FALLING, PASSED, RISING, PeakTracker, sharpness
from negconv.core.camera.worker import CameraWorker


def test_format_and_free_name(tmp_path):
    assert format_value("shutter", 62) == "1/160" and format_value("shutter", 2) == "1/4000"
    assert format_value("shutter", 333) == "1/30"
    assert format_value("shutter", 10000) == "1″"
    assert format_value("iso", 100) == "ISO 100"
    assert format_value("ev", -333) == "-0,3 EV" and format_value("ev", 0) == "0 EV"
    assert format_value("quality", 4) == "RAW (NEF)"
    assert free_name(tmp_path, "_DSC0001.NEF").name == "_DSC0001.NEF"
    (tmp_path / "_DSC0001.NEF").write_bytes(b"x")
    (tmp_path / "_DSC0001-2.NEF").write_bytes(b"x")
    assert free_name(tmp_path, "_DSC0001.NEF").name == "_DSC0001-3.NEF"


def test_fake_camera_and_sharpness(tmp_path):
    src = tmp_path / "src" / "_DSC0100.NEF"
    src.parent.mkdir()
    src.write_bytes(b"nef")
    cam = FakeCamera([src], frame_interval=0)
    cam.connect()
    assert cam.set("iso", 400).value == 400
    with pytest.raises(CameraError):
        cam.set("iso", 123)
    out = tmp_path / "rollo"
    out.mkdir()
    assert cam.capture(out).name == "_DSC0100.NEF"
    assert cam.capture(out).name == "_DSC0100-2.NEF"  # no pisa la anterior
    cam.liveview_start()
    vals = []
    for f in (0.0, 0.5, 1.0):
        cam.focus = f
        vals.append(sharpness(cam.liveview_frame()))
    assert vals[0] > vals[1] > vals[2]


def test_peak_tracker():
    t = PeakTracker()
    states = [t.update(v) for v in [1, 1.2, 1.5, 1.9, 2.2] + [2.3] * 10]
    assert RISING in [s.trend for s in states] and states[-1].trend == AT_PEAK
    states = [t.update(v) for v in [2.0, 1.7, 1.5, 1.4, 1.4]]
    assert states[-1].trend == PASSED and states[-1].ratio < 0.9
    t.reset()
    states = [t.update(v) for v in [2.0, 1.8, 1.6, 1.4, 1.3, 1.2]]
    assert states[-1].trend == FALLING  # arrancó para el lado malo: no "te pasaste"


def _wait(cond, timeout=5.0):
    t = time.perf_counter()
    while not cond():
        assert time.perf_counter() - t < timeout, "tiempo de espera agotado"
        time.sleep(0.01)


def test_worker_with_fake_camera(tmp_path):
    src = tmp_path / "_DSC0200.NEF"
    src.write_bytes(b"nef")
    events = []
    w = CameraWorker(lambda k, d: events.append((k, d)))
    cam = FakeCamera([src], frame_interval=0.01)
    try:
        w.connect(lambda: cam)
        _wait(lambda: any(k == "connected" for k, _ in events))
        assert "iso" in dict(events)["connected"]["settings"]
        w.liveview(True)
        _wait(lambda: any(k == "frame" for k, _ in events))
        frame, state = w.take_frame()
        assert frame.shape == (424, 640, 3) and state.value > 0
        roll = tmp_path / "rollo"
        roll.mkdir()
        w.capture(roll)
        _wait(lambda: any(k == "captured" for k, _ in events))
        assert (roll / "_DSC0200.NEF").exists() and cam.live  # el Live View vuelve después del disparo
        cam.fail_next = "capture"
        w.capture(roll)
        _wait(lambda: any(k == "error" for k, _ in events))
        assert "falla simulada" in [d for k, d in events if k == "error"][0]["message"]
        w.set("iso", 800)
        _wait(lambda: any(k == "settings" for k, _ in events))
        assert cam.settings()["iso"].value == 800
    finally:
        w.stop()
    assert any(k == "disconnected" for k, _ in events)


# ------------------------------------------------------------ Nikon sobre un enlace PTP simulado


def _s(text):
    raw = (text + "\x00").encode("utf-16-le")
    return struct.pack("<B", len(raw) // 2) + raw


def _a(fmt, values):
    return struct.pack("<I", len(values)) + b"".join(struct.pack(fmt, v) for v in values)


class D3400Link:
    """Lo que se vio en la fase 6: el archivo aparece en la lista a los WRITE_START s y queda escrito a
    WRITE_END s (CaptureComplete). Pedirlo antes traba el enlace hasta reabrirlo."""

    WRITE_START, WRITE_END = 0.05, 0.25
    HANDLE = 0x91C1E40

    def __init__(self, world):
        self.w = world

    def close(self):
        self.w["closed"] += 1

    def ptp(self, op, params=(), read=False, write=None):
        w = self.w
        if w["wedged"]:
            raise OSError("HRESULT 0x800700AA")
        now = time.perf_counter()
        shot = w.get("shot")
        if op == ptp.GET_DEVICE_INFO:
            data = (struct.pack("<HIH", 100, 0x0A, 100) + _s("") + struct.pack("<H", 0)
                    + _a("<H", [ptp.NIKON_CAPTURE_MEDIA, ptp.NIKON_CHECK_EVENT, ptp.NIKON_DEVICE_READY,
                                ptp.GET_OBJECT_HANDLES, ptp.GET_OBJECT_INFO, ptp.GET_OBJECT])
                    + _a("<H", []) + _a("<H", [ptp.ISO]) + _a("<H", []) + _a("<H", [])
                    + _s("Nikon Corporation") + _s("D3400") + _s("V1.12") + _s("0008807200"))
            return ptp.OK, [], data
        if op == ptp.NIKON_DEVICE_READY:
            return ptp.OK, [], b""
        if op == ptp.NIKON_CAPTURE_MEDIA:
            w["shot"] = now
            return ptp.OK, [], b""
        if op == ptp.GET_OBJECT_HANDLES:
            listed = shot is not None and now - shot >= self.WRITE_START
            return ptp.OK, [], _a("<I", [1, 2] + ([self.HANDLE] if listed else []))
        if op == ptp.NIKON_CHECK_EVENT:
            if shot is not None and now - shot >= self.WRITE_END and not w.get("announced"):
                w["announced"] = True
                return ptp.OK, [], struct.pack("<H", 2) + struct.pack("<HI", 0x4002, self.HANDLE) \
                    + struct.pack("<HI", 0x400D, 0)
            return ptp.OK, [], struct.pack("<H", 0)
        if op in (ptp.GET_OBJECT_INFO, ptp.GET_OBJECT):
            if shot is None or now - shot < self.WRITE_END:
                w["wedged"] = True  # pedirlo a medio escribir traba la conexión
                raise OSError("HRESULT 0x8007001F")
            if w.get("fail_once"):
                w["fail_once"] = False
                w["wedged"] = True
                raise OSError("HRESULT 0x8007001F")
            if op == ptp.GET_OBJECT_INFO:
                info = (struct.pack("<IHHI", 0x10001, 0x3000, 0, 3) + struct.pack("<HIII", 0, 0, 0, 0)
                        + struct.pack("<IIIIHII", 6016, 4016, 0, 0, 0, 0, 0) + _s("_DSC7745.NEF"))
                return ptp.OK, [], info
            return ptp.OK, [], b"NEF"
        return 0x2005, [], b""


def _nikon(world):
    def open_link():
        world["wedged"] = False
        world["opened"] += 1
        return D3400Link(world)
    return NikonCamera(open_link)


def test_nikon_capture_waits_for_capture_complete(tmp_path):
    world = {"wedged": False, "opened": 0, "closed": 0}
    cam = _nikon(world)
    info = cam.connect()
    assert info.model == "Nikon D3400" and info.serial == "8807200"
    path = cam.capture(tmp_path)
    assert path.name == "_DSC7745.NEF" and path.read_bytes() == b"NEF"
    assert world["opened"] == 1  # no hizo falta reabrir: esperó a que terminara de grabarse
    assert not list(tmp_path.glob("*.part"))


def test_nikon_download_reopens_after_failed_read(tmp_path):
    world = {"wedged": False, "opened": 0, "closed": 0, "fail_once": True}
    cam = _nikon(world)
    cam.connect()
    assert cam.capture(tmp_path).exists()
    assert world["opened"] == 2 and world["closed"] == 1


# ------------------------------------------------------------ foco en el Live View con zoom


def _zoomed_frame(sigma, hole_level=0.8):
    import cv2
    import numpy as np
    lin = np.full((480, 640), 0.05, np.float32)
    lin[100:373, 120:506] = hole_level  # perforación ~386×273 px del sensor
    lin = cv2.GaussianBlur(lin, (0, 0), sigma)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    return cv2.cvtColor((np.clip(srgb, 0, 1) * 255).round().astype(np.uint8), cv2.COLOR_GRAY2BGR)


def test_liveview_header_and_edges():
    from negconv.core.camera.lvfocus import measure_edges
    hdr = bytes.fromhex("00000178000092ad028001e017700fa0028001e00bb8012c01ec01980bb8012c")
    h = ptp.parse_liveview_header(hdr)
    assert h.area == (640, 480) and h.whole == (6000, 4000) and h.scale == 1.0 and h.center == (3000, 300)
    assert h.to_sensor(320, 240) == (3000, 300)
    sharp, soft = measure_edges(_zoomed_frame(1.7), h), measure_edges(_zoomed_frame(4.0), h)
    assert sharp.width == pytest.approx(2.355 * 1.7, rel=0.2) and soft.width == pytest.approx(2.355 * 4.0, rel=0.2)
    assert sharp.clipped == 0
    assert measure_edges(_zoomed_frame(1.7, hole_level=2.0), h).clipped > 0.9  # agujero quemado: se avisa
    wide = ptp.LiveViewHeader((640, 424), (6000, 4000), (6000, 4000), (3000, 2000))
    assert measure_edges(_zoomed_frame(1.7), wide) is None  # sin zoom 1:1 no se mide
