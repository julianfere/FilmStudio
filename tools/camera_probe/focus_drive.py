"""Prueba de autofoco y foco manual por USB (fase 9a). No toca la app.

    python tools/camera_probe/focus_drive.py [--ops config aperture af_lv af mf hold] [--repeat 5]

Cámara en M, RAW, tarjeta puesta, lente en M/A, y un negativo iluminado con textura en el centro.
Ninguna otra app con la cámara abierta. Mueve el foco del lente, cambia el diafragma y lo devuelve, y saca
UNA foto (queda en la tarjeta y se copia a resultados/). Tarda unos 2–3 minutos.
La nitidez es relativa: energía de gradiente del centro con el Live View a 1:1, solo para ver si el foco se movió.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import common  # noqa: E402
from common import Limited, Probe, Unsupported, save, to_markdown  # noqa: E402
from negconv.core.camera import ptp  # noqa: E402
from negconv.core.camera.nikon import NikonCamera, open_nikon  # noqa: E402

AF_DRIVE = 0x90C1
MF_DRIVE = 0x9204  # (sentido 1 = cerca, 2 = infinito; cantidad)
OUT_OF_FOCUS = 0xA002
STEP_END = 0xA00C
STEP_SHORT = 0xA00E  # paso insuficiente: menos de ~10 unidades, o ya en el tope (D3400, 2026-12-29)
MIN_STEP = 10
APERTURE = 0x5007
NEAR, FAR = 1, 2
NAMES = {0x5007: "Diafragma (f×100)", 0x500A: "Modo de enfoque", 0x5008: "Distancia focal",
         0xD05D: "Área AF en Live View", 0xD061: "AF en Live View", 0xD0E0: "Lente (ID)", 0xD161: "Modo de autofoco"}
VOLATILE = {0x5001, 0x5011}  # batería y hora

common.OPS = [
    ("config", "Conectar y comparar con la fase 6"),
    ("aperture", "Cambiar el diafragma"),
    ("af_lv", "Autofoco con Live View"),
    ("af", "Autofoco sin Live View"),
    ("mf", "Mover el foco (MfDrive)"),
    ("hold", "El foco queda quieto al disparar"),
]
common.NEEDS = {"aperture": "config", "af_lv": "config", "af": "config", "mf": "config", "hold": "mf"}


def sharpness(frame: np.ndarray) -> float:
    g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    h, w = g.shape
    g = cv2.GaussianBlur(g[h // 6: h - h // 6, w // 6: w - w // 6], (0, 0), 1.0)
    e = np.mean((g[:, 3:] - g[:, :-3]) ** 2) + np.mean((g[3:] - g[:-3]) ** 2)
    return float(1e4 * e / max(float(g.mean()), 1.0) ** 2)


class FocusProbe(Probe):
    name = "FOCO"

    def __init__(self, out_dir: Path, cam: NikonCamera, repeat: int = 5,
                 area: tuple[int, int] | None = None):
        super().__init__(out_dir)
        self.cam, self.repeat, self.area = cam, repeat, area
        self.zoom0: int | None = None

    # ------------------------------------------------------------ ayudas

    def close(self) -> None:
        try:
            if self.cam.link is not None:
                if self.zoom0 is not None:
                    self._write(ptp.LIVEVIEW_ZOOM, self.zoom0)
        finally:
            self.cam.close()

    def _write(self, code: int, value) -> int:
        d = self.cam._desc(code)
        return self.cam._call(ptp.SET_DEVICE_PROP_VALUE, [code], write=ptp.pack_value(d.dtype, value))[0]

    def _need(self, op: int, what: str) -> None:
        if not self.cam._has(op):
            raise Unsupported(f"la cámara no anuncia {what} (0x{op:04X})")

    def _run(self, op: int, params=(), timeout: float = 15.0) -> tuple[int, float]:
        """Manda la orden y espera a que termine. Devuelve (código final, segundos)."""
        t = time.perf_counter()
        while True:
            code = self.cam._call(op, params)[0]
            if code != ptp.BUSY or time.perf_counter() - t > timeout:
                break
            time.sleep(0.05)
        while code == ptp.OK and time.perf_counter() - t < timeout:
            code = self.cam._call(ptp.NIKON_DEVICE_READY)[0]
            if code != ptp.BUSY:
                break
            code = ptp.OK
            time.sleep(0.03)
        else:
            if code == ptp.OK:
                code = ptp.BUSY  # nunca terminó
        return code, time.perf_counter() - t

    def _live(self, zoom: int | None = None) -> None:
        if not self.cam.live:
            self.cam.liveview_start()
            if self.area:
                self.cam.liveview_area(*self.area)
        if zoom is not None:
            d = self.cam._desc(ptp.LIVEVIEW_ZOOM)
            if self.zoom0 is None:
                self.zoom0 = d.current
            if d.current != zoom:
                self._write(ptp.LIVEVIEW_ZOOM, zoom)
                time.sleep(0.3)

    def _sharp(self, n: int = 4) -> float:
        """Mediana de n cuadros nuevos a 1:1, dejando pasar los que quedaron de antes."""
        self._live(5)
        vals, t = [], time.perf_counter()
        while len(vals) < n + 3:
            if time.perf_counter() - t > 8:
                raise RuntimeError("el Live View no da cuadros nuevos")
            f = self.cam.liveview_frame()
            if f is None:
                time.sleep(0.01)
            else:
                vals.append(sharpness(f))
                self.frame = f
        return float(np.median(vals[3:]))

    def _move(self, direction: int, amount: int) -> bool:
        """True si se movió, False si llegó al tope."""
        code, _ = self._run(MF_DRIVE, [direction, max(MIN_STEP, int(amount))])
        if code in (STEP_END, STEP_SHORT):
            return False
        if code != ptp.OK:
            raise RuntimeError(f"MfDrive respondió {ptp.response_name(code)}")
        return True

    # ------------------------------------------------------------ operaciones

    def config(self) -> str:
        info = self.cam.connect()
        now = {}
        for code in sorted(self.cam._props):
            try:
                d = self.cam._desc(code)
                now[f"0x{code:04X}"] = {"name": NAMES.get(code, d.name), "writable": d.writable, "current": d.current,
                                        "form": d.form, "values": d.values}
            except Exception as e:  # noqa: BLE001 - se anota y se sigue
                now[f"0x{code:04X}"] = {"error": str(e)}
        self.data["config"] = now
        old = {}
        for p in sorted(HERE.glob("resultados/WPD-*.json")):
            old = json.loads(p.read_text(encoding="utf-8"))["data"].get("config") or old
        diff = {}
        for k, v in now.items():
            o = old.get(k)
            if int(k, 16) in VOLATILE or not o or "error" in v:
                continue
            ch = {f: (o.get(f), v[f]) for f in ("writable", "current") if str(o.get(f)) != str(v[f])}
            if ch:
                diff[k] = {"name": v["name"], **ch}
        self.data["changed"] = diff
        parts = [f"{info.model}, {len(now)} propiedades"]
        for code in (APERTURE, 0x500A, 0xD161, 0xD061):
            v = now.get(f"0x{code:04X}")
            if v and "error" not in v:
                parts.append(f"{v['name']}: {v['current']} ({'se escribe' if v['writable'] else 'solo lectura'})")
        parts.append("cambió desde la fase 6: " + (", ".join(f"{k} {v['name']}" for k, v in diff.items()) or "nada")
                     if old else "sin resultados de la fase 6 para comparar")
        return " · ".join(parts)

    def aperture(self) -> str:
        d = self.cam._desc(APERTURE)
        if not d.writable:
            raise Unsupported(f"solo lectura (f/{d.current / 100:g})")
        others = [v for v in d.values if v != d.current] if d.form == "enum" else []
        if not others:
            raise Unsupported("la cámara no da una lista de diafragmas")
        target = min(others, key=lambda v: abs(v - 560) if d.current != 560 else abs(v - 800))
        try:
            code = self._write(APERTURE, target)
            got = self.cam._desc(APERTURE).current
        finally:
            back = self._write(APERTURE, d.current)
        end = self.cam._desc(APERTURE).current
        if code != ptp.OK or got != target:
            raise RuntimeError(f"pedí f/{target / 100:g} y quedó f/{got / 100:g} ({ptp.response_name(code)})")
        if back != ptp.OK or end != d.current:
            raise Limited(f"cambió a f/{got / 100:g}, pero NO volvió: quedó en f/{end / 100:g}")
        return f"f/{d.current / 100:g} → f/{got / 100:g} → f/{end / 100:g} (leído de vuelta)"

    def _af_series(self, live: bool) -> str:
        self._need(AF_DRIVE, "AfDrive")
        rows = []
        for i in range(self.repeat):
            if self.cam._has(MF_DRIVE):  # desenfocar antes, alternando el lado: si no, repetir no prueba nada
                self._live(5)
                try:
                    self._move(NEAR if i % 2 else FAR, 300)
                except RuntimeError as e:
                    self.data["af_defocus_error"] = str(e)
            before = self._sharp()
            if live:
                self._live(0)
            else:
                self.cam.liveview_stop()
                self.cam._wait_ready()
            code, sec = self._run(AF_DRIVE)
            rows.append({"code": ptp.response_name(code), "ok": code == ptp.OK, "seconds": round(sec, 2),
                         "before": before, "after": self._sharp()})
        self.data["af_live" if live else "af_viewfinder"] = rows
        ok = [r for r in rows if r["ok"]]
        txt = f"{len(ok)} de {len(rows)} enfocó · nitidez antes → después: " + ", ".join(
            f"{r['before']:.1f}→{r['after']:.1f}" for r in rows)
        if not ok:
            raise Unsupported(f"{rows[0]['code']} · {txt}")
        a = np.array([r["after"] for r in ok])
        txt += f" · {np.median([r['seconds'] for r in ok]):.1f} s · dispersión {100 * np.ptp(a) / a.max():.0f} %"
        if len(ok) < len(rows):
            raise Limited(txt)
        return txt

    def af_lv(self) -> str:
        return self._af_series(True)

    def af(self) -> str:
        return self._af_series(False)

    def _sweep(self, direction: int, step: int, n: int) -> list[float]:
        vals = [self._sharp(2)]
        for _ in range(n):
            if not self._move(direction, step):
                break
            vals.append(self._sharp(2))
        return vals

    def mf(self) -> str:
        self._need(MF_DRIVE, "MfDrive")
        self._live(5)
        chunk, limit = 200, 200
        for _ in range(limit):  # hasta el tope de infinito
            if not self._move(FAR, chunk):
                break
        else:
            raise Limited(f"nunca avisó el tope después de {chunk * limit} unidades")
        n = 0
        while n < limit and self._move(NEAR, chunk):
            n += 1
        if n < 2:
            raise RuntimeError(f"el recorrido entero dio {n} pasos de {chunk}: no parece moverse")
        travel = n * chunk  # ± un paso
        while self._move(FAR, chunk):
            pass
        coarse_step = max(1, travel // 40)
        coarse = self._sweep(NEAR, coarse_step, 45)
        k = int(np.argmax(coarse))
        self.data["mf"] = d = {"travel": travel, "chunk": chunk, "coarse_step": coarse_step, "coarse": coarse}
        gain = max(coarse) / max(float(np.median(coarse)), 1e-6)
        if gain < 1.3:
            raise Limited(f"recorrido ~{travel} unidades, pero la nitidez casi no cambia ({gain:.2f}×): "
                          "¿hay textura en el centro?")
        # Barrido fino de ida y de vuelta alrededor del máximo: la diferencia es el juego.
        fine = max(MIN_STEP, coarse_step // 4)
        back = (len(coarse) - 1 - k) + 5
        for _ in range(back):
            self._move(FAR, coarse_step)
        for _ in range(3):  # llegar siempre desde infinito
            self._move(NEAR, coarse_step)
        go = self._sweep(NEAR, fine, 20)
        ret = self._sweep(FAR, fine, len(go) - 1)
        p_go, p_ret = int(np.argmax(go)), len(go) - 1 - int(np.argmax(ret))
        play = abs(p_ret - p_go) * fine
        d.update({"fine_step": fine, "go": go, "return": ret, "backlash": play})
        # Volver al máximo, desde infinito
        for _ in range(3):
            self._move(FAR, coarse_step)
        best, prev = max(go), 0.0
        for _ in range(40):
            v = self._sharp(2)
            if v >= 0.95 * best or (prev > 0.7 * best and v < prev):
                break
            prev = v
            self._move(NEAR, fine)
        d["final"] = self._sharp()
        cv2.imwrite(str(self.out_dir / "foco-maximo.jpg"), self.frame)
        txt = (f"recorrido ~{travel} unidades · máximo a ~{k * coarse_step} desde infinito "
               f"({100 * k * coarse_step / travel:.0f} % del recorrido) · nitidez {gain:.1f}× la mediana · "
               f"juego ~{play} (± {fine}) · vuelve al {100 * d['final'] / best:.0f} % del máximo")
        if max(ret) < 0.7 * max(go):
            raise Limited(txt + " · la vuelta no recuperó la nitidez de la ida: ¿se movió algo? No vale el juego")
        if p_go in (0, len(go) - 1) or int(np.argmax(ret)) in (0, len(ret) - 1):
            raise Limited(txt + " · el máximo quedó en la punta del barrido fino: el juego no es confiable")
        return txt

    def hold(self) -> str:
        """Desenfoca un poco a propósito: si el disparo reenfocara, la nitidez subiría."""
        step = self.data["mf"].get("fine_step")
        if not step:
            raise Unsupported("MfDrive no dio una curva útil: sin eso no se puede comprobar")
        best = self._sharp()
        moved, a = 0, best
        while a > 0.65 * best and moved < 30:
            if not self._move(NEAR, step):
                break
            moved += 1
            a = self._sharp()
        self.cam.liveview_stop()
        self.cam._wait_ready()
        b = self._sharp()
        # Con el Live View prendido el disparo no reenfoca; apagado, la D3400 sí (medido el 2026-12-29).
        path = self.cam.capture(self.out_dir)
        c = self._sharp()
        self.data["hold"] = {"best": best, "defocused": a, "after_liveview": b, "after_shot": c, "file": path.name}
        for _ in range(moved):
            self._move(FAR, step)
        self.cam.liveview_stop()
        txt = (f"en foco {best:.1f} · desenfocado {a:.1f} · al cortar el Live View {b:.1f} · después de disparar "
               f"{c:.1f} · {path.name}")
        if a > 0.8 * best:
            raise Limited(txt + " · no llegó a desenfocar lo suficiente: no prueba nada")
        if max(abs(b - a), abs(c - a)) > 0.5 * (best - a):
            raise Limited(txt + " · el foco se mueve")
        return txt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ops", nargs="+", choices=[o for o, _ in common.OPS], default=None)
    ap.add_argument("--repeat", type=int, default=5, help="veces que se repite el autofoco")
    ap.add_argument("--area", type=int, nargs=2, metavar=("X", "Y"), default=None,
                    help="zona con textura, en px del sensor (6000×4000); por defecto, el centro")
    ap.add_argument("--out", type=Path, default=HERE / "resultados")
    a = ap.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    ops = a.ops
    if ops:  # dependencias
        ops = set(ops) | {"config"} | ({"mf"} if "hold" in ops else set())
    try:
        cam = open_nikon()
    except Exception as e:  # noqa: BLE001
        print(e)
        return 3
    rep = FocusProbe(a.out, cam, a.repeat, tuple(a.area) if a.area else None).run(ops)
    js, _ = save(rep, a.out)
    print("\n" + to_markdown(rep) + f"Detalle: {js}")
    return 0 if all(r.status in ("funciona", "con límites") for r in rep.results) else 1


if __name__ == "__main__":
    sys.exit(main())
