"""Foco del escaneo, medido en los bordes de las perforaciones.

Las perforaciones están en el plano del film y tienen bordes rectos y cortados
en limpio: lo que se ve borroso en ellas es el escaneo (foco, lente, movimiento),
no la foto original. Por cada lado de cada perforación se promedian los perfiles
perpendiculares a lo largo del borde (eso baja el ruido unas 10 veces) y se mide
el borde principal como el ancho a media altura de la derivada: no lo agrandan el
resplandor alrededor del agujero ni un segundo escalón (borde doble).

Las perforaciones quedan fuera del cuadro, a la misma distancia del centro del
lente que el borde del cuadro: las del medio (arriba y abajo) muestran el foco
del medio del borde largo del cuadro; las de las puntas, el de las esquinas.

Se mide en px del sensor. Con buen foco (y un lente que rinda en los bordes)
el borde principal mide ~3–5 px; sobre el half_size el piso es ~4 px.

Foco y lente se separan así: el desenfoque agranda por igual los dos lados de
una perforación (están a menos de 1 mm), pero las aberraciones fuera del eje
(coma, astigmatismo) agrandan más un lado que el otro, y más cuanto más lejos
del centro. Por eso el foco se lee en el lado más nítido de las perforaciones
del medio, y el resto ("borde del campo") muestra cómo rinde el lente.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

import cv2
import numpy as np

SHARP_PX = 5.0  # hasta acá: bien enfocado
SOFT_PX = 9.0  # hasta acá: aceptable; más: fuera de foco
UNEVEN = 1.5  # un lado 1,5× peor que el otro: foco desparejo
ASYM = 1.3  # lados opuestos de una perforación que difieren más: aberración, no foco ni movimiento
MIN_VISIBLE = 0.6  # alto / ancho a la vista: entera 1,4; en samples/ ~0,86; con el 50 mm a 0,64×, 0,4
WINDOW = 0.02  # ventana a cada lado del borde, fracción del lado corto de la foto
_SMOOTH_FWHM2 = 8 * np.log(2) * 0.5  # el suavizado [¼ ½ ¼] suma varianza 0,5

PIXEL_UM = 23.5e3 / 6000  # D3400: 3,92 µm por píxel
PITCH_UM = 4750.0  # paso entre perforaciones KS (35 mm)


def verdict_for(width: float | None) -> str:
    if width is None:
        return "sin perforaciones"
    return "bien" if width <= SHARP_PX else "aceptable" if width <= SOFT_PX else "fuera de foco"


# ------------------------------------------------------------- medición de un borde


def _edge_width(profile: np.ndarray) -> float | None:
    """Ancho a media altura de la derivada de un perfil que sube de oscuro a claro (el pico
    más alto cerca del centro). Para un desenfoque gaussiano es ~0,92 del ancho 10–90 %."""
    d = np.convolve(np.diff(profile), [0.25, 0.5, 0.25], mode="same")
    c = len(d) // 2
    lo, hi = c - len(d) // 3, c + len(d) // 3
    i = lo + int(np.argmax(d[lo:hi]))
    peak = d[i]
    span = float(profile.max() - profile.min())
    if peak <= 0 or span <= 0 or peak * 2 < 0.01 * span:
        return None
    half = peak / 2
    left = i
    while left > 0 and d[left] > half:
        left -= 1
    right = i
    while right < len(d) - 1 and d[right] > half:
        right += 1
    if left == 0 or right == len(d) - 1:
        return None  # el borde no entra en la ventana
    a = left + (half - d[left]) / max(d[left + 1] - d[left], 1e-9)
    b = right - (half - d[right]) / max(d[right - 1] - d[right], 1e-9)
    return float(np.sqrt(max((b - a) ** 2 - _SMOOTH_FWHM2, 0.0)))


def _hole_edges(lum: np.ndarray, x0: int, y0: int, x1: int, y1: int, half: int) -> dict[str, float]:
    """Borde principal de los 4 lados de una perforación con caja [x0, x1) × [y0, y1).

    "top"/"bottom" son bordes horizontales (miden el desenfoque vertical);
    "left"/"right", verticales (desenfoque horizontal).
    """
    h, w = lum.shape
    xs = np.arange(x0 + (x1 - x0) // 4, x1 - (x1 - x0) // 4)
    ys = np.arange(y0 + (y1 - y0) // 4, y1 - (y1 - y0) // 4)
    out = {}
    sides = {"top": (y0, 1, True), "bottom": (y1 - 1, -1, True), "left": (x0, 1, False), "right": (x1 - 1, -1, False)}
    for key, (pos, inward, horizontal) in sides.items():
        lim = h if horizontal else w
        inner = (y1 - y0) if horizontal else (x1 - x0)
        hw = min(half, inner // 2 - 1)  # sin llegar al otro lado del agujero
        along = xs if horizontal else ys
        a, b = pos - inward * hw, pos + inward * hw
        if len(along) < 8 or hw < 6 or min(a, b) < 0 or max(a, b) >= lim or pos <= 1 or pos >= lim - 2:
            continue  # perforación cortada por el borde de la foto: ese lado no es borde
        block = lum[min(a, b) : max(a, b) + 1][:, along] if horizontal else lum[along][:, min(a, b) : max(a, b) + 1]
        prof = block.mean(axis=1 if horizontal else 0).astype(np.float64)
        if inward < 0:
            prof = prof[::-1]  # siempre del film (oscuro) al agujero (claro)
        v = _edge_width(prof)
        if v is not None:
            out[key] = v
    return out


def _holes(lum: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Perforaciones enteras o cortadas (cajas), en la orientación del sensor."""
    h, w = lum.shape
    ref = float(np.percentile(lum, 99.8))
    if ref <= 0:
        return []
    n, _, st, _ = cv2.connectedComponentsWithStats((lum > 0.6 * ref).astype(np.uint8), connectivity=8)
    boxes = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in st[i])
        if not (2e-4 * h * w <= area <= 1e-2 * h * w):
            continue
        if not (0.4 <= bw / bh <= 2.5) or area < 0.7 * bw * bh:  # rectángulo de esquinas redondeadas
            continue
        if (y <= 1 and y + bh >= h - 1) or (x <= 1 and x + bw >= w - 1):
            continue
        boxes.append((x, y, bw, bh))
    return boxes


# ------------------------------------------------------------- mapa por zonas

ROWS = ("sup", "inf")
COLS = ("izq", "centro", "der")


@dataclass
class FocusMap:
    """Ancho del borde principal por zona y dirección, en px del sensor.

    zones["sup-centro"] = {"h": desenfoque vertical (bordes horizontales), "v": desenfoque horizontal,
                           "min"/"max": lado más nítido / más borroso de cada perforación,
                           "asym": cociente entre los lados izquierdo y derecho de cada perforación}
    """

    zones: dict = field(default_factory=dict)
    magnification: float | None = None
    holes: int = 0

    def get(self, zone: str, d: str) -> float | None:
        return (self.zones.get(zone) or {}).get(d)

    def all_widths(self) -> list[float]:
        return [z[d] for z in self.zones.values() for d in ("h", "v") if z.get(d) is not None]

    def focus(self) -> float | None:
        """El foco: lado más nítido de las perforaciones del medio (o de todas, si no hay)."""
        v = self._med([f"{r}-centro" for r in ROWS], "min")
        return v if v is not None else self._med([f"{r}-{c}" for r in ROWS for c in COLS], "min")

    def _med(self, zones: list[str], d: str | None = None) -> float | None:
        v = [self.get(z, dd) for z in zones for dd in ((d,) if d else ("h", "v"))]
        v = [x for x in v if x is not None]
        return float(np.median(v)) if v else None

    def lines(self) -> list[str]:
        out = []
        if self.magnification:
            out.append(f"Magnificación: {self.magnification:.2f}× (por el paso entre perforaciones)")
        cell = lambda v: f"{v:6.1f}" if v is not None else "     –"  # noqa: E731
        out.append("Borde de las perforaciones (px)    izquierda      centro       derecha")
        out.append("                                  horiz  vert  horiz  vert  horiz  vert")
        for r, name in (("sup", "arriba"), ("inf", "abajo")):
            row = "".join(f"{cell(self.get(f'{r}-{c}', 'v'))}{cell(self.get(f'{r}-{c}', 'h'))}" for c in COLS)
            out.append(f"  {name:<30}{row}")
        out.append("  horiz = desenfoque en sentido horizontal (bordes verticales); vert = en sentido vertical")
        return out

    def diagnosis(self) -> list[str]:
        """Lectura de los números (bien enfocado: hasta ~5 px)."""
        focus = self.focus()
        if focus is None:
            return ["No se ven perforaciones enteras para medir."]
        center = [f"{r}-centro" for r in ROWS]
        ends = [f"{r}-{c}" for r in ROWS for c in ("izq", "der")]
        field_w = float(np.median(self.all_widths()))
        c_all, e_all = self._med(center), self._med(ends)
        c_h, c_v = self._med(center, "h"), self._med(center, "v")
        e_h, e_v = self._med(ends, "h"), self._med(ends, "v")
        asym = self._med(ends, "asym")
        worst = self._med(ends, "max")
        notes = []
        if focus <= SHARP_PX:
            notes.append(f"Foco bien: en las perforaciones del medio, el lado más nítido mide {focus:.1f} px.")
        elif focus <= SOFT_PX:
            notes.append(f"Foco cerca pero no clavado: el lado más nítido de las perforaciones del medio mide "
                         f"{focus:.1f} px. Afiná el foco y volvé a medir.")
        else:
            notes.append(f"Foco corrido o movimiento: aun el lado más nítido de las perforaciones mide {focus:.1f} px.")
        motion = astig = False
        if c_h and c_v and max(c_h, c_v) > 1.4 * min(c_h, c_v):
            vert = c_h > c_v
            sharp_c, sharp_e = (c_v, e_v) if vert else (c_h, e_h)
            blur_e = e_h if vert else e_v
            # movimiento: el mismo sentido borroso en todo el campo y el otro igual de nítido en todos lados
            motion = bool(sharp_e and blur_e and blur_e > 1.4 * sharp_e and sharp_e < 1.4 * sharp_c
                          and not (asym and asym > ASYM))
            astig = not motion
        coma = asym is not None and asym > ASYM
        if (coma or astig) and worst and worst > 1.4 * focus:
            why = []
            if astig:
                why.append(f"en las perforaciones del medio el desenfoque vertical ({c_h:.1f} px) y el horizontal "
                           f"({c_v:.1f}) no son iguales, pero no es movimiento: en las puntas el sentido nítido "
                           "también se degrada")
            if coma:
                why.append(f"los dos lados de una misma perforación difieren {asym:.1f}×, cosa que el desenfoque no hace")
            notes.append(
                f"Lejos del centro el lente se degrada: en las puntas el lado más borroso de cada perforación mide "
                f"{worst:.1f} px (mediana de todos los bordes: {field_w:.1f}). " + _sentence("; ".join(why)) + " "
                "Es aberración del lente fuera del eje (astigmatismo, coma, curvatura de campo), típica de un gran "
                "angular usado a ~0,5× con tubo. No se arregla enfocando, y cerrar más que f/8 suma difracción: "
                "se arregla con un lente macro o de ampliadora.")
        elif c_all and e_all and e_all > 1.4 * c_all:
            notes.append(f"Las esquinas ({e_all:.1f} px) están peor que el medio ({c_all:.1f} px): curvatura de "
                         "campo o film combado. Enfocar a 2/3 del centro reparte mejor el foco.")
        if motion:
            d = "vertical" if c_h > c_v else "horizontal"
            notes.append(f"El desenfoque es mayor en sentido {d} en todas las zonas: movimiento o vibración de "
                         "la cámara (disparador a distancia o temporizador, y Live View).")
        for a, b, na, nb in (([f"{r}-izq" for r in ROWS], [f"{r}-der" for r in ROWS], "izquierdo", "derecho"),
                             ([f"sup-{c}" for c in COLS], [f"inf-{c}" for c in COLS], "de arriba", "de abajo")):
            ma, mb = self._med(a), self._med(b)
            if ma and mb and max(ma, mb) > UNEVEN * min(ma, mb):
                notes.append(f"El lado {na if ma > mb else nb} está peor ({max(ma, mb):.1f} contra {min(ma, mb):.1f} "
                             "px): la cámara no está paralela al negativo.")
        return notes


def focus_map(lin: np.ndarray, scale: float = 1.0) -> FocusMap:
    """Mapa de foco de una imagen lineal (float o uint16) en la orientación del sensor.

    `scale` pasa de píxeles de `lin` a píxeles del sensor (2 para half_size).
    """
    lum = lin.astype(np.float32).mean(axis=2) if lin.ndim == 3 else lin.astype(np.float32)
    h, w = lum.shape
    half = max(12, round(WINDOW * min(h, w)))
    acc: dict[str, dict[str, list[float]]] = {}
    centers = []
    holes = _holes(lum)
    shown = [bh / bw for x, _, bw, bh in holes if x > 1 and x + bw < w - 1]
    if not shown or np.median(shown) < MIN_VISIBLE:
        holes = []  # el cuadro casi llena la toma y apenas asoman: no representan el foco del cuadro (fase 9)
    for x, y, bw, bh in holes:
        e = _hole_edges(lum, x, y, x + bw, y + bh, half)
        if not e:
            continue
        cx, cy = x + bw / 2, y + bh / 2
        centers.append((cx, cy))
        zone = f"{'sup' if cy < h / 2 else 'inf'}-{'izq' if cx < w / 3 else 'der' if cx > 2 * w / 3 else 'centro'}"
        z = acc.setdefault(zone, {"h": [], "v": [], "min": [], "max": [], "asym": []})
        z["h"] += [e[k] * scale for k in ("top", "bottom") if k in e]
        z["v"] += [e[k] * scale for k in ("left", "right") if k in e]
        z["min"].append(min(e.values()) * scale)
        z["max"].append(max(e.values()) * scale)
        if "left" in e and "right" in e:
            z["asym"].append(max(e["left"], e["right"]) / max(min(e["left"], e["right"]), 0.5))
    mag = None
    for top in (True, False):
        xs = sorted(cx for cx, cy in centers if (cy < h / 2) == top)
        if len(xs) >= 3:
            d = np.diff(xs)
            m = np.median(d)
            d = d[(d > 0.6 * m) & (d < 1.4 * m)]
            if len(d):
                mag = round(float(np.median(d)) * scale * PIXEL_UM / PITCH_UM, 3)
                break
    return FocusMap(_median_zones(acc), mag, len(centers))


def _median_zones(acc: dict) -> dict:
    return {k: {d: (round(float(np.median(v)), 2) if v else None) for d, v in z.items()} for k, z in acc.items()}


def merge_maps(maps: list[FocusMap]) -> FocusMap:
    """Mapa del rollo: mediana por zona y dirección."""
    acc: dict[str, dict[str, list[float]]] = {}
    for m in maps:
        for k, z in m.zones.items():
            for d, v in z.items():
                if v is not None:
                    acc.setdefault(k, {}).setdefault(d, []).append(v)
    mags = [m.magnification for m in maps if m.magnification]
    return FocusMap(_median_zones(acc), round(float(np.median(mags)), 3) if mags else None, sum(m.holes for m in maps))


# ------------------------------------------------------------- resumen por foto (vista previa)


@dataclass
class FocusResult:
    width: float | None  # el foco: lado más nítido de las perforaciones del medio
    left: float | None  # mitad izquierda de la foto
    right: float | None  # mitad derecha
    holes: int
    verdict: str  # "bien" | "aceptable" | "fuera de foco" | "sin perforaciones"
    field: float | None = None  # todos los bordes (mediana): cómo rinde el lente lejos del centro
    method: int = 3  # mediciones de un método anterior no se usan

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "FocusResult | None":
        if not d or d.get("method", 1) != 3:
            return None
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    @property
    def uneven(self) -> bool:
        if not self.left or not self.right:
            return False
        return max(self.left, self.right) / min(self.left, self.right) > UNEVEN

    def message(self) -> str:
        if self.width is None:
            return "Foco sin medir: no se ven perforaciones enteras"
        txt = f"Foco: {self.width:.1f} px ({self.verdict})"
        if self.uneven:
            txt += f". Desparejo: izquierda {self.left:.1f} px, derecha {self.right:.1f} px"
        return txt


def summarize(m: FocusMap) -> FocusResult:
    widths = m.all_widths()
    width = m.focus()
    if width is None or not widths:
        return FocusResult(None, None, None, m.holes, verdict_for(None))

    def side(col):
        v = [m.get(f"{r}-{col}", d) for r in ROWS for d in ("h", "v")]
        v = [x for x in v if x is not None]
        return round(float(np.median(v)), 2) if v else None

    width = round(width, 2)
    return FocusResult(width, side("izq"), side("der"), m.holes, verdict_for(width),
                       field=round(float(np.median(widths)), 2))


def measure_focus(lin: np.ndarray, scale: float = 1.0) -> FocusResult:
    """Resumen del foco de una foto (lo que se guarda con la vista previa)."""
    return summarize(focus_map(lin, scale))


def needs_review(r: FocusResult | None) -> bool:
    """Va al filtro "revisar foco": fuera de foco o desparejo entre los lados. Sin medir: no."""
    return bool(r and r.width is not None and (r.verdict == "fuera de foco" or r.uneven))


def review_reason(r: FocusResult) -> str:
    """Texto corto para la marca de la miniatura."""
    return "Fuera de foco" if r.verdict == "fuera de foco" else "Foco desparejo"


def roll_focus(results: list[FocusResult | None]) -> FocusResult | None:
    """Resumen del rollo: medianas de las fotos que se pudieron medir."""
    ok = [r for r in results if r and r.width is not None]
    if not ok:
        return None

    def med(v):
        v = [x for x in v if x is not None]
        return round(float(np.median(v)), 2) if v else None

    width = med([r.width for r in ok])
    return FocusResult(width, med([r.left for r in ok]), med([r.right for r in ok]),
                       sum(r.holes for r in ok), verdict_for(width), field=med([r.field for r in ok]))


def focus_warning(roll: FocusResult | None) -> str | None:
    if roll is None or roll.width is None:
        return None
    if roll.verdict == "fuera de foco":
        return (f"el escaneo está fuera de foco: el lado más nítido de las perforaciones mide {roll.width:.0f} px "
                f"(bien enfocado: hasta {SHARP_PX:.0f} px). negconv focus --detalle dice dónde y por qué")
    if roll.uneven:
        return (f"el foco es desparejo entre los lados (izquierda {roll.left:.1f} px, derecha {roll.right:.1f} px): "
                "la cámara o el film no están paralelos")
    return None


def _sentence(txt: str) -> str:
    return txt[:1].upper() + txt[1:] + "."
