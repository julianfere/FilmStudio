import numpy as np
import pytest

from negconv.core.edit import Edit, apply_edit
from negconv.core.invert import PROPHOTO_Y, Print


def _gray_ramp(h=64, w=256) -> np.ndarray:
    x = np.linspace(0.01, 1.0, w, dtype=np.float32) ** 1.8
    lin = np.repeat(np.repeat(x[None, :, None], h, 0), 3, 2)
    lin[h // 2 :, : w // 2] *= 0.3  # un borde, para los filtros que miran vecinos
    return np.round(np.power(lin, 1 / 1.8) * 65535).astype(np.uint16)


def test_empty_edit_is_free_and_roundtrips():
    img = _gray_ramp()
    assert apply_edit(img, Edit(), 0.5) is img
    e = Edit(exposure=0.5, contrast=0.3, split_shadow=0.2, print=Print(**{**Edit().print.__dict__, "grade": 0.2}))
    d = e.to_dict()
    assert d == {"exposure": 0.5, "contrast": 0.3, "split_shadow": 0.2, "print": {"grade": 0.2}}  # solo lo cambiado
    assert Edit.from_dict(d) == e
    assert Edit().to_dict() == {} and Edit().empty


@pytest.mark.parametrize("kw", [
    {"contrast": 0.8}, {"contrast": -0.8}, {"highlights": -1, "shadows": 1}, {"local_contrast": 1},
    {"local_contrast": -1}, {"sharpen": 1}, {"denoise": 1}, {"saturation": 1}, {"vibrance": 1}, {"denoise_color": 1},
])
def test_luminance_modules_keep_grays_gray(kw):
    out = apply_edit(_gray_ramp(), Edit(**kw), 1.0).astype(int)
    assert np.abs(out[..., 0] - out[..., 1]).max() <= 2 and np.abs(out[..., 2] - out[..., 1]).max() <= 2


def test_contrast_steepens_around_mid_gray_and_never_clips():
    img = _gray_ramp(8)
    up = apply_edit(img, Edit(contrast=1), 1.0)[0, :, 1].astype(int)
    base = img[0, :, 1].astype(int)
    assert np.all(np.diff(up) >= 0) and up.max() < 65535  # monótona, el blanco entra con el hombro
    assert up[10] < base[10] and up[-40] > base[-40]  # sombras más oscuras, luces más claras


def test_saturation_minus_one_is_black_and_white():
    rng = np.random.default_rng(0)
    img = rng.integers(5000, 60000, (32, 32, 3), dtype=np.uint16)
    out = apply_edit(img, Edit(saturation=-1), 1.0).astype(int)
    assert np.abs(out - out.mean(axis=-1, keepdims=True)).max() <= 2


def test_split_toning_tints_only_its_zone():
    img = _gray_ramp(8)
    out = apply_edit(img, Edit(split_highlight=1, split_highlight_hue=40), 1.0).astype(int)
    lights, darks = out[0, -20:], out[0, 5:20]
    assert (lights[:, 0] - lights[:, 2]).min() > 500  # luces más cálidas (rojo > azul)
    assert np.abs(darks[:, 0] - darks[:, 2]).max() < 300  # sombras casi sin tocar


def test_white_balance_gains_keep_luminance():
    for t, g in ((1, 0), (-1, 0.5), (0.3, -1)):
        gains = np.array(Edit(temperature=t, tint=g).wb_gains())
        assert float(gains @ PROPHOTO_Y) == pytest.approx(1.0)
    warm = Edit(temperature=1).wb_gains()
    assert warm[0] > 1 > warm[2]


def test_mono_image_edits():
    img = _gray_ramp(16)[..., 1]
    out = apply_edit(img, Edit(contrast=0.5, saturation=1, sharpen=0.5), 1.0)
    assert out.shape == img.shape and out.dtype == np.uint16
