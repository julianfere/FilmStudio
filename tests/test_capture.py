"""Captura: tomas de una sesión (núcleo) y pantalla Captura con la cámara simulada."""
import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from conftest import SAMPLES, require_samples
from negconv.core.capture import DISCARDED, INBOX, KEPT, PENDING, CaptureSession, check_shot


def _nef(path, data=b"nef"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_keep_and_discard(tmp_path):
    roll = tmp_path / "rollo"
    _nef(roll / "_DSC0001.NEF", b"ya estaba")
    s = CaptureSession(roll)
    a = s.add(_nef(s.ensure_inbox() / "_DSC0001.NEF", b"nueva"))
    b = s.add(_nef(s.inbox / "_DSC0002.NEF"))
    dest = s.keep(a)
    assert dest.name == "_DSC0001-2.NEF" and dest.read_bytes() == b"nueva"  # no pisa la del rollo
    assert (roll / "_DSC0001.NEF").read_bytes() == b"ya estaba"
    assert a.status == KEPT and a.name == "_DSC0001-2.NEF"
    with pytest.raises(ValueError):
        s.keep(a)
    s.discard(b)
    assert b.status == DISCARDED and not (roll / INBOX).exists()  # bandeja vacía: se borra
    assert s.counts() == {PENDING: 0, KEPT: 1, DISCARDED: 1}


def test_leftovers_come_back(tmp_path):
    roll = tmp_path / "rollo"
    _nef(roll / INBOX / "_DSC0009.NEF")
    s = CaptureSession(roll)
    assert [x.name for x in s.pending()] == ["_DSC0009.NEF"]


@pytest.mark.samples
def test_check_shot_on_sample():
    require_samples()
    nef = sorted(SAMPLES.glob("*.NEF"))[0]
    c = check_shot(nef)
    assert c.result.width is not None and c.notes
    assert set(c.zones()) >= {"sup-centro", "inf-centro"}
    assert c.seconds < 10


@pytest.mark.samples
def test_capture_page_flow(qtbot, tmp_path):
    """Disparar con la cámara simulada, ver la medición, dejar la toma en el rollo y verla en la grilla."""
    require_samples()
    pytest.importorskip("PySide6")
    from negconv.core.camera.fake import FakeCamera
    from negconv.core.preview import PreviewCache
    from negconv.ui.app import MainWindow
    from negconv.ui.camera_ctl import CameraController
    from negconv.ui.controller import Controller

    nefs = sorted(SAMPLES.glob("*.NEF"))[:3]
    roll = tmp_path / "rollo"
    roll.mkdir()
    for p in nefs[:2]:
        shutil.copy(p, roll / p.name)
    cam_ctl = CameraController(lambda: FakeCamera([nefs[2]], capture_delay=0.05))
    ctl = Controller(PreviewCache(tmp_path / "cache"), workers=2)
    win = MainWindow(ctl, cam=cam_ctl)
    qtbot.addWidget(win)
    win.show()

    def wait(cond, timeout=180):
        t = time.perf_counter()
        while not cond():
            assert time.perf_counter() - t < timeout, "tiempo de espera agotado"
            qtbot.wait(20)

    win.open(str(roll))
    wait(lambda: win.ctl.session and win.ctl.session.analyzed and not win.ctl.busy)
    win.roll.capture_btn.click()
    page = win.capture
    assert win.stack.currentWidget() is page
    wait(lambda: cam_ctl.connected)
    assert page.shoot_btn.isEnabled() and page.combos["iso"].isEnabled()
    assert not page.combos["mode"].isEnabled()  # el modo se cambia en el dial
    page.shoot_btn.click()
    wait(lambda: cam_ctl.session.shots and cam_ctl.session.shots[-1].check is not None)
    shot = cam_ctl.session.shots[-1]
    assert shot.path.parent.name == INBOX
    assert page.verdict.text().lower() == shot.check.result.verdict
    assert page.cells["sup-centro"].text() != "–" or page.cells["inf-centro"].text() != "–"
    assert len(win.ctl.names) == 2  # todavía no está en el rollo
    page.keep_btn.click()
    wait(lambda: len(win.ctl.names) == 3 and not win.ctl.busy and win.ctl.session.complete)
    assert nefs[2].name in win.ctl.state.frames
    assert not page.keep_btn.isVisible()
    win.capture.back.emit()
    assert win.stack.currentWidget() is win.roll
    cam_ctl.shutdown()
    ctl.shutdown()
