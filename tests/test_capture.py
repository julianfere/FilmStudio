"""Captura: tomas de una sesión (núcleo) y pantalla Captura con la cámara simulada."""
import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from conftest import SAMPLES, require_samples
from negconv.core.capture import BASE, DISCARDED, INBOX, KEPT, PENDING, CaptureSession, check_shot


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
    assert s.counts() == {PENDING: 0, KEPT: 1, DISCARDED: 1, BASE: 0}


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


@pytest.mark.samples
def test_use_shot_as_roll_base(qtbot, tmp_path, monkeypatch):
    """"Usar como base": con una foto común avisa y no cambia nada; con film sin exponer cambia la base, y se deshace."""
    require_samples()
    pytest.importorskip("PySide6")
    from negconv.core import capture
    from negconv.core.base_shot import BaseShot, find_base_shot
    from negconv.core.camera.fake import FakeCamera
    from negconv.core.preview import PreviewCache
    from negconv.ui.app import MainWindow
    from negconv.ui.camera_ctl import CameraController
    from negconv.ui.controller import Controller

    nefs = sorted(SAMPLES.glob("*.NEF"))[:3]
    roll = tmp_path / "rollo"
    (roll / INBOX).mkdir(parents=True)
    for p in nefs[:2]:
        shutil.copy(p, roll / p.name)
    shutil.copy(nefs[2], roll / INBOX / nefs[2].name)
    cam_ctl = CameraController(lambda: FakeCamera([nefs[2]], capture_delay=0.05))
    ctl = Controller(PreviewCache(tmp_path / "cache"), workers=2)
    errors = []
    monkeypatch.setattr(MainWindow, "show_error", lambda self, msg: errors.append(msg))  # la ventana espera un clic
    win = MainWindow(ctl, cam=cam_ctl)
    qtbot.addWidget(win)
    win.show()
    try:
        win.open(str(roll))
        qtbot.waitUntil(lambda: bool(ctl.session and ctl.session.analyzed and not ctl.busy), timeout=60000)
        win.roll.capture_btn.click()
        shot = cam_ctl.session.shots[0]
        qtbot.waitUntil(lambda: shot.check is not None, timeout=30000)
        before = dict(ctl.state.base)
        assert win.capture.base_btn.isVisible()
        win.capture.base_btn.click()
        qtbot.waitUntil(lambda: bool(errors), timeout=30000)
        assert "No sirve como base" in errors[0]
        assert shot.status == PENDING and ctl.state.base == before

        ref = ctl.state.ref_exposure
        rgb = [v * 0.9 / 2 for v in before["rgb"]]
        monkeypatch.setattr(capture, "measure_base_shot", lambda p, wb: BaseShot(p.name, rgb, ref / 2))
        win.capture.base_btn.click()
        qtbot.waitUntil(lambda: ctl.state.base["source"] == "manual" and not ctl.busy, timeout=30000)
        assert ctl.state.base["rgb"] == pytest.approx([v * 0.9 for v in before["rgb"]])
        assert shot.status == BASE and find_base_shot(roll) is not None and len(ctl.names) == 2
        assert not win.capture.base_btn.isVisible()
        ctl.undo()
        assert ctl.state.base == before
    finally:
        cam_ctl.shutdown()
        ctl.shutdown()


def test_focus_series_in_the_page(qtbot, tmp_path, monkeypatch):
    """Autofoco, serie y cancelación desde la pantalla, con la cámara simulada y la medición reemplazada."""
    pytest.importorskip("PySide6")
    from negconv.core import grain as G
    from negconv.core.camera.fake import FakeCamera
    from negconv.ui import camera_ctl
    from negconv.ui.camera_ctl import CameraController
    from negconv.ui.capture_page import CapturePage

    seen = {}

    def measure(paths, steps, on_progress=None):
        seen["n"] = (len(paths), all(p.exists() for p in paths))
        shots = [G.GrainShot({f"{z}/0": 1 / (1 + (s + 1) ** 2) for z in G.ZONES} |
                             {f"{z}/1": 1 / (1 + (s + 1) ** 2) for z in G.ZONES}, 0.7, False, 0.63) for s in steps]
        return G.analyze_series(steps, shots)

    monkeypatch.setattr(camera_ctl, "measure_series", measure)
    src = _nef(tmp_path / "_DSC0001.NEF")
    roll = tmp_path / "rollo"
    roll.mkdir()
    fake = FakeCamera([src], capture_delay=0.02, frame_interval=0)
    cam = CameraController(lambda: fake)
    page = CapturePage(cam)
    qtbot.addWidget(page)
    errors = []
    cam.error.connect(errors.append)
    try:
        cam.set_folder(roll)
        page.resize(1200, 760)
        page.show()
        qtbot.waitUntil(lambda: cam.connected, timeout=10000)
        assert page.series_btn.isEnabled() and not page.focus_row.isVisible()
        page.series_btn.click()
        assert not page.shoot_btn.isEnabled() and page.focus_row.isVisible()
        qtbot.waitUntil(lambda: cam.series is not None and not cam.focusing, timeout=30000)
        assert seen["n"] == (10, True) and not list(roll.iterdir())  # las tomas de la serie se borran
        assert page.series_box.isVisible() and page.shoot_btn.isEnabled() and not fake.live
        assert fake.focus == pytest.approx(-0.5, abs=0.15)  # paso −1, desde un foco confirmado

        page.series_btn.click()
        qtbot.waitUntil(lambda: cam.focus_total == 10 and cam.focus_done >= 2, timeout=30000)
        page.cancel_btn.click()
        qtbot.waitUntil(lambda: not cam.focusing, timeout=10000)
        assert not list(roll.iterdir()) and cam.series is None and abs(fake.focus) < 0.15

        fake.fail_next = "autofocus"
        page.af_btn.click()
        qtbot.waitUntil(lambda: bool(errors), timeout=10000)
        assert not cam.focusing and page.af_btn.isEnabled()

        fake.focus = 0.3  # disparar no reenfoca: se prende el Live View para la toma
        page.shoot_btn.click()
        qtbot.waitUntil(lambda: bool(cam.session.shots), timeout=10000)
        assert fake.focus_at_shot[-1] == 0.3 and not fake.live
        qtbot.waitUntil(lambda: cam.session.shots[0].check is not None or cam.session.shots[0].error, timeout=10000)
        assert page.height() == 760 and page.minimumSizeHint().height() <= 760  # el panel no estira la ventana
    finally:
        cam.shutdown()
