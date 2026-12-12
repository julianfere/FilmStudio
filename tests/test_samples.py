"""Tests con NEF reales (se saltean si no está samples/)."""

import shutil

import numpy as np
import pytest
import cv2

from negconv.core import roll as R
from negconv.core.base import downscale, find_clusters, pick_base
from negconv.core.develop import develop, read_daylight_wb
from conftest import require_samples, SAMPLES

pytestmark = pytest.mark.samples
BW_FRAMES = ["_DSC7610.NEF", "_DSC7611.NEF", "_DSC7613.NEF"]


def test_half_size_shape_and_linear_range():
    f = require_samples()[0]
    img = develop(f, read_daylight_wb(f), half_size=True)
    assert img.shape == (2008, 3008, 3) and img.dtype == np.float32
    assert 0 <= img.min() and img.max() <= 1


def test_half_and_full_give_same_base():
    require_samples()
    f = SAMPLES / "_DSC7610.NEF"
    if not f.exists():
        pytest.skip("falta _DSC7610.NEF")
    wb = read_daylight_wb(f)
    half = downscale(develop(f, wb, half_size=True))
    full = downscale(develop(f, wb, demosaic="fast"))
    a = pick_base(find_clusters(half), None).rgb
    b = pick_base(find_clusters(full), None).rgb
    assert np.all(np.abs(np.log10(np.divide(a, b))) < np.log10(1.02))


def test_convert_small_roll(tmp_path):
    require_samples()
    if not all((SAMPLES / n).exists() for n in BW_FRAMES):
        pytest.skip("faltan NEF de prueba")
    for n in BW_FRAMES:
        shutil.copy(SAMPLES / n, tmp_path / n)
    files = R.list_nefs(tmp_path)
    res = R.analyze_roll(files, "bw", workers=3)
    assert res.base.confidence > 0.5
    state = res.to_state("bw", 90, False)
    jobs = R.make_jobs(files[:1], tmp_path / R.OUTPUT_DIR, state, "fast", metadata=True)
    events = []
    out = R.export_roll(jobs, workers=1, on_event=events.append)
    assert "error" not in out[0]
    stages = [e.stage for e in events]
    assert stages[0] == R.QUEUED and stages[-1] == R.DONE and R.DEVELOPING in stages
    img = cv2.imread(str(tmp_path / R.OUTPUT_DIR / "_DSC7610.png"), cv2.IMREAD_UNCHANGED)
    assert img.ndim == 2 and img.dtype == np.uint16  # B/N
    h, w = img.shape
    assert h / w == pytest.approx(1.5, abs=0.01)  # 3:2 rotado 90°
    assert 3000 < h < 6016  # recortado
    assert 1000 < np.median(img) < 64000
    crop = state.frames["_DSC7610.NEF"]["crop"]
    assert crop["source"] == "auto" and abs(crop["angle"]) < 5
