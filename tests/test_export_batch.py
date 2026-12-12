import errno
import shutil

import pytest

from negconv.core import roll as R
from negconv.core.session import RollSession
from negconv.core.preview import PreviewCache
from conftest import SAMPLES, require_samples


def test_error_report_and_messages(tmp_path):
    res = [{"name": "a.NEF", "file": "x"}, {"name": "b.NEF", "error": "sin memoria suficiente", "attempts": 2}]
    p = R.write_error_report(tmp_path, res)
    txt = p.read_text(encoding="utf-8")
    assert "b.NEF: sin memoria suficiente (2 intentos)" in txt and "a.NEF" not in txt
    assert R.write_error_report(tmp_path, res[:1]) is None and not p.exists()  # sin errores: se borra
    assert "espacio" in R.describe_error(OSError(errno.ENOSPC, "x"))
    assert "memoria" in R.describe_error(MemoryError())


@pytest.mark.samples
def test_retry_record_and_only_changed(tmp_path):
    require_samples()
    names = ["_DSC7610.NEF", "_DSC7611.NEF"]
    for n in names:
        try:
            (tmp_path / n).hardlink_to(SAMPLES / n)
        except OSError:
            shutil.copy(SAMPLES / n, tmp_path / n)
    s = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    frames = s.develop(workers=2)
    s.apply_analysis(frames, *s.analyze(frames, film="bw"))
    s.set_output_dir(tmp_path / "out")

    jobs = s.export_jobs("fast", True, names)
    assert set(s.export_statuses(jobs).values()) == {R.NEW}
    bad = R.ExportJob(**{**jobs[1].__dict__, "src": str(tmp_path / "no-existe.NEF")})
    events = []
    res = R.export_roll([jobs[0], bad], workers=2, on_event=events.append)
    err = [r for r in res if "error" in r]
    assert len(err) == 1 and err[0]["attempts"] == 2
    assert any(e.stage == R.QUEUED and "reintento" in e.message for e in events)
    report = s.finish_export([jobs[0], bad], res)
    assert report is not None and report.exists()

    # Reabrir: la exportada está al día; cambiar el demosaico o el recorte la vuelve "cambió".
    s2 = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    st = s2.export_statuses(s2.export_jobs("fast", True, names))
    assert st == {names[0]: R.CURRENT, names[1]: R.NEW}
    assert s2.export_statuses(s2.export_jobs("quality", True, names[:1]))[names[0]] == R.CHANGED
    s2.state.frames[names[0]]["crop"]["angle"] += 0.5
    assert s2.export_statuses(s2.export_jobs("fast", True, names[:1]))[names[0]] == R.CHANGED

    # Reanalizar conserva el registro de exportación.
    s2.state.frames[names[0]]["crop"]["angle"] -= 0.5
    fr = s2.develop(workers=2)
    s2.apply_analysis(fr, *s2.analyze(fr))
    assert s2.export_statuses(s2.export_jobs("fast", True, names[:1]))[names[0]] == R.CURRENT
