import cv2
import numpy as np
import pytest

from negconv.core.frame import (
    Crop, FrameDetection, _pair_with_span, apply_crop, detect_frame, fit_aspect, refine_with_roll,
    roll_frame_size, rotate_canvas, shrink,
)
from conftest import BACKLIGHT, COLOR_MASK_T

H, W = 400, 600
FRAME = (90, 60, 510, 340)  # x0, y0, x1, y1: 420 × 280 = 3:2


def strip(seed=0, frame=FRAME) -> np.ndarray:
    """Negativo sintético: portanegativos, tira con perforaciones y un frame 3:2 con textura."""
    rng = np.random.default_rng(seed)
    img = np.empty((H, W, 3), np.float32)
    img[:] = BACKLIGHT * 0.03
    base = BACKLIGHT * COLOR_MASK_T
    img[20:380, :] = base
    for x in range(10, W - 30, 45):
        img[26:46, x : x + 24] = BACKLIGHT
        img[354:374, x : x + 24] = BACKLIGHT
    x0, y0, x1, y1 = frame
    dens = rng.uniform(0.4, 0.9, (8, 12)).astype(np.float32)
    dens = cv2.resize(dens, (x1 - x0, y1 - y0), interpolation=cv2.INTER_CUBIC)
    dens += rng.normal(0, 0.004, dens.shape).astype(np.float32)
    img[y0:y1, x0:x1] = base * 10 ** (-dens[..., None])
    return img


def expected_rect(frame=FRAME):
    x0, y0, x1, y1 = frame
    return [x0 / W, y0 / H, x1 / W, y1 / H]


def test_detect_straight_frame():
    d = detect_frame(strip())
    assert abs(d.angle) <= 0.1
    assert np.allclose(d.rect, expected_rect(), atol=0.02)
    assert not d.doubtful, d.reasons


@pytest.mark.parametrize("angle", [-3.0, -1.2, 2.5])
def test_detect_rotated_frame(angle):
    d = detect_frame(rotate_canvas(strip(), angle))
    assert d.angle == pytest.approx(-angle, abs=0.15)
    assert np.allclose(d.rect, expected_rect(), atol=0.025)


def test_angle_out_of_range_is_doubtful():
    d = detect_frame(rotate_canvas(strip(), 8.0), max_angle=5.0)
    assert d.doubtful


def test_pair_with_span_prefers_frame_spacing():
    prof = np.zeros(200, np.float32)
    prof[[10, 60, 110]] = [0.9, 1.0, 0.9]  # 60: borde fuerte del contenido
    a, b, cut = _pair_with_span(prof, 100)
    assert (a, b, cut) == (10, 110, False)


def test_pair_with_span_virtual_edge_and_penalty():
    prof = np.zeros(100, np.float32)
    prof[[5, 30, 85]] = [1.0, 0.9, 0.6]
    pen_start = np.zeros(100, np.float32)
    pen_start[5] = 1.0  # adentro del borde 5 hay luz directa: no es un borde de frame
    a, b, cut = _pair_with_span(prof, 80, pen_start=pen_start)
    assert a == 30 and cut and b == 99  # el frame sigue fuera de la foto


def test_roll_size_and_refine():
    good = [FrameDetection(0, [0.1, 0.1, 0.8, 0.8], [1] * 4, False, [], edges=[0.1, 0.1, 0.8, 0.8])] * 4
    odd = FrameDetection(0, [0.1, 0.1, 0.3, 0.9], [1] * 4, True, ["x"], edges=[0.1, 0.1, 0.3, 0.9])
    assert roll_frame_size(good + [odd]) == pytest.approx((0.7, 0.7))
    assert roll_frame_size([odd]) is None
    img = strip()
    free = detect_frame(img)
    size = (420 / W, 280 / H)
    d = refine_with_roll(img, free, size, base_lum=float(np.mean(BACKLIGHT * COLOR_MASK_T)))
    assert np.allclose(d.rect, expected_rect(), atol=0.02)


def test_frame_cut_by_photo_edge():
    # Frame corrido hacia abajo: el borde inferior queda fuera de la foto.
    img = strip(frame=(90, 160, 510, 400))
    img[380:, :] = img[379:380, :]  # sin margen ni perforaciones abajo
    free = detect_frame(img)
    d = refine_with_roll(img, free, (420 / W, 280 / H), base_lum=float(np.mean(BACKLIGHT * COLOR_MASK_T)))
    assert d.doubtful and any("cortado" in r for r in d.reasons)
    assert d.rect[1] == pytest.approx(160 / H, abs=0.02)


def test_shrink_and_fit_aspect():
    r = shrink([0.1, 0.1, 0.9, 0.9], 0.01, 600, 400)
    assert r == pytest.approx([0.1 + 4 / 600, 0.1 + 0.01, 0.9 - 4 / 600, 0.9 - 0.01])
    f = fit_aspect([0.0, 0.0, 1.0, 1.0], 1.5, 600, 600)  # cuadrado -> 3:2 apaisado
    assert (f[2] - f[0]) * 600 / ((f[3] - f[1]) * 600) == pytest.approx(1.5)
    f = fit_aspect([0.0, 0.0, 0.5, 1.0], 1.5, 600, 600)  # vertical -> 2:3
    assert (f[3] - f[1]) / (f[2] - f[0]) == pytest.approx(1.5)


def test_apply_crop_matches_full_rotation():
    rng = np.random.default_rng(3)
    img = cv2.GaussianBlur(rng.random((200, 300, 3)).astype(np.float32), (0, 0), 3)
    crop = Crop(angle=2.0, rect=[0.2, 0.25, 0.8, 0.75])
    out = apply_crop(img, crop)
    ref = rotate_canvas(img, 2.0)[50:150, 60:240]
    assert out.shape == ref.shape
    assert np.abs(out - ref).max() < 1e-3
    assert apply_crop(img, Crop(rect=[0, 0, 0.5, 0.5])).shape == (100, 150, 3)
    u16 = (img * 65535).astype(np.uint16)
    assert apply_crop(u16, crop).dtype == np.uint16
    assert apply_crop(img[..., :1], crop).shape == (100, 180, 1)


def test_crop_margins_and_roundtrip():
    c = Crop(angle=1.5, rect=[0.1, 0.2, 0.85, 0.9], source="manual", approved=True)
    assert c.margins == pytest.approx((0.2, 0.15, 0.1, 0.1))
    assert Crop.from_dict(c.to_dict()) == c
