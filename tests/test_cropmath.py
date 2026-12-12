import pytest

from negconv.ui import cropmath as CM

W, H = 6000, 4000


def ratio(r, w=W, h=H):
    return (r[2] - r[0]) * w / ((r[3] - r[1]) * h)


@pytest.mark.parametrize("corner", [0, 1, 2, 3])
def test_corner_drag_keeps_3_2_and_anchor(corner):
    rect = [0.2, 0.2, 0.8, 0.8 * 0 + 0.2 + 0.6 * W / H / 1.5]  # 3:2 en píxeles
    assert ratio(rect) == pytest.approx(1.5)
    anchor = CM.corners(rect)[(corner + 2) % 4]
    for mx, my in ((0.05, 0.9), (0.95, 0.1), (0.5, 0.5), (0.3, 0.35)):
        r = CM.drag_corner(rect, corner, mx, my, W, H, "3:2")
        assert ratio(r) == pytest.approx(1.5)
        assert anchor in [pytest.approx(c) for c in CM.corners(r)] or any(
            c == pytest.approx(anchor) for c in CM.corners(r))
        assert 0 <= r[0] < r[2] <= 1 and 0 <= r[1] < r[3] <= 1


def test_corner_drag_respects_canvas_and_min_size():
    rect = [0.4, 0.4, 0.6, 0.6 * 0 + 0.4 + 0.2 * W / H / 1.5]
    r = CM.drag_corner(rect, 2, 5.0, 5.0, W, H, "3:2")  # mouse fuera del lienzo
    assert r[2] <= 1.0 + 1e-9 and r[3] <= 1.0 + 1e-9 and ratio(r) == pytest.approx(1.5)
    r = CM.drag_corner(rect, 2, 0.0, 0.0, W, H, "3:2")  # cruza la esquina fija: queda el mínimo
    assert r[2] - r[0] >= CM.MIN_SIZE - 1e-9


def test_portrait_crop_stays_portrait():
    rect = [0.4, 0.1, 0.4 + 0.4 * (H / W) / 1.5 * 1.0, 0.5]  # 2:3 vertical
    rect[2] = rect[0] + (rect[3] - rect[1]) * H / 1.5 / W
    r = CM.drag_corner(rect, 2, 0.9, 0.9, W, H, "3:2")
    assert ratio(r) == pytest.approx(1 / 1.5)


def test_free_drag_and_move():
    r = CM.drag_corner([0.2, 0.2, 0.6, 0.6], 1, 0.9, 0.05, W, H, "libre")
    assert r == pytest.approx([0.2, 0.05, 0.9, 0.6])
    m = CM.move_rect([0.2, 0.2, 0.6, 0.6], 0.6, -0.5)
    assert m == pytest.approx([0.6, 0.0, 1.0, 0.4])
    assert CM.margins([0.1, 0.2, 0.7, 0.9]) == pytest.approx((0.2, 0.3, 0.1, 0.1))


def test_slider_sign():
    assert CM.angle_from_slider(CM.slider_from_angle(2.4)) == pytest.approx(2.4)
    assert CM.slider_from_angle(2.4) == pytest.approx(-2.4)  # como en el diseño: inclinación 2.4°, corrección −2.4°
