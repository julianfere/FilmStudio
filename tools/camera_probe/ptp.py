"""PTP (ISO 15740) y extensiones de Nikon: códigos y lectura de los datos que devuelve la cámara.

Sin dependencias: lo usan todas las opciones de conexión que hablen PTP crudo.
Códigos de Nikon tomados de la documentación pública de PTP/libgphoto2 (solo números).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

# Operaciones
GET_DEVICE_INFO = 0x1001
GET_STORAGE_IDS = 0x1004
GET_OBJECT_HANDLES = 0x1007
GET_OBJECT_INFO = 0x1008
GET_OBJECT = 0x1009
DELETE_OBJECT = 0x100B
INITIATE_CAPTURE = 0x100E
GET_DEVICE_PROP_DESC = 0x1014
GET_DEVICE_PROP_VALUE = 0x1015
SET_DEVICE_PROP_VALUE = 0x1016
NIKON_CAPTURE_SDRAM = 0x90C0  # InitiateCaptureRecInSdram (param 0xFFFFFFFF: sin AF)
NIKON_GET_VENDOR_PROP_CODES = 0x90CA
NIKON_CHECK_EVENT = 0x90C7
NIKON_DEVICE_READY = 0x90C8
NIKON_START_LIVEVIEW = 0x9201
NIKON_END_LIVEVIEW = 0x9202
NIKON_GET_LIVEVIEW_IMAGE = 0x9203
NIKON_CAPTURE_MEDIA = 0x9207  # InitiateCaptureRecInMedia
NIKON_SDRAM_HANDLE = 0xFFFF0001  # objeto de la toma en la memoria de la cámara

OP_NAMES = {
    GET_DEVICE_INFO: "GetDeviceInfo", GET_STORAGE_IDS: "GetStorageIDs", GET_OBJECT_HANDLES: "GetObjectHandles",
    GET_OBJECT_INFO: "GetObjectInfo", GET_OBJECT: "GetObject", DELETE_OBJECT: "DeleteObject",
    INITIATE_CAPTURE: "InitiateCapture", GET_DEVICE_PROP_DESC: "GetDevicePropDesc",
    GET_DEVICE_PROP_VALUE: "GetDevicePropValue", SET_DEVICE_PROP_VALUE: "SetDevicePropValue",
    NIKON_CAPTURE_SDRAM: "Nikon InitiateCaptureRecInSdram", NIKON_CHECK_EVENT: "Nikon CheckEvent",
    NIKON_DEVICE_READY: "Nikon DeviceReady", NIKON_GET_VENDOR_PROP_CODES: "Nikon GetVendorPropCodes", NIKON_START_LIVEVIEW: "Nikon StartLiveView",
    NIKON_END_LIVEVIEW: "Nikon EndLiveView", NIKON_GET_LIVEVIEW_IMAGE: "Nikon GetLiveViewImage",
    NIKON_CAPTURE_MEDIA: "Nikon InitiateCaptureRecInMedia",
}

# Eventos
EVENTS = {0x4002: "ObjectAdded", 0x4006: "DevicePropChanged", 0x400D: "CaptureComplete",
          0xC101: "Nikon ObjectAddedInSdram", 0xC102: "Nikon CaptureCompleteRecInSdram"}
OBJECT_ADDED = (0x4002, 0xC101)
CAPTURE_DONE = (0x400D, 0xC102)


def parse_events(data: bytes) -> list[tuple[int, int]]:
    """Respuesta de Nikon CheckEvent: cantidad (u16) y pares (código u16, parámetro u32)."""
    r = Reader(data)
    return [(r.take("<H"), r.take("<I")) for _ in range(r.take("<H"))] if len(data) >= 2 else []


# Respuestas
OK = 0x2001
RESPONSES = {
    0x2001: "OK", 0x2002: "GeneralError", 0x2003: "SessionNotOpen", 0x2005: "OperationNotSupported",
    0x2006: "ParameterNotSupported", 0x2009: "InvalidObjectHandle", 0x200A: "DevicePropNotSupported",
    0x200C: "StoreFull", 0x200F: "AccessDenied", 0x2013: "StoreNotAvailable", 0x2019: "DeviceBusy",
    0x201B: "InvalidDevicePropFormat", 0x201C: "InvalidDevicePropValue", 0x201D: "InvalidParameter",
    0xA001: "Nikon HardwareError", 0xA002: "Nikon OutOfFocus", 0xA004: "Nikon InvalidStatus",
    0xA00B: "Nikon NotLiveView", 0xA00C: "Nikon MfDriveStepEnd",
}
BUSY = 0x2019

# Propiedades
PROPS = {
    0x5001: "Batería", 0x5003: "Tamaño de imagen", 0x5004: "Calidad (compresión)", 0x5005: "Balance de blancos",
    0x5007: "Diafragma (f×100)", 0x5008: "Distancia focal", 0x500A: "Modo de enfoque", 0x500C: "Flash",
    0x500D: "Tiempo (1/10000 s)", 0x500E: "Modo de exposición (dial)", 0x500F: "ISO",
    0x5010: "Compensación de exposición", 0x5011: "Fecha y hora", 0x5013: "Modo de disparo",
    0xD100: "Nikon tiempo", 0xD10B: "Nikon destino de la toma (0 tarjeta, 1 PC)", 0xD1A2: "Nikon estado del Live View",
    0xD1A3: "Nikon zoom del Live View", 0xD1A4: "Nikon motivo que impide el Live View",
}
ISO = 0x500F
EXPOSURE_TIME = 0x500D
RECORDING_MEDIA = 0xD10B
LIVEVIEW_ZOOM = 0xD1A3
LIVEVIEW_PROHIBIT = 0xD1A4

# Tipos de dato
_SCALARS = {1: "<b", 2: "<B", 3: "<h", 4: "<H", 5: "<i", 6: "<I", 7: "<q", 8: "<Q"}
STRING = 0xFFFF


def response_name(code: int) -> str:
    return f"0x{code:04X} {RESPONSES.get(code, '?')}"


class Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos

    def take(self, fmt: str):
        v = struct.unpack_from(fmt, self.data, self.pos)[0]
        self.pos += struct.calcsize(fmt)
        return v

    def string(self) -> str:
        n = self.take("<B")
        if n == 0:
            return ""
        raw = self.data[self.pos:self.pos + 2 * n]
        self.pos += 2 * n
        return raw.decode("utf-16-le").rstrip("\x00")

    def array(self, fmt: str) -> list:
        return [self.take(fmt) for _ in range(self.take("<I"))]

    def value(self, dtype: int):
        if dtype == STRING:
            return self.string()
        if dtype & 0x4000:
            return self.array(_SCALARS[dtype & 0xFF])
        return self.take(_SCALARS[dtype])


@dataclass
class DeviceInfo:
    vendor_ext: int
    vendor_desc: str
    operations: list[int]
    events: list[int]
    properties: list[int]
    capture_formats: list[int]
    image_formats: list[int]
    manufacturer: str
    model: str
    version: str
    serial: str


def parse_device_info(data: bytes) -> DeviceInfo:
    r = Reader(data)
    r.take("<H")  # StandardVersion
    vendor = r.take("<I")
    r.take("<H")  # VendorExtensionVersion
    desc = r.string()
    r.take("<H")  # FunctionalMode
    ops, events, props = r.array("<H"), r.array("<H"), r.array("<H")
    cap, img = r.array("<H"), r.array("<H")
    return DeviceInfo(vendor, desc, ops, events, props, cap, img, r.string(), r.string(), r.string(), r.string())


@dataclass
class PropDesc:
    code: int
    dtype: int
    writable: bool
    default: object
    current: object
    form: str = "none"  # "none" | "range" | "enum"
    values: list = field(default_factory=list)  # enum: valores; range: [min, max, paso]

    @property
    def name(self) -> str:
        return PROPS.get(self.code, f"0x{self.code:04X}")


def parse_prop_desc(data: bytes) -> PropDesc:
    r = Reader(data)
    code, dtype, getset = r.take("<H"), r.take("<H"), r.take("<B")
    default, current = r.value(dtype), r.value(dtype)
    flag = r.take("<B") if r.pos < len(data) else 0
    if flag == 1:
        return PropDesc(code, dtype, getset == 1, default, current, "range", [r.value(dtype) for _ in range(3)])
    if flag == 2:
        return PropDesc(code, dtype, getset == 1, default, current, "enum",
                        [r.value(dtype) for _ in range(r.take("<H"))])
    return PropDesc(code, dtype, getset == 1, default, current)


def pack_value(dtype: int, value) -> bytes:
    if dtype == STRING:
        s = (str(value) + "\x00").encode("utf-16-le")
        return struct.pack("<B", len(s) // 2) + s
    return struct.pack(_SCALARS[dtype], value)


@dataclass
class ObjectInfo:
    storage: int
    format: int
    size: int
    width: int
    height: int
    filename: str


def parse_object_info(data: bytes) -> ObjectInfo:
    r = Reader(data)
    storage, fmt = r.take("<I"), r.take("<H")
    r.take("<H")
    size = r.take("<I")
    r.take("<H"), r.take("<I"), r.take("<I"), r.take("<I")  # miniatura
    w, h = r.take("<I"), r.take("<I")
    r.take("<I"), r.take("<I"), r.take("<H"), r.take("<I"), r.take("<I")
    return ObjectInfo(storage, fmt, size, w, h, r.string())


def liveview_jpeg(data: bytes) -> tuple[bytes, int] | None:
    """JPEG dentro de la respuesta de GetLiveViewImage: el encabezado de Nikon cambia de tamaño según el
    modelo, así que se busca el inicio del JPEG. Devuelve (jpeg, tamaño del encabezado)."""
    i = data.find(b"\xff\xd8\xff")
    if i < 0:
        return None
    j = data.rfind(b"\xff\xd9")
    return data[i:j + 2 if j > i else len(data)], i
