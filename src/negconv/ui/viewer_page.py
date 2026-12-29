"""Pantalla 2: Visor (recorte y enderezado, modo revisión, base manual, gris para el balance)."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QImage, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QLabel, QListView, QMessageBox, QSlider, QStackedWidget,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

from . import cropmath as CM
from . import theme as T
from ..core.invert import PROFILES
from .controller import NEG, POS, Controller
from .edit_panel import EditPanel, _scroll
from .roll_page import GridModel, paint_image
from .widgets import Segmented, alert_icon, button, chevron_left, hbox, label, section, separator

PAD = 28


def fmt_angle(a: float, sign: bool = True) -> str:
    a = round(a, 1)
    if a == 0:
        return "0.0°"
    return f"{a:+.1f}°" if sign else f"{a:.1f}°"


class CropCanvas(QWidget):
    """La foto enderezada con el recuadro de recorte. Coordenadas normalizadas del lienzo mostrado."""

    crop_changing = Signal(list)
    crop_committed = Signal(list)
    base_clicked = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.setObjectName("photoArea")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMouseTracking(True)
        self.setMinimumSize(400, 300)
        self.image: QImage | None = None
        self.canvas_size = (3, 2)
        self.angle = 0.0  # grados, positivo = antihorario (OpenCV)
        self.rect_: list[float] | None = None
        self.aspect = "3:2"
        self.pick_mode = False
        self.crop_view = False  # Revelado: solo la foto recortada, ocupando todo el lienzo
        self.editable = True
        self.message = ""
        self._drag = None

    # ------------------------------------------------------------ estado

    def set_image(self, img: QImage | None, message: str = "") -> None:
        if img is not None:
            self.image = img
        self.message = message if img is None else ""
        self.update()

    def set_crop(self, rect, angle: float, aspect: str) -> None:
        self.rect_ = list(rect) if rect else None
        self.angle = angle
        self.aspect = aspect
        self._drag = None
        self.update()

    def set_angle(self, angle: float) -> None:
        self.angle = angle
        self.update()

    def set_pick_mode(self, on: bool) -> None:
        self.pick_mode = on
        self.setCursor(Qt.CursorShape.CrossCursor if on else Qt.CursorShape.ArrowCursor)
        self.update()

    # ------------------------------------------------------------ geometría

    def set_crop_view(self, on: bool) -> None:
        self.crop_view = on
        self.update()

    def target(self) -> QRectF:
        """Dónde va el lienzo entero. En la vista recortada, escalado y corrido para que el
        recorte ocupe el espacio disponible (el resto queda fuera, recortado al pintar)."""
        W, H = self.canvas_size
        avail = QRectF(self.rect()).adjusted(PAD, PAD, -PAD, -PAD)
        if self.crop_view and self.rect_ is not None:
            x0, y0, x1, y1 = self.rect_
            s = min(avail.width() / ((x1 - x0) * W), avail.height() / ((y1 - y0) * H))
            cx, cy = (x0 + x1) / 2 * W * s, (y0 + y1) / 2 * H * s
            return QRectF(avail.center().x() - cx, avail.center().y() - cy, W * s, H * s)
        s = min(avail.width() / W, avail.height() / H)
        w, h = W * s, H * s
        return QRectF(avail.center().x() - w / 2, avail.center().y() - h / 2, w, h)

    def to_px(self, rect) -> QRectF:
        t = self.target()
        x0, y0, x1, y1 = rect
        return QRectF(t.left() + x0 * t.width(), t.top() + y0 * t.height(), (x1 - x0) * t.width(), (y1 - y0) * t.height())

    def to_norm(self, pos: QPointF) -> tuple[float, float]:
        t = self.target()
        return (pos.x() - t.left()) / t.width(), (pos.y() - t.top()) / t.height()

    def hit(self, pos: QPointF):
        if self.rect_ is None:
            return None
        r = self.to_px(self.rect_)
        for i, (x, y) in enumerate([(r.left(), r.top()), (r.right(), r.top()), (r.right(), r.bottom()), (r.left(), r.bottom())]):
            if abs(pos.x() - x) <= CM.HANDLE_TOL and abs(pos.y() - y) <= CM.HANDLE_TOL:
                return ("corner", i)
        if r.contains(pos):
            return ("move", None)
        return None

    # ------------------------------------------------------------ dibujo

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        t = self.target()
        cropped = self.crop_view and self.rect_ is not None
        if self.image is not None:
            p.save()
            p.setClipRect(self.to_px(self.rect_) if cropped else t)
            p.translate(t.center())
            p.rotate(-self.angle)  # Qt gira en sentido horario; el ángulo es antihorario
            p.drawImage(QRectF(-t.width() / 2, -t.height() / 2, t.width(), t.height()), self.image)
            p.restore()
        else:
            p.fillRect(t, T.qcolor(T.PANEL))
        if self.message:
            p.setPen(T.qcolor(T.TEXT_MUTED))
            p.setFont(T.ui_font(13))
            p.drawText(t, Qt.AlignmentFlag.AlignCenter, self.message)
        if self.rect_ is not None and not self.pick_mode and not cropped:
            r = self.to_px(self.rect_)
            outside = QPainterPath()
            outside.addRect(t)
            inner = QPainterPath()
            inner.addRect(r)
            p.fillPath(outside.subtracted(inner), T.qcolor("#000000", 0.55))
            p.setPen(QPen(T.qcolor(T.ACCENT, 0.4), 1))
            for k in (1, 2):
                x = r.left() + r.width() * k / 3
                y = r.top() + r.height() * k / 3
                p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
                p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            pen = QPen(T.qcolor(T.ACCENT), 1.5)
            pen.setDashPattern([4, 3])
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            if self.editable:
                p.setPen(QPen(T.qcolor("#1A1408"), 1.5))
                p.setBrush(T.qcolor(T.ACCENT))
                for x, y in ((r.left(), r.top()), (r.right(), r.top()), (r.right(), r.bottom()), (r.left(), r.bottom())):
                    p.drawRoundedRect(QRectF(x - 6, y - 6, 12, 12), 2, 2)
        p.end()

    # ------------------------------------------------------------ mouse

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position()
        if self.pick_mode:
            x, y = self.to_norm(pos)
            if 0 <= x <= 1 and 0 <= y <= 1:
                self.base_clicked.emit(x, y)
            return
        if not self.editable or self.crop_view:
            return
        h = self.hit(pos)
        if h:
            self._drag = (h, self.to_norm(pos), list(self.rect_))

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        pos = e.position()
        if self._drag is None:
            if self.pick_mode:
                return
            h = self.hit(pos) if (self.editable and not self.crop_view) else None
            shape = Qt.CursorShape.ArrowCursor
            if h and h[0] == "corner":
                shape = Qt.CursorShape.SizeFDiagCursor if h[1] in (0, 2) else Qt.CursorShape.SizeBDiagCursor
            elif h:
                shape = Qt.CursorShape.SizeAllCursor
            self.setCursor(shape)
            return
        (kind, corner), (sx, sy), start = self._drag
        x, y = self.to_norm(pos)
        if kind == "corner":
            W, H = self.canvas_size
            self.rect_ = CM.drag_corner(start, corner, x, y, W, H, self.aspect)
        else:
            self.rect_ = CM.move_rect(start, x - sx, y - sy)
        self.crop_changing.emit(list(self.rect_))
        self.update()

    def mouseReleaseEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if self._drag is not None and e.button() == Qt.MouseButton.LeftButton:
            changed = self.rect_ != self._drag[2]
            self._drag = None
            if changed:
                self.crop_committed.emit(list(self.rect_))


class StripDelegate(QStyledItemDelegate):
    def __init__(self, ctl: Controller, strip: "Filmstrip"):
        super().__init__(strip)
        self.ctl, self.strip = ctl, strip

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self.strip.cell

    def paint(self, p: QPainter, option, index) -> None:
        name = index.data()
        if not name or self.ctl.session is None:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(option.rect).adjusted(4, 6, -4, -6)
        info = self.ctl.info(name)
        paint_image(p, self.ctl.thumbnail(name), r)
        if name == self.strip.current:
            p.setPen(QPen(T.qcolor(T.ACCENT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 4, 4)
        dot = T.ACCENT if info.pending_review else T.OK if info.approved else None
        if dot:
            p.setPen(QPen(T.qcolor(T.PHOTO_BG), 1.5))
            p.setBrush(T.qcolor(dot))
            p.drawEllipse(QPointF(r.right() - 8, r.top() + 8), 4.5, 4.5)
        p.setFont(T.mono(11))
        num = f"{info.index + 1:02d}"
        fm = QFontMetrics(p.font())
        box = QRectF(r.left() + 3, r.bottom() - 17, fm.horizontalAdvance(num) + 8, 14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qcolor(T.PHOTO_BG, 0.75))
        p.drawRoundedRect(box, 3, 3)
        p.setPen(T.qcolor(T.TEXT))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, num)
        p.restore()


class Filmstrip(QListView):
    chosen = Signal(str)

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.model_ = GridModel()
        self.setModel(self.model_)
        self.setItemDelegate(StripDelegate(ctl, self))
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(False)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedHeight(82)
        self.setStyleSheet(f"background: {T.BG}; border-top: 1px solid {T.BORDER};")
        self.current: str | None = None
        self.cell = QSize(96, 70)
        self.clicked.connect(lambda idx: self.chosen.emit(idx.data()))

    def set_portrait(self, portrait: bool) -> None:
        self.cell = QSize(56, 70) if portrait else QSize(96, 70)
        self.doItemsLayout()

    def set_current(self, name: str) -> None:
        self.current = name
        if name in self.model_.names:
            idx = self.model_.index(self.model_.names.index(name))
            self.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtCenter)
        self.viewport().update()

    def wheelEvent(self, e) -> None:  # noqa: N802 - la rueda desplaza la tira en horizontal
        sb = self.horizontalScrollBar()
        sb.setValue(sb.value() - e.angleDelta().y())


class ViewerPage(QWidget):
    back = Signal()

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.name: str | None = None
        self.mode = POS
        self.review: list[str] | None = None
        self.review_i = 0
        self._angle_timer = QTimer(self)
        self._angle_timer.setSingleShot(True)
        self._angle_timer.setInterval(250)
        self._angle_timer.timeout.connect(self._commit_angle)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        root.addWidget(self._review_bar())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        left = QVBoxLayout()
        left.setSpacing(0)
        self.canvas = CropCanvas()
        self.canvas.crop_changing.connect(self._show_margins)
        self.canvas.crop_committed.connect(self._commit_rect)
        self.canvas.base_clicked.connect(self._base_clicked)
        left.addWidget(self.canvas, 1)
        self.strip = Filmstrip(ctl)
        self.strip.chosen.connect(self._strip_chosen)
        left.addWidget(self.strip)
        body.addLayout(left, 1)
        body.addWidget(self._panel())
        root.addLayout(body, 1)

        ctl.display_ready.connect(self._on_display_ready)
        ctl.state_changed.connect(self._on_state_changed)
        ctl.frame_changed.connect(self._on_frame_changed)
        # Métodos y no lambdas: Qt los desconecta solo si la pantalla se destruye antes que el controlador.
        ctl.thumbs_changed.connect(self._on_thumbs)
        ctl.busy_changed.connect(self._on_busy)

    def _on_thumbs(self, _names) -> None:
        self.strip.viewport().update()

    def _on_busy(self, _busy) -> None:
        self._refresh_panel()
        self.edit_panel.refresh()

    # ------------------------------------------------------------ armado

    def _header(self) -> QWidget:
        w = QFrame()
        w.setObjectName("viewerHeader")
        self.back_btn = button("Rollo", kind="back")
        self.back_btn.setIcon(chevron_left())
        self.back_btn.clicked.connect(self._go_back)
        self.title = label("", "muted", mono=13)
        self.mode_seg = Segmented([(NEG, "Negativo"), (POS, "Positivo")])
        self.mode_seg.changed.connect(self.set_mode)
        w.setLayout(hbox(self.back_btn, 18, self.title, None, self.mode_seg, margins=(16, 10, 16, 10)))
        return w

    def _review_bar(self) -> QWidget:
        self.rbar = QFrame()
        self.rbar.setObjectName("reviewBar")
        self.rtitle = QLabel("")
        self.rtitle.setFont(T.ui_font(14, QFont.Weight.DemiBold))
        self.rtitle.setProperty("role", "accent")
        self.rtext = label("Arrastrá las esquinas o el recuadro, y corregí el ángulo si hace falta.", "muted")
        self.prev_btn = button("Anterior")
        self.prev_btn.clicked.connect(self._review_prev)
        self.approve_btn = button("Aprobar y seguir", primary=True)
        self.approve_btn.clicked.connect(self._approve)
        self.rbar.setLayout(hbox(self.rtitle, 14, self.rtext, None, self.prev_btn, 10, self.approve_btn,
                                 margins=(18, 10, 16, 10)))
        return self.rbar

    def _panel(self) -> QWidget:
        """Panel derecho con dos pestañas: Recorte (recorte, orientación, base, gris) y Revelado."""
        w = QFrame()
        w.setObjectName("rightPanel")
        w.setFixedWidth(320)
        outer = QVBoxLayout(w)
        outer.setContentsMargins(18, 16, 8, 16)
        outer.setSpacing(12)
        self.panel_seg = Segmented([("crop", "Recorte"), ("edit", "Revelado")])
        self.panel_seg.setValue("crop")
        self.panel_seg.changed.connect(self._panel_tab)
        outer.addWidget(self.panel_seg)
        self.panel_stack = QStackedWidget()
        self.panel_stack.addWidget(_scroll(self._crop_panel()))
        self.edit_panel = EditPanel(self.ctl)
        self.panel_stack.addWidget(self.edit_panel)
        outer.addWidget(self.panel_stack, 1)
        outer.addWidget(label("Vista previa: media resolución", "faint", wrap=True))
        return w

    def _panel_tab(self, key: str) -> None:
        self.panel_stack.setCurrentIndex(1 if key == "edit" else 0)
        self.canvas.set_crop_view(key == "edit")
        if key == "edit":
            self.set_pick_mode(False)
            if self.mode != POS and self.ctl.state and self.ctl.state.stats:
                self.set_mode(POS)  # se edita mirando el positivo
            self.edit_panel.show_photo(self.name)

    def _crop_panel(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 4, 10, 0)
        lay.setSpacing(10)
        lay.addWidget(section("Recorte y enderezado"))
        self.notice = QFrame()
        self.notice.setObjectName("notice")
        self.notice_icon = QLabel()
        self.notice_icon.setPixmap(alert_icon(16))
        self.notice_label = QLabel("")
        self.notice.setLayout(hbox(self.notice_icon, self.notice_label, None, spacing=8, margins=(12, 9, 12, 9)))
        lay.addWidget(self.notice)
        self.reason_label = label("", "faint", wrap=True)
        lay.addWidget(self.reason_label)
        self.focus_label = label("", "faint", wrap=True)
        self.focus_label.setToolTip("Lado más nítido de las perforaciones del medio, en píxeles del sensor.\n"
                                    "Bien enfocado: hasta 5 px. Más de 9 px: fuera de foco.\n"
                                    "Borde del campo: el resto de los bordes (cómo rinde el lente lejos del centro).\n"
                                    "Sin perforaciones enteras no hay medida: el foco se controla en Captura.\n"
                                    "Detalle por zona: negconv focus --detalle")
        lay.addWidget(self.focus_label)
        lay.addSpacing(4)
        self.angle_value = label("", "muted", mono=13)
        lay.addLayout(hbox(QLabel("Corrección de ángulo"), None, self.angle_value))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(-50, 50)
        self.slider.setSingleStep(1)
        self.slider.setPageStep(5)
        self.slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.slider.valueChanged.connect(self._slider_moved)
        lay.addWidget(self.slider)
        lay.addSpacing(4)
        lay.addWidget(label("Proporción", "muted"))
        self.aspect_seg = Segmented([("3:2", "3:2"), ("libre", "Libre")], kind="option")
        self.aspect_seg.changed.connect(self._aspect_changed)
        lay.addWidget(self.aspect_seg)
        self.margins_label = label("", "faint", mono=12)
        lay.addWidget(self.margins_label)
        lay.addSpacing(4)
        self.reset_btn = button("Volver al recorte automático")
        self.reset_btn.clicked.connect(lambda: self.name and self.ctl.reset_crop(self.name))
        lay.addWidget(self.reset_btn)
        self.copy_btn = button("Copiar recorte al resto del rollo")
        self.copy_btn.clicked.connect(self._copy_all)
        lay.addWidget(self.copy_btn)
        lay.addSpacing(10)
        lay.addWidget(section("Orientación de esta foto"))
        self.rot_left = button("↺ 90°")
        self.rot_right = button("↻ 90°")
        self.rot_left.setToolTip("Girar esta foto 90° a la izquierda")
        self.rot_right.setToolTip("Girar esta foto 90° a la derecha (tecla R)")
        self.rot_left.clicked.connect(lambda: self._rotate_photo(90))
        self.rot_right.clicked.connect(lambda: self._rotate_photo(270))
        lay.addLayout(hbox(self.rot_left, self.rot_right, spacing=10))
        lay.addSpacing(10)
        lay.addWidget(separator())
        lay.addSpacing(10)
        lay.addWidget(section("Base del film"))
        lay.addWidget(label("Si la conversión sale rara, marcá una zona sin imagen del borde.", "muted", wrap=True))
        self.pick_btn = button("Elegir zona en esta foto", kind="dashed", checkable=True)
        self.pick_btn.toggled.connect(self.set_pick_mode)
        lay.addWidget(self.pick_btn)
        self.pick_hint = label("Hacé clic en film sin imagen: el margen entre fotos o al lado de las perforaciones. "
                               "Esc para cancelar.", "accent", wrap=True)
        lay.addWidget(self.pick_hint)
        self.base_state = label("", "faint", wrap=True)
        lay.addWidget(self.base_state)
        lay.addSpacing(10)
        lay.addWidget(separator())
        lay.addSpacing(10)
        self.gray_section = section("Balance de color")
        lay.addWidget(self.gray_section)
        self.gray_text = label("Si el rollo tiene una dominante, marcá algo que debería ser gris o blanco. "
                               "Vale para todo el rollo.", "muted", wrap=True)
        lay.addWidget(self.gray_text)
        self.gray_btn = button("Elegir algo gris en esta foto", kind="dashed", checkable=True)
        self.gray_btn.toggled.connect(lambda on: self.set_pick_mode(on, "neutral"))
        lay.addWidget(self.gray_btn)
        self.gray_hint = label("Hacé clic en algo gris o blanco con detalle: una pared, una remera, el asfalto. "
                               "Esc para cancelar.", "accent", wrap=True)
        lay.addWidget(self.gray_hint)
        self.gray_state = label("", "faint", wrap=True)
        lay.addWidget(self.gray_state)
        self.gray_reset = button("Volver al balance automático", kind="link")
        self.gray_reset.clicked.connect(self.ctl.reset_neutral)
        lay.addLayout(hbox(self.gray_reset, None))
        lay.addStretch(1)
        lay.addWidget(separator())
        lay.addSpacing(6)
        lay.addWidget(label("Punto ámbar en la tira: falta revisar · verde: aprobada", "faint", wrap=True))
        return w

    # ------------------------------------------------------------ navegación

    def order(self) -> list[str]:
        return self.review if self.review else self.ctl.names

    def show_photo(self, name: str, review: list[str] | None = None) -> None:
        if review is not None:
            self.review = list(review)
        elif self.review and name not in self.review:
            self.review = None
        if self.review:
            self.review_i = self.review.index(name)
        if self.name != name:
            self.canvas.image = None
        self.name = name
        self.set_pick_mode(False)
        self.strip.model_.set_names(self.ctl.names)
        st = self.ctl.state
        self.strip.set_portrait(bool(st and st.rotate % 180 == 90))
        self.strip.set_current(name)
        if not (st and st.stats) and self.mode == POS:
            self.mode = NEG
        self._load_image()
        self._load_crop()
        self._refresh_panel()
        self.edit_panel.show_photo(name)
        self.setFocus()
        names = self.order()
        i = names.index(name) if name in names else 0
        self.ctl.preload([n for n in names[i + 1 : i + 3] + names[max(0, i - 1) : i] if n != name], self.mode)

    def start_review(self) -> None:
        names = self.ctl.session.review_list() if self.ctl.session else []
        if names:
            self.show_photo(names[0], review=names)

    def _step(self, d: int) -> None:
        names = self.order()
        if self.name in names:
            i = names.index(self.name) + d
            if 0 <= i < len(names):
                self.show_photo(names[i])

    def _strip_chosen(self, name: str) -> None:
        self.show_photo(name)

    def _go_back(self) -> None:
        self.set_pick_mode(False)
        self.review = None
        self.back.emit()

    def _review_prev(self) -> None:
        if self.review and self.review_i > 0:
            self.show_photo(self.review[self.review_i - 1])

    def _approve(self) -> None:
        if not self.name:
            return
        self._flush_angle()
        self.ctl.approve(self.name)
        if self.review:
            if self.review_i + 1 < len(self.review):
                self.show_photo(self.review[self.review_i + 1])
            else:
                self._go_back()
        else:
            self._refresh_panel()

    def keyPressEvent(self, e: QKeyEvent) -> None:  # noqa: N802
        k = e.key()
        if k == Qt.Key.Key_Escape:
            if self.canvas.pick_mode:
                self.set_pick_mode(False, getattr(self, "_pick_kind", "base"))
            else:
                self._go_back()
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            self._step(1)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            self._step(-1)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.rbar.isVisible():
            self._approve()
        elif k == Qt.Key.Key_N:
            self.set_mode(NEG if self.mode == POS else POS)
        elif k == Qt.Key.Key_R:
            self._rotate_photo(90 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 270)
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------ imagen

    def _rotate_photo(self, degrees: int) -> None:
        if self.name and self.ctl.state is not None:
            self.ctl.rotate_photo(self.name, degrees)

    def set_mode(self, mode: str) -> None:
        st = self.ctl.state
        if mode == POS and not (st and st.stats):
            mode = NEG
        self.mode = mode
        self.mode_seg.setValue(mode)
        self._load_image()

    def _load_image(self) -> None:
        if not self.name:
            return
        st = self.ctl.state
        self.canvas.canvas_size = self.ctl.display_canvas(self.name) if st else (3, 2)
        q = self.ctl.display_image(self.name, self.mode)
        # Mientras se renderiza un cambio, sigue la imagen anterior (sin cartel).
        waiting = q is None and self.canvas.image is None
        self.canvas.set_image(q, "Cargando vista previa…" if waiting else "")
        self.mode_seg.setValue(self.mode)
        self.mode_seg.setOptionEnabled(POS, bool(st and st.stats), "Disponible cuando termine el análisis")

    def _on_display_ready(self, name: str, mode: str) -> None:
        if name == self.name and mode == self.mode:
            self._load_image()

    def _on_state_changed(self) -> None:
        if not self.name or self.ctl.session is None:
            return
        if self.name not in self.ctl.names:
            return
        if self.review:
            pending = set(self.ctl.session.review_list())
            self.review = [n for n in self.review if n in pending or n == self.name or self._approved(n)]
        st = self.ctl.state
        self.strip.set_portrait(bool(st and st.rotate % 180 == 90))
        self._load_image()
        self._load_crop()
        self._refresh_panel()
        self.edit_panel.refresh()

    def _approved(self, n: str) -> bool:
        return self.ctl.info(n).approved

    def _on_frame_changed(self, name: str) -> None:
        self.strip.viewport().update()
        if name == self.name:
            self._load_image()  # por si se giró o cambió la edición
            self._load_crop()
            self._refresh_panel()
            self.edit_panel.refresh()

    # ------------------------------------------------------------ recorte

    def _load_crop(self) -> None:
        if not self.name or not self.ctl.state:
            self.canvas.set_crop(None, 0.0, "3:2")
            return
        c = self.ctl.display_crop(self.name)
        if c is None:
            self.canvas.set_crop(None, 0.0, "3:2")
            return
        rect, angle, aspect = c
        self.canvas.set_crop(rect, angle, aspect)
        self.slider.blockSignals(True)
        self.slider.setValue(round(CM.slider_from_angle(angle) * 10))
        self.slider.blockSignals(False)
        self.angle_value.setText(fmt_angle(CM.slider_from_angle(angle)))
        self.aspect_seg.setValue(aspect)
        self._show_margins(rect)

    def _show_margins(self, rect) -> None:
        t, r, b, l = CM.margins(rect)
        self.margins_label.setText(f"Sup {t * 100:.1f}%   Der {r * 100:.1f}%   Inf {b * 100:.1f}%   Izq {l * 100:.1f}%")

    def _commit_rect(self, rect) -> None:
        if self.name:
            self._angle_timer.stop()
            self.ctl.set_crop(self.name, rect, self.canvas.angle, self.canvas.aspect)

    def _slider_moved(self, v: int) -> None:
        angle = CM.angle_from_slider(v / 10)
        self.canvas.set_angle(angle)
        self.angle_value.setText(fmt_angle(v / 10))
        self._angle_timer.start()

    def _commit_angle(self) -> None:
        if self.name and self.canvas.rect_ is not None:
            self.ctl.set_crop(self.name, self.canvas.rect_, self.canvas.angle, self.canvas.aspect)

    def _flush_angle(self) -> None:
        if self._angle_timer.isActive():
            self._angle_timer.stop()
            self._commit_angle()

    def _aspect_changed(self, aspect: str) -> None:
        if self.name:
            self._flush_angle()
            self.ctl.set_aspect(self.name, aspect)

    def _copy_all(self) -> None:
        if not self.name:
            return
        self._flush_angle()
        n = len(self.ctl.names) - 1
        box = QMessageBox(self)
        box.setWindowTitle("Copiar recorte")
        box.setText(f"¿Copiar este recorte y su ángulo a las otras {n} fotos del rollo?")
        box.setInformativeText("Reemplaza sus recortes actuales. Cada una se puede volver al automático después.")
        ok = box.addButton("Copiar", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is ok:
            self.ctl.copy_crop_to_all(self.name)

    # ------------------------------------------------------------ base

    def set_pick_mode(self, on: bool, kind: str = "base") -> None:
        """Clic en la imagen para elegir la base (sobre el negativo) o un gris (sobre el positivo)."""
        if on:
            self._pick_kind = kind
        btn, other = (self.gray_btn, self.pick_btn) if kind == "neutral" else (self.pick_btn, self.gray_btn)
        for b, val in ((btn, on), (other, False)):
            if b.isChecked() != val:
                b.blockSignals(True)
                b.setChecked(val)
                b.blockSignals(False)
        want = (POS if kind == "neutral" else NEG) if on else None
        if want and self.mode != want:
            if getattr(self, "_mode_before_pick", None) is None:
                self._mode_before_pick = self.mode
            self.set_mode(want)
        elif not on and getattr(self, "_mode_before_pick", None):
            mode, self._mode_before_pick = self._mode_before_pick, None
            self.set_mode(mode)
        self.canvas.set_pick_mode(on)
        self.pick_hint.setVisible(on and kind == "base")
        self.gray_hint.setVisible(on and kind == "neutral")

    def _base_clicked(self, x: float, y: float) -> None:
        if not self.name:
            return
        kind = getattr(self, "_pick_kind", "base")
        self._mode_before_pick = POS
        self.set_pick_mode(False, kind)
        if kind == "neutral":
            self.ctl.pick_neutral(self.name, x, y)
        else:
            self.ctl.pick_base(self.name, x, y)

    # ------------------------------------------------------------ panel

    def _refresh_panel(self) -> None:
        ctl, name = self.ctl, self.name
        if not name or ctl.session is None:
            return
        info = ctl.info(name)
        total = len(ctl.names)
        self.title.setText(f"{name} · {info.index + 1:02d} de {total}")
        crop = info.crop
        has = crop is not None and not ctl.busy
        for w in (self.slider, self.aspect_seg, self.reset_btn, self.copy_btn):
            w.setEnabled(has)
        self.canvas.editable = has
        self.pick_btn.setEnabled(ctl.state is not None and not ctl.busy)
        st = ctl.state
        color = bool(st and not PROFILES[st.film].mono)
        for w in (self.gray_section, self.gray_text, self.gray_btn, self.gray_state):
            w.setVisible(color)
        self.gray_btn.setEnabled(bool(color and st.stats) and not ctl.busy)
        manual_gray = bool(color and st.neutral)
        self.gray_state.setText(("Gris elegido a mano" + (f" ({st.neutral.get('note')})" if st.neutral.get("note") else ""))
                                if manual_gray else "Balance automático del rollo")
        self.gray_reset.setVisible(manual_gray)
        self.gray_reset.setEnabled(not ctl.busy)

        if self.review:
            n = len(self.review)
            self.rbar.setVisible(True)
            self.rtitle.setText(f"Revisión de recorte · {self.review_i + 1} de {n}")
            self.rtext.setText("Arrastrá las esquinas o el recuadro, y corregí el ángulo si hace falta.")
            self.prev_btn.setVisible(True)
            self.prev_btn.setEnabled(self.review_i > 0)
            self.approve_btn.setText("Aprobar y terminar" if self.review_i + 1 >= n else "Aprobar y seguir")
        elif info.pending_review:
            self.rbar.setVisible(True)
            self.rtitle.setText("Recorte dudoso")
            self.rtext.setText("Revisalo y aprobalo, o corregilo arrastrando las esquinas.")
            self.prev_btn.setVisible(False)
            self.approve_btn.setText("Aprobar")
        else:
            self.rbar.setVisible(False)
        self.approve_btn.setEnabled(has)
        fo = info.focus
        if fo is None or fo.width is None:
            self.focus_label.setText("Foco: sin medir (no se ven perforaciones enteras)" if fo else "")
            self.focus_label.setStyleSheet("")
        else:
            txt = f"Foco (perforaciones): {fo.width:.1f} px · {fo.verdict}"
            if fo.field and fo.field > 1.4 * fo.width:
                txt += f"\nBorde del campo: {fo.field:.0f} px (rinde del lente, no foco)"
            if fo.uneven:
                txt += f"\nDesparejo: izq. {fo.left:.1f} px, der. {fo.right:.1f} px"
            self.focus_label.setText(txt)
            bad = fo.verdict == "fuera de foco" or fo.uneven
            self.focus_label.setStyleSheet(f"color: {T.ACCENT_LIGHT};" if bad else "")

        if crop is None:
            self.notice.setVisible(False)
            self.reason_label.setText("Analizando el rollo…" if ctl.busy else "Sin recorte")
            self.margins_label.setText("")
            self.angle_value.setText("")
        else:
            self.notice.setVisible(True)
            det = ctl.display_detected_angle(name)
            self.notice.setObjectName("notice" if info.pending_review else "noticeNeutral")
            self.notice.style().unpolish(self.notice)  # reaplicar el estilo por nombre
            self.notice.style().polish(self.notice)
            self.notice_label.setStyleSheet(f"color: {T.ACCENT_LIGHT if info.pending_review else T.TEXT};")
            self.notice_icon.setVisible(info.pending_review)
            self.notice_label.setText(f"Inclinación detectada: {fmt_angle(det, sign=False)}")
            parts = ["Recorte manual" if crop.source == "manual" else "Recorte automático"]
            if crop.approved:
                parts.append("aprobado")
            text = " · ".join(parts)
            if info.pending_review and crop.reasons:
                text += "\nMotivo: " + "; ".join(crop.reasons)
            self.reason_label.setText(text)
            self.reset_btn.setEnabled(has and (crop.source == "manual" or crop.approved))

        st = ctl.state
        if st and st.base:
            manual = st.base.get("source") == "manual"
            note = st.base.get("note", "")
            self.base_state.setText(("Base elegida a mano" + (f" ({note})" if note else "")) if manual
                                    else "Base detectada automáticamente en el rollo")
        else:
            self.base_state.setText("")
        if ctl.busy and st is not None:
            self.base_state.setText("Recalculando la conversión del rollo…")
        kind = getattr(self, "_pick_kind", "base")
        self.pick_hint.setVisible(self.canvas.pick_mode and kind == "base")
        self.gray_hint.setVisible(self.canvas.pick_mode and kind == "neutral")
