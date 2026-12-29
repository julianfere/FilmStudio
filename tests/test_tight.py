"""Cuadro que casi llena la toma (50 mm con tubos): bordes, base en el margen y toma de base."""

import cv2
import numpy as np
import pytest

from conftest import BACKLIGHT, BW_BASE_T
from negconv.core import roll as R
from negconv.core import tight as T
from negconv.core.base_shot import BaseShot, base_from_image, find_base_shot
from negconv.core.capture import BASE, INBOX, CaptureSession
from negconv.core.focus import FocusResult

W, H = 800, 534
BASE_RGB = BACKLIGHT * BW_BASE_T
PHOTO_MM = 23.5


def scan(mag=0.625, dx=0.0, dy=0.0, angle=0.0, seed=0, light=None, dark_line=False):
    """Toma sintética de una tira de 35 mm: (imagen, bordes del cuadro en px antes de girar). dx, dy en mm."""
    rng = np.random.default_rng(seed)
    q = 2  # se dibuja al doble y se reduce
    k = mag * W * q / PHOTO_MM
    w, h = W * q, H * q
    img = np.empty((h, w, 3), np.float32)
    img[:] = BASE_RGB
    cx, cy = w / 2 + dx * k, h / 2 + dy * k
    for side in (-1, 1):  # bordes internos de las perforaciones a 12,7 mm del centro
        for i in range(-6, 7):
            x = cx + (i + 0.3) * T.PITCH_MM * k
            y = sorted((cy + side * 12.7 * k, cy + side * 15.5 * k))
            cv2.rectangle(img, (round(x), round(y[0])), (round(x + 1.98 * k), round(y[1])), BACKLIGHT.tolist(), -1)
    fw, fh = 36.4 * k, 24.4 * k
    edges = []
    for n in (-1, 0, 1):  # el cuadro y sus vecinos, con 1,6 mm entre medio
        x0 = cx - fw / 2 + n * 38.0 * k
        dens = cv2.resize(rng.uniform(0.25, 1.1, (9, 13)).astype(np.float32), (round(fw), round(fh)),
                          interpolation=cv2.INTER_CUBIC)
        if dark_line and n == 0:  # línea larga y clara adentro de la escena, más oscura que la base
            dens[:, round(fw * 0.08) : round(fw * 0.10)] = 0.28
            dens[:, round(fw * 0.10) : round(fw * 0.16)] = 0.9
        ix, iy = round(x0), round(cy - fh / 2)
        a, b = max(0, ix), min(w, ix + dens.shape[1])
        c, d = max(0, iy), min(h, iy + dens.shape[0])
        if b > a:
            img[c:d, a:b] = BASE_RGB * 10 ** (-dens[c - iy : d - iy, a - ix : b - ix, None])
        if n == 0:
            edges = [iy / q, (ix + dens.shape[1]) / q, (iy + dens.shape[0]) / q, ix / q]
    img = cv2.GaussianBlur(img, (0, 0), 2.5)
    img = T.rotate_canvas(img, angle)
    img = cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)
    if light is not None:
        img = img * light
    return (img * (1 + rng.normal(0, 0.004, img.shape))).astype(np.float32), edges


def frame(name, img, holes=0, exposure=1.0):
    return R.FrameAnalysis(name, img, exposure, canvas=(6000, 4000), free=R.detect_frame(img), tight=T.examine(img),
                           focus=FocusResult(None, None, None, holes, "sin perforaciones"))


@pytest.mark.parametrize("dx,dy,angle", [(0, 0, 0), (0.4, 0.2, 0.0), (-0.5, -0.2, 0.4), (0.2, 0.1, -0.7)])
def test_edges_with_tiny_margins(dx, dy, angle):
    img, want = scan(dx=dx, dy=dy, angle=angle, seed=3)
    e = T.find_edges(img)
    roll = T.roll_geometry([e])
    d = T.resolve(e, roll)
    k = T.px_per_mm(0.625, W)
    got = [d.edges[1] * H, d.edges[2] * W, d.edges[3] * H, d.edges[0] * W]
    assert np.abs(np.subtract(got, want)).max() < 0.25 * k
    assert d.angle == pytest.approx(-angle, abs=0.15)
    assert not d.doubtful, d.reasons


def test_magnification_from_cut_holes():
    img, _ = scan(mag=0.61, dy=0.1)
    assert T.pitch_magnification(T._log_lum(img)) == pytest.approx(0.61, abs=0.01)


def test_cut_frame_is_doubtful():
    img, _ = scan(dx=2.5, seed=1)
    e = T.find_edges(img)
    d = T.resolve(e, T.roll_geometry([e]))
    assert d.doubtful and any("falta film a la derecha" in r for r in d.reasons)


def test_nothing_visible_is_doubtful():
    img, _ = scan(mag=0.70, seed=2)  # el cuadro no entra: no se ve ningún borde
    e = T.find_edges(img)
    assert T.resolve(e, T.roll_geometry([e])).doubtful


def test_false_edges_are_rejected():
    good = [T.TightEdges(0, [10, 780, 520, 12], [0.9, 0, 0.9, 0.9], [0, 0, W, H], (H, W),
                         margin=[[0.2] * 3, None, [0.23] * 3, [0.17] * 3]) for _ in range(5)]
    bad = T.TightEdges(2.0, [10, 780, 520, 90], [0, 0, 0, 0.8], [0, 0, W, H], (H, W),
                       margin=[None, None, None, [0.1] * 3])
    T.reject_false_edges(good + [bad], [1.0] * 6)
    assert bad.score[3] == 0 and bad.margin[3] is None
    assert all(min(e.score[0], e.score[2], e.score[3]) > 0 for e in good)  # la luz despareja no los descarta


def test_analysis_uses_the_margin():
    imgs = [scan(dx=dx, dy=dy, seed=s)[0] for s, (dx, dy) in enumerate([(0, 0), (0.3, 0.1), (-0.3, 0), (0.1, -0.1)])]
    frames = [frame(f"{i}.NEF", im) for i, im in enumerate(imgs)]
    res = R.analyze_frames(frames, "bw", [1, 1, 1, 1])
    assert np.abs(np.log10(np.divide(res.base.rgb, BASE_RGB))).max() < np.log10(1.03)
    assert res.backlight is None
    assert not any(f.crop.doubtful for f in frames)


def test_uneven_light_is_averaged_and_reported():
    light = np.linspace(0.75, 1.25, H, dtype=np.float32)[:, None, None]
    frames = [frame(f"{i}.NEF", scan(dy=0.05 * i, seed=i, light=light)[0]) for i in range(4)]
    res = R.analyze_frames(frames, "bw", [1, 1, 1, 1])
    assert np.abs(np.log10(np.divide(res.base.rgb, BASE_RGB))).max() < np.log10(1.08)
    assert any("luz no es pareja" in w for w in res.warnings)


def test_wide_margins_keep_the_usual_path():
    img, _ = scan(mag=0.50)
    f = frame("a.NEF", img, holes=12)
    assert R.tight_edges([f]) is None
    f.focus = None  # sin perforaciones contadas decide la magnificación
    assert R.tight_edges([f]) is None


def test_base_shot_measure():
    flat = np.ones((100, 150, 3), np.float32) * np.array([0.2, 0.15, 0.22], np.float32)
    assert base_from_image(flat) == pytest.approx([0.2, 0.15, 0.22])
    with pytest.raises(ValueError, match="saturada"):
        base_from_image(flat * 5)
    with pytest.raises(ValueError, match="negra"):
        base_from_image(flat * 0.005)
    busy = flat.copy()
    busy[40:60, 60:90] *= 0.3
    with pytest.raises(ValueError, match="sin exponer"):
        base_from_image(busy)
    assert BaseShot("x", [0.1, 0.1, 0.1], 2.0).roll_rgb(4.0) == pytest.approx([0.2] * 3)


def test_use_shot_as_base(tmp_path, monkeypatch):
    from negconv.core import capture

    s = CaptureSession(tmp_path)
    p = s.ensure_inbox() / "_DSC0001.NEF"
    p.write_bytes(b"nef")
    shot = s.add(p)

    def refuse(path, wb):
        raise ValueError("no")

    monkeypatch.setattr(capture, "read_daylight_wb", lambda p: [1, 1, 1, 1])
    monkeypatch.setattr(capture, "measure_base_shot", refuse)
    with pytest.raises(ValueError):
        s.use_as_base(shot)
    assert p.exists() and s.pending() == [shot]  # si no sirve, sigue sin decidir
    monkeypatch.setattr(capture, "measure_base_shot", lambda path, wb: BaseShot(path.name, [0.1] * 3, 1.0))
    assert s.use_as_base(shot).name == "_DSC0001.NEF"
    assert shot.status == BASE and not (tmp_path / INBOX).exists()
    assert find_base_shot(tmp_path).name == "_DSC0001.NEF"
    assert R.list_nefs(tmp_path) == []  # no es una foto del rollo
