"""The board fit at services' call site (`checkerboard.board`).

`fishsense_core.board_fit` (4.4.0) is tested in core. These pin what services
adds around it: the board built from the contract's target, body points at the
pitch of each axis, and the rule that admits a dot.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest
from fishsense_core.plane import laser_point_on_plane, plane_from_correspondences

from fishsense_services_contracts.slate_calibration import (
    CheckerboardTarget,
    SheetMargins,
)
from fishsense_services_processor.checkerboard import board as sut

PITCH = 0.04217
K = np.array([[2800.0, 0.0, 800.0], [0.0, 2800.0, 600.0], [0.0, 0.0, 1.0]])
RVEC, TVEC = np.array([0.25, -0.18, 0.06]), np.array([-0.28, -0.18, 1.9])
E4E = CheckerboardTarget(
    rows=10,
    cols=14,
    pitch_x_m=PITCH,
    pitch_y_m=PITCH,
    margins=SheetMargins(left_m=0.045, top_m=0.121, right_m=0.032, bottom_m=0.117),
)


def _scene(size=(1600, 1200)):
    """The E4E sheet in gray water, seen through `K` from a known pose."""
    ppm = 2000.0  # px per meter of the flat sheet
    m = E4E.margins
    width = m.left_m + 15 * PITCH + m.right_m
    height = m.top_m + 11 * PITCH + m.bottom_m
    sheet = np.full((round(height * ppm), round(width * ppm)), 225, np.uint8)
    for r in range(11):
        for c in range(15):
            if (r + c) % 2 == 0:
                y, x = m.top_m + r * PITCH, m.left_m + c * PITCH
                sheet[
                    round(y * ppm) : round((y + PITCH) * ppm),
                    round(x * ppm) : round((x + PITCH) * ppm),
                ] = 30
    corners = np.float64([[0, 0], [width, 0], [width, height], [0, height]])
    body = np.column_stack([corners - [m.left_m + PITCH, m.top_m + PITCH], np.zeros(4)])
    image, _ = cv2.projectPoints(body, RVEC, TVEC, K, np.zeros(5))
    warp = cv2.getPerspectiveTransform(
        (corners * ppm).astype(np.float32), image.reshape(4, 2).astype(np.float32)
    )
    scene = cv2.warpPerspective(sheet, warp, size, flags=cv2.INTER_AREA, borderValue=90)
    scene = cv2.GaussianBlur(scene, (0, 0), 1.0).astype(np.float64)
    # Sensor noise. On perfectly flat gray core's acceptance score divides by
    # next to nothing (1927, where a board scores 1.3) and picks a wrong pose.
    scene += np.random.default_rng(0).normal(0, 2, scene.shape)
    return scene.clip(0, 255).astype(np.uint8)


def _at(row: float, col: float) -> tuple[float, float]:
    """Where board position (row, col), in corners, lands in the frame."""
    point, _ = cv2.projectPoints(
        np.array([[col * PITCH, row * PITCH, 0.0]]), RVEC, TVEC, K, np.zeros(5)
    )
    return float(point[0, 0, 0]), float(point[0, 0, 1])


@pytest.fixture(scope="module", name="scene")
def _the_scene():
    return _scene()


@pytest.fixture(scope="module", name="detected")
def _detected(scene):
    found = sut.detect_board(scene, E4E)
    assert found is not None
    return found


def test_the_fit_recovers_a_known_pose(detected):
    """The control: a point whose place in space is known by construction."""
    assert (detected.rows, detected.cols) == (10, 14)
    assert len(detected.image_points) >= 0.95 * 140
    plane = plane_from_correspondences(detected.body_points, detected.image_points, K)
    dot = _at(4.5, 6.5)
    rotation, _ = cv2.Rodrigues(RVEC)
    truth = rotation @ np.array([6.5 * PITCH, 4.5 * PITCH, 0.0]) + TVEC

    assert laser_point_on_plane(plane, np.array(dot), K) == pytest.approx(
        truth, abs=0.002
    )


def test_body_points_take_each_axis_its_own_pitch(scene, detected):
    """The fit renders one square size; the pose gets the board as measured."""
    stretched = E4E.model_copy(update={"pitch_x_m": 0.0424, "pitch_y_m": 0.0420})
    found = sut.detect_board(scene, stretched)
    assert found is not None
    rows, cols = found.rows_cols.T
    assert found.body_points[:, 0] == pytest.approx(cols * 0.0424)
    assert found.body_points[:, 1] == pytest.approx(rows * 0.0420)


def test_a_target_without_margins_is_refused(scene):
    bare = E4E.model_copy(update={"margins": None})
    with pytest.raises(ValueError, match="margins"):
        sut.detect_board(scene, bare)


def test_no_board_is_none():
    noise = np.random.default_rng(0).normal(90, 6, (600, 800))
    assert sut.detect_board(noise.clip(0, 255).astype(np.uint8), E4E) is None


@pytest.mark.parametrize(("row", "col"), [(4.5, 6.5), (0.3, 0.3), (8.7, 12.6)])
def test_a_dot_inside_the_measured_corners_is_on_the_board(detected, row, col):
    assert sut.dot_on_board(detected, *_at(row, col))


@pytest.mark.parametrize(
    ("row", "col"), [(-0.4, 5.5), (4.5, 13.5), (9.6, 5.5), (-6.0, -6.0)]
)
def test_a_dot_outside_the_interior_corners_is_not(detected, row, col):
    """The outer ring of squares is on the board and still refused, as with
    OpenCV's grid: its corners are the sheet's, and nothing measured them."""
    assert not sut.dot_on_board(detected, *_at(row, col))


@pytest.mark.parametrize("squares", [2, 3, 4])
def test_a_dot_on_something_in_front_of_the_board_is_not(scene, squares):
    """What OpenCV's shrinking grid gave for free and this fit does not: it
    keeps the corners all around an occluder, so the outline still covers it.
    A fish model hung in front of the board (the George missions) would lend
    its dot the board's depth."""
    x, y = _at(4.5, 6.5)
    half = squares * float(np.hypot(*np.subtract(_at(4.5, 7.5), (x, y)))) / 2
    blocked = scene.copy()
    cv2.rectangle(
        blocked,
        (round(x - half), round(y - half)),
        (round(x + half), round(y + half)),
        128,
        -1,
    )
    found = sut.detect_board(blocked, E4E)
    assert found is not None, "the rest of the board is still measured"
    hull = cv2.convexHull(found.image_points.astype(np.float32))
    assert cv2.pointPolygonTest(hull, (x, y), False) > 0, "an outline admits it"

    assert not sut.dot_on_board(found, x, y)


def test_a_missing_corner_of_the_dots_square_refuses_it(detected):
    """All four, not most of them."""
    row, col = 4, 6
    keep = ~((detected.rows_cols == (row, col)).all(axis=1))
    lacking = sut.DetectedBoard(
        image_points=detected.image_points[keep],
        body_points=detected.body_points[keep],
        rows_cols=detected.rows_cols[keep],
    )
    assert sut.dot_on_board(detected, *_at(row + 0.5, col + 0.5))
    assert not sut.dot_on_board(lacking, *_at(row + 0.5, col + 0.5))


def test_the_spacing_is_between_neighbors(detected):
    across = np.hypot(*np.subtract(_at(4.5, 7.0), _at(4.5, 6.0)))
    assert sut.median_spacing(detected) == pytest.approx(across, rel=0.05)


# ---------- a fit that is not the board ----------
#
# Mission 499, P8140003 (2026-12-22): a board 0.57 m away that fills the
# frame. Core's full-size search settled ten columns over, measured 48 corners
# (one false column along the pattern's edge) and accepted them: the dot 1%
# too near. Started from the half-size frame's pose, the same frame gives all
# 140 at 0.7 px.


def _fit(*, spec, noise=0.0, anchored=True, rows=10, cols=14, scale=1.0):
    """A core fit of a square-on board of 60 px squares."""
    from fishsense_core.board_fit import BoardFit

    rows_cols = np.array([(r, c) for r in range(rows) for c in range(cols)])
    points = rows_cols[:, ::-1] * 60.0 + 100.0
    points = points + np.random.default_rng(1).normal(0, noise, points.shape)
    homography = np.array([[60 / PITCH, 0, 100], [0, 60 / PITCH, 100], [0, 0, 1.0]])
    return BoardFit(
        image_points=points * scale,
        body_points=rows_cols[:, ::-1] * PITCH,
        rows_cols=rows_cols,
        homography=np.diag([scale, scale, 1.0]) @ homography,
        specificity=spec,
        local_corr=np.ones(len(points)),
        anchored=anchored,
        visible=np.ones((rows + 1, cols + 1), bool),
        init="fake",
    )


@pytest.fixture(name="fits")
def _fits(monkeypatch):
    """Core answering from a script, and what it was asked."""
    calls = []

    def _install(*answers):
        script = iter(answers)

        def fake(image, _board, *, inits=None):
            calls.append((image.shape[:2], inits))
            return next(script)

        monkeypatch.setattr(sut, "fit_board", fake)
        return calls

    return _install


FRAME = np.zeros((1200, 1600), np.uint8)


def test_an_anchored_fit_is_not_searched_for_twice(fits):
    calls = fits(_fit(spec=1.3))
    assert sut.detect_board(FRAME, E4E) is not None
    assert len(calls) == 1


@pytest.mark.parametrize("first", [None, _fit(spec=0.9, anchored=False, cols=5)])
def test_a_doubtful_fit_starts_again_from_the_half_size_frame(fits, first):
    calls = fits(first, _fit(spec=1.2, scale=0.5), _fit(spec=1.3))

    found = sut.detect_board(FRAME, E4E)

    assert found is not None and found.cols == 14
    assert [shape for shape, _ in calls] == [(1200, 1600), (600, 800), (1200, 1600)]
    # The half-size pose, scaled back up to the full frame.
    ((_, pose),) = calls[2][1]
    assert pose[0, 2] == pytest.approx(100.0)


@pytest.mark.parametrize(("cols", "kept"), [(7, True), (6, False), (5, False)])
def test_a_fit_of_less_than_half_the_board_is_refused(fits, cols, kept):
    """Flat corners are not enough: mission 521's P8180175 fitted ten columns
    over read 1.45% rms, and 512's P8180022 a 16-corner patch 0.08%. The
    wrong fits found measured 48, 49 and 16 of 140 corners."""
    fits(_fit(spec=1.3, cols=cols))
    assert (sut.detect_board(FRAME, E4E) is not None) is kept


def test_the_better_of_the_two_fits_is_kept(fits):
    """A board whose top is hidden by the surface is unanchored and right
    (mission 544, P1290008): a worse second fit must not replace it."""
    fits(
        _fit(spec=1.4, anchored=False),
        _fit(spec=0.6, scale=0.5),
        _fit(spec=0.6, cols=5),
    )
    found = sut.detect_board(FRAME, E4E)
    assert found is not None and found.cols == 14


def test_no_board_at_either_size_is_none(fits):
    calls = fits(None, None)
    assert sut.detect_board(FRAME, E4E) is None
    assert len(calls) == 2


@pytest.mark.parametrize(("noise", "kept"), [(0.6, True), (1.6, False)])
def test_corners_that_are_no_flat_board_are_refused(fits, noise, kept):
    """Per-axis noise on 60 px squares: 1.4% and 3.8% rms. The good
    production fits read at most 1.7%, the bad one 2.2%."""
    fits(_fit(spec=1.3, noise=noise))
    assert (sut.detect_board(FRAME, E4E) is not None) is kept


# ---------- a partial view (from test_checkerboard_call_site.py) ----------


def _project(body_points, rvec, tvec):
    """Where a body grid lands in a rectified image, exactly.

    Analytic rather than detected, because the property below is about the
    geometry and detected corners carry sub-pixel noise that would swamp it —
    the noise is characterized separately in the next test.
    """
    points_3d = np.column_stack(
        [body_points, np.zeros(len(body_points), dtype=np.float64)]
    )
    projected, _ = cv2.projectPoints(points_3d, rvec, tvec, K, np.zeros((5,)))
    return projected.reshape(-1, 2)


def test_a_sub_grid_recovers_the_identical_plane():
    """The whole justification for accepting sub-grids.

    A sub-grid of a regular grid has the same pitch, and only the plane
    reaches the answer — the sub-board's unknown offset into the full board
    lands in the in-plane pose, which nothing downstream reads. So a detector
    that returns 10 x 10 of a 14 x 10 board, with no idea *which* 10 x 10, is
    still answering the question stage 13 asks.
    """
    rvec = np.array([0.28, -0.16, 0.07])
    tvec = np.array([-0.10, -0.08, 1.40])
    grid = np.stack(np.meshgrid(np.arange(14), np.arange(10)), axis=-1).astype(
        np.float64
    )
    body = grid * PITCH
    image = _project(body.reshape(-1, 2), rvec, tvec).reshape(10, 14, 2)

    dot = np.array([620.0, 500.0])

    def _hit(body_grid, image_grid):
        points = body_grid.reshape(-1, 2)
        # Re-based to the sub-grid's own origin, as the detector emits it.
        points = points - points.min(axis=0)
        plane = plane_from_correspondences(points, image_grid.reshape(-1, 2), K)
        return laser_point_on_plane(plane, dot, K)

    whole = _hit(body, image)
    for rows, cols in (
        (slice(2, None), slice(None, 7)),
        (slice(None, 5), slice(4, None)),
    ):
        assert np.allclose(whole, _hit(body[rows, cols], image[rows, cols]), atol=1e-6)
