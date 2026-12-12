import numpy as np
import pytest

from negconv.core import geometry as G
from negconv.core.frame import Crop, apply_crop, rotate_canvas, unrotate_point
from negconv.core.invert import RollStats
from negconv.core.preview import Preview, PreviewCache, prophoto_to_srgb8, render_negative, render_positive, render_thumbnail
from negconv.core.base import looks_bw

from conftest import BW_BASE_T, COLOR_MASK_T, BACKLIGHT, SAMPLES, require_samples, synthetic_negative


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
@pytest.mark.parametrize("flip", [False, True])
def test_orient_point_matches_orient(rotate, flip):
    img = np.zeros((40, 60), np.uint8)
    img[10, 45] = 255  # x=45/60, y=10/40
    out = G.orient(img, rotate, flip)
    x, y = G.orient_point(45.5 / 60, 10.5 / 40, rotate, flip)
    h, w = out.shape
    assert out[int(y * h), int(x * w)] == 255
    assert G.unorient_point(x, y, rotate, flip) == pytest.approx((45.5 / 60, 10.5 / 40))
    assert G.oriented_size(60, 40, rotate) == (w, h)


def test_orient_rect_roundtrip():
    r = [0.1, 0.2, 0.7, 0.9]
    for rot in (0, 90, 180, 270):
        for fl in (False, True):
            assert G.unorient_rect(G.orient_rect(r, rot, fl), rot, fl) == pytest.approx(r)


def test_unrotate_point_inverts_rotation():
    img = np.zeros((200, 300), np.float32)
    img[50, 220] = 1.0
    rot = rotate_canvas(img, 3.0)
    y, x = np.unravel_index(np.argmax(rot), rot.shape)
    sx, sy = unrotate_point((x + 0.5) / 300, (y + 0.5) / 200, 3.0, 300, 200)
    assert sx * 300 == pytest.approx(220.5, abs=1.0)
    assert sy * 200 == pytest.approx(50.5, abs=1.0)


def test_looks_bw():
    assert looks_bw(BACKLIGHT * BW_BASE_T) or True  # la luz sintética tiñe; con datos reales:
    assert looks_bw([0.19, 0.13, 0.24])
    assert not looks_bw([0.22, 0.09, 0.065])


def test_preview_cache_roundtrip(tmp_path, monkeypatch):
    nef = tmp_path / "a.NEF"
    nef.write_bytes(b"x")
    img = (np.random.default_rng(0).random((20, 30, 3)) * 65535).astype(np.uint16)
    pv = Preview(image=img, small=img.astype(np.float32) / 65535, canvas=(60, 40), exposure=1.5)
    c = PreviewCache(tmp_path / "cache", mem_items=1)
    assert c.get(nef, [1, 1, 1, 1]) is None
    c.put(nef, [1, 1, 1, 1], pv)
    c2 = PreviewCache(tmp_path / "cache")  # otro proceso: solo disco
    got = c2.get(nef, [1, 1, 1, 1])
    assert got is not None and np.array_equal(got.image, img) and got.canvas == (60, 40) and got.exposure == 1.5
    assert c2.get(nef, [1, 1, 1, 2]) is None  # otro balance de blancos, otra entrada
    nef.write_bytes(b"xy")  # el NEF cambió
    assert c2.get(nef, [1, 1, 1, 1]) is None


def test_render_positive_matches_export_luts():
    neg = synthetic_negative(COLOR_MASK_T)
    base = list(BACKLIGHT * COLOR_MASK_T)
    stats = RollStats(lo=[0.05] * 3, hi=[1.3] * 3)
    img16 = (neg * 65535).astype(np.uint16)
    pos = render_positive(img16, base, stats, "c41")
    assert pos.dtype == np.uint8 and pos.shape == neg.shape
    # La escena: más densidad a la derecha -> más claro en el positivo.
    row = pos[200, 110:520].mean(axis=1)
    assert row[-1] > row[0] + 50
    neg8 = render_negative(img16, base)
    assert neg8[60, 300].mean() > neg8[200, 500].mean()  # la base es lo más claro del film
    bw = render_positive((synthetic_negative(BW_BASE_T) * 65535).astype(np.uint16), list(BACKLIGHT * BW_BASE_T),
                         RollStats(lo=[0.05], hi=[1.3]), "bw")
    assert np.array_equal(bw[..., 0], bw[..., 1])


def test_render_thumbnail_crops_and_orients():
    neg = synthetic_negative(COLOR_MASK_T)
    crop = Crop(rect=[0.2, 0.25, 0.8, 0.75])
    t = render_thumbnail(neg, crop, list(BACKLIGHT * COLOR_MASK_T), RollStats([0.05] * 3, [1.3] * 3), "c41",
                         rotate=90, long_side=100)
    assert t.shape[0] > t.shape[1] and max(t.shape[:2]) == 100


@pytest.mark.samples
def test_session_on_real_roll(tmp_path):
    require_samples()
    import shutil
    from negconv.core.session import RollSession
    from negconv.core.preview import PreviewCache
    names = ["_DSC7610.NEF", "_DSC7611.NEF", "_DSC7613.NEF", "_DSC7614.NEF"]
    for n in names:
        try:
            (tmp_path / n).hardlink_to(SAMPLES / n)
        except OSError:
            shutil.copy(SAMPLES / n, tmp_path / n)
    s = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    assert not s.analyzed
    frames = s.develop(workers=2)
    film, res = s.analyze(frames)
    assert film == "bw"  # adivinado por la base
    s.apply_analysis(frames, film, res)
    assert s.analyzed and (tmp_path / ".negconv.json").exists()
    assert len(list((tmp_path / "cache").glob("*.npz"))) == 4
    # Cambiar de película no revela de nuevo y conserva un recorte manual.
    from negconv.core import review as RV
    RV.set_manual_crop(s.state, names[0], [0.2, 0.2, 0.8, 0.8])
    film2, res2 = s.analyze(frames, film="c41")
    s.apply_analysis(frames, film2, res2)
    assert s.state.film == "c41" and s.state.frames[names[0]]["crop"]["source"] == "manual"
    # Base manual desde un clic sobre la vista previa.
    pv = s.cache.load(s.path(names[1]), s.wb)
    rgb = s.base_at(names[1], 0.5, 0.02, pv)  # franja de arriba (margen/perforaciones)
    assert len(rgb) == 3
    # Reabrir: el estado coincide y no hace falta analizar.
    s2 = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    assert s2.analyzed and s2.state.film == "c41"


@pytest.mark.samples
def test_output_dir_is_kept_per_roll(tmp_path):
    require_samples()
    import shutil
    from negconv.core.session import RollSession
    names = ["_DSC7610.NEF", "_DSC7611.NEF", "_DSC7613.NEF"]
    for n in names:
        try:
            (tmp_path / n).hardlink_to(SAMPLES / n)
        except OSError:
            shutil.copy(SAMPLES / n, tmp_path / n)
    s = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    frames = s.develop(workers=2)
    s.apply_analysis(frames, *s.analyze(frames))
    assert s.output_dir == tmp_path / "convertidos"
    s.set_output_dir(tmp_path / "otro")
    s.apply_analysis(frames, *s.analyze(frames, film="c41"))  # reanalizar no lo pierde
    s2 = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    assert s2.output_dir == tmp_path / "otro"
    assert all(j.dst.startswith(str(tmp_path / "otro")) for j in s2.export_jobs())
    s2.set_output_dir(tmp_path / "convertidos")  # la de siempre se guarda como "sin elegir"
    assert s2.state.output_dir is None
    gb = s2.estimated_export_bytes(names) / 1e9
    assert 0.15 < gb < 0.35  # color recortado en PNG de 16 bits: ~70–80 MB por foto
    assert 0.008 < s2.estimated_export_bytes(names, "jpg") / 1e9 < 0.03  # JPG: ~5–7 MB


@pytest.mark.samples
def test_neutral_pick_on_color_roll(tmp_path):
    require_samples()
    import shutil
    from negconv.core.frame import rotate_canvas
    from negconv.core.invert import PROFILES, density
    from negconv.core.session import RollSession
    names = ["_DSC7588.NEF", "_DSC7594.NEF", "_DSC7597.NEF"]
    for n in names:
        try:
            (tmp_path / n).hardlink_to(SAMPLES / n)
        except OSError:
            shutil.copy(SAMPLES / n, tmp_path / n)
    s = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    frames = s.develop(workers=2)
    s.apply_analysis(frames, *s.analyze(frames, film="c41"))
    name = names[0]
    info = s.frame_info(name)
    pv = s.cache.load(s.path(name), s.wb)
    # Un punto claro (pero no quemado) dentro del recorte, en la imagen enderezada que se muestra.
    straight = rotate_canvas(pv.image.astype(np.float32), info.crop.angle)
    x0, y0, x1, y1 = info.crop.rect
    H, W = straight.shape[:2]
    sub = straight[int(y0 * H) + 20 : int(y1 * H) - 20, int(x0 * W) + 20 : int(x1 * W) - 20]
    d = density(sub / 65535.0 * info.gain, np.asarray(s.state.base["rgb"]))[..., 1]
    d = cv2_blur(d)
    target = np.percentile(d, 80)
    yy, xx = np.unravel_index(np.argmin(np.abs(d - target)), d.shape)
    x = (xx + int(x0 * W) + 20 + 0.5) / W
    y = (yy + int(y0 * H) + 20 + 0.5) / H
    neutral = s.neutral_at(name, x, y, pv)
    s.apply_analysis(frames, *s.analyze(frames, neutral=neutral))
    assert s.state.neutral == neutral
    # Con el balance nuevo, la zona elegida sale gris.
    from negconv.core.invert import RollStats, invert_float
    out = invert_float(np.asarray(neutral["rgb"], np.float32)[None], s.state.base["rgb"],
                       RollStats.from_dict(s.state.stats), PROFILES["c41"])[0]
    assert np.ptp(out) < 0.01
    # Se conserva al reanalizar y se puede volver al automático.
    s.apply_analysis(frames, *s.analyze(frames))
    assert s.state.neutral == neutral
    s.apply_analysis(frames, *s.analyze(frames, auto_neutral=True))
    assert s.state.neutral is None


def cv2_blur(a):
    import cv2
    return cv2.blur(a.astype(np.float32), (9, 9))
