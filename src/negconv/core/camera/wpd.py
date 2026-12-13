"""Transporte WPD (Windows Portable Devices) con PTP directo: el driver que Windows ya usa para la cámara.

Detectar y abrir son WPD estándar; todo lo demás va como comandos PTP crudos a través de WPD
(comandos "MTP extendidos", con o sin datos). Probado con la D3400 en la fase 6
(docs/plan/fase-6-informe.md). Solo Windows; necesita comtypes.
Este módulo se importa recién al conectar: el resto de la app no depende de comtypes.
"""

from __future__ import annotations

import ctypes
import time
from pathlib import Path

import comtypes
import comtypes.client
from comtypes import GUID


try:  # generados de antes (en el .exe vienen empaquetados: ver packaging/negconv.spec)
    import comtypes.gen.PortableDeviceApiLib as port
    import comtypes.gen.PortableDeviceTypesLib as types
except ImportError:  # la primera vez: comtypes los genera desde las bibliotecas de tipos de Windows
    comtypes.client.GetModule("portabledeviceapi.dll")
    comtypes.client.GetModule("portabledevicetypes.dll")
    import comtypes.gen.PortableDeviceApiLib as port
    import comtypes.gen.PortableDeviceTypesLib as types

_COMMON = "{F0422A9C-5DC8-4440-B5BD-5DF28835658A}"
_MTP = "{4D545058-1A2E-4106-A357-771E0819FC56}"
_CLIENT = "{204D9F0C-2292-4080-9F42-40664E70F859}"
_STILL = "{4FCD6982-22A2-4B05-A48B-62D38BF27B32}"
_FUNC_STILL = "{613CA327-AB93-4900-B4FA-895BB5874B79}"


def key(fmtid: str, pid: int):
    k = port._tagpropertykey()
    k.fmtid = GUID(fmtid)
    k.pid = pid
    return k


CMD_CATEGORY, CMD_ID, CMD_HRESULT, CMD_TARGET = (key(_COMMON, p) for p in (1001, 1002, 1003, 1006))
CLIENT_NAME = key(_CLIENT, 2)
(OPCODE, OP_PARAMS, RESP_CODE, RESP_PARAMS, VENDOR_OPCODES, CONTEXT, TOTAL_SIZE, TO_READ, BYTES_READ, TO_WRITE,
 BYTES_WRITTEN, DATA, OPTIMAL) = (key(_MTP, p) for p in range(1001, 1014))
MTP_VENDOR_OPCODES, MTP_NO_DATA, MTP_READ, MTP_WRITE, MTP_READ_DATA, MTP_WRITE_DATA, MTP_END = range(11, 18)
STILL_CAPTURE = 2

_ole32 = ctypes.windll.ole32


def _values():
    return comtypes.client.CreateObject(types.PortableDeviceValues, clsctx=comtypes.CLSCTX_INPROC_SERVER,
                                        interface=port.IPortableDeviceValues)


def _collection():
    return comtypes.client.CreateObject(types.PortableDevicePropVariantCollection,
                                        clsctx=comtypes.CLSCTX_INPROC_SERVER,
                                        interface=port.IPortableDevicePropVariantCollection)


def _pv_u32(pv) -> int:
    """Valor VT_UI4 de un PROPVARIANT (el dato está a 8 bytes del comienzo)."""
    return ctypes.cast(ctypes.byref(pv), ctypes.POINTER(ctypes.c_uint32))[2]


def _items(coll) -> list:
    """PROPVARIANT de una colección (GetCount/GetAt reciben punteros que pone uno)."""
    n = ctypes.c_ulong(0)
    coll.GetCount(ctypes.byref(n))
    out = []
    for i in range(n.value):
        pv = port.tag_inner_PROPVARIANT()
        coll.GetAt(i, ctypes.byref(pv))
        out.append(pv)
    return out


def _pv_str(pv) -> str:
    return ctypes.cast(ctypes.byref(pv), ctypes.POINTER(ctypes.c_wchar_p))[1]


class WpdError(RuntimeError):
    pass


def list_devices() -> list[dict]:
    mgr = comtypes.client.CreateObject(port.PortableDeviceManager, clsctx=comtypes.CLSCTX_INPROC_SERVER,
                                       interface=port.IPortableDeviceManager)
    raw = mgr._IPortableDeviceManager__com_GetDevices
    n = ctypes.c_ulong(0)
    raw(None, ctypes.byref(n))
    ids = (ctypes.c_wchar_p * n.value)()
    if n.value:
        raw(ids, ctypes.byref(n))

    def text(fn, dev):
        ln = ctypes.c_ulong(0)
        try:
            fn(dev, None, ctypes.byref(ln))
            buf = ctypes.create_unicode_buffer(ln.value)
            fn(dev, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)), ctypes.byref(ln))
            return buf.value
        except comtypes.COMError:
            return ""

    return [{"id": d, "name": text(mgr._IPortableDeviceManager__com_GetDeviceFriendlyName, d),
             "manufacturer": text(mgr._IPortableDeviceManager__com_GetDeviceManufacturer, d),
             "description": text(mgr._IPortableDeviceManager__com_GetDeviceDescription, d)} for d in ids]


class WpdDevice:
    """Un dispositivo WPD abierto, con PTP directo."""

    def __init__(self, device_id: str):
        self.id = device_id
        self.dev = comtypes.client.CreateObject(port.PortableDevice, clsctx=comtypes.CLSCTX_INPROC_SERVER,
                                                interface=port.IPortableDevice)
        info = _values()
        info.SetStringValue(CLIENT_NAME, "Negconv")
        self.dev.Open(device_id, info)

    def close(self) -> None:
        try:
            self.dev.Close()
        except comtypes.COMError:
            pass

    def _send(self, cmd_pid: int, category: str = _MTP, **set_values):
        p = _values()
        p.SetGuidValue(CMD_CATEGORY, GUID(category))
        p.SetUnsignedIntegerValue(CMD_ID, cmd_pid)
        for setter, k, v in set_values.get("extra", []):
            getattr(p, setter)(k, *v) if isinstance(v, tuple) else getattr(p, setter)(k, v)
        res = self.dev.SendCommand(0, p)
        hr = res.GetErrorValue(CMD_HRESULT)
        if hr != 0:
            hint = {0x80004001: "el driver no acepta comandos PTP directos (¿no es una cámara PTP/MTP?)",
                    0x80070005: "acceso denegado (¿otra app tiene la cámara abierta?)",
                    0x8007001F: "el dispositivo no responde (¿se desconectó o se apagó?)"}.get(hr & 0xFFFFFFFF, "")
            raise WpdError(f"WPD devolvió HRESULT 0x{hr & 0xFFFFFFFF:08X} (comando {cmd_pid})"
                           + (f": {hint}" if hint else ""))
        return res

    @staticmethod
    def _params(values: list[int]):
        coll, tmp = _collection(), _values()
        for v in values:
            tmp.SetUnsignedIntegerValue(OP_PARAMS, v & 0xFFFFFFFF)
            coll.Add(tmp.GetValue(OP_PARAMS))
        return coll

    @staticmethod
    def _response(res) -> tuple[int, list[int]]:
        code = res.GetUnsignedIntegerValue(RESP_CODE)
        try:
            coll = res.GetIPortableDevicePropVariantCollectionValue(RESP_PARAMS)
            params = [_pv_u32(pv) for pv in _items(coll)]
        except comtypes.COMError:
            params = []
        return code, params

    def vendor_opcodes(self) -> list[int]:
        res = self._send(MTP_VENDOR_OPCODES)
        coll = res.GetIPortableDevicePropVariantCollectionValue(VENDOR_OPCODES)
        return [_pv_u32(pv) for pv in _items(coll)]

    def ptp(self, op: int, params: list[int] = (), read: bool = False, write: bytes | None = None
            ) -> tuple[int, list[int], bytes]:
        """Una operación PTP. Devuelve (código de respuesta, parámetros, datos leídos)."""
        extra = [("SetUnsignedIntegerValue", OPCODE, op),
                 ("SetIPortableDevicePropVariantCollectionValue", OP_PARAMS, self._params(list(params)))]
        if not read and write is None:
            code, rp = self._response(self._send(MTP_NO_DATA, extra=extra))
            return code, rp, b""
        if read:
            res = self._send(MTP_READ, extra=extra)
            ctx = res.GetStringValue(CONTEXT)
            total = res.GetUnsignedLargeIntegerValue(TOTAL_SIZE)
            chunks, got = [], 0
            while got < total:
                n = min(total - got, 4 << 20)
                buf = (ctypes.c_ubyte * n)()
                r = self._send(MTP_READ_DATA, extra=[("SetStringValue", CONTEXT, ctx),
                                                     ("SetUnsignedIntegerValue", TO_READ, n),
                                                     ("SetBufferValue", DATA, (buf, n))])
                ptr, size = r.GetBufferValue(DATA)
                chunks.append(ctypes.string_at(ptr, size))
                _ole32.CoTaskMemFree(ptr)
                done = r.GetUnsignedIntegerValue(BYTES_READ)
                if done == 0:
                    break
                got += done
            data = b"".join(chunks)[:total]
        else:
            res = self._send(MTP_WRITE, extra=extra + [("SetUnsignedLargeIntegerValue", TOTAL_SIZE, len(write))])
            ctx = res.GetStringValue(CONTEXT)
            buf = (ctypes.c_ubyte * len(write)).from_buffer_copy(write)
            self._send(MTP_WRITE_DATA, extra=[("SetStringValue", CONTEXT, ctx),
                                              ("SetUnsignedIntegerValue", TO_WRITE, len(write)),
                                              ("SetBufferValue", DATA, (buf, len(write)))])
            data = b""
        code, rp = self._response(self._send(MTP_END, extra=[("SetStringValue", CONTEXT, ctx)]))
        return code, rp, data

    def still_capture(self) -> None:
        """Disparo con el comando WPD estándar (sin PTP directo)."""
        caps = self.dev.Capabilities()
        objs = caps.GetFunctionalObjects(GUID(_FUNC_STILL))
        found = _items(objs)
        if not found:
            raise WpdError("el driver no expone la función de captura de WPD")
        target = _pv_str(found[0])
        self._send(STILL_CAPTURE, category=_STILL, extra=[("SetStringValue", CMD_TARGET, target)])
