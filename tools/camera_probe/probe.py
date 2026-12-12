"""Prueba de conexión con la D3400 (fase 6). No toca la app.

    python tools/camera_probe/probe.py --list                 # dispositivos que ve Windows (WPD)
    python tools/camera_probe/probe.py wpd [--ops detect config ...] [--lv-seconds 60] [--device nikon]

Cámara en modo M, conectada directo a la PC, con la calidad en RAW (NEF).
Deja una tabla (.md) y el detalle (.json) en tools/camera_probe/resultados/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common import OPS, save, to_markdown  # noqa: E402

BACKENDS = {"wpd": ("wpd", "WpdProbe")}


def main() -> int:
    ap = argparse.ArgumentParser(description="prueba de conexión con la cámara")
    ap.add_argument("backend", nargs="?", choices=sorted(BACKENDS))
    ap.add_argument("--list", action="store_true", help="listar los dispositivos WPD y salir")
    ap.add_argument("--ops", nargs="+", choices=[o for o, _ in OPS], default=None)
    ap.add_argument("--device", default=None, help="parte del nombre del dispositivo (por defecto: nikon)")
    ap.add_argument("--lv-seconds", type=float, default=20, help="cuánto tiempo pedir cuadros de Live View")
    ap.add_argument("--out", type=Path, default=HERE / "resultados")
    a = ap.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")

    if a.list:
        from wpd import list_devices
        devs = list_devices()
        for d in devs:
            print(f"- {d['name']} · {d['manufacturer']} · {d['description']}\n  {d['id']}")
        if not devs:
            print("Windows no ve ningún dispositivo WPD.")
        return 0
    if not a.backend:
        ap.error("falta la opción de conexión (wpd) o --list")

    module, cls = BACKENDS[a.backend]
    probe = getattr(__import__(module), cls)(a.out, device=a.device, lv_seconds=a.lv_seconds)
    print(f"Probando {probe.name}…")
    rep = probe.run(a.ops)
    js, md = save(rep, a.out)
    print()
    print(to_markdown(rep))
    print(f"Detalle: {js}")
    return 0 if all(r.status in ("funciona", "con límites") for r in rep.results) else 1


if __name__ == "__main__":
    sys.exit(main())
