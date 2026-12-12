"""Operaciones de revisión de recortes sobre el estado del rollo.

Funciones puras sobre `RollState`, para la CLI y la interfaz (modo revisión):
aprobar, recorte manual, volver al automático, copiar al resto del rollo y
seleccionar fotos del lote. Quien llama guarda el estado con `save_state`.
"""

from __future__ import annotations

from .frame import FRAME_ASPECT, MAX_ANGLE, Crop, fit_aspect
from .state import RollState


def _frame(state: RollState, name: str) -> dict:
    if name in state.frames:
        return state.frames[name]
    for k, v in state.frames.items():  # aceptar sin extensión y sin distinguir mayúsculas
        if k.lower() == name.lower() or k.rsplit(".", 1)[0].lower() == name.lower():
            return v
    raise KeyError(f"no encuentro la foto {name!r} en el rollo")


def resolve(state: RollState, name: str) -> str:
    fr = _frame(state, name)
    return next(k for k, v in state.frames.items() if v is fr)


def get_crop(state: RollState, name: str) -> Crop | None:
    c = _frame(state, name).get("crop")
    return Crop.from_dict(c) if c else None


def needs_review(state: RollState) -> list[str]:
    """Fotos con recorte dudoso todavía sin aprobar, en el orden del rollo."""
    return [
        n for n, f in state.frames.items()
        if f.get("crop") and f["crop"].get("doubtful") and not f["crop"].get("approved")
    ]


def summary(state: RollState) -> tuple[int, int]:
    """(ok, para revisar), como en la barra de estado ("33 ok · 3 para revisar")."""
    pending = len(needs_review(state))
    total = sum(1 for f in state.frames.values() if f.get("crop"))
    return total - pending, pending


def approve(state: RollState, name: str, approved: bool = True) -> None:
    fr = _frame(state, name)
    if not fr.get("crop"):
        raise ValueError("la foto no tiene recorte")
    fr["crop"]["approved"] = approved


def set_manual_crop(
    state: RollState, name: str, rect: list[float], angle: float | None = None, aspect: str | None = None
) -> Crop:
    """Recorte manual. Con 3:2 se ajusta al mayor 3:2 centrado dentro de `rect`."""
    fr = _frame(state, name)
    cur = Crop.from_dict(fr["crop"]) if fr.get("crop") else Crop()
    angle = cur.angle if angle is None else float(angle)
    aspect = aspect or cur.aspect
    if abs(angle) > MAX_ANGLE:
        raise ValueError(f"el ángulo tiene que estar entre −{MAX_ANGLE:g}° y +{MAX_ANGLE:g}°")
    x0, y0, x1, y1 = (min(1.0, max(0.0, float(v))) for v in rect)
    if x1 - x0 < 0.05 or y1 - y0 < 0.05:
        raise ValueError("el recorte es demasiado chico")
    r = [x0, y0, x1, y1]
    if aspect == "3:2":
        w, h = state.canvas or (3, 2)
        r = fit_aspect(r, FRAME_ASPECT, w, h)
    crop = Crop(
        angle=round(angle, 2), rect=r, aspect=aspect, source="manual", doubtful=cur.doubtful,
        reasons=cur.reasons, detected_angle=cur.detected_angle, approved=cur.approved,
    )
    fr["crop"] = crop.to_dict()
    return crop


def reset_crop(state: RollState, name: str) -> Crop | None:
    """Vuelve al recorte automático y descarta la aprobación."""
    fr = _frame(state, name)
    auto = fr.get("auto_crop")
    fr["crop"] = dict(auto, approved=False) if auto else None
    return Crop.from_dict(fr["crop"]) if fr["crop"] else None


def copy_crop_to_all(state: RollState, name: str) -> int:
    """Aplica el recorte de `name` a las demás fotos del rollo (quedan como manuales)."""
    src = _frame(state, name).get("crop")
    if not src:
        raise ValueError("la foto no tiene recorte")
    n = 0
    for fr in state.frames.values():
        if fr is _frame(state, name):
            continue
        prev = fr.get("crop") or {}
        fr["crop"] = dict(
            src, source="manual", approved=prev.get("approved", False),
            doubtful=prev.get("doubtful", False), reasons=prev.get("reasons", []),
            detected_angle=prev.get("detected_angle", 0.0),
        )
        n += 1
    return n


def set_selected(state: RollState, names: list[str] | None, selected: bool = True) -> None:
    """Marca fotos para el lote; `names=None` aplica a todas."""
    targets = state.frames.values() if names is None else [_frame(state, n) for n in names]
    for fr in targets:
        fr["selected"] = selected


def selected(state: RollState) -> list[str]:
    return [n for n, f in state.frames.items() if f.get("selected", True)]


def rotate_frame(state: RollState, name: str, degrees: int) -> int:
    """Gira una foto sola (además de la orientación del rollo). Devuelve su giro propio."""
    fr = _frame(state, resolve(state, name))
    extra = (int(fr.get("rotate", 0)) + degrees) % 360
    if extra % 90:
        raise ValueError("el giro tiene que ser múltiplo de 90°")
    if extra:
        fr["rotate"] = extra
    else:
        fr.pop("rotate", None)
    return extra
