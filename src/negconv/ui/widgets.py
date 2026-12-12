"""Piezas comunes: íconos de trazo, tarjetas de opción, segmentados, separadores."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import theme as T


def _pixmap(size: int, draw) -> QPixmap:
    dpr = 2.0
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw(p, size)
    p.end()
    return pm


def _pen(color: str, width: float = 1.6) -> QPen:
    pen = QPen(T.qcolor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def film_icon(size: int = 24, color: str = T.ACCENT) -> QPixmap:
    def draw(p: QPainter, s: int):
        p.setPen(_pen(color, 1.7))
        r = QRectF(s * 0.08, s * 0.22, s * 0.84, s * 0.56)
        p.drawRoundedRect(r, 2, 2)
        for y in (r.top() + s * 0.12, r.bottom() - s * 0.12):
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        for i in range(5):
            x = r.left() + s * 0.12 + i * (r.width() - s * 0.24) / 4
            for y0 in (r.top() + s * 0.03, r.bottom() - s * 0.09):
                p.drawPoint(QPointF(x, y0 + s * 0.03))
    return _pixmap(size, draw)


def chevron_left(size: int = 14, color: str = T.TEXT_MUTED) -> QIcon:
    def draw(p: QPainter, s: int):
        p.setPen(_pen(color, 1.6))
        path = QPainterPath(QPointF(s * 0.62, s * 0.2))
        path.lineTo(QPointF(s * 0.35, s * 0.5))
        path.lineTo(QPointF(s * 0.62, s * 0.8))
        p.drawPath(path)
    return QIcon(_pixmap(size, draw))


def alert_icon(size: int = 16, color: str = T.ACCENT) -> QPixmap:
    def draw(p: QPainter, s: int):
        p.setPen(_pen(color, 1.5))
        p.drawEllipse(QRectF(1.5, 1.5, s - 3, s - 3))
        p.drawLine(QPointF(s / 2, s * 0.3), QPointF(s / 2, s * 0.56))
        p.drawPoint(QPointF(s / 2, s * 0.72))
    return _pixmap(size, draw)


def section(text: str) -> QLabel:
    lb = QLabel(text)
    lb.setProperty("role", "section")
    lb.setFont(T.section_font())
    return lb


def label(text: str, role: str | None = None, wrap: bool = False, mono: int | None = None) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    if mono:
        lb.setFont(T.mono(mono))
    lb.setWordWrap(wrap)
    return lb


def separator() -> QFrame:
    f = QFrame()
    f.setObjectName("separator")
    f.setFrameShape(QFrame.Shape.NoFrame)
    return f


def button(text: str, *, primary: bool = False, kind: str | None = None, checkable: bool = False) -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setProperty("primary", True)
    if kind:
        b.setProperty("kind", kind)
    b.setCheckable(checkable)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class OptionCard(QFrame):
    """Opción excluyente de dos líneas (tipo de película)."""

    clicked = Signal()

    def __init__(self, title: str, subtitle: str):
        super().__init__()
        self.setObjectName("optionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 9, 14, 9)
        lay.setSpacing(1)
        t = QLabel(title)
        t.setProperty("role", "cardTitle")
        s = QLabel(subtitle)
        s.setProperty("role", "cardSub")
        lay.addWidget(t)
        lay.addWidget(s)
        self.setMinimumHeight(52)

    def setSelected(self, on: bool) -> None:
        T.set_prop(self, "selected", bool(on))
        for ch in self.findChildren(QLabel):
            T.set_prop(ch, "role", ch.property("role"))

    def setEnabled(self, on: bool) -> None:  # noqa: N802 - API de Qt
        super().setEnabled(on)
        T.set_prop(self, "enabled", bool(on))

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.isEnabled() and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class Segmented(QWidget):
    """Botones excluyentes pegados (Negativo / Positivo, 3:2 / Libre)."""

    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]], kind: str = "seg"):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0 if kind == "seg" else 10)
        self.group = QButtonGroup(self)
        self.buttons: dict[str, QPushButton] = {}
        for i, (key, text) in enumerate(options):
            b = button(text, kind=kind, checkable=True)
            if kind == "seg":
                b.setProperty("pos", "left" if i == 0 else "right" if i == len(options) - 1 else "mid")
            self.group.addButton(b)
            self.buttons[key] = b
            lay.addWidget(b)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))

    def setValue(self, key: str) -> None:
        b = self.buttons.get(key)
        if b:
            b.setChecked(True)

    def value(self) -> str | None:
        for k, b in self.buttons.items():
            if b.isChecked():
                return k
        return None

    def setOptionEnabled(self, key: str, on: bool, tip: str = "") -> None:
        b = self.buttons[key]
        b.setEnabled(on)
        b.setToolTip("" if on else tip)


def hbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)
    return lay


ICON_SIZE = QSize(14, 14)
