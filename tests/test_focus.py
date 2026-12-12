import cv2
import numpy as np
import pytest

from negconv.core.focus import (
    FocusResult, focus_map, focus_warning, measure_focus, merge_maps, needs_review, review_reason, roll_focus,
    summarize,
)


def _strip(sigma_left: float, sigma_right: float, sigma_y: float | None = None, noise: float = 0.01) -> np.ndarray:
    """Borde de película con 2 filas de perforaciones claras, desenfocado distinto a cada lado."""
    h, w = 1400, 2100
    sharp = np.full((h, w), 0.25, np.float32)
    sharp[300:1100, :] = 0.1  # imagen
    for i in range(9):
        x = 60 + i * 230
        sharp[80:240, x : x + 120] = 0.95
        sharp[1160:1320, x : x + 120] = 0.95
    out = np.empty_like(sharp)
    half = w // 2
    for sl, s in ((slice(0, half), sigma_left), (slice(half, w), sigma_right)):
        sy = sigma_y if sigma_y is not None else s
        out[:, sl] = cv2.GaussianBlur(sharp, (0, 0), sigmaX=s, sigmaY=sy)[:, sl]
    rng = np.random.default_rng(0)
    return out + rng.normal(0, noise, out.shape).astype(np.float32)


@pytest.mark.parametrize("sigma", [1.0, 2.5, 6.0])
def test_width_matches_gaussian_blur_despite_noise(sigma):
    r = measure_focus(_strip(sigma, sigma, noise=0.03))
    assert r.holes >= 12
    assert r.width == pytest.approx(2.355 * sigma, rel=0.15, abs=0.4)


def test_verdicts_and_scale():
    assert measure_focus(_strip(1.0, 1.0)).verdict == "bien"
    assert measure_focus(_strip(6.0, 6.0)).verdict == "fuera de foco"
    assert measure_focus(_strip(1.5, 1.5), scale=2.0).width == pytest.approx(2 * 2.355 * 1.5, rel=0.15)


def test_uneven_focus_is_reported():
    r = measure_focus(_strip(1.0, 4.0))
    assert r.uneven and r.left < r.right
    assert "desparejo" in focus_warning(roll_focus([r, r]))
    assert any("izquierdo" in n or "derecho" in n for n in focus_map(_strip(1.0, 4.0)).diagnosis())


def test_directional_blur_everywhere_reads_as_motion():
    m = focus_map(_strip(1.0, 1.0, sigma_y=4.0))
    c = m.zones["sup-centro"]
    assert c["h"] > 2.5 * c["v"]  # bordes horizontales: desenfoque vertical
    assert any("movimiento" in n for n in m.diagnosis())


def test_no_holes_and_merge():
    m = focus_map(np.full((400, 600), 0.3, np.float32))
    r = summarize(m)
    assert r.width is None and r.verdict == "sin perforaciones"
    assert roll_focus([r, None]) is None
    a = focus_map(_strip(2.0, 2.0))
    assert merge_maps([a, a]).zones == a.zones


def test_roundtrip_and_old_method_ignored():
    r = measure_focus(_strip(2.0, 2.0))
    assert FocusResult.from_dict(r.to_dict()) == r
    assert FocusResult.from_dict({"width": 18, "left": 1, "right": 1, "holes": 3, "verdict": "x"}) is None


def _offaxis_strip() -> np.ndarray:
    """Foco bien (σ 1) pero, lejos del centro, el lado de cada perforación que mira al centro
    sale mucho más borroso que el otro: aberración del lente, no desenfoque."""
    img = _strip(1.0, 1.0, noise=0.0)
    blurred = cv2.GaussianBlur(img, (0, 0), 5.0)
    w = img.shape[1]
    for i in range(9):
        x = 60 + i * 230
        off = (x + 60 - w / 2) / (w / 2)
        if abs(off) < 0.4:
            continue
        ex = x + 120 if off < 0 else x  # lado que mira al centro
        for y0, y1 in ((80, 240), (1160, 1320)):
            img[y0 - 30 : y1 + 30, ex - 25 : ex + 25] = blurred[y0 - 30 : y1 + 30, ex - 25 : ex + 25]
    return img + np.random.default_rng(1).normal(0, 0.01, img.shape).astype(np.float32)


def test_offaxis_aberration_is_not_read_as_focus():
    m = focus_map(_offaxis_strip())
    r = summarize(m)
    assert r.verdict == "bien" and r.field > r.width
    notes = m.diagnosis()
    assert notes[0].startswith("Foco bien")
    assert any("lente" in n for n in notes) and not any("movimiento" in n for n in notes)


def test_needs_review_criterion():
    ok = FocusResult(4.0, 4.2, 4.4, 6, "bien")
    fair = FocusResult(8.0, 8.0, 8.5, 6, "aceptable")
    soft = FocusResult(12.0, 12.0, 12.5, 6, "fuera de foco")
    uneven = FocusResult(4.5, 4.0, 7.0, 6, "bien")  # derecha 1,75× la izquierda
    blind = FocusResult(None, None, None, 0, "sin perforaciones")
    assert not needs_review(ok) and not needs_review(fair)
    assert needs_review(soft) and review_reason(soft) == "Fuera de foco"
    assert needs_review(uneven) and review_reason(uneven) == "Foco desparejo"
    assert not needs_review(blind) and not needs_review(None)
