"""Foco por grano, autofoco confirmado y serie de foco (sin cámara)."""

import cv2
import numpy as np
import pytest

from negconv.core import focus as F
from negconv.core import grain as G
from negconv.core.camera import focusing as FD
from negconv.core.camera import ptp
from negconv.core.camera.base import CameraError
from negconv.core.camera.fake import FakeCamera
from negconv.core.camera.nikon import NikonCamera

STEPS = list(range(-5, 5))


def shots(peaks: dict, width=1.6, color=False, match=1.0, level=0.7):
    out = []
    for s in STEPS:
        v = {f"{z}/{i}": float(np.exp(-((s - p) ** 2) / (2 * width**2))) * (1 + 0.1 * i)
             for z, p in peaks.items() for i in range(3)}
        out.append(G.GrainShot(v, level, color, 0.63, match=match))
    return out


def test_series_finds_the_best_step():
    r = G.analyze_series(STEPS, shots({z: -0.7 for z in G.ZONES}))
    assert r.ok and r.best == pytest.approx(-0.7, abs=0.15)
    assert all(p == pytest.approx(-0.7, abs=0.15) for p in r.peaks.values())
    assert any("paralela" in n for n in r.notes)


def test_series_reports_tilt_and_curvature():
    peaks = {z: (0.8 if z.startswith("sup") else -1.2 if z.startswith("inf") else -0.2) for z in G.ZONES}
    r = G.analyze_series(STEPS, shots(peaks))
    assert any("de arriba y el de abajo" in n for n in r.notes) and not any("izquierda" in n for n in r.notes)
    peaks = {z: -2.5 if z in G.CORNERS else 0.0 for z in G.ZONES}
    r = G.analyze_series(STEPS, shots(peaks))
    assert any("centro y las esquinas" in n for n in r.notes) and not any("paralelos" in n for n in r.notes)
    assert -2.5 < r.best < 0  # reparte


def test_series_without_a_clear_peak():
    r = G.analyze_series(STEPS, shots({z: 9.0 for z in G.ZONES}))  # el máximo queda afuera
    assert not r.ok and "No hay un máximo claro" in r.notes[0]
    r = G.analyze_series(STEPS, shots({z: 9.0 for z in G.ZONES}, level=0.03))
    assert "oscura" in r.notes[0]
    with pytest.raises(ValueError, match="movieron"):
        G.analyze_series(STEPS, shots({z: 0 for z in G.ZONES}, match=0.4))
    assert any("color" in n for n in G.analyze_series(STEPS, shots({z: 0 for z in G.ZONES}, color=True)).notes)


def _raw(sigma, seed=1, scene=0):
    """Crudo sintético: escena suave + grano desenfocado + ruido del sensor."""
    h, w = 1600, 2400
    rng = np.random.default_rng(scene)
    img = cv2.resize(rng.uniform(0.3, 0.8, (6, 9)).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    grain = cv2.GaussianBlur(np.random.default_rng(7).standard_normal((h, w)).astype(np.float32), (0, 0), sigma)
    noise = np.random.default_rng(seed).normal(0, 0.004, (h, w)).astype(np.float32)
    return (img * (1 + 0.5 * grain) + noise) * 10000


def test_measure_and_compare(monkeypatch):
    raws = {"foco": _raw(1.5), "igual": _raw(1.5, seed=2), "mal": _raw(6.0, seed=3), "otra": _raw(1.5, scene=9)}
    monkeypatch.setattr(G, "_load", lambda p: (raws[p], 0, 16000.0, False))
    m = {k: G.measure_shot(k) for k in raws}
    assert m["foco"].zone("centro") > 5 * abs(m["mal"].zone("centro"))
    assert G.compare(m["igual"], m["foco"]) == pytest.approx(1, abs=0.1)
    assert G.compare(m["mal"], m["foco"]) < 0.3
    assert G.compare(m["otra"], m["foco"]) is None  # otro negativo: no se compara


def test_barely_visible_holes_give_no_verdict():
    lum = np.full((1000, 1500), 0.1, np.float32)
    whole = lum.copy()
    for x in range(100, 1400, 170):
        whole[30:128, x : x + 70] = 1.0
        lum[0:28, x : x + 70] = 1.0
    assert F.measure_focus(whole).width is not None
    r = F.measure_focus(lum)
    assert r.width is None and not F.needs_review(r)


# ------------------------------------------------------------ mover el foco


def driver(cam, **kw):
    cam.connect()
    cam.liveview_start()
    return FD.FocusDriver(cam, **kw)


def fake(tmp_path, **kw):
    src = tmp_path / "_DSC0001.NEF"
    src.write_bytes(b"nef")
    cam = FakeCamera([src], frame_interval=0)
    for k, v in kw.items():
        setattr(cam, k, v)
    return cam


@pytest.mark.parametrize("error", [0.8, -1.5, 3.0])
def test_autofocus_is_confirmed_with_a_sweep(tmp_path, error):
    cam = fake(tmp_path, af_error=error, room=5.0)  # el autofoco dice OK, pero queda lejos
    driver(cam).autofocus()
    assert abs(cam.focus) <= 0.3


def test_autofocus_at_the_infinity_stop(tmp_path):
    cam = fake(tmp_path, af_error=0.5, room=-0.2)  # el máximo no se alcanza
    with pytest.raises(CameraError, match="tope"):
        driver(cam).autofocus()


def test_series_moves_shoots_and_goes_to_the_best(tmp_path):
    cam = fake(tmp_path)
    out = tmp_path / "serie"
    out.mkdir()
    d = driver(cam)
    cam.focus, d.position = 0.0, 0.0
    steps, files = d.series(out, False, lambda i, n: None)
    assert steps == list(range(-5, 5)) and len(files) == len(set(files)) == 10
    assert cam.focus_at_shot == pytest.approx([s / 2 for s in steps])  # 1 paso = media vuelta simulada
    d.go_to(-1.3)
    assert cam.focus == pytest.approx(-0.65, abs=0.01)


def test_series_near_the_stop(tmp_path):
    out = tmp_path / "serie"
    out.mkdir()
    cam = fake(tmp_path, room=2.1)
    d = driver(cam)
    cam.focus = 0.0
    steps, _ = d.series(out, False, lambda i, n: None)
    assert steps[0] in (-4, -3) and cam.focus_at_shot[0] == pytest.approx(steps[0] / 2, abs=0.3)
    cam = fake(tmp_path, room=0.8)
    d = driver(cam)
    with pytest.raises(CameraError, match="acercá"):
        d.series(out, False, lambda i, n: None)


def test_series_cancel_returns_to_the_start(tmp_path):
    cam = fake(tmp_path)
    out = tmp_path / "serie"
    out.mkdir()
    stop = []
    d = driver(cam, cancelled=lambda: bool(stop))
    cam.focus = 0.0
    with pytest.raises(FD.Cancelled):
        d.series(out, False, lambda i, n: stop.append(1) if i == 3 else None)
    assert abs(cam.focus) < 0.05


# ------------------------------------------------------------ órdenes de la D3400


class Link:
    def __init__(self, replies):
        self.replies, self.sent = replies, []

    def ptp(self, op, params=(), read=False, write=None):
        self.sent.append((op, list(params)))
        r = self.replies.get(op, [ptp.OK])
        return (r.pop(0) if len(r) > 1 else r[0]), [], b""


def nikon(replies):
    cam = NikonCamera(lambda: None)
    cam.link = Link(replies)
    return cam


def test_nikon_focus_orders():
    cam = nikon({ptp.NIKON_MF_DRIVE: [ptp.BUSY, ptp.OK], ptp.NIKON_DEVICE_READY: [ptp.BUSY, ptp.OK]})
    assert cam.focus_move(120)
    assert [s for s in cam.link.sent if s[0] == ptp.NIKON_MF_DRIVE][-1][1] == [1, 120]
    assert cam.focus_move(-3)
    assert cam.link.sent[-2] == (ptp.NIKON_MF_DRIVE, [2, 10])  # la D3400 rechaza menos de 10
    assert not nikon({ptp.NIKON_DEVICE_READY: [0xA00C]}).focus_move(500)  # tope
    assert not nikon({ptp.NIKON_MF_DRIVE: [0xA00E]}).focus_move(-60)
    with pytest.raises(CameraError, match="no pudo enfocar"):
        nikon({ptp.NIKON_DEVICE_READY: [0xA002]}).autofocus()
    with pytest.raises(CameraError, match="M/A"):
        nikon({ptp.NIKON_MF_DRIVE: [0xA004]}).focus_move(60)
