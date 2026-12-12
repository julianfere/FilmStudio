import numpy as np
import pytest

from negconv.core import review as RV
from negconv.core.invert import PROFILES, RollStats, build_luts, compensate
from negconv.core.roll import ExportJob, make_jobs
from negconv.core.state import RollState


def test_compensation_keeps_black_and_never_clips_hard():
    x = np.linspace(0, 1, 1001)
    up = compensate(x, 1.0)
    assert up[0] == 0 and np.all(np.diff(up) > 0)  # monótona: las luces se comprimen, no se cortan
    assert up[-1] == pytest.approx(1.0)  # el blanco de antes sigue siendo blanco
    assert up[100] == pytest.approx(0.2)  # tonos medios y bajos: el doble de luz
    down = compensate(x, -1.0)
    assert down[1000] == pytest.approx(0.5)
    assert compensate(x, 0.0) is x


def test_luts_brighter_with_positive_ev():
    stats, prof = RollStats([0.05] * 3, [1.2] * 3), PROFILES["c41"]
    a = build_luts([0.2, 0.08, 0.05], stats, prof).astype(int)
    b = build_luts([0.2, 0.08, 0.05], stats, prof, ev=1.0).astype(int)
    assert np.all(b >= a) and (b > a).any()  # más clara, nunca más oscura


def _state():
    st = RollState(rotate=90, wb=[1, 1, 1, 1], base={"rgb": [0.2, 0.08, 0.05]}, stats={"lo": [0] * 3, "hi": [1] * 3})
    st.frames = {"a.NEF": {"selected": True}, "b.NEF": {"selected": True}}
    return st


def test_frame_rotation_adds_to_roll(tmp_path):
    st = _state()
    assert RV.rotate_frame(st, "a.NEF", 90) == 90
    assert st.orientation("a.NEF") == (180, False) and st.orientation("b.NEF") == (90, False)
    RV.rotate_frame(st, "a.NEF", 270)
    assert "rotate" not in st.frames["a.NEF"]  # vuelta completa: sin giro propio
    RV.rotate_frame(st, "b.NEF", 270)
    for n in ("a.NEF", "b.NEF"):
        (tmp_path / n).write_bytes(b"x")
    jobs = {j.name: j for j in make_jobs([tmp_path / "a.NEF", tmp_path / "b.NEF"], tmp_path, st, "fast", True)}
    assert jobs["a.NEF"].rotate == 90 and jobs["b.NEF"].rotate == 0


def test_signature_without_compensation_is_stable(tmp_path):
    (tmp_path / "a.NEF").write_bytes(b"x")
    st = _state()
    j0 = make_jobs([tmp_path / "a.NEF"], tmp_path, st, "fast", True)[0]
    d = dict(j0.__dict__)
    d.pop("ev")
    assert ExportJob(**d).signature() == j0.signature()
    st.compensation = 0.5
    assert make_jobs([tmp_path / "a.NEF"], tmp_path, st, "fast", True)[0].signature() != j0.signature()
