"""Lectura de datos PTP de la prueba de conexión (tools/camera_probe/ptp.py), sin cámara."""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "camera_probe"))
import ptp  # noqa: E402


def _s(text):
    raw = (text + "\x00").encode("utf-16-le")
    return struct.pack("<B", len(raw) // 2) + raw


def _a(fmt, values):
    return struct.pack("<I", len(values)) + b"".join(struct.pack(fmt, v) for v in values)


def test_device_info():
    data = (struct.pack("<HIH", 100, 0x0A, 100) + _s("microsoft.com: 1.0") + struct.pack("<H", 0)
            + _a("<H", [0x1001, 0x90C0, 0x9201]) + _a("<H", [0x4002]) + _a("<H", [0x500F, 0xD1A3])
            + _a("<H", [0x3801]) + _a("<H", [0x3000]) + _s("Nikon Corporation") + _s("D3400") + _s("V1.13")
            + _s("000123"))
    info = ptp.parse_device_info(data)
    assert info.model == "D3400" and info.vendor_ext == 0x0A and info.serial == "000123"
    assert ptp.NIKON_CAPTURE_SDRAM in info.operations and ptp.ISO in info.properties


def test_prop_desc_enum_and_range():
    enum = struct.pack("<HHB", ptp.ISO, 4, 1) + struct.pack("<HH", 100, 200) + b"\x02" + struct.pack("<4H", 3, 100, 200, 400)
    d = ptp.parse_prop_desc(enum)
    assert d.writable and d.current == 200 and d.form == "enum" and d.values == [100, 200, 400]
    rng = struct.pack("<HHB", 0x5010, 3, 0) + struct.pack("<hh", 0, -3) + b"\x01" + struct.pack("<hhh", -5, 5, 1)
    d = ptp.parse_prop_desc(rng)
    assert not d.writable and d.current == -3 and d.values == [-5, 5, 1]
    assert ptp.pack_value(4, 400) == struct.pack("<H", 400)


def test_object_info_and_liveview():
    oi = (struct.pack("<IHHI", 0x10001, 0x3000, 0, 25_000_000) + struct.pack("<HIII", 0, 0, 0, 0)
          + struct.pack("<IIIIHII", 6016, 4016, 0, 0, 0, 0, 0) + _s("DSC_0001.NEF"))
    o = ptp.parse_object_info(oi)
    assert o.filename == "DSC_0001.NEF" and o.size == 25_000_000 and o.width == 6016
    jpeg, header = ptp.liveview_jpeg(b"\x00" * 384 + b"\xff\xd8\xff\xe0abc\xff\xd9" + b"\x00" * 7)
    assert header == 384 and jpeg.startswith(b"\xff\xd8") and jpeg.endswith(b"\xff\xd9")
    assert ptp.liveview_jpeg(b"nada") is None
