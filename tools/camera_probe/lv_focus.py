"""Fase 7, punto 1: ¿sirve el borde de las perforaciones en el Live View con zoom 1:1?

Con la cámara sobre el portanegativos, un negativo puesto y perforaciones a la vista:
    python tools/camera_probe/lv_focus.py [--seconds 45] [--zone arriba|abajo]

1. Busca las perforaciones del medio en el Live View sin zoom.
2. Zoom 5 (1 px del sensor por px) centrado en la perforación.
3. Durante --seconds muestra el ancho del borde (px del sensor) y la nitidez relativa: girá el anillo
   despacio de fuera de foco, pasá por el foco y volvé al mejor punto; quedate quieto los últimos 5 s.
4. Saca una toma (se borra de la tarjeta), mide el mismo borde en el NEF a resolución completa y compara.
Deja un CSV en tools/camera_probe/resultados/.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np

from negconv.core.camera.lvfocus import find_targets, measure_edges
from negconv.core.camera.nikon import open_nikon
from negconv.core.camera.peak import sharpness
from negconv.core.develop import develop_u16, read_daylight_wb
from negconv.core.focus import focus_map

OUT = Path(__file__).resolve().parent / "resultados"


def frame(cam, timeout=3.0):
    t = time.perf_counter()
    while time.perf_counter() - t < timeout:
        f = cam.liveview_frame()
        if f is not None:
            return f
        time.sleep(0.01)
    raise RuntimeError("no llegan cuadros de Live View")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=45)
    ap.add_argument("--zone", choices=["arriba", "abajo"], default="arriba")
    a = ap.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    stamp = time.strftime("%H%M%S")
    cam = open_nikon()
    print(cam.connect())
    cam.liveview_start()
    rows = []
    try:
        cam.set("lv_zoom", 0)
        time.sleep(0.8)
        f0 = frame(cam)
        import cv2
        cv2.imwrite(str(OUT / f"lvfocus-{stamp}-zoom0.jpg"), f0)
        targets = {t.zone: t for t in find_targets(f0, cam.lv_header)}
        print("Perforaciones del medio:", {k: (round(t.x), round(t.y)) for k, t in targets.items()} or "ninguna")
        if a.zone not in targets:
            print(f"No veo una perforación entera {a.zone} en el medio: encuadrá para que se vean y probá de nuevo.")
            return 1
        tg = targets[a.zone]
        cam.set("lv_zoom", 5)
        cam.liveview_area(tg.x, tg.y)
        time.sleep(0.8)
        print(f"Zoom 1:1 en la perforación de {a.zone}. Girá el anillo ({a.seconds:.0f} s)…")
        t0, last_print, good, recent, best = time.perf_counter(), 0.0, None, [], None
        tty = sys.stdout.isatty()
        while (now := time.perf_counter() - t0) < a.seconds:
            f = cam.liveview_frame()
            if f is None:
                time.sleep(0.005)
                continue
            good = f
            r = measure_edges(f, cam.lv_header)
            s = sharpness(f)
            rows.append({"t": round(now, 3), "borde_px": r.width if r else "", "lados": r.sides if r else "",
                         "quemado": r.clipped if r else "", "nitidez": s})
            if r:
                recent = (recent + [r.width])[-8:]  # mediana de ~0,25 s: el valor de un cuadro salta ±1 px
                smooth = float(np.median(recent))
                best = smooth if best is None else min(best, smooth)
            if now - last_print > 0.25:
                last_print = now
                txt = f"{float(np.median(recent)):5.1f} px (mejor {best:4.1f})" if r else "  sin perforación      "
                warn = f"  ¡agujero quemado {r.clipped:.0%}: bajá la exposición!" if r and r.clipped > 0.05 else ""
                print(f"{chr(13) if tty else ''}  {now:5.1f} s  borde {txt}   nitidez {s:.4f}{warn}    ",
                      end="" if tty else "\n", flush=True)
        print()
        if good is not None:
            cv2.imwrite(str(OUT / f"lvfocus-{stamp}-zoom5.jpg"), good)
        tail = [r["borde_px"] for r in rows if r["t"] > a.seconds - 3 and r["borde_px"] != ""]
        lv_width = float(np.median(tail)) if tail else None
    finally:
        try:
            cam.set("lv_zoom", 0)
            cam.liveview_area(3000, 2000)
        finally:
            cam.liveview_stop()
    with open(OUT / f"lvfocus-{stamp}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["t"])
        w.writeheader()
        w.writerows(rows)
    print("Disparo para comparar con el NEF…")
    path = cam.capture(OUT, delete_from_card=True)
    cam.close()
    m = focus_map(develop_u16(path, read_daylight_wb(path), demosaic="quality"), 1.0)
    zone = "sup-centro" if a.zone == "arriba" else "inf-centro"
    nef = [v for v in (m.get(zone, "h"), m.get(zone, "v")) if v is not None]
    print()
    print("\n".join(m.lines()))
    print()
    print(f"Live View (últimos 3 s, mediana): {lv_width:.1f} px" if lv_width else "Live View: sin medición al final")
    print(f"NEF, {zone}: {min(nef):.1f} px (lado más nítido)" if nef else f"NEF: sin medición en {zone}")
    if lv_width and nef:
        print(f"Relación Live View / NEF: {lv_width / min(nef):.2f}")
    print(f"Detalle: {OUT / f'lvfocus-{stamp}.csv'} · NEF: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
