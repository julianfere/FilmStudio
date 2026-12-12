import io
import struct

import numpy as np
import pytest
import cv2
from PIL import Image, ImageCms

from negconv.core.export import to_srgb8, write_image
from negconv.core.geometry import orient
from negconv.core.icc import gray_icc, gray_srgb_icc, prophoto_icc, srgb_icc
from negconv.core.metadata import CameraMeta, build_xmp
from negconv.core.state import RollState, load_state, save_state

META = CameraMeta("NIKON CORPORATION", "NIKON D3400", "2026:12:05 14:25:50", 1 / 400, 0, 100)


@pytest.mark.parametrize("make", [prophoto_icc, gray_icc, srgb_icc, gray_srgb_icc])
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
def test_png_roundtrip_16_bits(tmp_path, shape):
    img = np.random.default_rng(0).integers(0, 65536, shape, dtype=np.uint16)
    p = tmp_path / "out" / "x.png"
    write_image(p, img, META, "png")
    data = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
    assert data.dtype == np.uint16
    if shape[2] == 3:
        data = data[..., ::-1]
    assert np.array_equal(data.reshape(shape), img)  # sin pérdida
    with Image.open(p) as im:
        assert im.info["icc_profile"] == (gray_icc() if shape[2] == 1 else prophoto_icc())
        xmp = im.info["XML:com.adobe.xmp"]
    assert "<exif:DateTimeOriginal>2026-12-05T14:25:50</exif:DateTimeOriginal>" in xmp
    assert "<tiff:Model>NIKON D3400</tiff:Model>" in xmp
    assert not list(p.parent.glob("*.part"))


@pytest.mark.parametrize("shape", [(64, 96, 3), (64, 96, 1)])
def test_jpg_is_srgb_8_bits(tmp_path, shape):
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]]
    ramp = np.stack([xx / shape[1], yy / shape[0], 1 - xx / shape[1]], axis=-1)[..., : shape[2]]
    img = (ramp * 60000 + 2000).astype(np.uint16)  # degradé suave, como una foto (no ruido)
    img[:32] = 65535  # blanco (el decodificador interpola el color con la fila vecina)
    p = tmp_path / "x.jpg"
    write_image(p, img, META, "jpg")
    with Image.open(p) as im:
        assert im.mode == ("L" if shape[2] == 1 else "RGB")
        assert im.info["icc_profile"] == (gray_srgb_icc() if shape[2] == 1 else srgb_icc())
        xmp = im.info.get("xmp") or im.getxmp()
        px = np.asarray(im)
    assert b"2026-12-05T14:25:50" in (xmp if isinstance(xmp, bytes) else str(xmp).encode())
    assert px[:16].min() >= 250  # el blanco de ProPhoto es blanco en sRGB
    ref = to_srgb8(img[..., 0] if shape[2] == 1 else img).astype(int)
    assert np.abs(px.astype(int) - ref.reshape(px.shape)).mean() < 2  # JPG 95: poca pérdida


def test_png_without_metadata(tmp_path):
    p = tmp_path / "x.png"
    write_image(p, np.zeros((4, 4, 3), np.uint16), None, "png")
    with Image.open(p) as im:
        assert "XML:com.adobe.xmp" not in im.info and "icc_profile" in im.info


def test_unknown_format_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        write_image(tmp_path / "x.tif", np.zeros((4, 4, 3), np.uint16), None, "tif")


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
