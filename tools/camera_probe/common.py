"""Base común de las pruebas de conexión: las seis operaciones, tiempos, tabla y JSON."""

from __future__ import annotations

import json
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path

OPS = [
    ("detect", "Detectar la cámara"),
    ("config", "Listar la configuración"),
    ("set", "Cambiar un parámetro"),
    ("capture", "Disparar"),
    ("download", "Bajar el NEF"),
    ("liveview", "Live View"),
]
NEEDS = {"config": "detect", "set": "detect", "capture": "detect", "download": "capture", "liveview": "detect"}


class Limited(Exception):
    """Funcionó, pero con un límite que hay que anotar."""


class Unsupported(Exception):
    """La cámara o la opción no lo permite (no es un error de programación)."""


@dataclass
class OpResult:
    op: str
    title: str
    status: str  # "funciona" | "con límites" | "no funciona" | "no se probó"
    seconds: float | None = None
    detail: str = ""
    error: str = ""


@dataclass
class ProbeReport:
    backend: str
    started: str
    results: list[OpResult] = field(default_factory=list)
    data: dict = field(default_factory=dict)


class Probe:
    """Cada opción de conexión implementa los métodos con el nombre de la operación.

    Cada método devuelve un texto corto con lo que pasó (o levanta Limited / Unsupported)
    y puede guardar lo que haga falta en `self.data` (va al JSON).
    """

    name = "?"

    def __init__(self, out_dir: Path, **opts):
        self.out_dir = Path(out_dir)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.opts = opts
        self.data: dict = {}

    def close(self) -> None:
        pass

    def run(self, ops: list[str] | None = None) -> ProbeReport:
        rep = ProbeReport(self.name, time.strftime("%Y-%m-%d %H:%M:%S"), data=self.data)
        status: dict[str, str] = {}
        try:
            for op, title in OPS:
                if ops and op not in ops:
                    continue
                need = NEEDS.get(op)
                if need and status.get(need, "funciona") not in ("funciona", "con límites"):
                    rep.results.append(OpResult(op, title, "no se probó", detail=f"falló «{need}»"))
                    status[op] = "no se probó"
                    continue
                t = time.perf_counter()
                try:
                    detail = getattr(self, op)() or ""
                    r = OpResult(op, title, "funciona", time.perf_counter() - t, detail)
                except Limited as e:
                    r = OpResult(op, title, "con límites", time.perf_counter() - t, str(e))
                except Unsupported as e:
                    r = OpResult(op, title, "no funciona", time.perf_counter() - t, str(e))
                except Exception as e:  # noqa: BLE001 - se anota todo, es una prueba
                    r = OpResult(op, title, "no funciona", time.perf_counter() - t,
                                 error=f"{type(e).__name__}: {e}")
                    self.data.setdefault("tracebacks", {})[op] = traceback.format_exc()
                status[op] = r.status
                rep.results.append(r)
                print(f"  {title}: {r.status}" + (f" ({r.seconds:.2f} s)" if r.seconds is not None else "")
                      + (f" · {r.detail}" if r.detail else "") + (f" · {r.error}" if r.error else ""), flush=True)
        finally:
            self.close()
        return rep


def to_markdown(rep: ProbeReport) -> str:
    lines = [f"### {rep.backend} ({rep.started})", "",
             "| Operación | Resultado | Tiempo | Detalle |", "|---|---|---|---|"]
    for r in rep.results:
        t = f"{r.seconds:.2f} s" if r.seconds is not None else "–"
        det = (r.detail + (" · " if r.detail and r.error else "") + r.error).replace("|", "\\|")
        lines.append(f"| {r.title} | {r.status} | {t} | {det} |")
    return "\n".join(lines) + "\n"


def save(rep: ProbeReport, out_dir: Path) -> tuple[Path, Path]:
    stamp = rep.started.replace(":", "").replace(" ", "-")
    js = Path(out_dir) / f"{rep.backend}-{stamp}.json"
    md = js.with_suffix(".md")
    js.write_text(json.dumps(asdict(rep), indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    md.write_text(to_markdown(rep), encoding="utf-8")
    return js, md
