"""Fase 7, punto 1: Live View con zoom 1:1 contra NEF, de a pares con el anillo QUIETO.

    python tools/camera_probe/lv_pairs.py [--pares 7] [--zone arriba|abajo]

Por cada par: unos segundos para cambiar el foco y SOLTAR (el lente queda en infinito y se enfoca
acercando o alejando la cámara; tocarla hace vibrar la imagen) → vuelve a buscar la perforación
(se corre al cambiar la distancia) → 3 s de Live View quieto → toma (se borra de la tarjeta). Al final mide los NEF a resolución completa y compara por dirección:
    horizontal = lados izquierdo/derecho del Live View  ↔  "horiz" del NEF
    vertical   = lados de arriba/abajo del Live View    ↔  "vert" del NEF
Conviene repartir las posiciones: algunas bien fuera de foco, varias cerca del foco.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import numpy as np

from negconv.core.camera.lvfocus import find_targets, hole_center, measure_edges
from negconv.core.camera.nikon import open_nikon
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


def zoom_on(cam, x, y):
    cam.set("lv_zoom", 5)
    cam.liveview_area(x, y)
    time.sleep(0.7)
    for _ in range(3):  # recentrar sobre la perforación (se corre al cambiar el foco)
        c = hole_center(frame(cam), cam.lv_header)
        if c is None:
            break
        if abs(c[0] - cam.lv_header.center[0]) < 25 and abs(c[1] - cam.lv_header.center[1]) < 25:
            break
        cam.liveview_area(*c)
        time.sleep(0.5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pares", type=int, default=7)
    ap.add_argument("--zone", choices=["arriba", "abajo"], default="arriba")
    ap.add_argument("--mover", type=float, default=12, help="segundos para cambiar el foco entre pares")
    a = ap.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    OUT.mkdir(exist_ok=True)
    stamp = time.strftime("%H%M%S")
    zone = "sup-centro" if a.zone == "arriba" else "inf-centro"
    cam = open_nikon()
    print(cam.connect())
    pairs = []
    for i in range(a.pares):
        print(f"\nPar {i + 1} de {a.pares}: acercá o alejá la cámara a otra posición y SOLTALA.", flush=True)
        for s in range(int(a.mover), 0, -1):
            print(f"  {s}…", end=" ", flush=True)
            time.sleep(1)
        print("\n  Quieto, sin tocar nada: midiendo.", flush=True)
        cam.liveview_start()
        try:
            cam.set("lv_zoom", 0)
            time.sleep(0.7)
            targets = {t.zone: t for t in find_targets(frame(cam), cam.lv_header)}
            if a.zone not in targets:
                print("  No veo la perforación: salteo este par.")
                continue
            zoom_on(cam, targets[a.zone].x, targets[a.zone].y)
            sides: dict[str, list[float]] = {}
            n = clipped = 0
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < 3:
                f = cam.liveview_frame()
                if f is None:
                    time.sleep(0.005)
                    continue
                n += 1
                r = measure_edges(f, cam.lv_header)
                if r:
                    clipped = max(clipped, r.clipped)
                    for k, v in r.sides.items():
                        sides.setdefault(k, []).append(v)
            cam.set("lv_zoom", 0)
            cam.liveview_area(3000, 2000)
        finally:
            cam.liveview_stop()
        lv = {k: float(np.median(v)) for k, v in sides.items() if len(v) >= 5}
        path = cam.capture(OUT, delete_from_card=True)
        h = [lv[k] for k in ("left", "right") if k in lv]
        v = [lv[k] for k in ("top", "bottom") if k in lv]
        pairs.append({"par": i + 1, "nef": path.name, "lv_horiz": min(h) if h else None,
                      "lv_vert": min(v) if v else None, "lv_lados": lv, "cuadros": n, "quemado": clipped})
        print(f"  Live View: horiz {min(h) if h else float('nan'):.1f} · vert {min(v) if v else float('nan'):.1f} px"
              f"{'  ¡quemado!' if clipped > 0.05 else ''} · toma {path.name}", flush=True)
    cam.close()

    print("\nMidiendo los NEF a resolución completa…", flush=True)
    for p in pairs:
        path = OUT / p["nef"]
        m = focus_map(develop_u16(path, read_daylight_wb(path), demosaic="quality"), 1.0)
        p["nef_horiz"], p["nef_vert"] = m.get(zone, "v"), m.get(zone, "h")
    # Nota: en focus.py "v" son bordes verticales (desenfoque horizontal, columna "horiz") y "h" los horizontales.
    print(f"\n{'par':>3}  {'LV horiz':>8} {'NEF horiz':>9}   {'LV vert':>7} {'NEF vert':>8}")
    fmt = lambda x: f"{x:.1f}" if x is not None else "–"  # noqa: E731
    for p in pairs:
        print(f"{p['par']:>3}  {fmt(p['lv_horiz']):>8} {fmt(p['nef_horiz']):>9}   {fmt(p['lv_vert']):>7} {fmt(p['nef_vert']):>8}")
    for d in ("horiz", "vert"):
        xs = [(p[f"nef_{d}"], p[f"lv_{d}"]) for p in pairs if p[f"nef_{d}"] and p[f"lv_{d}"]]
        if len(xs) >= 3:
            x, y = np.array(xs).T
            k, b = np.polyfit(x, y, 1)
            print(f"{d}: LV ≈ {k:.2f} × NEF + {b:.1f} px · correlación {np.corrcoef(x, y)[0, 1]:+.2f}")
    out = OUT / f"lvpairs-{stamp}.csv"
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(pairs[0]) if pairs else ["par"])
        w.writeheader()
        w.writerows(pairs)
    print(f"Detalle: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
