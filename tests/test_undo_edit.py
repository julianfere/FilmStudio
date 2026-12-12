import numpy as np
import pytest

from negconv.core import review as RV
from negconv.core.edit import Edit, look_for
from negconv.core.invert import STATS_METHOD, Print
from negconv.core.preview import PreviewCache
from negconv.core.roll import make_jobs
from negconv.core.session import RollSession
from negconv.core.state import RollState, load_state, save_state

NAMES = ["a.NEF", "b.NEF", "c.NEF"]


def _session(tmp_path) -> RollSession:
    for n in NAMES:
        (tmp_path / n).write_bytes(b"x")
    st = RollState(wb=[2.0, 1.0, 1.5, 1.0], base={"rgb": [0.2, 0.08, 0.05], "source": "auto"},
                   stats={"lo": [0.03, 0.05, 0.02], "hi": [0.9, 1.0, 0.85], "method": STATS_METHOD},
                   canvas=[6000, 4000])
    st.frames = {n: {"selected": True, "exposure_gain": 1.0} for n in NAMES}
    save_state(tmp_path, st)
    s = RollSession(tmp_path, PreviewCache(tmp_path / "cache"))
    assert s.analyzed
    return s


def test_undo_redo_roundtrip(tmp_path):
    s = _session(tmp_path)
    assert s.can_undo is None
    s.checkpoint("recorte")
    RV.set_manual_crop(s.state, "a.NEF", [0.1, 0.1, 0.9, 0.9])
    s.checkpoint("edición", merge=("edit", "b.NEF", "contrast"))
    s.set_edit("b.NEF", Edit(contrast=0.3))
    s.checkpoint("edición", merge=("edit", "b.NEF", "contrast"))  # mismo arrastre: un solo paso
    s.set_edit("b.NEF", Edit(contrast=0.6))
    assert s.undo() == "edición"
    assert s.edit("b.NEF").empty  # vuelve a antes del arrastre entero
    assert s.state.frames["a.NEF"]["crop"]["source"] == "manual"
    assert s.undo() == "recorte"
    assert "crop" not in s.state.frames["a.NEF"]
    assert s.undo() is None
    assert s.redo() == "recorte" and s.redo() == "edición"
    assert s.edit("b.NEF").contrast == 0.6
    assert load_state(tmp_path).frames["b.NEF"]["edit"] == {"contrast": 0.6}  # queda guardado


def test_undo_keeps_exports_and_destination(tmp_path):
    s = _session(tmp_path)
    s.checkpoint("conversión del rollo")
    s.set_roll_print(Print(grade=1.3))
    s.state.output_dir = str(tmp_path / "otra")
    s.state.frames["a.NEF"]["export"] = {"signature": "x", "file": "f", "size": 1, "at": "hoy"}
    s.undo()
    assert s.roll_print() == Print()
    assert s.state.output_dir == str(tmp_path / "otra")  # no es una edición
    assert s.state.frames["a.NEF"]["export"]["signature"] == "x"  # lo exportado sigue exportado


def test_new_change_clears_redo(tmp_path):
    s = _session(tmp_path)
    s.checkpoint("selección")
    RV.set_selected(s.state, ["a.NEF"], False)
    s.undo()
    s.checkpoint("selección")
    RV.set_selected(s.state, ["b.NEF"], False)
    assert s.redo() is None


def test_look_combines_roll_and_photo(tmp_path):
    s = _session(tmp_path)
    s.state.compensation = 0.5
    s.set_roll_print(Print(grade=1.2, hi_red=0.3))
    s.set_edit("a.NEF", Edit(exposure=-0.25, temperature=0.5, print=Print(dmax=0.0, grade=0.1, gloss=0.0)))
    lk = look_for(s.state, "a.NEF")
    assert lk.ev == pytest.approx(0.25)
    assert lk.pr.grade == pytest.approx(1.3) and lk.pr.hi_red == pytest.approx(0.3) and lk.pr.dmax == pytest.approx(1.0)
    assert lk.wb is not None and lk.wb[0] > lk.wb[2]
    assert look_for(s.state, "b.NEF").wb is None


def test_edit_changes_export_signature(tmp_path):
    s = _session(tmp_path)
    files = [tmp_path / n for n in NAMES]
    before = {j.name: j.signature() for j in make_jobs(files, tmp_path / "out", s.state, "fast", True)}
    s.set_edit("a.NEF", Edit(sharpen=0.5))
    after = {j.name: j.signature() for j in make_jobs(files, tmp_path / "out", s.state, "fast", True)}
    assert before["a.NEF"] != after["a.NEF"] and before["b.NEF"] == after["b.NEF"]
    job = make_jobs(files[:1], tmp_path / "out", s.state, "fast", True)[0]
    assert job.look().edit.sharpen == 0.5


def test_copy_edit_to_selection(tmp_path):
    s = _session(tmp_path)
    s.set_edit("a.NEF", Edit(saturation=0.4))
    assert s.copy_edit("a.NEF", NAMES) == 2
    assert all(s.edit(n).saturation == 0.4 for n in NAMES)
