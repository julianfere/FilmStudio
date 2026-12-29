"""Experimento (fase 9b): serie de foco con la cámara y comparación de métricas de nitidez. No es parte de la app.

    python tools/focus_series.py mount                    # ¿la distancia sirve? magnificación y recorrido del foco
    python tools/focus_series.py shoot <carpeta>          # 7 pasos × 2 tomas + 5 con autofoco (~2 min)
    python tools/focus_series.py measure <carpeta>        # curvas, referencia de perforaciones y criterio

Lente en M/A, cámara en M y RAW, negativo iluminado y quieto. Todas las tomas van con el Live View prendido: si no,
la D3400 reenfoca al disparar. Se llega a cada paso siempre desde infinito. El tiempo de exposición se sube para la
serie y se devuelve al final.

Métricas (verde crudo sin demosaico, en los mismos lugares del film: se corrige el cambio de escala entre pasos):
  A  grano: potencia espectral en 15–30 ciclos/mm, menos el piso
  B  gradiente: diferencia cuadrática a ~18 µm de film, relativa a la señal, menos el ruido del sensor
     (medido en los pares de tomas repetidas)
  ref  borde de las perforaciones (core/focus.py), si se ven
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
import rawpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "camera_probe"))

import grain_fft as G  # noqa: E402
from negconv.core.develop import develop_u16, read_daylight_wb  # noqa: E402
from negconv.core.focus import PIXEL_UM, PITCH_UM, focus_map  # noqa: E402

STEP = 120  # unidades de MfDrive ≈ 0,25 mm de distancia (estimado en 9a)
SIDE = 3  # pasos a cada lado del foco
ROOM_MAX = 1000  # más recorrido hasta infinito: demasiado cerca, el cuadro no entra (1560 unidades = 0,67×)
MM_PER_UNIT = 0.0025  # distancia cámara–negativo por unidad de MfDrive (0,67× contra 0,64×: 2,2 mm, 870 unidades)
ROOM_GOAL = 700
TARGET = 0.75  # nivel del verde crudo más claro, fracción de la escala
EXPOSURE_TIME = 0x500D
ISO = 0x500F
MAX_TIME = 62  # 1/160 s: con 1/5–1/40 la sacudida del obturador borra detalle (medido el 2026-12-29); se sube el ISO
ZONES = {"centro": (0.5, 0.5), "sup-izq": (0.2, 0.2), "sup-der": (0.8, 0.2), "inf-izq": (0.2, 0.8),
         "inf-der": (0.8, 0.8), "sup-centro": (0.5, 0.15), "inf-centro": (0.5, 0.85)}
OFFSETS = [(dx, dy) for dx in (-0.07, 0.0, 0.07) for dy in (-0.09, 0.0, 0.09)]


# ------------------------------------------------------------------ lectura


def load_green(path) -> tuple[np.ndarray, int, float]:
    """(crudo sin negro, paridad del verde, escala máxima)."""
    with rawpy.imread(str(path)) as raw:
        parity, black = G._green_parity(raw)
        return raw.raw_image_visible.astype(np.float32) - black, parity, float(raw.white_level - black)


def load_lum(path) -> np.ndarray:
    return develop_u16(str(path), read_daylight_wb(path), demosaic="fast").astype(np.float32).mean(axis=2)


def hole_widths(lum: np.ndarray) -> dict:
    """Borde de las perforaciones (px), también de las cortadas por el borde de la foto, que focus_map descarta.
    Devuelve el lado más nítido (mediana del tercio del medio) y de qué lado de la foto están."""
    from negconv.core.focus import WINDOW, _hole_edges
    h, w = lum.shape
    ref = float(np.percentile(lum, 99.8))
    n, _, st, _ = cv2.connectedComponentsWithStats((lum > 0.6 * ref).astype(np.uint8), connectivity=8)
    half, rows = max(12, round(WINDOW * h)), []
    for x, y, bw, bh, area in st[1:n]:
        if not (230 <= bw <= 420 and bh >= 30 and area >= 0.7 * bw * bh and (y < 0.12 * h or y + bh > 0.88 * h)):
            continue
        if x <= 1 or x + bw >= w - 1:
            continue
        e = _hole_edges(lum, int(x), int(y), int(x + bw), int(y + bh), half)
        if e:
            rows.append(((x + bw / 2) / w, "sup" if y < h / 2 else "inf", e))
    mid = [r for r in rows if 1 / 3 <= r[0] <= 2 / 3] or rows
    return {"n": len(rows), "center": float(np.median([min(e.values()) for _, _, e in mid])) if mid else None,
            "side": max((s for _, s, _ in rows), key=[s for _, s, _ in rows].count) if rows else None,
            "edges": [(round(x, 3), e) for x, _, e in rows]}


def green_level(path) -> float:
    """Nivel del verde más claro (percentil 99,9), fracción de la escala."""
    img, parity, white = load_green(path)
    return float(np.percentile(img[0::2, parity::2][::2, ::2], 99.9)) / white


def magnification(lum: np.ndarray) -> float | None:
    """Por el paso entre perforaciones; sirve aunque estén cortadas por el borde de la foto."""
    m = focus_map(lum, 1.0).magnification
    if m:
        return m
    best = []
    for y in (12, 40, 80, lum.shape[0] - 80, lum.shape[0] - 40, lum.shape[0] - 12):
        r = np.convolve(lum[y - 6: y + 6].mean(axis=0), np.ones(15) / 15, "same")
        on = r > 0.6 * np.percentile(r, 97)
        e = np.flatnonzero(np.diff(on.astype(int)))
        c = [(a + b) / 2 for a, b in zip(e[:-1], e[1:]) if on[a + 1] and 200 < b - a < 420]
        d = np.diff(c)
        d = d[(d > 650) & (d < 850)]
        if len(d) >= 3 and np.ptp(d) < 0.05 * np.median(d) and (not best or len(d) > best[0]):
            best = [len(d), float(np.median(d))]
    return round(best[1] * PIXEL_UM / PITCH_UM, 3) if best else None


def textured_area(path) -> tuple[int, int]:
    """Zona con más detalle del centro de la foto, para el autofoco (px del sensor)."""
    img, parity, _ = load_green(path)
    g = cv2.resize(img[0::2, parity::2], None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA)
    lg = np.log(np.maximum(g, 1.0))
    e = cv2.boxFilter(np.hypot(cv2.Sobel(lg, cv2.CV_32F, 1, 0), cv2.Sobel(lg, cv2.CV_32F, 0, 1)), -1, (41, 31))
    h, w = e.shape
    y0, x0 = int(h * 0.25), int(w * 0.25)
    y, x = np.unravel_index(int(np.argmax(e[y0: h - y0, x0: w - x0])), (h - 2 * y0, w - 2 * x0))
    return int((x + x0) * 16), int((y + y0) * 16)


# ------------------------------------------------------------------ cámara


def _probe(out: Path, area=None):
    import focus_drive as F
    from negconv.core.camera.nikon import open_nikon
    p = F.FocusProbe(out, open_nikon(), area=area)
    p.cam.connect()
    return p


def _af(p) -> float:
    from focus_drive import AF_DRIVE
    from negconv.core.camera import ptp
    p._live(0)
    code, _ = p._run(AF_DRIVE)
    if code != ptp.OK:
        raise RuntimeError(f"el autofoco respondió {ptp.response_name(code)}")
    return p._sharp(3)


def _peak(p, span: int = 420, step: int = 60) -> float:
    """Máximo de nitidez del Live View alrededor del foco actual; se llega desde infinito. El autofoco solo no
    alcanza: a veces responde OK a cientos de unidades del máximo (medido el 2026-12-29)."""
    for _ in range(4):
        p._move(2, span + 60)
        p._move(1, 60)
        vals = p._sweep(1, step, 2 * span // step)
        k = int(np.argmax(vals))
        p._move(2, (len(vals) - 1 - k) * step + 60)
        p._move(1, 60)
        if 0 < k < len(vals) - 1:
            break
    return p._sharp(3)


def _set_area(p, area) -> None:
    p.area = area
    p._live()
    p.cam.liveview_area(*area)


def _to_infinity(p, step: int = 40, limit: int = 110) -> int:
    n = 0
    while n < limit and p._move(2, step):
        n += 1
    return n * step


def expose(p, out: Path) -> dict:
    """Pone 1/160 s y el ISO que haga falta. El Live View sigue la exposición: con un negativo color a la de B/N
    queda tan oscuro que el autofoco se pierde."""
    dt, di = p.cam._desc(EXPOSURE_TIME), p.cam._desc(ISO)
    p._live(0)
    level = green_level(p.cam.capture(out))
    want = dt.current * di.current * TARGET / max(level, 1e-4)  # tiempo × ISO
    t = max(v for v in dt.values if v <= MAX_TIME)
    iso = max([v for v in di.values if v * t <= want * 1.15 and v <= 6400], default=di.values[0])
    p._write(EXPOSURE_TIME, t)
    p._write(ISO, iso)
    got = green_level(p.cam.capture(out))
    while got > 0.92 and iso > di.values[0]:
        iso = max(v for v in di.values if v < iso)
        p._write(ISO, iso)
        got = green_level(p.cam.capture(out))
    print(f"exposición {dt.current / 10000:.4f} s ISO {di.current} → {t / 10000:.4f} s ISO {iso} · "
          f"verde más claro {level:.0%} → {got:.0%}", flush=True)
    return {"time": t, "iso": iso, "level_before": level, "level": got}


def _restore(p, t: int, iso: int) -> None:
    from negconv.core.camera import ptp
    bad = [n for n, k, v in (("tiempo", EXPOSURE_TIME, t), ("ISO", ISO, iso)) if p._write(k, v) != ptp.OK]
    if bad:
        print(f"OJO: no se pudo devolver {' ni '.join(bad)} a su valor: ponelo a mano", flush=True)


def check_mount(p, out: Path) -> dict:
    """Enfoca, mide cuánto falta hasta infinito y la magnificación. Deja el lente en foco."""
    _af(p)
    shot = p.cam.capture(out)
    area = textured_area(shot)
    _set_area(p, area)
    af = _af(p)
    best = _peak(p)
    room = _to_infinity(p)
    end = p._sharp(3)
    p._move(1, room)
    again = _peak(p)
    lum = load_lum(shot)
    d = {"area": area, "sharp_af": af, "sharp": best, "sharp_infinity": end, "sharp_again": again, "room": room,
         "magnification": magnification(lum), "shot": shot.name}
    need = (SIDE + 1) * STEP
    d["focuses"] = room >= need and end < 0.7 * best
    d["ok"] = d["focuses"] and room <= ROOM_MAX
    d["advice"] = ("Sirve para la serie." if d["ok"] else
                   f"NO sirve: demasiado cerca, el cuadro no entra. Alejá la cámara unos "
                   f"{(room - ROOM_GOAL) * MM_PER_UNIT:.0f} mm (estimado)." if d["focuses"] else
                   "NO sirve: el foco no llega. Acercá la cámara al negativo.")
    d["message"] = (
        f"magnificación {d['magnification'] or '?'}× · foco a ~{room} unidades de infinito (entre {need} y {ROOM_MAX}) · "
        f"nitidez {best:.1f} en foco, {end:.1f} en infinito")
    return d


def cmd_mount(a) -> int:
    out = a.folder or Path(__file__).parent / "camera_probe" / "resultados"
    out.mkdir(parents=True, exist_ok=True)
    p = _probe(out)
    t0, iso0 = p.cam._desc(EXPOSURE_TIME).current, p.cam._desc(ISO).current
    try:
        expose(p, out)
        d = check_mount(p, out)
    finally:
        try:
            _restore(p, t0, iso0)
        finally:
            p.close()
    print(d["message"])
    print(d["advice"])
    return 0 if d["ok"] else 2


def shoot(p, folder: Path, repeat: int = 2, af_shots: int = 5, force: bool = False,
          first: int = -SIDE, last: int = SIDE) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.glob("*.NEF")):
        raise SystemExit(f"{folder} ya tiene NEF: usá una carpeta nueva")
    tests = folder / "pruebas"
    tests.mkdir(exist_ok=True)
    t0, iso0 = p.cam._desc(EXPOSURE_TIME), p.cam._desc(ISO)
    meta = {"step": STEP, "shots": []}
    try:
        meta["exposure"] = expose(p, tests)
        m = check_mount(p, tests)
        print(m["message"], flush=True)
        meta["mount"] = m
        if not m["ok"] and not (force and m["focuses"]):
            raise SystemExit(m["advice"])
        _peak(p, 180)
        p._move(2, -first * STEP)
        p._move(2, 60)
        p._move(1, 60)  # se llega siempre desde infinito
        for i in range(first, last + 1):
            if i > first:
                p._move(1, STEP)
            lv = p._sharp(3)
            for r in range(repeat):
                f = p.cam.capture(folder)
                meta["shots"].append({"file": f.name, "step": i, "repeat": r, "lv": lv})
            print(f"paso {i:+d}: Live View {lv:.1f}", flush=True)
        for r in range(af_shots):
            p._move(2 if r % 2 else 1, 250)
            try:
                lv = _af(p)
            except RuntimeError as e:
                print(f"  {e}")
                lv = 0.0
            f = p.cam.capture(folder)
            meta["shots"].append({"file": f.name, "step": None, "repeat": r, "lv": lv})
        print("autofoco: Live View " + ", ".join(f"{s['lv']:.1f}" for s in meta["shots"] if s["step"] is None))
    finally:
        try:
            _restore(p, t0.current, iso0.current)
        finally:
            (folder / "serie.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False, default=float),
                                               encoding="utf-8")
    return meta


def cmd_shoot(a) -> int:
    a.folder.mkdir(parents=True, exist_ok=True)
    p = _probe(a.folder)
    try:
        shoot(p, a.folder, a.repeat, a.af, a.force, a.first, a.last)
    finally:
        p.close()
    return 0


# ------------------------------------------------------------------ métricas


def _thumb(img: np.ndarray, parity: int) -> np.ndarray:
    g = cv2.resize(img[0::2, parity::2], None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    lg = cv2.GaussianBlur(np.log(np.maximum(g, 1.0)), (0, 0), 3)
    return ((lg - lg.mean()) / max(float(lg.std()), 1e-6)).astype(np.float32)


def register(ref: np.ndarray, cur: np.ndarray) -> tuple[np.ndarray, float]:
    """Transformación afín de px de `ref` a px de `cur` (miniaturas 1/8) y su correlación."""
    w = np.eye(2, 3, dtype=np.float32)
    cc, w = cv2.findTransformECC(ref, cur, w, cv2.MOTION_AFFINE,
                                 (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-6), None, 5)
    return w, float(cc)


def patch_values(p: np.ndarray, step_mm: float) -> dict:
    """Valores de un recorte de verdes N×N (grilla girada): media, energía de gradiente y banda del grano."""
    mean = float(p.mean())
    f, spec = G._radial(G._psd(p))
    f_mm = f / step_mm
    band = float(spec[(f_mm >= G.BAND[0]) & (f_mm <= G.BAND[1])].mean())
    floor = float(spec[f >= G.FLOOR_FRAC * 0.5].mean())
    grad = float((np.mean((p[2:] - p[:-2]) ** 2) + np.mean((p[:, 2:] - p[:, :-2]) ** 2)) / 2)
    return {"mean": mean, "grad": grad, "band": band, "floor": floor}


def _measure_one(args) -> dict:
    path, centers, ref_thumb, mag, holes = args
    img, parity, white = load_green(path)
    h, w = img.shape
    warp, cc = register(ref_thumb, _thumb(img, parity))
    step_mm = np.sqrt(2) * PIXEL_UM / mag / 1000.0
    out = {"file": Path(path).name, "cc": cc, "scale": float(np.sqrt(abs(np.linalg.det(warp[:, :2])))), "patches": {}}
    small = {}
    for key, (cx, cy) in centers.items():
        x, y = warp @ np.array([cx / 8, cy / 8, 1.0])
        p = G._patch(img, int(round(y * 8)), int(round(x * 8)), parity)
        if p is None:
            continue
        out["patches"][key] = patch_values(p, step_mm)
        small[key] = p.astype(np.float32)
    out["raw"] = small
    if holes:
        out["holes"] = hole_widths(load_lum(path))
    return out


def fit_noise(pairs: list[tuple[np.ndarray, np.ndarray]]) -> tuple[float, float]:
    """Varianza del ruido del sensor = k · señal + r, de tomas repetidas del mismo lugar."""
    x, y = [], []
    for a, b in pairs:
        d = a / a.mean() - b / b.mean()
        d = d[1:, 1:] - d[:-1, :-1]  # quita lo que no sea ruido fino (corrimientos mínimos)
        s = 1.4826 * np.median(np.abs(d - np.median(d)))
        m = (a.mean() + b.mean()) / 2
        x.append(m)
        y.append(s * s / 4 * m * m)  # dos restas: 4 varianzas
    x, y = np.array(x), np.array(y)
    k = float(np.median(y / x))
    if len(x) >= 6 and np.ptp(x) > 0.3 * x.mean():
        kk, r = np.polyfit(x, y, 1)
        if kk > 0 and r > 0:
            return float(kk), float(r)
    return k, 0.0


def judge(steps: list[int], values: np.ndarray, invert: bool = False) -> dict:
    """Criterio de la fase 9b. `values`: pasos × repeticiones. `invert`: menos es mejor (perforaciones)."""
    v = -values if invert else values
    mean = v.mean(axis=1)
    noise = float(np.median(np.ptp(v, axis=1))) if v.shape[1] > 1 else 0.0
    k = int(np.argmax(mean))
    peak = float(steps[k])
    if 0 < k < len(mean) - 1:
        den = mean[k - 1] - 2 * mean[k] + mean[k + 1]
        if den < 0:
            peak += 0.5 * (mean[k - 1] - mean[k + 1]) / den
    d = np.diff(mean)
    single = bool((d[:k] > -1.5 * noise).all() and (d[k:] < 1.5 * noise).all())
    drops = [float(mean[k] - mean[j]) for j in (k - 2, k + 2) if 0 <= j < len(mean)]
    drop = min(drops) if drops else 0.0
    return {"peak": peak, "inside": 0 < k < len(mean) - 1, "single": single, "noise": noise, "drop": drop,
            "snr": drop / noise if noise > 0 else float("inf"),
            "relative_drop": drop / abs(float(mean[k])) if mean[k] else 0.0}


def _surface(x, y):
    x, y = np.asarray(x) - 0.5, np.asarray(y) - 0.5
    return np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], axis=-1)


def focus_surface(xs, ys, peaks) -> dict:
    """Paso de mejor foco según el lugar del cuadro (inclinación + curvatura). Sin los recortes que se apartan."""
    m, z = _surface(xs, ys), np.asarray(peaks, float)
    ok = np.ones(len(z), bool)
    for _ in range(4):
        c = np.linalg.lstsq(m[ok], z[ok], rcond=None)[0]
        res = z - m @ c
        ok = np.abs(res) < max(3 * 1.4826 * float(np.median(np.abs(res[ok]))), 0.3)
    return {"coef": c.tolist(), "residual": float(np.std(res[ok])), "used": int(ok.sum()), "total": len(z)}


def analyze(folder: Path, workers: int = 4) -> dict:
    meta = json.loads((folder / "serie.json").read_text(encoding="utf-8"))
    shots = meta["shots"]
    mag = (meta.get("mount") or {}).get("magnification") or 0.625
    ref = next(s for s in shots if s["step"] == 0)
    img, parity, _ = load_green(folder / ref["file"])
    h, w = img.shape
    top = float(np.percentile(img[::4, ::4], 99.5))
    centers = {}
    for zone, (zx, zy) in ZONES.items():
        for i, (dx, dy) in enumerate(OFFSETS):
            cx, cy = int((zx + dx) * w), int((zy + dy) * h)
            p = G._patch(img, cy, cx, parity)
            if p is not None and G.LEVEL[0] <= float(p.mean()) / top <= G.LEVEL[1]:
                centers[f"{zone}/{i}"] = (cx, cy)
    thumb = _thumb(img, parity)
    jobs = [(str(folder / s["file"]), centers, thumb, mag, True) for s in shots]
    with ProcessPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(_measure_one, jobs))

    by = {}
    for s, r in zip(shots, res):
        by.setdefault(s["step"], []).append(r)
    pairs = [(rs[0]["raw"][k], rs[1]["raw"][k]) for st, rs in by.items() if st is not None and len(rs) > 1
             for k in rs[0]["raw"] if k in rs[1]["raw"]]
    kn, rn = fit_noise(pairs) if pairs else (0.0, 0.0)
    for r in res:
        r.pop("raw")
        for v in r["patches"].values():
            v["A"] = v["band"] - v["floor"]
            v["B"] = (v["grad"] - 2 * (kn * v["mean"] + rn)) / v["mean"] ** 2

    keep = [k for k in centers if all(k in r["patches"] for r in res)]  # lugares que entran en todas las tomas

    def value(r, zone, metric):
        v = [r["patches"][k][metric] for k in keep if zone in (None, k.split("/")[0])]
        return float(np.median(v)) if v else np.nan

    steps = sorted(k for k in by if k is not None)
    out = {"magnification": mag, "noise": [kn, rn], "steps": steps, "patches": len(keep), "curves": {}, "judge": {},
           "af": {}, "register_cc": min(r["cc"] for r in res),
           "scale": {str(st): float(np.mean([r["scale"] for r in by[st]])) for st in steps}}
    for metric in ("A", "B"):
        for zone in (None, *ZONES):
            arr = np.array([[value(r, zone, metric) for r in by[st]] for st in steps])
            if np.isnan(arr).any():
                continue
            name = f"{metric} {zone or 'todo'}"
            out["curves"][name] = arr.tolist()
            out["judge"][name] = judge(steps, arr)
            out["af"][name] = [value(r, zone, metric) for r in by.get(None, [])]
    arr = [[r["holes"]["center"] for r in by[st]] for st in steps]
    enough = min(r["holes"]["n"] for st in steps for r in by[st]) >= 3  # con menos no hay referencia
    if enough and all(v is not None for row in arr for v in row):
        out["curves"]["ref"] = arr
        out["ref_side"] = by[0][0]["holes"]["side"]
        out["judge"]["ref"] = judge(steps, np.array(arr), invert=True)
        out["af"]["ref"] = [r["holes"]["center"] for r in by.get(None, [])]
    out["surface"] = {}
    for metric in ("A", "B"):
        pts = []
        for k in keep:
            j = judge(steps, np.array([[r["patches"][k][metric] for r in by[st]] for st in steps]))
            if j["inside"]:
                pts.append((centers[k][0] / w, centers[k][1] / h, j["peak"]))
        if len(pts) < 12:
            continue
        f = out["surface"][metric] = focus_surface(*np.array(pts).T)
        if "ref" in out["judge"]:  # las perforaciones del medio, contra el borde interno de la fila
            yy = 0.985 if out["ref_side"] == "inf" else 0.015
            f["at_holes"] = float(np.mean(_surface(np.linspace(0.35, 0.65, 7), np.full(7, yy)) @ np.array(f["coef"])))
    out["holes"] = {str(st): [r["holes"] for r in by[st]] for st in steps}
    return out


def cmd_measure(a) -> int:
    d = analyze(a.folder, a.workers)
    (a.folder / "medicion.json").write_text(json.dumps(d, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    with open(a.folder / "medicion.csv", "w", newline="", encoding="utf-8") as fh:
        wr = csv.writer(fh)
        wr.writerow(["curva", "paso", "repeticion", "valor"])
        for name, arr in d["curves"].items():
            for st, row in zip(d["steps"], arr):
                for i, v in enumerate(row):
                    wr.writerow([name, st, i, f"{v:.6g}"])
    print(f"m = {d['magnification']}× · {d['patches']} recortes · registro mínimo {d['register_cc']:.3f} · "
          f"ruido {d['noise'][0]:.3g}·señal + {d['noise'][1]:.3g}")
    print(f"{'curva':<12}" + "".join(f"{s:>+8d}" for s in d["steps"]) + "   máximo  único  caída/ruido  caída a 2 pasos")
    for name, arr in d["curves"].items():
        m = np.array(arr).mean(axis=1)
        m = m if name == "ref" else m / m.max()
        j = d["judge"][name]
        print(f"{name:<12}" + "".join(f"{v:8.2f}" for v in m)
              + f"   {j['peak']:+6.2f}  {'sí' if j['single'] else 'NO':>5}  {j['snr']:11.1f}  {j['relative_drop']:.0%}")
    ref = d["judge"].get("ref")
    for name in ("A centro", "B centro"):
        vals = d["af"].get(name)
        if vals:
            best = np.array(d["curves"][name]).mean(axis=1).max()
            print(f"autofoco, {name}: " + ", ".join(f"{v / best:.2f}" for v in vals) + " del mejor paso")
    for metric in ("A", "B"):
        zs = {k[2:]: j for k, j in d["judge"].items() if k.startswith(metric + " ") and k != f"{metric} todo"}
        ok = [z for z, j in zs.items() if j["single"] and j["inside"] and j["snr"] >= 3]
        print(f"{metric}: cumplen {len(ok)} de {len(zs)} zonas" + (f" (no: {', '.join(z for z in zs if z not in ok)})"
              if len(ok) < len(zs) else ""))
        f = d["surface"].get(metric)
        if f:
            g = np.array(f["coef"])
            at = lambda x, y: float(_surface(x, y) @ g)  # noqa: E731
            print(f"   mejor paso: centro {at(.5, .5):+.1f}; esquinas {at(.1, .1):+.1f} {at(.9, .1):+.1f} / "
                  f"{at(.1, .9):+.1f} {at(.9, .9):+.1f} · residuo {f['residual']:.2f} ({f['used']}/{f['total']} recortes)")
            if ref:
                gap = f["at_holes"] - ref["peak"]
                print(f"   en las perforaciones: {f['at_holes']:+.2f} contra {ref['peak']:+.2f} medido "
                      f"({'cumple' if abs(gap) <= 1 else 'NO cumple'})")
    if not ref:
        print("Sin referencia: no se ven al menos 3 perforaciones medibles en todos los pasos.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("mount", help="verifica la distancia")
    s.add_argument("folder", type=Path, nargs="?")
    s = sub.add_parser("shoot", help="saca la serie")
    s.add_argument("folder", type=Path)
    s.add_argument("--repeat", type=int, default=2)
    s.add_argument("--af", type=int, default=5, help="tomas con autofoco")
    s.add_argument("--first", type=int, default=-SIDE, help="primer paso (negativo = hacia infinito)")
    s.add_argument("--last", type=int, default=SIDE)
    s.add_argument("--force", action="store_true", help="aunque esté demasiado cerca (piloto)")
    s = sub.add_parser("measure", help="mide una serie")
    s.add_argument("folder", type=Path)
    s.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")
    return {"mount": cmd_mount, "shoot": cmd_shoot, "measure": cmd_measure}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
