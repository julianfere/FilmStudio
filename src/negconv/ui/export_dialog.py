"""Pantalla 3: Exportar (configuración y progreso, sin bloquear la interfaz)."""

from __future__ import annotations

import os
import threading
import time

import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QProgressBar, QStackedWidget,
    QVBoxLayout, QWidget, QHBoxLayout,
)

from ..core import roll as R
from . import theme as T
from .controller import Controller
from .roll_page import FILM_NAMES
from .widgets import OptionCard, button, hbox, label

STAGE_COLOR = {
    R.DONE: T.OK, R.ERROR: T.ERROR, R.CANCELLED: T.TEXT_MUTED, R.QUEUED: T.TEXT_MUTED,
    R.DEVELOPING: T.ACCENT_LIGHT, R.INVERTING: T.ACCENT_LIGHT, R.WRITING: T.ACCENT_LIGHT,
}
STAGE_PART = {R.QUEUED: 0.0, R.DEVELOPING: 0.15, R.INVERTING: 0.6, R.WRITING: 0.75}


def fmt_gb(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def fmt_time(s: float) -> str:
    s = round(s)
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


class ExportRunner(QObject):
    """Corre `export_roll` en un hilo; los eventos llegan al hilo de la interfaz."""

    event = Signal(str, str, str)
    finished = Signal(list, float, bool)

    def __init__(self, ctl: Controller, jobs, workers: int):
        super().__init__()
        self.ctl, self.jobs, self.workers = ctl, jobs, workers
        self.cancel = R.CancelToken()
        self.running = False

    def start(self) -> None:
        self.running = True
        threading.Thread(target=self._run, daemon=True, name="negconv-export").start()

    def _run(self) -> None:
        d = self.ctl.dispatch
        t0 = time.perf_counter()
        try:
            results = R.export_roll(
                self.jobs, workers=self.workers, cancel=self.cancel,
                on_event=lambda e: d.call(lambda ev: self.event.emit(ev.name, ev.stage, ev.message), e),
            )
        except Exception as e:  # noqa: BLE001
            results = [{"name": "", "error": f"{type(e).__name__}: {e}"}]
        dt = time.perf_counter() - t0
        d.call(lambda _: self._done(results, dt), None)

    def _done(self, results, dt) -> None:
        self.running = False
        self.finished.emit(results, dt, self.cancel.cancelled)


class ExportDialog(QDialog):
    progress = Signal(str)  # texto para el botón del encabezado mientras exporta; "" al terminar

    def __init__(self, ctl: Controller, parent=None):
        super().__init__(parent)
        self.ctl = ctl
        self.runner: ExportRunner | None = None
        self.setWindowTitle("Exportar")
        self.setModal(False)
        self.setMinimumWidth(620)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 28, 28, 28)
        card = QFrame()
        card.setObjectName("dialogCard")
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(30, 28, 30, 26)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack)
        self.stack.addWidget(self._config())
        self.stack.addWidget(self._progress())

    # ------------------------------------------------------------ configuración

    def _config(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.title = label("", "title")
        self.subtitle = label("", "muted")
        lay.addWidget(self.title)
        lay.addWidget(self.subtitle)
        lay.addSpacing(14)
        lay.addWidget(label("Destino", "muted"))
        self.dest = QLineEdit()
        self.dest.setObjectName("path")
        self.dest.setReadOnly(True)
        self.dest.setFont(T.mono(13))
        self.dest.setMinimumHeight(40)
        self.dest.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dest.mousePressEvent = lambda e: self._choose_dest()  # clic en la ruta = cambiar
        self.dest_btn = button("Cambiar…")
        self.dest_btn.clicked.connect(self._choose_dest)
        lay.addLayout(hbox(self.dest, self.dest_btn, spacing=10))
        self.dest_reset = button("Usar la carpeta convertidos del rollo", kind="link")
        self.dest_reset.clicked.connect(lambda: self._set_dest(None))
        self.space = label("", "faint", wrap=True)
        lay.addLayout(hbox(self.space, None, self.dest_reset))
        lay.addSpacing(8)
        lay.addWidget(label("Formato", "muted"))
        self.png = OptionCard("PNG 16 bits", "Sin pérdida · para editar en Lightroom")
        self.jpg = OptionCard("JPG 8 bits", "Liviano · para ver y compartir")
        self.png.clicked.connect(lambda: self._format("png"))
        self.jpg.clicked.connect(lambda: self._format("jpg"))
        lay.addLayout(hbox(self.png, self.jpg, spacing=12))
        self.color_note = label("", "faint", wrap=True)
        lay.addWidget(self.color_note)
        lay.addSpacing(10)
        lay.addWidget(label("Demosaico", "muted"))
        self.fast = OptionCard("Rápido", "Para lotes grandes")
        self.quality = OptionCard("Calidad", "Más lento, más detalle")
        self.fast.clicked.connect(lambda: self._demosaic("fast"))
        self.quality.clicked.connect(lambda: self._demosaic("quality"))
        lay.addLayout(hbox(self.fast, self.quality, spacing=12))
        lay.addSpacing(12)
        self.meta = QCheckBox("Copiar fecha y datos de cámara desde el NEF")
        self.meta.setChecked(True)
        self.meta.setCursor(Qt.CursorShape.PointingHandCursor)
        self.meta.toggled.connect(lambda _: self._refresh_status())
        lay.addWidget(self.meta)
        self.skip = QCheckBox("")
        self.skip.setChecked(True)
        self.skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.skip.toggled.connect(lambda _: self._refresh_status())
        lay.addWidget(self.skip)
        self.overwrite = label("", "faint", wrap=True)
        lay.addWidget(self.overwrite)
        lay.addSpacing(14)
        cancel = button("Cancelar")
        cancel.clicked.connect(self.close)
        self.go = button("Exportar", primary=True)
        self.go.clicked.connect(self._start)
        cancel.setMinimumWidth(110)
        self.go.setMinimumWidth(120)
        lay.addLayout(hbox(None, cancel, self.go, spacing=12))
        self._demosaic("fast")
        return w

    def _format(self, fmt: str) -> None:
        s = self.ctl.session
        if s is not None and s.state is not None and s.state.export_format != fmt:
            s.set_export_format(fmt)
        self.png.setSelected(fmt == "png")
        self.jpg.setSelected(fmt == "jpg")
        bw = s is not None and s.state is not None and s.state.film == "bw"
        if fmt == "png":
            self.color_note.setText("Escala de grises 16 bits + ICC" if bw else "ProPhoto RGB 16 bits + ICC")
        else:
            self.color_note.setText("Escala de grises 8 bits + ICC (curva sRGB)" if bw
                                    else "sRGB 8 bits + ICC · los colores fuera de sRGB se recortan")
        if getattr(self, "names", None) is not None:
            self._refresh_status()

    def _demosaic(self, mode: str) -> None:
        self.demosaic = mode
        self.fast.setSelected(mode == "fast")
        self.quality.setSelected(mode == "quality")
        if getattr(self, "names", None) is not None:
            self._refresh_status()

    def prepare(self) -> None:
        """Arma el estado de configuración con la selección actual."""
        s = self.ctl.session
        self.names = s.selected()
        n = len(self.names)
        st = s.state
        self.title.setText(f"Exportar {n} foto{'s' if n != 1 else ''}")
        self.subtitle.setText(f"{s.folder.name} · {FILM_NAMES.get(st.film, st.film)} · recorte y orientación aplicados")
        self._show_dest()
        self._format(st.export_format)
        self.stack.setCurrentIndex(0)
        self.adjustSize()

    # ------------------------------------------------------------ destino

    def _choose_dest(self) -> None:
        s = self.ctl.session
        settings = QSettings("negconv", "negconv")
        start = str(s.output_dir if s.output_dir.exists() else settings.value("last_out_parent", str(s.folder)))
        d = QFileDialog.getExistingDirectory(self, "Carpeta de destino", start)
        if d:
            settings.setValue("last_out_parent", str(Path(d).parent))
            self._set_dest(d)

    def _set_dest(self, path) -> None:
        self.ctl.session.set_output_dir(path)
        self._show_dest()

    def _show_dest(self) -> None:
        s = self.ctl.session
        out = s.output_dir
        self.dest.setText(str(out) + os.sep)
        self.dest.setCursorPosition(0)
        self.dest.setToolTip("Hacé clic para elegir otra carpeta")
        self.dest_reset.setVisible(out != s.default_output_dir)
        self._refresh_status()

    def _refresh_status(self) -> None:
        """Qué fotos ya están exportadas con esta misma configuración, y si entra en el disco."""
        s = self.ctl.session
        if s is None or getattr(self, "names", None) is None:
            return
        out = s.output_dir
        jobs = s.export_jobs(self.demosaic, self.meta.isChecked(), self.names)
        st = s.export_statuses(jobs)
        current = [n for n, v in st.items() if v == R.CURRENT]
        changed = [n for n, v in st.items() if v == R.CHANGED]
        self.skip.setVisible(bool(current))
        self.skip.setText(f"Saltear las {len(current)} que ya están exportadas y no cambiaron" if len(current) != 1
                          else "Saltear la que ya está exportada y no cambió")
        skip = set(current) if current and self.skip.isChecked() else set()
        self.todo = [n for n in self.names if n not in skip]
        n = len(self.todo)
        self.go.setText(f"Exportar {n}" if skip else "Exportar")
        replaced = len(changed) + (len(current) if not skip else 0)
        self.overwrite.setText((f"Ya hay {replaced} archivo{'s' if replaced != 1 else ''} de estas fotos en el destino: "
                                "se reemplazan.") if replaced else "")
        self.overwrite.setVisible(bool(replaced))
        need = s.estimated_export_bytes(self.todo)
        probe = out
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            free = None
        drive = out.drive or str(out.anchor)
        txt = f"Este lote ocupa unos {fmt_gb(need)}"
        if free is not None:
            txt += f" · libres en {drive} {fmt_gb(free)}"
        enough = free is None or free > need * 1.05
        self.space.setText(txt + ("" if enough else " — no alcanza el espacio"))
        self.space.setProperty("role", "faint" if enough else "error")
        self.space.style().unpolish(self.space)
        self.space.style().polish(self.space)
        self.go.setEnabled(bool(self.todo) and enough)

    # ------------------------------------------------------------ progreso

    def _progress(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.ptitle = label("", "title")
        self.psub = label("", "muted")
        lay.addWidget(self.ptitle)
        lay.addWidget(self.psub)
        lay.addSpacing(6)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)
        self.list = QListWidget()
        self.list.setMinimumHeight(260)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        lay.addWidget(self.list, 1)
        self.pnote = label("Podés seguir revisando otras fotos mientras exporta: los cambios valen para la próxima "
                           "exportación.", "faint", wrap=True)
        lay.addWidget(self.pnote)
        self.cancel_btn = button("Cancelar exportación")
        self.cancel_btn.clicked.connect(self._cancel)
        self.open_btn = button("Abrir carpeta")
        self.open_btn.clicked.connect(lambda: os.startfile(str(self.ctl.session.output_dir)))  # noqa: S606
        self.close_btn = button("Cerrar", primary=True)
        self.close_btn.clicked.connect(self.close)
        lay.addLayout(hbox(None, self.cancel_btn, self.open_btn, self.close_btn, spacing=12))
        return w

    def _row(self, name: str) -> tuple[QLabel, QLabel]:
        item = QListWidgetItem()
        row = QWidget()
        n = label(name, mono=13)
        st = label("", mono=12)
        row.setLayout(hbox(n, None, st, margins=(4, 6, 8, 6)))
        item.setSizeHint(row.sizeHint())
        self.list.addItem(item)
        self.list.setItemWidget(item, row)
        return n, st

    def _start(self) -> None:
        s = self.ctl.session
        jobs = s.export_jobs(self.demosaic, self.meta.isChecked(), self.todo)
        if not jobs:
            return
        self.jobs = jobs
        self.workers = R.default_workers()
        self.total = len(jobs)
        self.stages: dict[str, str] = {}
        self.list.clear()
        self.rows = {os.path.basename(j.src): self._row(os.path.basename(j.src)) for j in jobs}
        for name in self.rows:
            self._set_stage(name, R.QUEUED)
        self.t0 = time.perf_counter()
        self.cancel_btn.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self.open_btn.setVisible(False)
        self.close_btn.setVisible(False)
        self.pnote.setVisible(True)
        self.stack.setCurrentIndex(1)
        self._update_header()
        self.runner = ExportRunner(self.ctl, jobs, self.workers)
        self.runner.event.connect(self._on_event)
        self.runner.finished.connect(self._on_finished)
        self.runner.start()

    def _set_stage(self, name: str, stage: str, msg: str = "") -> None:
        self.stages[name] = stage
        _, lb = self.rows[name]
        lb.setText(stage + (f" · {msg}" if msg and stage in (R.DONE, R.ERROR, R.QUEUED) else ""))
        lb.setStyleSheet(f"color: {STAGE_COLOR.get(stage, T.TEXT_MUTED)};")
        if stage == R.ERROR:
            lb.setToolTip(msg)

    def _on_event(self, name: str, stage: str, msg: str) -> None:
        if name in self.rows:
            if self.stages.get(name) in (R.DONE, R.ERROR) and not (stage == R.QUEUED and msg):
                return  # salvo un reintento
            self._set_stage(name, stage, msg)
            self._update_header()

    def _done_count(self) -> int:
        return sum(1 for v in self.stages.values() if v == R.DONE)

    def _update_header(self) -> None:
        done = self._done_count()
        self.ptitle.setText(f"Procesando {min(done + 1, self.total)} de {self.total}")
        self.psub.setText(f"{self.workers} procesos en paralelo · {fmt_time(time.perf_counter() - self.t0)}")
        part = sum(1.0 if v in (R.DONE, R.ERROR) else STAGE_PART.get(v, 0.0) for v in self.stages.values())
        self.bar.setValue(round(1000 * part / max(1, self.total)))
        self.progress.emit(f"Exportando {done} de {self.total}…")

    def _cancel(self) -> None:
        if self.runner and self.runner.running:
            self.runner.cancel.cancel()
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText("Cancelando…")

    def _on_finished(self, results: list, dt: float, cancelled: bool) -> None:
        errors = [r for r in results if "error" in r]
        try:
            report = self.ctl.session.finish_export(self.jobs, results)
        except OSError:
            report = None
        done = self._done_count()
        for name, stage in self.stages.items():
            if stage not in (R.DONE, R.ERROR):
                self._set_stage(name, R.CANCELLED)
        if cancelled:
            self.ptitle.setText("Exportación cancelada")
            self.psub.setText(f"{done} de {self.total} listas · {fmt_time(dt)}")
        else:
            self.ptitle.setText(f"Listo: {done} foto{'s' if done != 1 else ''} en {fmt_time(dt)}")
            out = str(self.ctl.session.output_dir) + os.sep
            fm = QFontMetrics(self.psub.font())
            if errors:
                where = f" · detalle en {R.ERROR_REPORT}" if report else ""
                self.psub.setText(f"{len(errors)} con error: pasá el mouse por la foto para ver el motivo{where}")
            else:
                self.psub.setText(fm.elidedText(out, Qt.TextElideMode.ElideMiddle, 540))
            self.psub.setToolTip(out)
        self.bar.setValue(1000 if not cancelled else self.bar.value())
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setText("Cancelar exportación")
        self.open_btn.setVisible(True)
        self.close_btn.setVisible(True)
        self.pnote.setVisible(False)
        self.progress.emit("")
        self.runner = None

    @property
    def exporting(self) -> bool:
        return self.runner is not None and self.runner.running
