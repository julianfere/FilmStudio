"""Opción 1: WPD (Windows Portable Devices), el driver que Windows ya usa para la cámara.

Detectar, listar y bajar son WPD estándar. Para lo demás se mandan comandos PTP
directos a través de WPD (comandos "MTP extendidos": cualquier operación PTP, con o
sin datos), así que no hace falta cambiar drivers ni instalar nada fuera de comtypes.
"""

from __future__ import annotations

import ctypes
import time
from pathlib import Path

import comtypes
import comtypes.client
from comtypes import GUID

import ptp
from common import Limited, Probe, Unsupported

comtypes.client.GetModule("portabledeviceapi.dll")
comtypes.client.GetModule("portabledevicetypes.dll")
import comtypes.gen.PortableDeviceApiLib as port  # noqa: E402
import comtypes.gen.PortableDeviceTypesLib as types  # noqa: E402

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
        info.SetStringValue(CLIENT_NAME, "negconv camera probe")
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
            raise Unsupported("el driver no expone la función de captura de WPD")
        target = _pv_str(found[0])
        self._send(STILL_CAPTURE, category=_STILL, extra=[("SetStringValue", CMD_TARGET, target)])


def _check(code: int, what: str) -> None:
    if code != ptp.OK:
        raise RuntimeError(f"{what}: la cámara respondió {ptp.response_name(code)}")


class WpdProbe(Probe):
    name = "WPD"

    def __init__(self, out_dir: Path, **opts):
        super().__init__(out_dir, **opts)
        self.dev: WpdDevice | None = None
        self.info: ptp.DeviceInfo | None = None
        self.capture_handle: int | None = None

    def close(self) -> None:
        if self.dev:
            self.dev.close()

    def _wait_ready(self, timeout: float = 10.0) -> None:
        if ptp.NIKON_DEVICE_READY not in self.info.operations:
            time.sleep(0.5)
            return
        t = time.perf_counter()
        while time.perf_counter() - t < timeout:
            code, _, _ = self.dev.ptp(ptp.NIKON_DEVICE_READY)
            if code == ptp.OK:
                return
            if code != ptp.BUSY:
                raise RuntimeError(f"DeviceReady: {ptp.response_name(code)}")
            time.sleep(0.05)
        raise TimeoutError("la cámara sigue ocupada")

    def _desc(self, prop: int) -> ptp.PropDesc:
        code, _, data = self.dev.ptp(ptp.GET_DEVICE_PROP_DESC, [prop], read=True)
        _check(code, f"GetDevicePropDesc 0x{prop:04X}")
        return ptp.parse_prop_desc(data)

    # ------------------------------------------------------------ operaciones

    def detect(self) -> str:
        devs = list_devices()
        self.data["devices"] = devs
        want = self.opts.get("device") or "nikon"
        match = [d for d in devs if want.lower() in (d["name"] + d["manufacturer"] + d["description"]).lower()]
        if not match:
            names = ", ".join(d["name"] for d in devs) or "ninguno"
            raise Unsupported(f"no hay ningún dispositivo WPD que diga «{want}» (hay: {names})")
        d = match[0]
        self.dev = WpdDevice(d["id"])
        try:
            self.data["vendor_opcodes"] = [f"0x{o:04X}" for o in self.dev.vendor_opcodes()]
        except Exception as e:  # noqa: BLE001
            self.data["vendor_opcodes_error"] = str(e)
        code, _, data = self.dev.ptp(ptp.GET_DEVICE_INFO, read=True)
        _check(code, "GetDeviceInfo")
        self.info = info = ptp.parse_device_info(data)
        self.data["device_info"] = {
            "manufacturer": info.manufacturer, "model": info.model, "version": info.version, "serial": info.serial,
            "vendor_ext": f"0x{info.vendor_ext:08X}", "vendor_desc": info.vendor_desc,
            "operations": {f"0x{o:04X}": ptp.OP_NAMES.get(o, "") for o in info.operations},
            "properties": [f"0x{p:04X}" for p in info.properties],
        }
        key_ops = [ptp.INITIATE_CAPTURE, ptp.NIKON_CAPTURE_SDRAM, ptp.NIKON_CAPTURE_MEDIA,
                   ptp.NIKON_START_LIVEVIEW, ptp.NIKON_GET_LIVEVIEW_IMAGE, ptp.SET_DEVICE_PROP_VALUE]
        have = [ptp.OP_NAMES[o] for o in key_ops if o in info.operations]
        missing = [ptp.OP_NAMES[o] for o in key_ops if o not in info.operations]
        return (f"{info.manufacturer} {info.model}, firmware {info.version}, serie {info.serial}. "
                f"Anuncia: {', '.join(have) or 'nada útil'}" + (f". No anuncia: {', '.join(missing)}" if missing else ""))

    def config(self) -> str:
        props, rw, errors = {}, 0, {}
        if ptp.NIKON_GET_VENDOR_PROP_CODES in self.info.operations:
            code, _, data = self.dev.ptp(ptp.NIKON_GET_VENDOR_PROP_CODES, read=True)
            if code == ptp.OK:
                vendor = ptp.Reader(data).array("<H")
                self.data["vendor_props"] = [f"0x{v:04X}" for v in vendor]
                self.info.properties = list(dict.fromkeys(self.info.properties + vendor))
        for p in self.info.properties:
            try:
                d = self._desc(p)
            except Exception as e:  # noqa: BLE001
                errors[f"0x{p:04X}"] = str(e)
                continue
            rw += d.writable
            props[f"0x{p:04X}"] = {"name": d.name, "writable": d.writable, "current": d.current,
                                   "form": d.form, "values": d.values[:64]}
        self.data["config"] = props
        if errors:
            self.data["config_errors"] = errors
        names = [v["name"] for v in props.values() if v["writable"] and not v["name"].startswith("0x")]
        msg = f"{len(props)} propiedades, {rw} escribibles ({', '.join(names)})"
        if errors:
            raise Limited(msg + f"; {len(errors)} no se pudieron leer")
        return msg

    def set(self) -> str:
        if ptp.ISO not in self.info.properties:
            raise Unsupported("la cámara no expone el ISO")
        d = self._desc(ptp.ISO)
        if not d.writable:
            raise Unsupported(f"el ISO es de solo lectura (vale {d.current}); ¿el dial está en M?")
        opts = d.values if d.form == "enum" else list(range(d.values[0], d.values[1] + 1, d.values[2] or 1))
        target = next((v for v in opts if v != d.current), None)
        if target is None:
            raise Unsupported("el ISO tiene un solo valor posible")
        code, _, _ = self.dev.ptp(ptp.SET_DEVICE_PROP_VALUE, [ptp.ISO], write=ptp.pack_value(d.dtype, target))
        _check(code, "SetDevicePropValue ISO")
        after = self._desc(ptp.ISO).current
        self.dev.ptp(ptp.SET_DEVICE_PROP_VALUE, [ptp.ISO], write=ptp.pack_value(d.dtype, d.current))  # volver
        if after != target:
            raise Limited(f"aceptó el cambio pero leyó {after} en vez de {target}")
        return f"ISO {d.current} → {target} → {d.current} (leído de vuelta)"

    def capture(self) -> str:
        """Disparo a la tarjeta y búsqueda del archivo nuevo.

        Probado a mano (fase 6):
        - la D3400 acepta InitiateCaptureRecInSdram (0x90C0) pero no genera ningún archivo
          (destino en tarjeta, PC o ambos): no hay disparo directo a la PC;
        - 0x9207 (a la tarjeta): el archivo aparece en la lista a los ~0,2 s, pero se termina de escribir
          recién con ObjectAdded + CaptureComplete (~1,4 s). Pedirlo antes traba la conexión WPD
          (0x8007001F y después 0x800700AA hasta reabrirla). Se espera CaptureComplete; si no llega en
          5 s (pasó una vez), 3 s de margen desde que apareció en la lista.
        """
        ops = self.info.operations
        self._events()
        self._wait_ready(30)
        before = set(self._handles())
        op = ptp.NIKON_CAPTURE_MEDIA if ptp.NIKON_CAPTURE_MEDIA in ops else ptp.INITIATE_CAPTURE
        t = time.perf_counter()
        code, _, _ = self.dev.ptp(op, [0xFFFFFFFF, 0] if op == ptp.NIKON_CAPTURE_MEDIA else [0, 0])
        _check(code, ptp.OP_NAMES[op])
        seen, handle, listed_at, done, how = [], None, None, False, ""
        while time.perf_counter() - t < 30 and not done:
            now = time.perf_counter() - t
            for ev, param in self._events():
                seen.append((round(now, 2), ptp.EVENTS.get(ev, f"0x{ev:04X}"), f"0x{param:08X}"))
                if ev in ptp.OBJECT_ADDED:
                    handle = param
                if ev in ptp.CAPTURE_DONE and handle is not None:
                    done, how = True, "aviso CaptureComplete"
            if handle is None:
                new = [h for h in self._handles() if h not in before]
                if new:
                    handle, listed_at = new[-1], now
            elif listed_at is None:
                listed_at = now
            if not done and handle is not None and now > 5 and now - listed_at > 3:
                done, how = True, "sin aviso: 3 s de margen desde que apareció"
            time.sleep(0.05)
        found = time.perf_counter() - t
        self.data["capture_events"] = seen
        if handle is None:
            raise RuntimeError(f"disparó pero en 30 s no apareció ningún archivo (eventos: {seen})")
        if not done:
            raise RuntimeError(f"el archivo apareció pero no terminó de escribirse en 30 s (eventos: {seen})")
        self.capture_handle = handle
        self._wait_ready(30)
        ready = time.perf_counter() - t
        self.data["capture"] = {"op": ptp.OP_NAMES[op], "listed_s": listed_at, "written_s": found,
                                "ready_s": ready, "how": how}
        raise Limited(f"{ptp.OP_NAMES[op]}: va a la tarjeta (no hay disparo directo a la PC); en la lista a los "
                      f"{listed_at:.2f} s, escrito a los {found:.2f} s ({how})")

    def _events(self) -> list[tuple[int, int]]:
        if ptp.NIKON_CHECK_EVENT not in self.info.operations:
            return []
        code, _, data = self.dev.ptp(ptp.NIKON_CHECK_EVENT, read=True)
        return ptp.parse_events(data) if code == ptp.OK else []

    def _handles(self) -> list[int]:
        code, _, data = self.dev.ptp(ptp.GET_OBJECT_HANDLES, [0xFFFFFFFF, 0, 0], read=True)
        _check(code, "GetObjectHandles")
        return ptp.Reader(data).array("<I")

    def download(self) -> str:
        # Recién disparada, la toma aparece en la lista antes de terminar de escribirse en la tarjeta;
        # mientras tanto la cámara no contesta (WPD: 0x8007001F). Se reintenta hasta que se pueda leer.
        t0, tries, last = time.perf_counter(), 0, None
        while True:
            tries += 1
            try:
                code, _, data = self.dev.ptp(ptp.GET_OBJECT_INFO, [self.capture_handle], read=True)
                _check(code, "GetObjectInfo")
                oi = ptp.parse_object_info(data)
                t = time.perf_counter()
                code, _, blob = self.dev.ptp(ptp.GET_OBJECT, [self.capture_handle], read=True)
                _check(code, "GetObject")
                break
            except (WpdError, RuntimeError) as e:
                last = e
                if time.perf_counter() - t0 > 30:
                    raise RuntimeError(f"no se pudo bajar en 30 s ({tries} intentos): {last}") from e
                # una lectura fallida deja trabada la conexión: se reabre
                self.dev.close()
                time.sleep(0.5)
                self.dev = WpdDevice(self.dev.id)
        secs = time.perf_counter() - t
        self.data["download_wait"] = {"seconds_until_readable": t - t0, "tries": tries, "last_error": str(last)}
        name = oi.filename or "captura.nef"
        path = self.out_dir / f"wpd-{time.strftime('%H%M%S')}-{name}"
        path.write_bytes(blob)
        self.data["download"] = {"file": str(path), "bytes": len(blob), "seconds": secs, "object": oi.__dict__}
        msg = (f"{name}, {len(blob) / 1e6:.1f} MB en {secs:.2f} s ({len(blob) / 1e6 / max(secs, 1e-6):.1f} MB/s)"
               + (f", legible a los {t - t0:.1f} s ({tries} intentos)" if tries > 1 else ""))
        if not name.upper().endswith(".NEF"):
            raise Limited(msg + ". No es NEF: poné la calidad de imagen en RAW (NEF) en la cámara")
        try:
            import rawpy
            with rawpy.imread(str(path)) as raw:
                msg += f", se abre con rawpy ({raw.raw_image_visible.shape[1]}×{raw.raw_image_visible.shape[0]})"
        except Exception as e:  # noqa: BLE001
            raise Limited(msg + f", pero rawpy no lo abre: {e}") from e
        return msg

    def liveview(self) -> str:
        if ptp.NIKON_START_LIVEVIEW not in self.info.operations:
            raise Unsupported("la cámara no anuncia StartLiveView")
        t = time.perf_counter()
        while True:
            code, _, _ = self.dev.ptp(ptp.NIKON_START_LIVEVIEW)
            if code != ptp.BUSY or time.perf_counter() - t > 30:
                break
            time.sleep(0.2)
        if code != ptp.OK:
            why = ""
            if ptp.LIVEVIEW_PROHIBIT in self.info.properties:
                why = f" (motivo: 0x{self._desc(ptp.LIVEVIEW_PROHIBIT).current:08X})"
            raise RuntimeError(f"StartLiveView: {ptp.response_name(code)}{why}")
        try:
            self._wait_ready(5)
            import cv2
            import numpy as np
            seconds = float(self.opts.get("lv_seconds") or 20)
            frames, calls, sizes, first, last_err, stop_at, prev = 0, 0, set(), None, None, None, None
            t = time.perf_counter()
            while time.perf_counter() - t < seconds:
                code, _, data = self.dev.ptp(ptp.NIKON_GET_LIVEVIEW_IMAGE, read=True)
                if code != ptp.OK:
                    last_err = ptp.response_name(code)
                    if code == 0xA00B:  # se cortó el Live View
                        stop_at = time.perf_counter() - t
                        break
                    time.sleep(0.05)
                    continue
                calls += 1
                jp = ptp.liveview_jpeg(data)
                if not jp or jp[0] == prev:  # la cámara repite el último cuadro si se le pide antes
                    continue
                prev = jp[0]
                img = cv2.imdecode(np.frombuffer(jp[0], np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    continue
                frames += 1
                sizes.add((img.shape[1], img.shape[0], jp[1]))
                if first is None:
                    first = img
                    cv2.imwrite(str(self.out_dir / f"wpd-liveview-{time.strftime('%H%M%S')}.jpg"), img)
            elapsed = time.perf_counter() - t
            zoom = None
            if ptp.LIVEVIEW_ZOOM in self.info.properties:
                d = self._desc(ptp.LIVEVIEW_ZOOM)
                zoom = {"writable": d.writable, "current": d.current, "values": d.values}
                if d.writable and d.form == "range":
                    zoom["frames"] = {}
                    for z in range(d.values[0] + 1, d.values[1] + 1):
                        c, _, _ = self.dev.ptp(ptp.SET_DEVICE_PROP_VALUE, [ptp.LIVEVIEW_ZOOM],
                                               write=ptp.pack_value(d.dtype, z))
                        time.sleep(0.6)
                        c2, _, data = self.dev.ptp(ptp.NIKON_GET_LIVEVIEW_IMAGE, read=True)
                        jp = ptp.liveview_jpeg(data) if c2 == ptp.OK else None
                        img = cv2.imdecode(np.frombuffer(jp[0], np.uint8), cv2.IMREAD_COLOR) if jp else None
                        if img is not None:
                            f = self.out_dir / f"wpd-liveview-zoom{z}.jpg"
                            cv2.imwrite(str(f), img)
                            zoom["frames"][z] = {"set": ptp.response_name(c), "size": img.shape[1::-1], "file": str(f)}
                    self.dev.ptp(ptp.SET_DEVICE_PROP_VALUE, [ptp.LIVEVIEW_ZOOM], write=ptp.pack_value(d.dtype, d.current))
            self.data["liveview"] = {"frames": frames, "calls": calls, "seconds": elapsed, "sizes": sorted(sizes),
                                     "stopped_at": stop_at, "last_error": last_err, "zoom": zoom}
        finally:
            self.dev.ptp(ptp.NIKON_END_LIVEVIEW)
        if not frames:
            raise RuntimeError(f"no llegó ningún cuadro ({last_err})")
        w, h, hdr = sorted(sizes)[0]
        zf = (zoom or {}).get("frames") or {}
        msg = (f"{w}×{h}, {frames / elapsed:.1f} cuadros distintos/s, encabezado de {hdr} bytes, "
               f"zoom por USB: {f'sí, niveles {sorted(zf)}' if zf else 'no'}")
        if stop_at is not None:
            raise Limited(msg + f"; se cortó a los {stop_at:.0f} s")
        return msg + f"; {elapsed:.0f} s sin cortes"
