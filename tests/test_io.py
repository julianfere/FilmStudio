import io
import struct

import numpy as np
import pytest
import tifffile
from PIL import ImageCms

from negconv.core.export import write_tiff
from negconv.core.geometry import orient
from negconv.core.icc import gray_icc, prophoto_icc
from negconv.core.metadata import CameraMeta, build_xmp
from negconv.core.state import RollState, load_state, save_state

META = CameraMeta("NIKON CORPORATION", "NIKON D3400", "2026:12:05 14:25:50", 1 / 400, 0, 100)


@pytest.mark.parametrize("make", [prophoto_icc, gray_icc])
def test_icc_profiles_are_valid(make):
    data = make()
    assert struct.unpack(">I", data[:4])[0] == len(data)
    assert data[36:40] == b"acsp"
    prof = ImageCms.ImageCmsProfile(io.BytesIO(data))
    assert "negconv" in ImageCms.getProfileDescription(prof)


def test_prophoto_to_srgb_white_is_white():
    from PIL import Image

    src = ImageCms.ImageCmsProfile(io.BytesIO(prophoto_icc()))
    t = ImageCms.buildTransform(src, ImageCms.createProfile("sRGB"), "RGB", "RGB")
    px = ImageCms.applyTransform(Image.new("RGB", (1, 1), (255, 255, 255)), t).getpixel((0, 0))
    assert min(px) >= 250


def test_orient():
    a = np.arange(6).reshape(2, 3)
    assert orient(a, 90).tolist() == [[3, 0], [4, 1], [5, 2]]
    assert orient(a, 0, flip=True).tolist() == [[2, 1, 0], [5, 4, 3]]
    assert orient(a, 180).tolist() == a[::-1, ::-1].tolist()
    assert orient(orient(a, 90), 270).tolist() == a.tolist()
    with pytest.raises(ValueError):
        orient(a, 45)


@pytest.mark.parametrize("shape", [(20, 30, 3), (20, 30, 1)])
def test_tiff_roundtrip(tmp_path, shape):
    img = np.random.default_rng(0).integers(0, 65536, shape, dtype=np.uint16)
    p = tmp_path / "out" / "x.tif"
    write_tiff(p, img, META)
    with tifffile.TiffFile(p) as tf:
        page = tf.pages[0]
        data = page.asarray()
        tags = page.tags
        assert data.dtype == np.uint16
        assert data.shape == (shape[:2] if shape[2] == 1 else shape)
        assert np.array_equal(data.reshape(shape), img)
        assert page.compression == 1
        icc = bytes(tags[34675].value)
        assert icc == (gray_icc() if shape[2] == 1 else prophoto_icc())
        assert tags["Make"].value == "NIKON CORPORATION"
        assert tags["Model"].value == "NIKON D3400"
        assert tags["DateTime"].value == "2026:12:05 14:25:50"
        xmp = bytes(tags[700].value).decode()
        assert "<exif:DateTimeOriginal>2026-12-05T14:25:50</exif:DateTimeOriginal>" in xmp
    assert not list(p.parent.glob("*.part"))


def test_tiff_without_metadata(tmp_path):
    p = tmp_path / "x.tif"
    write_tiff(p, np.zeros((4, 4, 3), np.uint16), None)
    with tifffile.TiffFile(p) as tf:
        assert 700 not in tf.pages[0].tags


def test_exposure_value_without_aperture():
    assert META.exposure_value == pytest.approx(100 / 400)
    assert CameraMeta(exposure_time=0.01, f_number=4, iso=100).exposure_value == pytest.approx(1 / 16)
    assert CameraMeta().exposure_value == 0


def test_xmp_escapes():
    x = build_xmp(CameraMeta(make="A&B"), "negconv").decode()
    assert "A&amp;B" in x and "DateTimeOriginal" not in x


def test_state_roundtrip(tmp_path):
    s = RollState(film="bw", wb=[2.2, 0.9, 1.1, 0.9], base={"rgb": [0.1, 0.2, 0.3]}, rotate=90, flip=True,
                  frames={"a.NEF": {"exposure_gain": 1.25}})
    save_state(tmp_path, s)
    assert load_state(tmp_path) == s
    assert load_state(tmp_path / "nope") is None
