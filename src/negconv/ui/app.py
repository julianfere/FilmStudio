"""Ventana principal: navegación Rollo ↔ Visor y diálogo Exportar."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QMessageBox, QStackedWidget

from . import theme as T
from .camera_ctl import CameraController
from .capture_page import CapturePage
from .controller import Controller
from .export_dialog import ExportDialog
from .roll_page import RollPage
from .viewer_page import ViewerPage
from .widgets import film_icon


class MainWindow(QMainWindow):
    def __init__(self, ctl: Controller | None = None, cam: CameraController | None = None):
        super().__init__()
        self.ctl = ctl or Controller()
        self.cam = cam or CameraController()
        self.setWindowTitle("Negconv")
        self.setWindowIcon(QIcon(film_icon(64)))
        self.resize(1440, 960)
        self.setObjectName("app")
        self.stack = QStackedWidget()
        self.roll = RollPage(self.ctl)
        self.viewer = ViewerPage(self.ctl)
        self.stack.addWidget(self.roll)
        self.stack.addWidget(self.viewer)
        self.capture = CapturePage(self.cam)
        self.stack.addWidget(self.capture)
        self.setCentralWidget(self.stack)
        self.export_dialog: ExportDialog | None = None

        self.roll.open_folder.connect(self.choose_folder)
        self.roll.open_path.connect(self.open)
        self.setAcceptDrops(True)
        self.roll.set_recent(self._recent())
        self.roll.open_viewer.connect(self.open_viewer)
        self.roll.start_review.connect(self.start_review)
        self.roll.pick_base.connect(self.pick_base)
        self.roll.export.connect(self.show_export)
        self.viewer.back.connect(self.show_roll)
        self.roll.capture.connect(self.show_capture)
        self.capture.back.connect(self.show_roll)
        self.capture.choose_folder.connect(self.choose_capture_folder)
        self.cam.kept.connect(self.ctl.roll_files_changed)
        self.cam.base_shot.connect(self.ctl.use_base_shot)
        self.cam.message.connect(self.show_notice)
        self.cam.error.connect(self.show_error)
        self.ctl.error.connect(self.show_error)
        self.ctl.opened.connect(self._on_opened)

        # Deshacer / rehacer: Ctrl+Z, Ctrl+Shift+Z y Ctrl+Y, en cualquier pantalla.
        QShortcut(QKeySequence.StandardKey.Undo, self, self.ctl.undo)
        for seq in (QKeySequence("Ctrl+Shift+Z"), QKeySequence("Ctrl+Y")):
            QShortcut(seq, self, self.ctl.redo)
        self.toast = QLabel(self)
        self.toast.setObjectName("toast")
        self.toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.toast.setStyleSheet(f"background: {T.CONTROL_HOVER}; color: {T.TEXT}; border: 1px solid {T.BORDER_STRONG};"
                                 " border-radius: 8px; padding: 8px 16px;")
        self.toast.hide()
        self._toast_timer = QTimer(self, singleShot=True, interval=1800)
        self._toast_timer.timeout.connect(self.toast.hide)
        self.ctl.notice.connect(self.show_notice)

    def choose_folder(self) -> None:
        settings = QSettings("negconv", "negconv")
        start = str(self.ctl.session.folder.parent) if self.ctl.session else settings.value("last_dir", str(Path.home()))
        folder = QFileDialog.getExistingDirectory(self, "Abrir la carpeta de un rollo", start)
        if folder:
            self.open(folder)

    def open(self, folder: str) -> None:
        if self.export_dialog and self.export_dialog.exporting:
            self.show_error("Esperá a que termine la exportación antes de abrir otro rollo.")
            return
        self.ctl.open(folder)

    def _recent(self) -> list[str]:
        v = QSettings("negconv", "negconv").value("recent", [])
        v = [v] if isinstance(v, str) else list(v or [])
        return [f for f in v if Path(f).is_dir()]

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if self._dropped_folder(e) is not None:
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        folder = self._dropped_folder(e)
        if folder:
            self.open(folder)

    @staticmethod
    def _dropped_folder(e) -> str | None:
        """Una carpeta, o un NEF (se abre su carpeta)."""
        for u in e.mimeData().urls():
            p = Path(u.toLocalFile())
            if p.is_dir():
                return str(p)
            if p.is_file() and p.suffix.lower() == ".nef":
                return str(p.parent)
        return None

    def _on_opened(self) -> None:
        s = self.ctl.session
        settings = QSettings("negconv", "negconv")
        settings.setValue("last_dir", str(s.folder.parent))
        recent = [str(s.folder)] + [f for f in self._recent() if Path(f) != s.folder]
        settings.setValue("recent", recent[:10])
        self.roll.set_recent(recent[:10])
        self.setWindowTitle(f"Negconv · {s.folder.name}")
        self.cam.set_folder(s.folder)
        if self.stack.currentWidget() is not self.capture:
            self.show_roll()

    def show_roll(self) -> None:
        self.stack.setCurrentWidget(self.roll)
        self.roll.refresh()

    def show_capture(self) -> None:
        if self.ctl.session and self.cam.session is None:
            self.cam.set_folder(self.ctl.session.folder)
        self.stack.setCurrentWidget(self.capture)

    def choose_capture_folder(self) -> None:
        """Carpeta para las tomas cuando no hay un rollo abierto (un rollo nuevo, todavía vacío)."""
        start = QSettings("negconv", "negconv").value("last_dir", str(Path.home()))
        folder = QFileDialog.getExistingDirectory(self, "Carpeta del rollo para las tomas", start)
        if not folder:
            return
        if any(p.suffix.lower() == ".nef" for p in Path(folder).iterdir() if p.is_file()):
            self.open(folder)  # ya tiene fotos: se abre como rollo y las tomas se suman
        self.cam.set_folder(folder)

    def open_viewer(self, name: str) -> None:
        self.viewer.review = None
        self.stack.setCurrentWidget(self.viewer)
        self.viewer.show_photo(name)

    def start_review(self) -> None:
        if self.ctl.session and self.ctl.session.review_list():
            self.stack.setCurrentWidget(self.viewer)
            self.viewer.start_review()

    def pick_base(self) -> None:
        s = self.ctl.session
        if not s:
            return
        sel = s.selected()
        self.open_viewer(sel[0] if sel else s.names[0])
        self.viewer.set_pick_mode(True)

    def show_export(self) -> None:
        if self.ctl.session is None or self.ctl.state is None:
            return
        if self.export_dialog is None:
            self.export_dialog = ExportDialog(self.ctl, self)
            self.export_dialog.progress.connect(lambda t: self.roll.set_export_label(t or None))
        if not self.export_dialog.exporting:
            self.export_dialog.prepare()
        self.export_dialog.show()
        self.export_dialog.raise_()
        self.export_dialog.activateWindow()

    def show_notice(self, msg: str) -> None:
        """Aviso breve abajo al centro (se va solo)."""
        self.toast.setText(msg)
        self.toast.adjustSize()
        self.toast.move((self.width() - self.toast.width()) // 2, self.height() - self.toast.height() - 40)
        self.toast.raise_()
        self.toast.show()
        self._toast_timer.start()

    def show_error(self, msg: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Negconv")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(msg[:1].upper() + msg[1:] if msg else "Error")
        box.exec()

    def closeEvent(self, e: QCloseEvent) -> None:  # noqa: N802
        if self.export_dialog and self.export_dialog.exporting:
            r = QMessageBox.question(self, "Negconv", "Hay una exportación en curso. ¿Cancelarla y salir?")
            if r != QMessageBox.StandardButton.Yes:
                e.ignore()
                return
            self.export_dialog.runner.cancel.cancel()
        self.ctl.shutdown()
        self.cam.shutdown()
        e.accept()


def camera_smoke() -> int:
    """Prueba del .exe con la cámara: conecta, lee los parámetros y sale.
    0 = bien, 3 = no encuentra la cámara, 4 = la encuentra pero falla."""
    from ..core.camera.base import NotConnected
    from ..core.camera.nikon import open_nikon

    try:
        cam = open_nikon()
        cam.connect()
        try:
            cam.settings()
        finally:
            cam.close()
    except NotConnected:
        return 3
    except Exception:  # noqa: BLE001
        return 4
    return 0


def run(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    if "--camera-smoke" in argv:
        return camera_smoke()
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("Negconv")
    T.apply(app)
    smoke = "--smoke" in argv  # prueba del .exe: abre el rollo, espera el análisis y sale (0 = bien)
    argv = [a for a in argv if a != "--smoke"]
    win = MainWindow()
    win.show()
    if len(argv) > 1 and Path(argv[1]).is_dir():
        win.open(argv[1])
    if smoke:
        _smoke(app, win)
    return app.exec()


def _smoke(app, win: MainWindow) -> None:
    from PySide6.QtCore import QTimer

    def check():
        s = win.ctl.session
        if s is not None and s.analyzed and not win.ctl.busy:
            app.exit(0)

    t = QTimer(win)
    t.timeout.connect(check)
    t.start(250)
    win.ctl.error.disconnect(win.show_error)  # sin diálogos modales
    win.ctl.error.connect(lambda _msg: app.exit(2))
    QTimer.singleShot(180_000, lambda: app.exit(1))
