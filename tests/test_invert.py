import numpy as np
import pytest

from negconv.core.invert import (
    PROFILES, RollStats, apply_luts, build_luts, compute_roll_stats, density,
    NEUTRAL_LIGHT, SOFT_CLIP, TOE, NeutralError, apply_neutral, frame_samples, invert_float, paper,
    positive_from_density, stats_current,
)

C41, BW = PROFILES["c41"], PROFILES["bw"]


def test_density_of_base_is_zero():
    base = np.array([0.2, 0.1, 0.05], np.float32)
    assert np.allclose(density(base[None], base), 0, atol=1e-6)
    assert np.allclose(density(base[None] / 10, base), 1, atol=1e-5)


def test_positive_is_monotonic_with_soft_ends():
    stats = RollStats(lo=[0.1], hi=[1.3])
    d = np.linspace(-0.2, 1.8, 400, dtype=np.float32)[:, None]
    v = positive_from_density(d, stats, C41)[:, 0]
    assert np.all(np.diff(v) > 0)  # sin cortes: más allá del negro y del blanco sigue habiendo tono
    assert 0 < v[0] < 0.03 and 0.98 < v[-1] < 1
    black = positive_from_density(np.float32([[0.1]]), stats, C41)[0, 0]
    white = positive_from_density(np.float32([[1.3]]), stats, C41)[0, 0]
    assert 0.02 < black < 0.06  # el negro del rollo, apenas sobre 0
    assert 0.94 < white < 0.97  # el blanco del rollo, con lugar para las luces de más


def test_paper_is_smooth_and_leaves_midtones():
    x = np.linspace(-0.05, 30, 200001)
    y = paper(x)
    assert np.all(np.diff(y) > 0) and y.min() > 0 and y.max() < 1
    mid = (x > TOE) & (x < SOFT_CLIP)
    assert np.allclose(y[mid], x[mid])
    slope = np.diff(y) / np.diff(x)
    assert np.abs(np.diff(slope)).max() < 0.05  # sin saltos de pendiente en el pie ni en el hombro


def test_balance_anchors_blacks_and_whites_not_scene_color():
    # Rollo gris con gamma distinta por capa, más mucho "pasto" (verde) en los medios tonos.
    rng = np.random.default_rng(1)
    gamma, off = np.array([0.55, 0.65, 0.75]), np.array([0.02, 0.05, 0.08])
    loge = rng.uniform(0, 2.0, 20000)[:, None]
    gray = off + loge * gamma
    grass = off + rng.uniform(0.6, 1.4, 20000)[:, None] * gamma + np.array([0.08, -0.06, 0.08])
    stats = compute_roll_stats([np.vstack([gray, grass]).astype(np.float32)], C41)
    t = (gray[:, None] - np.array(stats.lo)) / (np.array(stats.hi) - np.array(stats.lo))
    t = t[:, 0]
    assert np.abs(t - t.mean(axis=1, keepdims=True)).max() < 0.02  # los grises quedan grises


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


def test_old_stats_are_not_current():
    assert not stats_current({"lo": [0.1], "hi": [1.2]})  # guardadas con el método anterior
    assert stats_current(RollStats([0.1], [1.2]).to_dict())
    assert not stats_current(None)


def _t(rgb, base, stats):
    d = density(np.asarray(rgb, np.float64)[None], np.asarray(base, np.float64))[0]
    return (d - np.array(stats.lo)) / (np.array(stats.hi) - np.array(stats.lo))


@pytest.mark.parametrize("level", [0.15, 0.7])  # gris oscuro (sombras) y claro (luces)
def test_neutral_pick_makes_that_patch_gray(level):
    base = np.array([0.2, 0.09, 0.06])
    stats = RollStats(lo=[0.03, 0.05, 0.02], hi=[0.9, 1.05, 0.85])
    d_g = stats.lo[1] + level * (stats.hi[1] - stats.lo[1])
    pick = base * 10 ** -np.array([d_g * 0.9, d_g, d_g * 1.1])  # un gris con dominante
    new = apply_neutral(stats, base, pick, C41)
    t = _t(pick, base, new)
    assert np.ptp(t) < 1e-6 and t[1] == pytest.approx(level)  # queda gris; verde no cambia
    assert new.lo[1] == stats.lo[1] and new.hi[1] == stats.hi[1]
    if level >= NEUTRAL_LIGHT:
        assert new.lo == stats.lo  # balance de luces: los negros quedan anclados
    else:
        assert new.hi == stats.hi  # balance de sombras: los blancos quedan anclados


def test_neutral_pick_rejects_black_and_ignores_mono():
    base = [0.2, 0.09, 0.06]
    stats = RollStats(lo=[0.03, 0.05, 0.02], hi=[0.9, 1.05, 0.85])
    with pytest.raises(NeutralError):
        apply_neutral(stats, base, base, C41)  # film sin exponer = negro
    mono = RollStats(lo=[0.05], hi=[1.5])
    assert apply_neutral(mono, base, [0.01, 0.01, 0.01], BW) is mono
