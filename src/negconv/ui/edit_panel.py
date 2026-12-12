"""Paneles de edición: revelado de la foto (visor) y copia del rollo (pantalla Rollo).

Los deslizadores muestran el valor al instante y avisan al controlador con una pequeña
espera (el render de la vista previa tarda); doble clic vuelve al valor por defecto.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QScrollArea, QSlider, QVBoxLayout, QWidget

from ..core.edit import Edit
from ..core.invert import PROFILES, Print
from . import theme as T
from .controller import Controller
from .widgets import button, hbox, label, section, separator

STEPS = 200  # posiciones del deslizador entre mínimo y máximo
DEBOUNCE_MS = 120


@dataclass(frozen=True)
class Param:
    key: str  # campo de Edit, o "print.<campo>" para la copia
    text: str
    lo: float
    hi: float
    default: float = 0.0
    fmt: str = "{:+.2f}"
    tip: str = ""
    color_only: bool = False  # se oculta en B/N


# ------------------------------------------------------------------ definiciones

PHOTO_PRINT_PARAMS = [
    Param("print.dmax", "Dmax", -0.5, 0.5, tip="Rango de densidad del negativo. Más: copia más suave; menos: más dura."),
    Param("print.grade", "Grado del papel", -0.8, 0.8, tip="Contraste de la copia, como cambiar de grado de papel."),
    Param("print.black", "Negro del papel", -0.05, 0.05, fmt="{:+.3f}",
          tip="Más: sombras más hundidas. Menos: negros levantados."),
    Param("print.gloss", "Brillo del papel", -0.12, 0.12, fmt="{:+.2f}",
          tip="Dónde empiezan a comprimirse las luces. Más: luces más brillantes y duras."),
    Param("print.hi_red", "Luces: cian ↔ rojo", -1, 1, color_only=True, tip="Balance de color de las luces."),
    Param("print.hi_blue", "Luces: amarillo ↔ azul", -1, 1, color_only=True),
    Param("print.lo_red", "Sombras: cian ↔ rojo", -1, 1, color_only=True, tip="Balance de color de las sombras."),
    Param("print.lo_blue", "Sombras: amarillo ↔ azul", -1, 1, color_only=True),
]

SECTIONS = [
    ("Exposición y color", [
        Param("exposure", "Exposición", -3, 3, fmt="{:+.2f} EV", tip="Como abrir o cerrar el diafragma al copiar."),
        Param("temperature", "Temperatura", -1, 1, color_only=True, tip="Más: más cálida. Menos: más fría."),
        Param("tint", "Tinte", -1, 1, color_only=True, tip="Más: más magenta. Menos: más verde."),
    ]),
    ("Copia de esta foto", PHOTO_PRINT_PARAMS),
    ("Tono", [
        Param("contrast", "Contraste", -1, 1, tip="Alrededor del gris medio, sin cambiar los colores."),
        Param("highlights", "Luces", -1, 1, tip="Baja o sube las zonas claras con una máscara que respeta los bordes."),
        Param("shadows", "Sombras", -1, 1, tip="Levanta o hunde las zonas oscuras."),
    ]),
    ("Color", [
        Param("saturation", "Saturación", -1, 1, color_only=True),
        Param("vibrance", "Vibrance", -1, 1, color_only=True, tip="Satura más lo que tiene poco color."),
        Param("split_shadow", "Virado de sombras", 0, 1, fmt="{:.2f}", color_only=True),
        Param("split_shadow_hue", "Tono de sombras", 0, 360, default=220, fmt="{:.0f}°", color_only=True),
        Param("split_highlight", "Virado de luces", 0, 1, fmt="{:.2f}", color_only=True),
        Param("split_highlight_hue", "Tono de luces", 0, 360, default=45, fmt="{:.0f}°", color_only=True),
    ]),
    ("Detalle", [
        Param("local_contrast", "Contraste local", -1, 1, tip="Detalle de escala media (claridad)."),
        Param("sharpen", "Enfoque", 0, 1, fmt="{:.2f}", tip="Se ve a partir del zoom 1:1; en la exportación, siempre."),
        Param("denoise", "Ruido", 0, 1, fmt="{:.2f}", tip="Suaviza el grano de luminancia."),
        Param("denoise_color", "Ruido de color", 0, 1, fmt="{:.2f}", color_only=True),
    ]),
]

ROLL_PRINT_PARAMS = [
    Param("dmax", "Dmax", 0.6, 1.6, default=1.0, fmt="{:.2f}", tip="Rango de densidad del negativo del rollo."),
    Param("grade", "Grado del papel", 0.5, 2.0, default=1.0, fmt="{:.2f}", tip="Contraste de la copia."),
    Param("black", "Negro del papel", -0.05, 0.1, fmt="{:+.3f}"),
    Param("gloss", "Brillo del papel", 0.7, 0.97, default=0.85, fmt="{:.2f}"),
    Param("hi_red", "Luces: cian ↔ rojo", -1, 1, color_only=True),
    Param("hi_blue", "Luces: amarillo ↔ azul", -1, 1, color_only=True),
    Param("lo_red", "Sombras: cian ↔ rojo", -1, 1, color_only=True),
    Param("lo_blue", "Sombras: amarillo ↔ azul", -1, 1, color_only=True),
]


# ------------------------------------------------------------------ deslizador


class ParamSlider(QWidget):
    """Nombre, valor y deslizador. `changed(key, valor)` llega con una pequeña espera."""

    changed = Signal(str, float)

    def __init__(self, p: Param):
        super().__init__()
        self.p = p
        self.title = QLabel(p.text)
        self.value_label = label("", "muted", mono=12)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, STEPS)
        self.slider.setPageStep(STEPS // 20)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        if p.tip:
            self.setToolTip(p.tip + "\nDoble clic: volver a cero.")
        else:
            self.setToolTip("Doble clic: volver a cero.")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addLayout(hbox(self.title, None, self.value_label))
        lay.addWidget(self.slider)
        self._timer = QTimer(self, singleShot=True, interval=DEBOUNCE_MS)
        self._timer.timeout.connect(lambda: self.changed.emit(self.p.key, self.value()))
        self.slider.valueChanged.connect(self._moved)
        self.set_value(p.default)

    def value(self) -> float:
        p = self.p
        v = p.lo + (p.hi - p.lo) * self.slider.value() / STEPS
        return p.default if abs(v - p.default) < (p.hi - p.lo) / STEPS / 2 else round(v, 4)

    def set_value(self, v: float) -> None:
        """Desde el estado (no avisa)."""
        if self._timer.isActive():
            return  # el usuario lo está moviendo
        p = self.p
        pos = round((min(max(v, p.lo), p.hi) - p.lo) / (p.hi - p.lo) * STEPS)
        self.slider.blockSignals(True)
        self.slider.setValue(pos)
        self.slider.blockSignals(False)
        self._show(v)

    def _show(self, v: float) -> None:
        self.value_label.setText(self.p.fmt.format(v))
        changed = abs(v - self.p.default) > 1e-6
        self.title.setStyleSheet(f"color: {T.ACCENT_LIGHT};" if changed else "")
        if self.p.key.endswith("_hue"):
            c = QColor.fromHsvF((v % 360) / 360, 0.7, 0.95)
            self.value_label.setStyleSheet(f"color: {c.name()};")

    def _moved(self, _pos: int) -> None:
        self._show(self.value())
        self._timer.start()

    def mouseDoubleClickEvent(self, e) -> None:  # noqa: N802
        self._timer.stop()
        self.set_value(self.p.default)
        self.changed.emit(self.p.key, self.p.default)


def _scroll(inner: QWidget) -> QScrollArea:
    sc = QScrollArea()
    sc.setWidgetResizable(True)
    sc.setFrameShape(QFrame.Shape.NoFrame)
    sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sc.setWidget(inner)
    sc.setStyleSheet("QScrollArea { background: transparent; } QScrollArea > QWidget > QWidget { background: transparent; }")
    return sc


# ------------------------------------------------------------------ revelado de la foto


class EditPanel(QWidget):
    """Revelado de una foto: copia propia, exposición y color, tono, color y detalle."""

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.sliders: dict[str, ParamSlider] = {}
        self.color_widgets: list[QWidget] = []
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)
        lay.addWidget(label("Se suma a la conversión del rollo. Ctrl+Z deshace.", "faint", wrap=True))
        for i, (title, params) in enumerate(SECTIONS):
            if i:
                lay.addSpacing(4)
                lay.addWidget(separator())
            lay.addWidget(section(title))
            for p in params:
                s = ParamSlider(p)
                s.changed.connect(self._changed)
                self.sliders[p.key] = s
                lay.addWidget(s)
                if p.color_only:
                    self.color_widgets.append(s)
        lay.addSpacing(6)
        lay.addWidget(separator())
        self.reset_btn = button("Restablecer esta foto")
        self.reset_btn.clicked.connect(lambda: self.name and self.ctl.reset_edit(self.name))
        self.copy_btn = button("Copiar a las seleccionadas")
        self.copy_btn.setToolTip("Copia toda la edición de esta foto a las fotos seleccionadas del lote.")
        self.copy_btn.clicked.connect(self._copy)
        lay.addWidget(self.reset_btn)
        lay.addWidget(self.copy_btn)
        lay.addStretch(1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(_scroll(inner))

    def show_photo(self, name: str | None) -> None:
        self.name = name
        self.refresh()

    def refresh(self) -> None:
        ctl, name = self.ctl, self.name
        st = ctl.state
        ok = bool(name and st and st.stats and not ctl.busy)
        self.setEnabled(ok)
        if not (name and st):
            return
        mono = PROFILES[st.film].mono
        for w in self.color_widgets:
            w.setVisible(not mono)
        e = ctl.edit(name)
        for key, s in self.sliders.items():
            s.set_value(getattr(e.print, key[6:]) if key.startswith("print.") else getattr(e, key))
        sel = [n for n in ctl.session.selected() if n != name] if ctl.session else []
        self.copy_btn.setText(f"Copiar a las seleccionadas ({len(sel)})")
        self.copy_btn.setEnabled(ok and bool(sel))
        self.reset_btn.setEnabled(ok and not e.empty)

    def _changed(self, key: str, value: float) -> None:
        if not self.name or self.ctl.state is None:
            return
        e = self.ctl.edit(self.name)
        if key.startswith("print."):
            e = replace(e, print=replace(e.print, **{key[6:]: value}))
        else:
            e = replace(e, **{key: value})
        self.ctl.set_edit(self.name, e, key)

    def _copy(self) -> None:
        if self.name and self.ctl.session:
            n = self.ctl.copy_edit(self.name, self.ctl.session.selected())
            self.ctl.notice.emit(f"Edición copiada a {n} foto{'s' if n != 1 else ''}")


# ------------------------------------------------------------------ copia del rollo


class RollPrintPanel(QWidget):
    """Copia del rollo (como negadoctor): vale para todas las fotos."""

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.sliders: dict[str, ParamSlider] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        for p in ROLL_PRINT_PARAMS:
            s = ParamSlider(p)
            s.changed.connect(self._changed)
            self.sliders[p.key] = s
            lay.addWidget(s)
        self.reset_btn = button("Volver a la copia neutra", kind="link")
        self.reset_btn.clicked.connect(lambda: self.ctl.set_roll_print(Print()))
        lay.addLayout(hbox(self.reset_btn, None))

    def refresh(self) -> None:
        st = self.ctl.state
        ok = bool(st and st.stats and not self.ctl.busy)
        self.setEnabled(ok)
        if not st:
            return
        mono = PROFILES[st.film].mono
        pr = self.ctl.session.roll_print()
        for key, s in self.sliders.items():
            s.setVisible(not (mono and s.p.color_only))
            s.set_value(getattr(pr, key))
        self.reset_btn.setVisible(pr != Print())

    def _changed(self, key: str, value: float) -> None:
        if self.ctl.session is None or self.ctl.state is None:
            return
        pr = replace(self.ctl.session.roll_print(), **{key: value})
        self.ctl.set_roll_print(pr, key)
