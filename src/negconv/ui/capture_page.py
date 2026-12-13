"""Pantalla Captura: disparar desde la PC y ver el foco de cada toma por zonas.

El foco se ajusta por el visor; la toma de verificación dice cómo quedó (borde de las perforaciones a
resolución completa). El Live View es solo para encuadrar. Maqueta: docs/design/4 · Captura.png.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from . import theme as T
from ..core.capture import DISCARDED, KEPT, PENDING, Shot
from ..core.focus import COLS, SHARP_PX, SOFT_PX, verdict_for
from .camera_ctl import CameraController
from .widgets import Segmented, button, chevron_left, film_icon, hbox, label, section

SHOWN = ("mode", "shutter", "iso", "ev", "wb", "quality")  # en este orden; el zoom del Live View no
VERDICT_COLOR = {"bien": T.OK, "aceptable": T.ACCENT, "fuera de foco": T.ERROR}
ROW_NAMES = (("sup", "Arriba"), ("inf", "Abajo"))
COL_NAMES = {"izq": "izq.", "centro": "centro", "der": "der."}


def color_for(width: float | None) -> str:
    return VERDICT_COLOR.get(verdict_for(width), T.TEXT_MUTED)


def px(v: float | None) -> str:
    return "–" if v is None else f"{v:.1f}".replace(".", ",")


def pair(cell) -> str:
    h, v = cell
    return "–" if h is None and v is None else f"{px(h)} · {px(v)}"


class ShotCanvas(QWidget):
    """La última toma (negativo, JPEG embebido) con las zonas medidas, o el Live View."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName("photoArea")
        self.image: QImage | None = None
        self.shot: Shot | None = None
        self.live = False
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_shot(self, shot: Shot | None, image: QImage | None) -> None:
        self.shot, self.image, self.live = shot, image, False
        self.update()

    def set_live(self, image: QImage) -> None:
        self.image, self.live = image, True
        self.update()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), T.qcolor(T.PHOTO_BG))
        area = QRectF(self.rect()).adjusted(28, 28, -28, -28)
        img = self.image
        if img is None or img.isNull():
            p.setPen(T.qcolor(T.TEXT_MUTED))
            p.setFont(T.ui_font(13))
            msg = "Midiendo…" if self.shot and self.shot.check is None and not self.shot.error else (
                "Sin vista para esta toma" if self.shot else "Todavía no hay tomas: disparar mide el foco")
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, msg)
            return
        s = min(area.width() / img.width(), area.height() / img.height())
        w, h = img.width() * s, img.height() * s
        r = QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(r, img)
        if self.live or self.shot is None or self.shot.check is None:
            return
        # Zonas: las perforaciones de arriba y de abajo, a la izquierda, en el medio y a la derecha.
        f = T.mono(12, QFont.Weight.Medium)
        p.setFont(f)
        fm = QFontMetrics(f)
        bw, bh = max(44.0, w * 0.06), max(30.0, h * 0.07)
        for row, _ in ROW_NAMES:
            y = r.top() + h * 0.055 if row == "sup" else r.bottom() - h * 0.055
            for i, col in enumerate(COLS):
                hv = self.shot.check.cell(row, col)
                vals = [v for v in hv if v is not None]
                if not vals:
                    continue
                x = r.left() + w * (0.08, 0.5, 0.92)[i]
                c = T.qcolor(color_for(min(vals)))
                p.setPen(QPen(c, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(QRectF(x - bw / 2, y - bh / 2, bw, bh), 6, 6)
                text = pair(hv)
                tw = fm.horizontalAdvance(text) + 14
                ty = y + bh / 2 + 6 if row == "sup" else y - bh / 2 - 6 - 22
                tag = QRectF(x - tw / 2, ty, tw, 22)
                tag.moveLeft(min(max(tag.left(), r.left() + 4), r.right() - tw - 4))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(T.qcolor(T.PHOTO_BG, 0.9))
                p.drawRoundedRect(tag, 4, 4)
                p.setPen(c)
                p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)


class ShotCard(QFrame):
    clicked = Signal()

    def __init__(self, ctl: CameraController, shot: Shot):
        super().__init__()
        self.ctl, self.shot = ctl, shot
        self.current = False
        self.setFixedSize(116, 82)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(shot.name)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def paintEvent(self, e) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.shot
        if s.status == DISCARDED:
            p.setOpacity(0.5)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(T.qcolor(T.ACCENT if self.current else T.BORDER), 1.5 if self.current else 1))
        p.setBrush(T.qcolor(T.CONTROL))
        p.drawRoundedRect(r, 6, 6)
        img_r = QRectF(r.left() + 6, r.top() + 6, r.width() - 12, 46)
        img = self.ctl.image(s)
        if img is not None and not img.isNull():
            sc = min(img_r.width() / img.width(), img_r.height() / img.height())
            w, h = img.width() * sc, img.height() * sc
            p.drawImage(QRectF(img_r.center().x() - w / 2, img_r.center().y() - h / 2, w, h), img)
        else:
            p.fillRect(img_r, T.qcolor(T.PHOTO_BG))
        width = s.check.result.width if s.check else None
        y = r.bottom() - 13
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.qcolor(color_for(width) if s.check else T.TEXT_MUTED))
        p.drawEllipse(QPointF(r.left() + 11, y), 4, 4)
        p.setPen(T.qcolor(T.TEXT))
        p.setFont(T.mono(11))
        txt = "error" if s.error else "…" if s.check is None else px(width)
        p.drawText(QRectF(r.left() + 19, y - 8, 40, 16), Qt.AlignmentFlag.AlignVCenter, txt)
        p.setPen(T.qcolor(T.TEXT_MUTED))
        p.setFont(T.ui_font(11))
        st = {PENDING: "", KEPT: "en el rollo", DISCARDED: "descartada"}[s.status]
        p.drawText(QRectF(r.left() + 50, y - 8, r.width() - 56, 16),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, st)


class CapturePage(QWidget):
    back = Signal()
    choose_folder = Signal()

    def __init__(self, cam: CameraController):
        super().__init__()
        self.cam = cam
        self.cards: list[ShotCard] = []
        self.combos: dict[str, QComboBox] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._header())
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self._main(), 1)
        body.addWidget(self._panel())
        lay.addLayout(body, 1)

        cam.status_changed.connect(self._status)
        cam.settings_changed.connect(self._settings)
        cam.shots_changed.connect(self._shots)
        cam.shot_selected.connect(self._show_shot)
        cam.liveview_frame.connect(self._live_frame)
        cam.liveview_changed.connect(self._live_changed)
        sc = QShortcut(QKeySequence(Qt.Key.Key_Space), self, cam.shoot)
        sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._status()
        self._settings()
        self._shots()
        self._show_shot(cam.current)

    # ------------------------------------------------------------ armado

    def _header(self) -> QWidget:
        w = QFrame()
        w.setObjectName("viewerHeader")
        b = button("Rollo", kind="back")
        b.setIcon(chevron_left())
        b.clicked.connect(self.back)
        title = QLabel("Captura")
        title.setFont(T.ui_font(15, QFont.Weight.DemiBold))
        self.folder_label = label("", "muted", mono=12)
        self.cam_label = QLabel("")
        self.cam_label.setObjectName("camPill")
        self.cam_label.setStyleSheet(f"#camPill {{ background: {T.CONTROL}; border: 1px solid {T.BORDER};"
                                     " border-radius: 14px; padding: 5px 12px; }")
        w.setLayout(hbox(b, 12, title, 18, self.folder_label, None, self.cam_label, margins=(14, 10, 18, 10)))
        return w

    def _main(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("filterBar")
        self.view_seg = Segmented([("shot", "Última toma"), ("live", "Live View (encuadre)")])
        self.view_seg.setValue("shot")
        self.view_seg.changed.connect(lambda k: self.cam.set_liveview(k == "live"))
        self.shot_label = label("", "muted", mono=12)
        legend = label(f"horiz · vert, px del sensor · bien ≤ {SHARP_PX:g} · aceptable ≤ {SOFT_PX:g}", "muted")
        bar.setLayout(hbox(self.view_seg, 14, self.shot_label, None, legend, margins=(20, 8, 20, 8)))
        lay.addWidget(bar)

        self.center = QStackedWidget()
        self.canvas = ShotCanvas()
        self.center.addWidget(self.canvas)
        self.empty = QWidget()
        self.empty.setObjectName("photoArea")
        self.empty.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        el = QVBoxLayout(self.empty)
        el.addStretch(1)
        icon = QLabel()
        icon.setPixmap(film_icon(44, T.TEXT_MUTED))
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title = QLabel("")
        self.empty_title.setFont(T.ui_font(18, QFont.Weight.DemiBold))
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text = label("", "muted", wrap=True)
        self.empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_text.setFixedWidth(440)
        self.empty_btn = button("Buscar de nuevo")
        self.empty_btn.setFixedWidth(200)
        self.empty_btn.clicked.connect(self._empty_action)
        el.addWidget(icon)
        el.addSpacing(10)
        el.addWidget(self.empty_title)
        el.addLayout(hbox(None, self.empty_text, None))
        el.addSpacing(14)
        el.addLayout(hbox(None, self.empty_btn, None))
        el.addStretch(2)
        self.center.addWidget(self.empty)
        lay.addWidget(self.center, 1)

        strip = QFrame()
        strip.setObjectName("statusBar")
        sl = QVBoxLayout(strip)
        sl.setContentsMargins(20, 10, 20, 12)
        sl.setSpacing(8)
        self.strip_count = label("", "muted")
        sl.addLayout(hbox(section("Tomas de esta sesión"), 12, self.strip_count, None))
        self.strip_box = QHBoxLayout()
        self.strip_box.setContentsMargins(0, 0, 0, 0)
        self.strip_box.setSpacing(10)
        holder = QWidget()
        holder.setObjectName("stripHolder")
        holder.setStyleSheet("#stripHolder { background: transparent; }")
        holder.setLayout(self.strip_box)
        scroll = QScrollArea()
        scroll.setWidget(holder)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setFixedHeight(96)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.strip_scroll = scroll
        sl.addWidget(scroll)
        lay.addWidget(strip)
        return w

    def _panel(self) -> QWidget:
        frame = QFrame()
        frame.setObjectName("rightPanel")
        frame.setFixedWidth(340)
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)
        lay.addWidget(section("Cámara"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for i, key in enumerate(SHOWN):
            name = QLabel("")
            name.setProperty("role", "muted")
            cb = QComboBox()
            cb.setFont(T.mono(12))
            cb.setFixedWidth(150)
            cb.activated.connect(lambda _i, k=key: self._combo_changed(k))
            self.combos[key] = cb
            grid.addWidget(name, i, 0)
            grid.addWidget(cb, i, 1, Qt.AlignmentFlag.AlignRight)
            cb.setProperty("label", name)
        lay.addLayout(grid)
        self.settings_note = label("Diafragma: en el lente (manual)", "faint", wrap=True)
        lay.addWidget(self.settings_note)
        lay.addSpacing(10)
        self.shoot_btn = button("Disparar y medir foco   Espacio", primary=True)
        self.shoot_btn.setMinimumHeight(52)
        self.shoot_btn.setFont(T.ui_font(15, QFont.Weight.DemiBold))
        self.shoot_btn.clicked.connect(self.cam.shoot)
        lay.addWidget(self.shoot_btn)
        self.delete_box = QCheckBox("Borrar de la tarjeta después de bajarla")
        self.delete_box.setChecked(self.cam.delete_from_card)
        self.delete_box.toggled.connect(lambda on: setattr(self.cam, "delete_from_card", on))
        lay.addWidget(self.delete_box)
        lay.addSpacing(12)

        self.result = QWidget()
        rl = QVBoxLayout(self.result)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)
        rl.addWidget(section("Foco de la última toma"))
        self.verdict = QLabel("")
        self.verdict.setFont(T.ui_font(22, QFont.Weight.DemiBold))
        self.verdict_px = label("", None, mono=15)
        self.verdict_sub = label("", "muted")
        rl.addLayout(hbox(self.verdict, 10, self.verdict_px, 8, self.verdict_sub, None))
        table = QGridLayout()
        table.setHorizontalSpacing(8)
        table.setVerticalSpacing(6)
        for j, col in enumerate(COLS):
            h = label(COL_NAMES[col], "muted")
            h.setAlignment(Qt.AlignmentFlag.AlignCenter)
            table.addWidget(h, 0, j + 1)
        self.cells: dict[str, QLabel] = {}
        for i, (row, rname) in enumerate(ROW_NAMES):
            table.addWidget(label(rname, "muted"), i + 1, 0)
            for j, col in enumerate(COLS):
                c = label("–", None, mono=12)
                c.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.cells[f"{row}-{col}"] = c
                table.addWidget(c, i + 1, j + 1)
        rl.addLayout(table)
        self.notes = QLabel("")
        self.notes.setObjectName("notice")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet(f"color: {T.ACCENT_LIGHT}; padding: 10px 12px;")
        self.notes.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.notes_scroll = QScrollArea()  # el diagnóstico puede ser largo: se lee entero desplazando
        self.notes_scroll.setWidget(self.notes)
        self.notes_scroll.setWidgetResizable(True)
        self.notes_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.notes_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.notes_scroll.setMinimumHeight(150)
        self.notes_scroll.setMaximumHeight(320)
        rl.addWidget(self.notes_scroll, 1)
        self.discard_btn = button("Descartar")
        self.keep_btn = button("Dejarla en el rollo")
        self.keep_btn.setStyleSheet(f"QPushButton {{ color: {T.OK}; border: 1px solid {T.OK}; }}")
        self.discard_btn.clicked.connect(lambda: self.cam.current and self.cam.discard(self.cam.current))
        self.keep_btn.clicked.connect(lambda: self.cam.current and self.cam.keep(self.cam.current))
        rl.addLayout(hbox(self.discard_btn, self.keep_btn, spacing=8))
        self.decided = label("", "muted")
        rl.addWidget(self.decided)
        lay.addWidget(self.result)
        lay.addStretch(1)
        return frame

    # ------------------------------------------------------------ estado

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        if not self.cam.connected:
            self.cam.connect_camera()

    def hideEvent(self, e) -> None:  # noqa: N802
        super().hideEvent(e)
        self.cam.set_liveview(False)

    def _empty_action(self) -> None:
        if self.cam.session is None:
            self.choose_folder.emit()
        else:
            self.cam.connect_camera()

    def _status(self) -> None:
        cam = self.cam
        folder = cam.session.folder if cam.session else None
        self.folder_label.setText(str(folder) if folder else "Sin carpeta")
        if cam.connected:
            self.cam_label.setText(f"<span style='color:{T.OK}'>●</span>  {cam.info.model}  "
                                   f"<span style='color:{T.TEXT_MUTED}'>USB</span>")
        elif cam.connecting:
            self.cam_label.setText(f"<span style='color:{T.TEXT_MUTED}'>● Buscando la cámara…</span>")
        else:
            self.cam_label.setText(f"<span style='color:{T.TEXT_MUTED}'>● Sin cámara</span>")
        show_empty = folder is None or (not cam.connected and not (cam.session and cam.session.shots))
        if folder is None:
            self.empty_title.setText("Elegí dónde guardar las tomas")
            self.empty_text.setText("Abrí un rollo (las tomas que dejes van a su carpeta) o elegí una carpeta nueva.")
            self.empty_btn.setText("Elegir carpeta")
        else:
            self.empty_title.setText("Conectá la cámara por USB" if not cam.connecting else "Buscando la cámara…")
            why = f"\n\n{cam.last_error}" if cam.last_error else ""
            self.empty_text.setText("Prendé la D3400 en modo M y conectala con el cable USB, directo a la PC. "
                                    "Si Windows abre la app Fotos, cerrala. El resto de Negconv sigue funcionando."
                                    + why)
            self.empty_btn.setText("Buscar de nuevo")
            self.empty_btn.setEnabled(not cam.connecting)
        self.center.setCurrentWidget(self.empty if show_empty else self.canvas)
        can = cam.connected and folder is not None and not cam.capturing
        self.shoot_btn.setEnabled(can)
        self.shoot_btn.setText("Disparando…" if cam.capturing else "Disparar y medir foco   Espacio")
        self.view_seg.setEnabled(cam.connected)
        if not cam.connected:
            self.view_seg.setValue("shot")

    def _settings(self) -> None:
        st = self.cam.settings
        for key, cb in self.combos.items():
            s = st.get(key)
            name: QLabel = cb.property("label")
            cb.setVisible(s is not None)
            name.setVisible(s is not None)
            if s is None:
                continue
            name.setText(s.label)
            cb.blockSignals(True)
            cb.clear()
            choices = s.choices if s.writable and s.choices else [s.value]
            for v in choices:
                cb.addItem(s.text(v), v)
            i = cb.findData(s.value)
            cb.setCurrentIndex(max(i, 0))
            cb.setEnabled(bool(s.writable and len(choices) > 1))
            cb.blockSignals(False)
        self.settings_note.setVisible(bool(st))
        mode = st.get("mode")
        if mode is not None and mode.text() != "M":
            self.settings_note.setText(f"El dial está en {mode.text()}: pasalo a M para que la exposición "
                                       "sea igual en todo el rollo. Diafragma: en el lente.")
        else:
            self.settings_note.setText("Diafragma: en el lente (manual)")

    def _combo_changed(self, key: str) -> None:
        cb = self.combos[key]
        self.cam.set_setting(key, cb.currentData())

    def _shots(self) -> None:
        sess = self.cam.session
        shots = sess.shots if sess else []
        while self.strip_box.count():
            it = self.strip_box.takeAt(0)
            if it.widget():
                it.widget().hide()  # se borra después: que no quede dibujada debajo de la nueva
                it.widget().deleteLater()
        self.cards = []
        for s in shots:
            c = ShotCard(self.cam, s)
            c.current = s is self.cam.current
            c.clicked.connect(lambda s=s: self.cam.select(s))
            self.strip_box.addWidget(c)
            self.cards.append(c)
        self.strip_box.addStretch(1)
        if sess:
            n = sess.counts()
            parts = [f"{len(shots)}"]
            if n[KEPT]:
                parts.append(f"{n[KEPT]} en el rollo")
            if n[DISCARDED]:
                parts.append(f"{n[DISCARDED]} descartada{'s' if n[DISCARDED] > 1 else ''}")
            if n[PENDING]:
                parts.append(f"{n[PENDING]} sin decidir")
            self.strip_count.setText(" · ".join(parts))
        else:
            self.strip_count.setText("")
        self.strip_scroll.horizontalScrollBar().setValue(self.strip_scroll.horizontalScrollBar().maximum())
        self._status()
        self._show_shot(self.cam.current)

    def _show_shot(self, shot: Shot | None) -> None:
        for c in self.cards:
            if c.current != (c.shot is shot):
                c.current = c.shot is shot
                c.update()
        if self.view_seg.value() != "live":
            self.canvas.set_shot(shot, self.cam.image(shot))
        self.result.setVisible(shot is not None)
        if shot is None:
            self.shot_label.setText("")
            return
        extra = f" · bajó en {shot.download:.1f} s".replace(".", ",") if shot.download else ""
        self.shot_label.setText(shot.name + extra)
        chk = shot.check
        if shot.error:
            self.verdict.setText("No se pudo medir")
            self.verdict.setStyleSheet(f"color: {T.ERROR}")
            self.verdict_px.setText("")
            self.verdict_sub.setText("")
            self.notes.setText(shot.error)
        elif chk is None:
            self.verdict.setText("Midiendo…")
            self.verdict.setStyleSheet(f"color: {T.TEXT_MUTED}")
            self.verdict_px.setText("")
            self.verdict_sub.setText("")
            self.notes.setText("")
        else:
            w = chk.result.width
            self.verdict.setText(chk.result.verdict.capitalize())
            self.verdict.setStyleSheet(f"color: {color_for(w)}")
            self.verdict_px.setText("" if w is None else f"{px(w)} px")
            self.verdict_sub.setText("en el centro" if w is not None else "")
            self.notes.setText("\n\n".join(chk.notes))
        for z, lb in self.cells.items():
            cell = chk.cell(*z.split("-")) if chk else (None, None)
            vals = [v for v in cell if v is not None]
            lb.setText(pair(cell))
            lb.setStyleSheet(f"color: {color_for(min(vals)) if vals else T.TEXT_MUTED}")
        self.notes_scroll.setVisible(bool(self.notes.text()))
        self.notes_scroll.verticalScrollBar().setValue(0)
        pending = shot.status == PENDING
        self.keep_btn.setVisible(pending)
        self.discard_btn.setVisible(pending)
        self.decided.setVisible(not pending)
        self.decided.setText(f"{shot.name}: {shot.status}")

    def _live_frame(self, img: QImage) -> None:
        if self.view_seg.value() == "live":
            self.canvas.set_live(img)

    def _live_changed(self, on: bool) -> None:
        self.view_seg.setValue("live" if on else "shot")
        if not on:
            self._show_shot(self.cam.current)
        elif self.center.currentWidget() is not self.canvas:
            self.center.setCurrentWidget(self.canvas)

    def sizeHint(self) -> QSize:  # noqa: D102
        return QSize(1440, 900)
