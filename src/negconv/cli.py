"""CLI de negconv.

    negconv convert <carpeta> --film c41|ecn2|bw [--flip] [--rotate 90] [--demosaic fast|quality]
    negconv review <carpeta>                    fotos con recorte dudoso
    negconv crop <carpeta> FOTO [--rect ...] [--angle ...] [--auto] [--approve] [--copy-to-all]
    negconv bench <carpeta> [--limit N]
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

import numpy as np

from .core import review as RV
from .core import roll as R
from .core.base import BaseNotFound, load_base_file
from .core.frame import MARGIN, Crop
from .core.invert import stats_current
from .core.state import load_state, save_state


def _parse_rect(s: str):
    try:
        name, coords = s.rsplit(":", 1)
        x, y, w, h = (int(v) for v in coords.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("formato: FOTO:x,y,ancho,alto (p. ej. _DSC7600.NEF:120,40,200,80)")
    return name, (x, y, w, h)


def _parse_norm_rect(s: str):
    try:
        v = [float(x) for x in s.split(",")]
        assert len(v) == 4
    except (ValueError, AssertionError):
        raise argparse.ArgumentTypeError("formato: x0,y0,x1,y1 normalizados de 0 a 1 (p. ej. 0.1,0.08,0.92,0.9)")
    return v


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="negconv", description="Conversor de negativos NEF a positivos PNG o JPG.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("convert", help="convierte un rollo (una carpeta de NEF)")
    c.add_argument("folder", type=Path)
    c.add_argument("--film", choices=["c41", "ecn2", "bw"], required=True, help="tipo de película del rollo")
    c.add_argument("--flip", action="store_true", help="espejado horizontal de todo el rollo")
    c.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0, help="rotación horaria del rollo")
    c.add_argument("--demosaic", choices=["fast", "quality"], default="fast", help="por defecto fast (rápido)")
    c.add_argument("--format", choices=["png", "jpg"], default=None,
                   help="png: 16 bits ProPhoto, para editar · jpg: 8 bits sRGB, para ver "
                        "(por defecto el guardado para el rollo, o png; se guarda en el rollo)")
    g = c.add_mutually_exclusive_group()
    g.add_argument("--base-rect", type=_parse_rect, metavar="FOTO:x,y,w,h",
                   help="base manual: zona sin imagen (píxeles de resolución completa, sin rotar)")
    g.add_argument("--base-file", type=Path, help='base manual: JSON {"rgb":[r,g,b]} o un .negconv.json')
    c.add_argument("--aspect", choices=["3:2", "libre"], default="3:2", help="proporción del recorte automático")
    c.add_argument("--margin", type=float, default=MARGIN,
                   help=f"margen del recorte hacia adentro, fracción del lado corto (por defecto {MARGIN})")
    c.add_argument("--out", type=Path, default=None,
                   help="carpeta de salida (por defecto la guardada para el rollo, o <rollo>/convertidos)")
    c.add_argument("--ev", type=float, default=None,
                   help="compensación de exposición del rollo en pasos, de -2 a 2 (se guarda en el rollo)")
    c.add_argument("--changed", action="store_true",
                   help="exportar solo las fotos nuevas o que cambiaron desde la última exportación")
    c.add_argument("--no-crop", action="store_true", help="exportar la foto entera, sin recortar ni enderezar")
    c.add_argument("--workers", type=int, default=None, help=f"procesos en paralelo (por defecto {R.default_workers()})")
    c.add_argument("--reanalyze", action="store_true",
                   help="recalcular base, estadísticas y recortes automáticos (los manuales se conservan)")
    c.add_argument("--no-metadata", action="store_true", help="no copiar fecha ni cámara del NEF")
    c.add_argument("--debug", action="store_true", help="guardar imágenes con la base y el recorte detectados")
    c.add_argument("--only", nargs="*", default=None, metavar="FOTO",
                   help="exportar solo estas fotos (por defecto, las seleccionadas)")

    r = sub.add_parser("review", help="lista las fotos con recorte dudoso")
    r.add_argument("folder", type=Path)
    r.add_argument("--all", action="store_true", help="mostrar todas las fotos, no solo las dudosas")

    k = sub.add_parser("crop", help="ajusta el recorte de una foto (requiere un convert previo)")
    k.add_argument("folder", type=Path)
    k.add_argument("photo")
    k.add_argument("--rect", type=_parse_norm_rect, metavar="x0,y0,x1,y1",
                   help="recorte manual normalizado sobre la imagen enderezada")
    k.add_argument("--angle", type=float, help="corrección de ángulo en grados (−5 a 5)")
    k.add_argument("--aspect", choices=["3:2", "libre"])
    k.add_argument("--auto", action="store_true", help="volver al recorte automático")
    k.add_argument("--approve", action="store_true", help="aprobar el recorte")
    k.add_argument("--copy-to-all", action="store_true", help="copiar este recorte al resto del rollo")

    f = sub.add_parser("focus", help="mide el foco del escaneo en el borde de las perforaciones")
    f.add_argument("paths", type=Path, nargs="+", help="NEF sueltos o carpetas")
    f.add_argument("--detalle", action="store_true",
                   help="mapa por zona y dirección y diagnóstico, a resolución completa (con un solo NEF, siempre)")
    f.add_argument("--workers", type=int, default=None)

    c = sub.add_parser("camera", help="cámara por USB: muestra los parámetros; con --disparar saca una toma y mide el foco")
    c.add_argument("--disparar", type=Path, metavar="CARPETA", help="disparar y bajar la toma a esta carpeta")
    c.add_argument("--borrar", action="store_true", help="borrar la toma de la tarjeta después de bajarla")

    b = sub.add_parser("bench", help="mide tiempos por etapa con los NEF de una carpeta")
    b.add_argument("folder", type=Path)
    b.add_argument("--film", choices=["c41", "ecn2", "bw"], default="c41")
    b.add_argument("--limit", type=int, default=8, help="fotos medidas en serie (por defecto 8)")
    b.add_argument("--workers", type=int, default=None)
    b.add_argument("--out", type=Path, default=None, help="carpeta de salida (por defecto una temporal)")
    return ap


def cmd_camera(a) -> int:
    import time

    from .core.camera.base import CameraError, NotConnected
    from .core.camera.nikon import open_nikon
    from .core.capture import check_shot

    try:
        cam = open_nikon()
        info = cam.connect()
    except NotConnected as e:
        print(e)
        return 3
    except CameraError as e:
        print(f"No pude conectar: {e}")
        return 4
    try:
        print(f"{info.model} (firmware {info.version})")
        for s in cam.settings().values():
            print(f"  {s.label:<22}{s.text():<16}{'' if s.writable else '(solo lectura)'}")
        if a.disparar is None:
            return 0
        a.disparar.mkdir(parents=True, exist_ok=True)
        t = time.perf_counter()
        try:
            cam.liveview_start()  # apagado, con el lente en M/A la cámara reenfoca al disparar
        except CameraError as e:
            print(f"Sin Live View ({e}): si el lente está en M/A, puede reenfocar al disparar")
        path = cam.capture(a.disparar, a.borrar)
        print(f"Toma: {path} ({time.perf_counter() - t:.1f} s)")
    except CameraError as e:
        print(f"Error: {e}")
        return 4
    finally:
        cam.close()
    chk = check_shot(path)
    print(f"{chk.result.message()} · medido en {chk.seconds:.1f} s")
    for line in chk.map.lines() if chk.grain is None else ():
        print(line)
    for n in chk.notes:
        print("- " + n)
    return 0


def _printer():
    def on_event(e: R.ProgressEvent):
        if e.stage in (R.DONE, R.ERROR, R.CANCELLED):
            extra = f" ({e.message})" if e.message else ""
            print(f"  {e.name}: {e.stage}{extra}", flush=True)
    return on_event


def cmd_convert(a) -> int:
    folder: Path = a.folder
    files = R.list_nefs(folder)
    if not files:
        print(f"No hay NEF en {folder}", file=sys.stderr)
        return 2
    print(f"Rollo: {folder} — {len(files)} fotos — película {a.film}")

    prev = load_state(folder)
    manual = a.base_rect is not None or a.base_file is not None
    reuse = (
        prev is not None and not a.reanalyze and not manual and prev.film == a.film and stats_current(prev.stats) and prev.base
        and prev.aspect == a.aspect and abs(prev.margin - a.margin) < 1e-9
        and set(prev.frames) == {p.name for p in files}
        and all(f.get("auto_crop") for f in prev.frames.values())
    )
    if reuse:
        state = prev
        state.rotate, state.flip = a.rotate, a.flip
        print("Uso base, estadísticas y recortes guardados en .negconv.json (--reanalyze para recalcular)")
    else:
        t = time.perf_counter()
        print("Analizando el rollo (half_size)…", flush=True)
        try:
            res = R.analyze_roll(
                files, a.film,
                base_rect=a.base_rect,
                base_rgb=load_base_file(a.base_file) if a.base_file else None,
                workers=a.workers, aspect=a.aspect, margin=a.margin,
                neutral=prev.neutral if prev else None,  # gris elegido en la interfaz
            )
        except (BaseNotFound, ValueError, OSError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 3
        print(f"  listo en {time.perf_counter() - t:.1f} s")
        print(f"  base ({res.base_source}): {np.round(res.base.rgb, 4).tolist()}  confianza {res.base.confidence:.2f}")
        print(f"  densidades negro {np.round(res.stats.lo, 3).tolist()}  blanco {np.round(res.stats.hi, 3).tolist()}")
        for w in res.warnings:
            print(f"  aviso: {w}")
        state = res.to_state(a.film, a.rotate, a.flip, previous=prev)
        if a.debug:
            _write_debug(folder, res)
    if a.format is not None:
        state.export_format = a.format
    if a.ev is not None:
        state.compensation = round(min(max(a.ev, -2.0), 2.0), 2)
    save_state(folder, state)

    ok, pending = RV.summary(state)
    print(f"  recorte: {ok} ok · {pending} para revisar" + (" (negconv review para verlas)" if pending else ""))

    out_dir = Path(a.out) if a.out else Path(state.output_dir) if state.output_dir else folder / R.OUTPUT_DIR
    if a.only:
        wanted = {s.lower() for s in a.only}
        sel = [p for p in files if p.name.lower() in wanted or p.stem.lower() in wanted]
    else:
        chosen = set(RV.selected(state))
        sel = [p for p in files if p.name in chosen]
    jobs = R.make_jobs(sel, out_dir, state, a.demosaic, metadata=not a.no_metadata, crop=not a.no_crop)
    if a.changed:
        current = [j for j in jobs if R.export_status(state, j) == R.CURRENT]
        jobs = [j for j in jobs if j not in current]
        if current:
            print(f"  {len(current)} ya están al día: se saltean")
        if not jobs:
            print("Nada para exportar.")
            return 0
    print(f"Exportando {len(jobs)} fotos a {out_dir} …", flush=True)
    t = time.perf_counter()
    cancel = R.CancelToken()
    try:
        results = R.export_roll(jobs, workers=a.workers, on_event=_printer(), cancel=cancel)
    except KeyboardInterrupt:
        cancel.cancel()
        print("Cancelado.")
        return 130
    errors = [r for r in results if "error" in r]
    R.record_exports(state, jobs, results)
    save_state(folder, state)
    report = R.write_error_report(out_dir, results)
    print(f"Listo: {len(results) - len(errors)} {state.export_format.upper()} en {time.perf_counter() - t:.1f} s"
          + (f", {len(errors)} con error (detalle en {report})" if errors else ""))
    return 1 if errors else 0


def _fmt_crop(c: Crop) -> str:
    t, r, b, l = (f"{v * 100:.1f}" for v in c.margins)
    return f"ángulo {c.angle:+.1f}° · bordes sup {t} der {r} inf {b} izq {l} % · {c.aspect} · {c.source}"


def cmd_review(a) -> int:
    state = load_state(a.folder)
    if state is None or not state.frames:
        print("Ese rollo no tiene estado: corré primero negconv convert", file=sys.stderr)
        return 2
    ok, pending = RV.summary(state)
    print(f"{ok} ok · {pending} para revisar")
    names = list(state.frames) if a.all else RV.needs_review(state)
    for n in names:
        c = RV.get_crop(state, n)
        if c is None:
            print(f"  {n}: sin recorte")
            continue
        mark = "aprobada" if c.approved else ("REVISAR" if c.doubtful else "ok")
        print(f"  {n}: {mark} · {_fmt_crop(c)}")
        if c.doubtful and c.reasons:
            print(f"      motivo: {'; '.join(c.reasons)}")
    return 0


def cmd_crop(a) -> int:
    state = load_state(a.folder)
    if state is None or not state.frames:
        print("Ese rollo no tiene estado: corré primero negconv convert", file=sys.stderr)
        return 2
    try:
        name = RV.resolve(state, a.photo)
        if a.auto:
            RV.reset_crop(state, name)
        if a.rect is not None or a.angle is not None or a.aspect:
            cur = RV.get_crop(state, name)
            RV.set_manual_crop(state, name, a.rect or (cur.rect if cur else [0, 0, 1, 1]), a.angle, a.aspect)
        if a.approve:
            RV.approve(state, name)
        if a.copy_to_all:
            n = RV.copy_crop_to_all(state, name)
            print(f"recorte copiado a {n} fotos")
    except (KeyError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 3
    save_state(a.folder, state)
    c = RV.get_crop(state, name)
    print(f"{name}: {_fmt_crop(c)}" + (" · aprobada" if c.approved else ""))
    return 0


def _write_debug(folder: Path, res: R.AnalysisResult) -> None:
    """Base (verde) y recorte (ámbar; rojo si es dudoso) sobre la imagen reducida sin enderezar."""
    import cv2

    from .core.base import BLOCK

    d = folder / R.OUTPUT_DIR / "_debug"
    d.mkdir(parents=True, exist_ok=True)
    for f in res.frames:
        img = np.clip(f.small * f.gain / max(res.backlight or [1.0]), 0, 1) ** (1 / 2.2)
        vis = (img[..., ::-1] * 255).astype(np.uint8).copy()
        h, w = vis.shape[:2]
        if f.base is not None and f.base.mask is not None:
            for gy, gx in zip(*np.nonzero(f.base.mask)):
                cv2.rectangle(vis, (gx * BLOCK, gy * BLOCK), (gx * BLOCK + BLOCK - 1, gy * BLOCK + BLOCK - 1), (0, 255, 0), 1)
        if f.crop is not None:
            x0, y0, x1, y1 = f.crop.rect
            pts = np.array([[x0 * w, y0 * h], [x1 * w, y0 * h], [x1 * w, y1 * h], [x0 * w, y1 * h]], np.float32)
            m = cv2.invertAffineTransform(cv2.getRotationMatrix2D((w / 2, h / 2), f.crop.angle, 1.0))
            poly = cv2.transform(pts[None], m)[0].round().astype(np.int32)
            color = (0, 0, 255) if f.crop.doubtful else (67, 164, 229)
            cv2.polylines(vis, [poly], True, color, 2)
            cv2.putText(vis, f"{f.crop.angle:+.1f}", (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
        cv2.imwrite(str(d / (Path(f.name).stem + ".png")), vis)
    print(f"  imágenes de depuración en {d}")


def cmd_bench(a) -> int:
    import shutil
    import tempfile

    from .core.develop import develop, develop_u16, read_daylight_wb
    from .core.state import RollState

    files = R.list_nefs(a.folder)
    if not files:
        print(f"No hay NEF en {a.folder}", file=sys.stderr)
        return 2
    n = min(a.limit, len(files))
    sample = files[:n]
    wb = read_daylight_wb(files[0])
    print(f"Benchmark: {len(files)} NEF en {a.folder}; {n} medidas en serie; workers={a.workers or R.default_workers()}")

    def timed(fn, *args, **kw):
        t = time.perf_counter()
        fn(*args, **kw)
        return time.perf_counter() - t

    develop_u16(sample[0], wb, half_size=True)  # calentar
    half = [timed(develop, p, wb, half_size=True) for p in sample]

    with tempfile.TemporaryDirectory() as tmp:
        out = a.out or Path(tmp)
        t = time.perf_counter()
        res = R.analyze_roll(files, a.film, wb=wb, workers=a.workers)
        t_analysis = time.perf_counter() - t
        state: RollState = res.to_state(a.film, 0, False)

        serial = {}
        for mode in ("fast", "quality"):
            jobs = R.make_jobs(sample, out / mode, state, mode, metadata=True)
            serial[mode] = [R.export_one(j) for j in jobs]

        shutil.rmtree(out / "fast", ignore_errors=True)
        shutil.rmtree(out / "quality", ignore_errors=True)

        def parallel(mode):
            d = out / f"parallel_{mode}"
            t = time.perf_counter()
            R.export_roll(R.make_jobs(files, d, state, mode, metadata=True), workers=a.workers)
            dt = time.perf_counter() - t
            shutil.rmtree(d, ignore_errors=True)  # 24 MP en PNG de 16 bits: ~100 MB por foto
            return dt

        t_parallel = parallel("quality")
        t_parallel_fast = parallel("fast")

    def row(label, xs):
        print(f"  {label:<34} {statistics.median(xs):6.2f} s  (mín {min(xs):.2f}, máx {max(xs):.2f})")

    print("\nPor foto (mediana, en serie):")
    row("revelado half_size", half)
    for mode in ("fast", "quality"):
        rs = serial[mode]
        row(f"revelado completo ({mode})", [r["develop"] for r in rs])
        row(f"inversión + orientación ({mode})", [r["invert"] for r in rs])
        row(f"escritura {state.export_format.upper()} ({mode})", [r["write"] for r in rs])
        row(f"total por foto ({mode})", [r["total"] for r in rs])
    k = len(files)
    print(f"\nRollo de {k} fotos:")
    print(f"  análisis (pasada 1, paralelo)      {t_analysis:6.1f} s")
    print(f"  exportación paralela (quality)     {t_parallel:6.1f} s  ({t_parallel / k:.2f} s/foto)")
    print(f"  exportación paralela (fast)        {t_parallel_fast:6.1f} s  ({t_parallel_fast / k:.2f} s/foto)")
    print(f"  total análisis + export (quality)  {t_analysis + t_parallel:6.1f} s")
    print(f"  estimado 36 fotos (quality)        {(t_analysis + t_parallel) * 36 / k:6.1f} s")
    return 0


def _focus_one(args):
    from .core.develop import develop_u16, read_daylight_wb
    from .core.focus import focus_map
    path, full = args
    wb = read_daylight_wb(path)
    if full:  # resolución completa: sin el piso de ~4 px del half_size, para comparar tomas de prueba
        return path, focus_map(develop_u16(path, wb, demosaic="quality"), 1.0)
    return path, focus_map(develop_u16(path, wb, half_size=True), 2.0)


def _px(v) -> str:
    return "–" if v is None else f"{v:.1f}"


def cmd_focus(a) -> int:
    from concurrent.futures import ProcessPoolExecutor

    from .core.focus import SHARP_PX, SOFT_PX, merge_maps, needs_review, review_reason, summarize
    files = []
    for p in a.paths:
        files += sorted(R.list_nefs(p)) if p.is_dir() else [p]
    if not files:
        print("No hay NEF para medir.")
        return 1
    detail = a.detalle or len(files) == 1
    print(f"Foco = lado más nítido de las perforaciones del medio (px del sensor): bien ≤ {SHARP_PX:.0f}, "
          f"aceptable ≤ {SOFT_PX:.0f}"
          + (" · resolución completa" if detail else ""))
    maps, rows, flagged = [], [], []
    with ProcessPoolExecutor(max_workers=a.workers or R.default_workers()) as ex:
        for path, m in ex.map(_focus_one, [(str(f), detail) for f in files]):
            maps.append(m)
            r = summarize(m)
            name = Path(path).name
            if r.width is None:
                print(f"  {name}: sin medir (no se ven perforaciones enteras)")
                continue
            rows.append((r.width, name))
            if needs_review(r):
                flagged.append(f"{name} ({review_reason(r).lower()})")
            print(f"  {name}: foco {r.width:5.1f} px  {r.verdict:<13} borde del campo {_px(r.field)} · "
                  f"izq. {_px(r.left)} · der. {_px(r.right)}")
    if not rows:
        print("No se pudo medir: ninguna foto muestra perforaciones enteras. Con el cuadro casi lleno, "
              "usá el autofoco o la serie de foco de la pantalla Captura.")
        return 1
    if len(rows) > 1:
        rows.sort()
        print(f"La más nítida: {rows[0][1]} ({rows[0][0]:.1f} px) · la menos: {rows[-1][1]} ({rows[-1][0]:.1f} px)")
    print("Para revisar: " + ", ".join(flagged) if flagged else "Para revisar: ninguna")
    if detail:
        m = merge_maps(maps)
        print()
        for line in m.lines():
            print(line)
        print()
        for note in m.diagnosis():
            print("- " + note)
    else:
        print("Para ver dónde y por qué: negconv focus --detalle (más lento, a resolución completa).")
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # consolas y tuberías en cp1252: "≤", "→"… no rompen
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    a = _parser().parse_args(argv)
    cmds = {"convert": cmd_convert, "review": cmd_review, "crop": cmd_crop, "focus": cmd_focus, "bench": cmd_bench,
            "camera": cmd_camera}
    return cmds[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
