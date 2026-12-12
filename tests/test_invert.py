import numpy as np
import pytest

from negconv.core.invert import (
    PROFILES, RollStats, apply_luts, build_luts, compute_roll_stats, density,
    frame_samples, invert_float, positive_from_density,
)

C41, BW = PROFILES["c41"], PROFILES["bw"]


def test_density_of_base_is_zero():
    base = np.array([0.2, 0.1, 0.05], np.float32)
    assert np.allclose(density(base[None], base), 0, atol=1e-6)
    assert np.allclose(density(base[None] / 10, base), 1, atol=1e-5)


def test_positive_is_monotonic_and_spans_range():
    stats = RollStats(lo=[0.1], hi=[1.3])
    d = np.linspace(0, 1.5, 200, dtype=np.float32)[:, None]
    v = positive_from_density(d, stats, C41)[:, 0]
    assert np.all(np.diff(v) >= 0)
    assert v[0] == 0 and v[-1] == 1  # bajo lo -> negro, sobre hi -> blanco
    assert positive_from_density(np.float32([[0.1]]), stats, C41)[0, 0] == 0
    assert positive_from_density(np.float32([[1.3]]), stats, C41)[0, 0] == pytest.approx(1)


def test_roll_normalization_neutralizes_gray_scale():
    # Escala de grises con gamma y offset distintos por capa (como un C-41 real).
    base = np.array([0.18, 0.08, 0.06], np.float32)
    loge = np.linspace(0, 2.0, 500, dtype=np.float32)[:, None]
    dens = 0.1 + loge * np.array([0.55, 0.65, 0.75], np.float32) + np.array([0.02, 0.05, 0.08], np.float32)
    lin = (base * 10 ** (-dens))[None]  # (1, 500, 3)
    stats = compute_roll_stats([frame_samples(np.repeat(lin, 10, 0), base, C41)], C41)
    out = invert_float(lin, base, stats, C41)[0]
    mid = out[50:450]
    assert np.abs(mid - mid.mean(axis=1, keepdims=True)).max() < 0.01  # gris neutro


def test_stats_ignore_leaks_and_unexposed_film():
    base = np.array([0.2, 0.1, 0.05], np.float32)
    img = np.empty((100, 100, 3), np.float32)
    img[:] = base * 10 ** -0.5
    img[40:60, 40:60] = base * 2  # luz directa dentro de la zona central
    img[20:40, 40:60] = base  # film sin exponer dentro de la zona central
    s = frame_samples(img, base, C41)
    assert np.allclose(s, 0.5, atol=1e-4)


def test_lut_matches_float_path():
    rng = np.random.default_rng(0)
    base = [0.2, 0.09, 0.06]
    stats = RollStats(lo=[0.05, 0.08, 0.1], hi=[1.1, 1.3, 1.4])
    rgb16 = rng.integers(0, 65536, (64, 64, 3), dtype=np.uint16)
    for gain in (1.0, 1.25):
        lut_out = apply_luts(rgb16, build_luts(base, stats, C41, gain=gain), mono=False)
        ref = invert_float(rgb16.astype(np.float32) / 65535 * gain, base, stats, C41)
        assert np.abs(lut_out.astype(np.float32) / 65535 - ref).max() < 2e-4


def test_mono_has_one_channel():
    base = [0.2, 0.15, 0.25]
    stats = RollStats(lo=[0.05], hi=[1.5])
    rgb16 = np.full((8, 8, 3), 4000, np.uint16)
    out = apply_luts(rgb16, build_luts(base, stats, BW), mono=True)
    assert out.shape == (8, 8) and out.dtype == np.uint16
    assert invert_float(rgb16.astype(np.float32) / 65535, base, stats, BW).shape == (8, 8, 1)


def test_stats_roundtrip():
    s = RollStats(lo=[0.1, 0.2, 0.3], hi=[1, 1.1, 1.2])
    assert RollStats.from_dict(s.to_dict()) == s
