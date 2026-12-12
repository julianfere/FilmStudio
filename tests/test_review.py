import numpy as np
import pytest

from negconv.core import review as RV
from negconv.core import roll as R
from negconv.core.base import BaseEstimate
from negconv.core.frame import Crop
from negconv.core.invert import RollStats
from negconv.core.state import RollState


def _state():
    auto_ok = Crop(rect=[0.1, 0.1, 0.9, 0.9]).to_dict()
    auto_bad = Crop(angle=2.4, rect=[0.1, 0.1, 0.9, 0.9], doubtful=True, reasons=["borde poco claro"],
                    detected_angle=2.4).to_dict()
    frames = {
        "a.NEF": {"auto_crop": auto_ok, "crop": dict(auto_ok), "selected": True},
        "b.NEF": {"auto_crop": auto_bad, "crop": dict(auto_bad), "selected": True},
        "c.NEF": {"auto_crop": auto_bad, "crop": dict(auto_bad), "selected": False},
    }
    return RollState(canvas=[6000, 4000], frames=frames)


def test_needs_review_and_approve():
    s = _state()
    assert RV.needs_review(s) == ["b.NEF", "c.NEF"]
    assert RV.summary(s) == (1, 2)
    RV.approve(s, "b")  # sin extensión
    assert RV.needs_review(s) == ["c.NEF"]
    with pytest.raises(KeyError):
        RV.approve(s, "zzz")


def test_manual_crop_keeps_3_2_and_reset():
    s = _state()
    c = RV.set_manual_crop(s, "b.NEF", [0.0, 0.0, 1.0, 0.5], angle=-1.0)
    w, h = (c.rect[2] - c.rect[0]) * 6000, (c.rect[3] - c.rect[1]) * 4000
    assert w / h == pytest.approx(1.5) and c.source == "manual" and c.angle == -1.0
    assert c.detected_angle == 2.4 and c.doubtful
    free = RV.set_manual_crop(s, "b.NEF", [0.0, 0.0, 1.0, 0.5], aspect="libre")
    assert free.rect == [0.0, 0.0, 1.0, 0.5]
    with pytest.raises(ValueError):
        RV.set_manual_crop(s, "b.NEF", [0, 0, 1, 1], angle=7)
    with pytest.raises(ValueError):
        RV.set_manual_crop(s, "b.NEF", [0.5, 0.5, 0.52, 0.9])
    RV.approve(s, "b.NEF")
    back = RV.reset_crop(s, "b.NEF")
    assert back.source == "auto" and back.angle == 2.4 and not back.approved


def test_copy_to_all_and_selection():
    s = _state()
    RV.set_manual_crop(s, "a.NEF", [0.05, 0.05, 0.95, 0.95], angle=0.5, aspect="libre")
    assert RV.copy_crop_to_all(s, "a.NEF") == 2
    for n in ("b.NEF", "c.NEF"):
        c = RV.get_crop(s, n)
        assert c.rect == [0.05, 0.05, 0.95, 0.95] and c.angle == 0.5 and c.source == "manual"
        assert c.doubtful  # sigue en la lista de revisión hasta aprobarla
    assert RV.selected(s) == ["a.NEF", "b.NEF"]
    RV.set_selected(s, None, True)
    assert len(RV.selected(s)) == 3
    RV.set_selected(s, ["a"], False)
    assert RV.selected(s) == ["b.NEF", "c.NEF"]


def test_to_state_keeps_manual_crops_and_valid_approvals():
    def fa(name, rect):
        f = R.FrameAnalysis(name, np.zeros((4, 4, 3), np.float32), 1.0)
        f.crop = Crop(rect=rect)
        return f

    res = R.AnalysisResult(
        wb=[2, 1, 1.2, 1], ref_exposure=1.0, base=BaseEstimate([0.2, 0.1, 0.05], 1.0), base_source="auto",
        stats=RollStats([0, 0, 0], [1, 1, 1]), backlight=None, warnings=[], canvas=(6000, 4000),
        frames=[fa("a.NEF", [0.1, 0.1, 0.9, 0.9]), fa("b.NEF", [0.1, 0.1, 0.9, 0.9]), fa("c.NEF", [0.1, 0.1, 0.9, 0.9])],
    )
    prev = RollState(frames={
        "a.NEF": {"crop": Crop(rect=[0.2, 0.2, 0.8, 0.8], source="manual").to_dict(), "selected": False},
        "b.NEF": {"crop": Crop(rect=[0.1, 0.1, 0.9, 0.9], approved=True).to_dict()},
        "c.NEF": {"crop": Crop(rect=[0.3, 0.1, 0.9, 0.9], approved=True).to_dict()},
    })
    st = res.to_state("c41", 0, False, previous=prev)
    assert st.frames["a.NEF"]["crop"]["source"] == "manual" and st.frames["a.NEF"]["selected"] is False
    assert st.frames["b.NEF"]["crop"]["approved"] is True  # mismo recorte: la aprobación sigue
    assert st.frames["c.NEF"]["crop"]["approved"] is False  # el automático cambió: hay que revisar de nuevo
    assert st.canvas == [6000, 4000]
