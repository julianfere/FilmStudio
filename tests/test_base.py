import json

import numpy as np
import pytest

from negconv.core.base import (
    BaseEstimate, BaseNotFound, base_from_rect, combine_bases, detect_base,
    estimate_backlight, find_clusters, load_base_file, pick_base,
)
from conftest import BACKLIGHT, BW_BASE_T, COLOR_MASK_T, synthetic_negative


def _close(a, b, tol=0.02):
    return np.all(np.abs(np.log10(np.asarray(a) / np.asarray(b))) < tol)


def test_color_base_ignores_sprocket_light(color_negative):
    est = detect_base(color_negative)
    assert _close(est.rgb, BACKLIGHT * COLOR_MASK_T)
    assert est.leak_rgb is not None and _close(est.leak_rgb, BACKLIGHT)
    assert est.confidence > 0.5


def test_bw_base_ignores_sprocket_light(bw_negative):
    est = detect_base(bw_negative)
    assert _close(est.rgb, BACKLIGHT * BW_BASE_T)


def test_clipped_holes_use_roll_backlight():
    # Perforaciones saturadas: se descartan, y la luz directa viene del rollo.
    img = synthetic_negative(COLOR_MASK_T, hole_level=3.0)
    est = pick_base(find_clusters(img), backlight=BACKLIGHT)
    assert _close(est.rgb, BACKLIGHT * COLOR_MASK_T)


def test_estimate_backlight_from_frames(color_negative, bw_negative):
    bl = estimate_backlight([find_clusters(color_negative), find_clusters(bw_negative)])
    assert _close(bl, BACKLIGHT)


def test_gain_scales_clusters_but_not_clipping(color_negative):
    a = find_clusters(color_negative)[0].rgb
    b = find_clusters(color_negative, gain=2.0)[0].rgb
    assert np.allclose(b, a * 2, rtol=1e-4)


def test_no_flat_border_raises():
    rng = np.random.default_rng(1)
    noise = rng.uniform(0.05, 0.9, (300, 450, 3)).astype(np.float32)
    with pytest.raises(BaseNotFound):
        detect_base(noise)


def test_base_from_rect_scales_coordinates(color_negative):
    # Rect en resolución completa (el doble) sobre la zona de margen entre perforaciones.
    rgb = base_from_rect(color_negative, (2 * 90, 2 * 75, 2 * 10, 2 * 6), scale=0.5)
    assert _close(rgb, BACKLIGHT * COLOR_MASK_T)
    with pytest.raises(ValueError):
        base_from_rect(color_negative, (5000, 5000, 10, 10), scale=0.5)


def test_load_base_file_formats(tmp_path):
    p = tmp_path / "b.json"
    p.write_text(json.dumps({"rgb": [0.2, 0.1, 0.05]}))
    assert load_base_file(p) == [0.2, 0.1, 0.05]
    p.write_text(json.dumps({"film": "c41", "base": {"rgb": [0.3, 0.2, 0.1], "source": "auto"}}))
    assert load_base_file(p) == [0.3, 0.2, 0.1]
    p.write_text(json.dumps({"rgb": [0, 1]}))
    with pytest.raises(ValueError):
        load_base_file(p)


def test_combine_bases_weighted_median_and_agreement():
    good = [BaseEstimate([0.2, 0.1, 0.05], 1.0) for _ in range(4)]
    odd = BaseEstimate([0.4, 0.3, 0.2], 0.2)
    roll = combine_bases(good + [odd])
    assert _close(roll.rgb, [0.2, 0.1, 0.05], tol=1e-6)
    assert 0.9 < roll.confidence < 1.0
