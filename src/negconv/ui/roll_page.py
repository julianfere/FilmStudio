"""Pantalla 1: Rollo (grilla de miniaturas y decisiones del rollo)."""

from __future__ import annotations

from PySide6.QtCore import QTimer, QAbstractListModel, QModelIndex, QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QMenu, QHBoxLayout, QLabel, QLineEdit, QListView, QSlider, QStackedWidget, QStyle,
    QStyledItemDelegate, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from . import theme as T
from ..core.focus import needs_review, review_reason
from .controller import Controller
from .widgets import OptionCard, alert_icon, button, film_icon, hbox, label, section, separator

FILMS = [
    ("c41", "Color C-41", "Portra, Gold, Superia"),
    ("ecn2", "Cine ECN-2", "Vision3, CineStill"),
    ("bw", "Blanco y negro", "HP5, Tri-X, Fomapan"),
]
FILM_NAMES = {k: t for k, t, _ in FILMS}
MIN_CELL = 150
GAP = 14
NAME_ROW = 28
ALL, SELECTED, REVIEW, FOCUS = "all", "selected", "review", "focus"


class GridModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.names: list[str] = []

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.names)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role == Qt.ItemDataRole.DisplayRole:
            return self.names[index.row()]
        return None

    def set_names(self, names: list[str]) -> None:
        if names != self.names:
            self.beginResetModel()
            self.names = list(names)
            self.endResetModel()

    def refresh(self, names: list[str] | None = None) -> None:
        if not self.names:
            return
        if names is None:
            self.dataChanged.emit(self.index(0), self.index(len(self.names) - 1))
            return
        for n in names:
            if n in self.names:
                i = self.index(self.names.index(n))
                self.dataChanged.emit(i, i)


def paint_check(p: QPainter, center: QPointF, r: float) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(T.qcolor(T.ACCENT))
    p.drawEllipse(center, r, r)
    pen = QPen(T.qcolor("#1A1408"), max(1.6, r * 0.18))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath(QPointF(center.x() - r * 0.42, center.y() + r * 0.02))
    path.lineTo(QPointF(center.x() - r * 0.1, center.y() + r * 0.34))
    path.lineTo(QPointF(center.x() + r * 0.45, center.y() - r * 0.3))
    p.drawPath(path)


def paint_image(p: QPainter, img, area: QRectF, dim: bool = False) -> None:
    """Imagen ajustada (sin recortar) y centrada en `area`, sobre el fondo de foto."""
    p.save()
    clip = QPainterPath()
    clip.addRoundedRect(area, 4, 4)
    p.setClipPath(clip)
    p.fillRect(area, T.qcolor(T.PHOTO_BG))
    if img is not None and not img.isNull():
        s = min(area.width() / img.width(), area.height() / img.height())
        w, h = img.width() * s, img.height() * s
        target = QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)
        if dim:
            p.setOpacity(0.38)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(target, img)
    p.restore()


class ThumbDelegate(QStyledItemDelegate):
    def __init__(self, ctl: Controller, view: "ThumbGrid"):
        super().__init__(view)
        self.ctl, self.view = ctl, view

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self.view.cell_size()

    def image_rect(self, rect: QRect) -> QRectF:
        return QRectF(rect.x(), rect.y(), rect.width(), rect.height() - NAME_ROW)

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        name = index.data()
        if not name or self.ctl.session is None:
            return
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect
        cell = self.view.cell_size()
        rect = QRect(rect.x() + (rect.width() - cell.width()) // 2, rect.y(), cell.width(), cell.height())
        area = self.image_rect(rect)
        info = self.ctl.info(name)
        paint_image(p, self.ctl.thumbnail(name), area, dim=not info.selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if info.selected:
            p.setPen(QPen(T.qcolor(T.ACCENT), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(area.adjusted(1, 1, -1, -1), 4, 4)
            paint_check(p, QPointF(area.right() - 18, area.top() + 18), 10)
        elif hovered:
            p.setPen(QPen(T.qcolor(T.BORDER_STRONG), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        if info.pending_review:
            a = round(self.ctl.display_detected_angle(name), 1)
            text = f"Revisar {0.0 if a == 0 else a:.1f}°"
            f = T.ui_font(12, QFont.Weight.Medium)
            p.setFont(f)
            fm = QFontMetrics(f)
            bw, bh = fm.horizontalAdvance(text) + 16, 22
            badge = QRectF(area.left() + 10, area.bottom() - 10 - bh, bw, bh)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(T.qcolor("#141210", 0.88))
            p.drawRoundedRect(badge, 4, 4)
            p.setPen(T.qcolor(T.ACCENT_LIGHT))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        if needs_review(info.focus):
            # Arriba a la izquierda y en gris: el acento queda para el recorte.
            text = f"{review_reason(info.focus)} {info.focus.width:.0f} px"
            f = T.ui_font(12, QFont.Weight.Medium)
            p.setFont(f)
            fm = QFontMetrics(f)
            badge = QRectF(area.left() + 10, area.top() + 10, fm.horizontalAdvance(text) + 16, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(T.qcolor("#141210", 0.88))
            p.drawRoundedRect(badge, 4, 4)
            p.setPen(T.qcolor(T.TEXT))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)
        # Nombre y número de frame
        row = QRectF(rect.x(), area.bottom() + 6, rect.width(), NAME_ROW - 6)
        p.setFont(T.mono(12))
        name_hover = hovered and self.view.hover_on_name
        p.setPen(T.qcolor(T.ACCENT_LIGHT if name_hover else (T.TEXT if info.selected else T.TEXT_MUTED)))
        fm = QFontMetrics(p.font())
        num = f"{info.index + 1:02d}"
        p.drawText(row, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop,
                   fm.elidedText(name, Qt.TextElideMode.ElideMiddle, int(row.width() - fm.horizontalAdvance(num) - 8)))
        p.setPen(T.qcolor(T.TEXT_MUTED))
        p.drawText(row, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop, num)
        p.restore()


class ThumbGrid(QListView):
    toggle = Signal(str)
    open_name = Signal(str)

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.model_ = GridModel()
        self.setModel(self.model_)
        self.setItemDelegate(ThumbDelegate(ctl, self))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setViewportMargins(18, 18, 8, 0)
        self._cell = QSize(MIN_CELL, int(MIN_CELL / 1.5) + NAME_ROW)
        self.hover_on_name = False
        self.portrait = False

    def cell_size(self) -> QSize:
        return self._cell

    def relayout(self) -> None:
        avail = max(MIN_CELL + GAP, self.viewport().width() - GAP)  # QListView corta la fila antes del borde
        cols = max(1, avail // (MIN_CELL + GAP))
        w = avail // cols - GAP  # cada celda de la cuadrícula lleva su separación
        ratio = 2 / 3 if self.portrait else 1.5
        self._cell = QSize(w, int(w / ratio) + NAME_ROW)
        self.setGridSize(QSize(w + GAP, self._cell.height() + GAP + 4))
        self.doItemsLayout()

    def resizeEvent(self, e) -> None:  # noqa: N802
        super().resizeEvent(e)
        self.relayout()

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        self.relayout()

    def viewportEvent(self, e) -> bool:  # noqa: N802 - el ancho útil cambia también con la barra de desplazamiento
        if e.type() == e.Type.Resize and self.viewport().width() != getattr(self, "_last_w", None):
            self._last_w = self.viewport().width()
            self.relayout()
        return super().viewportEvent(e)

    def _hit(self, pos) -> tuple[str | None, bool]:
        idx = self.indexAt(pos)
        if not idx.isValid():
            return None, False
        r = self.visualRect(idx)
        img_bottom = r.y() + self._cell.height() - NAME_ROW
        return idx.data(), pos.y() > img_bottom

    def mouseMoveEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        name, on_name = self._hit(e.position().toPoint())
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if name else Qt.CursorShape.ArrowCursor)
        if on_name != self.hover_on_name:
            self.hover_on_name = on_name
            self.viewport().update()
        super().mouseMoveEvent(e)

    def contextMenuEvent(self, e) -> None:  # noqa: N802
        name, _ = self._hit(e.pos())
        if not name or self.ctl.state is None:
            return
        m = QMenu(self)
        m.addAction("Girar 90° a la derecha", lambda: self.ctl.rotate_photo(name, 270))
        m.addAction("Girar 90° a la izquierda", lambda: self.ctl.rotate_photo(name, 90))
        m.addAction("Girar 180°", lambda: self.ctl.rotate_photo(name, 180))
        m.exec(e.globalPos())

    def mousePressEvent(self, e: QMouseEvent) -> None:  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton:
            return
        name, on_name = self._hit(e.position().toPoint())
        if name:
            (self.open_name if on_name else self.toggle).emit(name)


def fmt_ev(ev: float) -> str:
    return "0 EV" if abs(ev) < 0.05 else f"{ev:+.1f} EV".replace(".", ",")


class RollPage(QWidget):
    open_folder = Signal()
    open_path = Signal(str)
    open_viewer = Signal(str)
    start_review = Signal()
    pick_base = Signal()
    export = Signal()
    capture = Signal()

    def __init__(self, ctl: Controller):
        super().__init__()
        self.ctl = ctl
        self.filter = ALL
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._header())
        self.stack = QStackedWidget()
        self.stack.addWidget(self._empty())
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(self._side())
        bl.addWidget(self._main(), 1)
        self.stack.addWidget(body)
        root.addWidget(self.stack, 1)

        ctl.opened.connect(self._on_opened)
        ctl.state_changed.connect(self.refresh)
        ctl.busy_changed.connect(self._on_busy)
        ctl.thumbs_changed.connect(self.grid.model_.refresh)
        ctl.frame_changed.connect(self._on_frame)
        ctl.analysis_progress.connect(self._on_progress)
        self.export_label: str | None = None

    def _on_busy(self, _busy) -> None:
        self.refresh()

    def _on_frame(self, name: str) -> None:
        self.grid.model_.refresh([name])

    # ------------------------------------------------------------ armado

    def _header(self) -> QWidget:
        w = QFrame()
        w.setObjectName("header")
        logo = QLabel()
        logo.setPixmap(film_icon(24))
        name = QLabel("Negconv")
        name.setFont(T.ui_font(16, QFont.Weight.DemiBold))
        self.path = QLineEdit()
        self.path.setObjectName("path")
        self.path.setReadOnly(True)
        self.path.setFont(T.mono(13))
        self.path.setPlaceholderText("Ninguna carpeta abierta")
        self.path.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.open_btn = button("Abrir carpeta")
        self.open_menu = QMenu(self.open_btn)
        self.open_btn.setMenu(self.open_menu)
        self.path.setCursor(Qt.CursorShape.PointingHandCursor)
        self.path.setToolTip("Hacé clic para abrir otro rollo (o arrastrá una carpeta a la ventana)")
        self.path.mousePressEvent = lambda e: self.open_folder.emit()
        self.export_btn = button("Exportar", primary=True)
        self.export_btn.clicked.connect(self.export)
        self.export_btn.setMinimumWidth(170)
        self.capture_btn = button("Captura")
        self.capture_btn.setToolTip("Disparar la cámara desde la PC y medir el foco de cada toma")
        self.capture_btn.clicked.connect(self.capture)
        lay = hbox(logo, 8, name, 22, self.path, 16, self.open_btn, 10, self.capture_btn, 10, self.export_btn,
                   margins=(18, 10, 18, 10))
        lay.setStretchFactor(self.path, 1)
        w.setLayout(lay)
        return w

    def _empty(self) -> QWidget:
        w = QWidget()
        w.setObjectName("photoArea")
        w.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        lay = QVBoxLayout(w)
        lay.addStretch(1)
        icon = QLabel()
        icon.setPixmap(film_icon(44, T.TEXT_MUTED))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t = QLabel("Abrí la carpeta de un rollo")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        t.setFont(T.ui_font(18, QFont.Weight.DemiBold))
        sub = label("Los NEF de la carpeta se analizan como un solo rollo. El estado se guarda en .negconv.json.",
                    "muted")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b = button("Abrir carpeta", primary=True)
        b.clicked.connect(self.open_folder)
        b.setFixedWidth(180)
        lay.addWidget(icon)
        lay.addSpacing(12)
        lay.addWidget(t)
        lay.addWidget(sub)
        lay.addSpacing(18)
        lay.addLayout(hbox(None, b, None))
        lay.addSpacing(6)
        lay.addLayout(hbox(None, label("o arrastrá la carpeta a esta ventana", "faint"), None))
        lay.addSpacing(26)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(2)
        lay.addLayout(hbox(None, self.recent_box, None))
        lay.addStretch(2)
        return w

    def set_recent(self, folders: list[str]) -> None:
        """Rollos abiertos hace poco: en el menú de "Abrir carpeta" y en la pantalla vacía."""
        m = self.open_menu
        m.clear()
        m.addAction("Elegir carpeta…", self.open_folder.emit)
        if folders:
            m.addSeparator()
            sec = m.addAction("Recientes")
            sec.setEnabled(False)
            for f in folders:
                m.addAction(f, lambda f=f: self.open_path.emit(f))
        while self.recent_box.count():
            it = self.recent_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if folders:
            self.recent_box.addWidget(section("Recientes"))
            for f in folders[:6]:
                b = button(f, kind="link")
                b.setFont(T.mono(13))
                b.clicked.connect(lambda _=False, f=f: self.open_path.emit(f))
                self.recent_box.addWidget(b, 0, Qt.AlignmentFlag.AlignLeft)

    def _side(self) -> QWidget:
        from .edit_panel import RollPrintPanel, _scroll

        frame = QFrame()
        frame.setObjectName("sidePanel")
        frame.setFixedWidth(290)
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(0, 0, 0, 0)
        w = QWidget()
        fl.addWidget(_scroll(w))
        lay = QVBoxLayout(w)
        lay.setContentsMargins(18, 22, 14, 18)
        lay.setSpacing(10)
        lay.addWidget(section("Tipo de película"))
        self.film_cards: dict[str, OptionCard] = {}
        for key, title, sub in FILMS:
            c = OptionCard(title, sub)
            c.clicked.connect(lambda k=key: self._choose_film(k))
            self.film_cards[key] = c
            lay.addWidget(c)
        lay.addSpacing(16)
        lay.addWidget(section("Orientación del rollo"))
        self.rotate_btn = button("Rotar 90°")
        self.flip_btn = button("Espejar", kind="option", checkable=True)
        self.rotate_btn.clicked.connect(self._rotate)
        self.flip_btn.clicked.connect(self._flip)
        lay.addLayout(hbox(self.rotate_btn, self.flip_btn, spacing=10))
        self.orient_label = label("", "faint", wrap=True)
        lay.addWidget(self.orient_label)
        lay.addSpacing(10)
        lay.addWidget(section("Copia del rollo"))
        self.ev_value = label("", "muted", mono=13)
        self.ev_reset = button("0", kind="link")
        self.ev_reset.setToolTip("Volver a 0")
        self.ev_reset.clicked.connect(lambda: self.ev_slider.setValue(0))
        self.ev_slider = QSlider(Qt.Orientation.Horizontal)
        self.ev_slider.setRange(-20, 20)  # décimas de paso
        self.ev_slider.setPageStep(5)
        self.ev_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ev_slider.setToolTip("Aclara u oscurece todo el rollo por igual, como abrir o cerrar el diafragma\n"
                                  "al copiar. Las luces se comprimen con el brillo del papel en vez de quemarse.")
        self.ev_timer = QTimer(self)
        self.ev_timer.setSingleShot(True)
        self.ev_timer.setInterval(200)
        self.ev_timer.timeout.connect(lambda: self.ctl.set_compensation(self.ev_slider.value() / 10))
        self.ev_slider.valueChanged.connect(self._ev_moved)
        lay.addLayout(hbox(QLabel("Exposición de copia"), None, self.ev_value, 8, self.ev_reset))
        lay.addWidget(self.ev_slider)
        self.print_panel = RollPrintPanel(self.ctl)
        lay.addWidget(self.print_panel)
        lay.addWidget(label("Vale para todo el rollo. Cada foto se ajusta encima en el visor, pestaña Revelado.",
                            "faint", wrap=True))
        lay.addSpacing(10)
        lay.addWidget(section("Base del film"))
        card = QFrame()
        card.setObjectName("baseCard")
        self.swatch = QLabel()
        self.swatch.setFixedSize(38, 38)
        self.base_title = QLabel("—")
        self.base_title.setFont(T.ui_font(14, QFont.Weight.Medium))
        self.base_title.setWordWrap(True)
        self.base_rgb = label("", "muted", mono=12)
        info = QVBoxLayout()
        info.setSpacing(2)
        info.addWidget(self.base_title)
        info.addWidget(self.base_rgb)
        card.setLayout(hbox(self.swatch, 6, info, spacing=8, margins=(12, 12, 12, 12)))
        lay.addWidget(card)
        self.pick_btn = button("Elegir zona manualmente", kind="dashed")
        self.pick_btn.clicked.connect(self.pick_base)
        lay.addWidget(self.pick_btn)
        self.reset_base_btn = button("Volver a la base detectada", kind="link")
        self.reset_base_btn.clicked.connect(self.ctl.reset_base)
        lay.addLayout(hbox(self.reset_base_btn, None))
        self.warn = QFrame()
        self.warn.setObjectName("warnBox")
        wl = QVBoxLayout(self.warn)
        wl.setContentsMargins(12, 10, 12, 10)
        self.warn_label = label("", wrap=True)
        wl.addWidget(self.warn_label)
        lay.addWidget(self.warn)
        lay.addStretch(1)
        lay.addWidget(separator())
        lay.addSpacing(8)
        lay.addWidget(label("Normalización calculada sobre todo el rollo", wrap=True))
        lay.addWidget(label("Ctrl+Z deshace cualquier cambio.", "muted", wrap=True))
        return frame

    def _main(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("filterBar")
        self.pills = {k: button(t, kind="pill", checkable=True)
                      for k, t in ((ALL, "Todas"), (SELECTED, "Seleccionadas"), (REVIEW, "Revisar recorte"),
                                     (FOCUS, "Revisar foco"))}
        for k, b in self.pills.items():
            b.clicked.connect(lambda _=False, k=k: self.set_filter(k))
        self.count_label = label("", "muted")
        self.all_btn = button("Todas", kind="link")
        self.none_btn = button("Ninguna", kind="link")
        self.all_btn.clicked.connect(lambda: self.ctl.select_all(True))
        self.none_btn.clicked.connect(lambda: self.ctl.select_all(False))
        bar.setLayout(hbox(*self.pills.values(), None, self.count_label, 16, self.all_btn, 8, self.none_btn,
                           spacing=10, margins=(20, 12, 20, 12)))
        lay.addWidget(bar)
        self.banner = QFrame()
        self.banner.setObjectName("reviewBanner")
        icon = QLabel()
        icon.setPixmap(alert_icon(16))
        self.banner_label = QLabel("")
        self.review_btn = button("Empezar revisión", primary=True)
        self.review_btn.clicked.connect(self.start_review)
        self.banner.setLayout(hbox(icon, self.banner_label, None, self.review_btn, spacing=10, margins=(14, 8, 8, 8)))
        holder = QWidget()
        holder.setLayout(hbox(self.banner, margins=(20, 14, 20, 0)))
        self.banner_holder = holder
        lay.addWidget(holder)
        self.grid = ThumbGrid(self.ctl)
        self.grid.toggle.connect(self.ctl.toggle_selected)
        self.grid.open_name.connect(self.open_viewer)
        lay.addWidget(self.grid, 1)
        status = QFrame()
        status.setObjectName("statusBar")
        self.cache_label = QLabel("")
        self.crop_label = QLabel("")
        self.hint_label = QLabel("Hacé clic en el nombre para abrir el visor")
        status.setLayout(hbox(self.cache_label, 28, self.crop_label, None, self.hint_label, margins=(20, 8, 20, 8)))
        lay.addWidget(status)
        return w

    # ------------------------------------------------------------ acciones

    def _choose_film(self, film: str) -> None:
        self.ctl.set_film(film)
        self._show_film(film)

    def _show_film(self, film: str | None) -> None:
        for k, c in self.film_cards.items():
            c.setSelected(k == film)

    def _rotate(self) -> None:
        st = self.ctl.state
        if st:
            self.ctl.set_orientation(st.rotate + 90, st.flip)

    def _ev_moved(self, v: int) -> None:
        self.ev_value.setText(fmt_ev(v / 10))
        self.ev_timer.start()

    def _flip(self) -> None:
        st = self.ctl.state
        if st:
            self.ctl.set_orientation(st.rotate, not st.flip)

    def set_filter(self, key: str) -> None:
        self.filter = key
        self.refresh()

    def set_export_label(self, text: str | None) -> None:
        self.export_label = text
        self.refresh()

    def _on_opened(self) -> None:
        s = self.ctl.session
        self.path.setText(str(s.folder))
        self.path.setCursorPosition(0)
        self.filter = ALL
        self.stack.setCurrentIndex(1)
        self.refresh()

    def _on_progress(self, done: int, total: int) -> None:
        if self.ctl.busy:
            self.crop_label.setText(f"Analizando el rollo… {done} de {total}")

    # ------------------------------------------------------------ refresco

    def refresh(self) -> None:
        ctl, s = self.ctl, self.ctl.session
        if s is None:
            self.export_btn.setEnabled(False)
            self.export_btn.setText("Exportar")
            return
        st = s.state
        names = s.names
        total = len(names)
        sel = s.selected() if st else names
        review = s.review_list()
        focus, unmeasured = s.focus_review()
        if (self.filter == REVIEW and not review) or (self.filter == FOCUS and not focus):
            self.filter = ALL
        shown = {ALL: names, SELECTED: [n for n in names if n in set(sel)], REVIEW: review,
                 FOCUS: focus}[self.filter]
        self.grid.model_.set_names(shown)
        portrait = bool(st and st.rotate % 180 == 90)
        if portrait != self.grid.portrait:
            self.grid.portrait = portrait
            self.grid.relayout()
        self.grid.viewport().update()

        for k, b in self.pills.items():
            b.setChecked(k == self.filter)
        self.pills[ALL].setText(f"Todas ({total})")
        self.pills[REVIEW].setText(f"Revisar recorte ({len(review)})" if st else "Revisar recorte")
        self.pills[REVIEW].setEnabled(bool(review))
        self.pills[FOCUS].setText(f"Revisar foco ({len(focus)})" if st else "Revisar foco")
        self.pills[FOCUS].setEnabled(bool(focus))
        self.pills[FOCUS].setToolTip("Fuera de foco (más de 9 px en el borde de las perforaciones) o desparejo "
                                     "entre izquierda y derecha. Las fotos sin perforaciones enteras quedan sin medir: "
                                     "su foco se controla en Captura")
        self.count_label.setText(f"{len(sel)} de {total} seleccionadas")
        self.banner_holder.setVisible(self.filter == REVIEW)
        n = len(review)
        self.banner_label.setText(
            f"En {'esta foto' if n == 1 else f'estas {n} fotos'} el recorte automático no está seguro")

        if self.export_label:
            self.export_btn.setText(self.export_label)
            self.export_btn.setEnabled(True)
        else:
            self.export_btn.setText(f"Exportar {len(sel)} foto{'s' if len(sel) != 1 else ''}")
            self.export_btn.setEnabled(bool(st) and bool(sel) and not ctl.busy)

        self._show_film(ctl._pending_film or (st.film if st else None))
        for c in self.film_cards.values():
            c.setEnabled(st is not None or not ctl.busy)
        has_state = st is not None
        self.rotate_btn.setEnabled(has_state)
        self.flip_btn.setEnabled(has_state)
        self.flip_btn.setChecked(bool(st and st.flip))
        if st:
            parts = [f"rotación {st.rotate}°" if st.rotate else "sin rotar"] + (["espejado"] if st.flip else [])
            own = sum(1 for fr in st.frames.values() if fr.get("rotate"))
            extra = f". {own} foto{'s' if own != 1 else ''} con giro propio" if own else ""
            self.orient_label.setText("Ahora: " + ", ".join(parts) + extra
                                      + ". Para girar una sola foto: clic derecho en la miniatura.")
            ev10 = round(st.compensation * 10)
            if not self.ev_timer.isActive() and self.ev_slider.value() != ev10:
                self.ev_slider.blockSignals(True)
                self.ev_slider.setValue(ev10)
                self.ev_slider.blockSignals(False)
            self.ev_value.setText(fmt_ev(st.compensation))
        else:
            self.orient_label.setText("")
        self.ev_slider.setEnabled(bool(st and st.stats))
        self.ev_reset.setVisible(bool(st and st.compensation))
        self.print_panel.refresh()

        color = ctl.base_color()
        if color is not None:
            self.swatch.setStyleSheet(f"background: {color.name()}; border-radius: 6px;")
            manual = st.base.get("source") == "manual"
            self.base_title.setText("Elegida a mano" if manual else "Detectada automáticamente")
            rgb = st.base["rgb"]
            self.base_rgb.setText("RGB " + " · ".join(f"{v:.3f}" for v in rgb))
            self.reset_base_btn.setVisible(manual)
        else:
            self.swatch.setStyleSheet(f"background: {T.CONTROL}; border-radius: 6px;")
            self.base_title.setText("Analizando…" if ctl.busy else "Sin detectar")
            self.base_rgb.setText("")
            self.reset_base_btn.setVisible(False)
        self.pick_btn.setEnabled(has_state and not ctl.busy)
        self.reset_base_btn.setEnabled(not ctl.busy)
        warns = s.warnings
        self.warn.setVisible(bool(warns))
        self.warn_label.setText("\n".join(f"• {w[:1].upper()}{w[1:]}" for w in warns))

        self.cache_label.setText(f"Vistas previas en caché: {ctl.cached_previews()}/{total}")
        if ctl.busy:
            d, t = ctl._progress
            self.crop_label.setText(f"Analizando el rollo… {d} de {t}" if d < t else "Calculando base y recortes…")
        elif st:
            ok, pend = s.summary()
            text = f"Recorte detectado: {ok} ok · {pend} para revisar · Foco: {len(focus)} para revisar"
            self.crop_label.setText(text + (f" · sin medir: {unmeasured}" if unmeasured else ""))
        else:
            self.crop_label.setText("")
