"""Interfaz con pytest-qt, sin ventana (QT_QPA_PLATFORM=offscreen)."""
import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QPoint, Qt  # noqa: E402

from conftest import SAMPLES, require_samples  # noqa: E402
from negconv.core.state import load_state  # noqa: E402
from negconv.ui.controller import POS  # noqa: E402
from negconv.ui.viewer_page import CropCanvas  # noqa: E402


def test_canvas_corner_drag_commits_3_2(qtbot):
    c = CropCanvas()
    qtbot.addWidget(c)
    c.resize(900, 640)
    c.canvas_size = (6000, 4000)
    c.set_crop([0.2, 0.2, 0.8, 0.6], 0.0, "3:2")
    c.show()
    r = c.to_px(c.rect_)
    start = r.bottomRight().toPoint()
    with qtbot.waitSignal(c.crop_committed) as sig:
        qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=start)
        qtbot.mouseMove(c, start + QPoint(60, 10))
        qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=start + QPoint(60, 10))
    x0, y0, x1, y1 = sig.args[0]
    assert (x1 - x0) * 6000 / ((y1 - y0) * 4000) == pytest.approx(1.5)
    assert x0 == pytest.approx(0.2) and y0 == pytest.approx(0.2)
    assert x1 > 0.8


def test_canvas_move_keeps_size(qtbot):
    c = CropCanvas()
    qtbot.addWidget(c)
    c.resize(900, 640)
    c.set_crop([0.2, 0.2, 0.5, 0.5], 0.0, "libre")
    c.show()
    mid = c.to_px(c.rect_).center().toPoint()
    with qtbot.waitSignal(c.crop_committed) as sig:
        qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=mid)
        qtbot.mouseMove(c, mid + QPoint(-400, 0))
        qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=mid + QPoint(-400, 0))
    x0, y0, x1, y1 = sig.args[0]
    assert x0 == pytest.approx(0.0) and x1 == pytest.approx(0.3) and y0 == pytest.approx(0.2)


def _wait(qtbot, cond, timeout=120):
    t = time.perf_counter()
    while not cond():
        assert time.perf_counter() - t < timeout, "tiempo de espera agotado"
        qtbot.wait(20)


@pytest.mark.samples
def test_app_flow_on_real_roll(qtbot, tmp_path, monkeypatch):
    require_samples()
    from negconv.core.preview import PreviewCache
    from negconv.ui.app import MainWindow
    from negconv.ui.controller import Controller

    roll = tmp_path / "rollo"
    roll.mkdir()
    names = ["_DSC7610.NEF", "_DSC7611.NEF", "_DSC7613.NEF", "_DSC7614.NEF"]
    for n in names:
        try:
            (roll / n).hardlink_to(SAMPLES / n)
        except OSError:
            shutil.copy(SAMPLES / n, roll / n)
    errors = []
    monkeypatch.setattr(MainWindow, "show_error", lambda self, m: errors.append(m))
    ctl = Controller(PreviewCache(tmp_path / "cache"), workers=2)
    win = MainWindow(ctl)
    qtbot.addWidget(win)
    win.resize(1440, 960)
    win.show()
    win.open(str(roll))
    _wait(qtbot, lambda: ctl.state is not None and not ctl.busy and len(ctl._pos) == len(names))
    assert not errors
    assert ctl.state.film == "bw"  # adivinado por la base
    assert win.roll.grid.model_.rowCount() == 4

    # Selección desde la grilla: clic en la miniatura saca la foto del lote.
    g = win.roll.grid
    r = g.visualRect(g.model_.index(0))
    qtbot.mouseClick(g.viewport(), Qt.MouseButton.LeftButton, pos=r.center())
    assert not load_state(roll).frames[names[0]]["selected"]
    assert win.roll.export_btn.text() == "Exportar 3 fotos"

    # Filtro "revisar foco": una foto fuera de foco y otra sin perforaciones.
    from negconv.core.focus import FocusResult
    from negconv.ui.roll_page import ALL, FOCUS
    saved = {n: ctl.state.frames[n].get("focus") for n in names[:2]}
    ctl.state.frames[names[0]]["focus"] = FocusResult(12.0, 12.0, 12.5, 6, "fuera de foco").to_dict()
    ctl.state.frames[names[1]]["focus"] = FocusResult(None, None, None, 0, "sin perforaciones").to_dict()
    flagged, unmeasured = ctl.session.focus_review()
    assert names[0] in flagged and names[1] not in flagged and unmeasured >= 1
    win.roll.refresh()
    assert win.roll.pills[FOCUS].text() == f"Revisar foco ({len(flagged)})"
    win.roll.pills[FOCUS].click()
    assert win.roll.grid.model_.rowCount() == len(flagged)
    assert "sin medir" in win.roll.crop_label.text()
    for n, f in saved.items():
        ctl.state.frames[n]["focus"] = f
    win.roll.refresh()
    if not ctl.session.focus_review()[0]:
        assert win.roll.filter == ALL  # se vació: vuelve a "Todas"
    win.roll.set_filter(ALL)

    # Visor: recorte manual arrastrando una esquina; queda guardado y en 3:2.
    win.open_viewer(names[1])
    _wait(qtbot, lambda: win.viewer.canvas.image is not None and not win.viewer.canvas.message)
    c = win.viewer.canvas
    p = c.to_px(c.rect_).topLeft().toPoint()
    qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=p)
    qtbot.mouseMove(c, p + QPoint(30, 30))
    qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=p + QPoint(30, 30))
    crop = load_state(roll).frames[names[1]]["crop"]
    assert crop["source"] == "manual"
    w, h = ctl.state.canvas
    x0, y0, x1, y1 = crop["rect"]
    assert (x1 - x0) * w / ((y1 - y0) * h) == pytest.approx(1.5, rel=1e-3)
    win.viewer.reset_btn.click()
    assert load_state(roll).frames[names[1]]["crop"]["source"] == "auto"

    # Orientación del rollo: el recorte mostrado rota con la imagen.
    before = ctl.display_crop(names[1])[0]
    win.roll.rotate_btn.click()
    after = ctl.display_crop(names[1])[0]
    assert ctl.display_canvas() == (h, w)
    assert after == pytest.approx([1 - before[3], before[0], 1 - before[1], before[2]])
    win.roll.rotate_btn.click(), win.roll.rotate_btn.click(), win.roll.rotate_btn.click()
    assert ctl.state.rotate == 0

    # Cambiar el tipo de película no revela de nuevo y conserva la selección.
    win.roll.film_cards["c41"].clicked.emit()
    _wait(qtbot, lambda: not ctl.busy and ctl.state.film == "c41")
    assert not load_state(roll).frames[names[0]]["selected"]

    # Gris con un clic (solo en color): pasa al positivo, el clic recalcula el balance del rollo.
    win.open_viewer(names[1])
    v = win.viewer
    _wait(qtbot, lambda: v.canvas.image is not None and not v.canvas.message)
    assert v.gray_btn.isVisible() and v.gray_btn.isEnabled() and not v.gray_reset.isVisible()
    v.gray_btn.click()
    assert v.mode == POS and v.canvas.pick_mode and v.gray_hint.isVisible()
    qtbot.mouseClick(v.canvas, Qt.MouseButton.LeftButton, pos=v.canvas.rect().center())
    assert not v.canvas.pick_mode
    _wait(qtbot, lambda: not ctl.busy)
    if errors:  # la zona del centro puede no servir (p. ej. muy oscura): se avisa y no cambia nada
        assert ctl.state.neutral is None
        errors.clear()
    else:
        assert load_state(roll).neutral and v.gray_reset.isVisible()
        v.gray_reset.click()
        _wait(qtbot, lambda: not ctl.busy and ctl.state.neutral is None)
    win.show_roll()

    # Revelado: un deslizador cambia la edición de la foto; Ctrl+Z la deshace y Ctrl+Y la rehace.
    win.open_viewer(names[1])
    v = win.viewer
    v.panel_seg.buttons["edit"].click()
    assert v.panel_stack.currentIndex() == 1 and v.mode == POS
    sl = v.edit_panel.sliders["contrast"]
    sl.slider.setValue(sl.slider.maximum())
    qtbot.waitUntil(lambda: ctl.edit(names[1]).contrast == 1.0, timeout=3000)
    assert load_state(roll).frames[names[1]]["edit"] == {"contrast": 1.0}
    qtbot.keyClick(win, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert ctl.edit(names[1]).empty and sl.value() == 0.0
    qtbot.keyClick(win, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    assert ctl.edit(names[1]).contrast == 1.0
    _wait(qtbot, lambda: v.canvas.image is not None and not v.canvas.message)
    v.edit_panel.reset_btn.click()
    assert ctl.edit(names[1]).empty
    v.panel_seg.buttons["crop"].click()
    win.show_roll()

    # Modo revisión: aprobar todas las dudosas (si hay) las saca de la lista.
    pending = ctl.session.review_list()
    if pending:
        win.start_review()
        for _ in pending:
            win.viewer.approve_btn.click()
        assert ctl.session.review_list() == []
        assert win.stack.currentWidget() is win.roll

    # Exportar una foto desde el diálogo, sin bloquear.
    ctl.select_all(False)
    ctl.toggle_selected(names[2])
    win.show_export()
    dlg = win.export_dialog
    assert dlg.title.text() == "Exportar 1 foto"
    dlg.go.click()
    assert dlg.exporting
    _wait(qtbot, lambda: not dlg.exporting, 180)
    assert (roll / "convertidos" / "_DSC7613.png").exists()
    assert "Listo" in dlg.ptitle.text()
    ctl.shutdown()
