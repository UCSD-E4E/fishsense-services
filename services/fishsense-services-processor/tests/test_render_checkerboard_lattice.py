"""Unit tests for the per-frame lattice render, and the per-frame detect.

Ported from fishsense-lite@77e8f8e5 services/fishsense-data-processing-
workflow-worker/tests/test_render_checkerboard_lattice.py. Fast counterparts
to v1's lattice integration tests: no Temporal, no object store, no rawpy.
What they cover is the *admission* branches and the payload shape, both of
which decide what a labeler ends up judging.

`dot_off_board` is the branch that matters most: it keeps the study's
population the fit's population.

v2 changes: frames are captures with a raw `ObjectRef`, the render is written
to the `ObjectRef` the orchestrator issued (v1: a folder and checksum), and the
render DTO says where it went; the board carries its pitch per axis. v1 had no
unit test of `detect_checkerboard_laser_point` (only its integration test,
which needs a real `.ORF`); its admission branches are the render's, so they
are pinned here the same way.
"""

from __future__ import annotations

import uuid

import cv2
import numpy as np
import pytest

from fishsense_services_contracts.object_store import ObjectRef
from fishsense_services_contracts.slate_calibration import (
    CheckerboardObservation,
    CheckerboardTarget,
    SheetMargins,
)
from fishsense_services_processor.checkerboard import activities as sut
from fishsense_services_processor.checkerboard.activities import (
    DetectCheckerboardLaserPointInput,
    RenderCheckerboardLatticeInput,
)

_K = [[1800.0, 0.0, 640.0], [0.0, 1800.0, 480.0], [0.0, 0.0, 1.0]]

# The E4E board: 15 x 11 squares -> 14 x 10 interior corners.
_COLS_SQ, _ROWS_SQ = 15, 11
_COLS, _ROWS = _COLS_SQ - 1, _ROWS_SQ - 1
_SQUARE_PX = 60
_BORDER = 120
_TENANT = "7b0c7d4e-3f58-4d8e-9a3c-0c5f1f7f2d11"
_RAW = ObjectRef(bucket="fishsense-lite", key=f"tenants/{_TENANT}/raw/{'c' * 32}.ORF")
_RENDER = ObjectRef(
    bucket="labels",
    key=f"tenants/{_TENANT}/checkerboard_lattice_jpeg/{'c' * 32}.JPG",
)
_PITCH = 0.042


def _board_gray(square: int = _SQUARE_PX, border: int = _BORDER) -> np.ndarray:
    height = _ROWS_SQ * square + 2 * border
    width = _COLS_SQ * square + 2 * border
    img = np.full((height, width), 255, np.uint8)
    for row in range(_ROWS_SQ):
        for col in range(_COLS_SQ):
            if (row + col) % 2 == 0:
                y_0, x_0 = border + row * square, border + col * square
                img[y_0 : y_0 + square, x_0 : x_0 + square] = 0
    return img


def _target(border: int = _BORDER, square: int = _SQUARE_PX) -> CheckerboardTarget:
    margin = border / square * _PITCH
    return CheckerboardTarget(
        rows=_ROWS,
        cols=_COLS,
        pitch_x_m=_PITCH,
        pitch_y_m=_PITCH,
        margins=SheetMargins(
            left_m=margin, top_m=margin, right_m=margin, bottom_m=margin
        ),
    )


def _photo(gray: np.ndarray) -> np.ndarray:
    """A frame of the sheet: gray water around it, blur and sensor noise.
    Core's fit looks for the sheet's edge, and on perfectly flat gray its
    acceptance score divides by next to nothing."""
    pad = 150
    frame = np.full((gray.shape[0] + 2 * pad, gray.shape[1] + 2 * pad), 90, np.uint8)
    frame[pad:-pad, pad:-pad] = np.clip(gray, 30, 225)
    frame = cv2.GaussianBlur(frame, (0, 0), 1.0).astype(np.float64)
    frame += np.random.default_rng(0).normal(0, 2, frame.shape)
    return cv2.cvtColor(frame.clip(0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def _board() -> np.ndarray:
    return _photo(_board_gray())


def _blank() -> np.ndarray:
    noise = np.random.default_rng(0).normal(200, 2, (800, 1000, 3))
    return noise.clip(0, 255).astype(np.uint8)


@pytest.fixture
def rectified_is(monkeypatch):
    """Substitute the decode so these stay unit tests.

    Only the decode: the detector, the overlay, the spacing and the DTO
    assembly below are all production code.
    """

    def _install(image: np.ndarray):
        class _FakeRectified:  # pylint: disable=too-few-public-methods
            def __init__(self, _raw, _intrinsics):
                self.data = image

        monkeypatch.setattr(sut, "RectifiedImage", _FakeRectified)
        monkeypatch.setattr(sut, "RawImage", lambda raw: raw)

    return _install


def _dot(image, dot):
    height, width = image.shape[:2]
    return dot if dot is not None else (width / 2, height / 2)


def _payload(
    image: np.ndarray, *, dot=None, target=None
) -> RenderCheckerboardLatticeInput:
    dot_x, dot_y = _dot(image, dot)
    return RenderCheckerboardLatticeInput(
        capture_id=uuid.UUID(int=11),
        raw=_RAW,
        render=_RENDER,
        laser_x=dot_x,
        laser_y=dot_y,
        camera_matrix=_K,
        distortion_coefficients=[0.0] * 5,
        target=target or _target(),
    )


def _detect_payload(
    image: np.ndarray, *, dot=None, target=None
) -> DetectCheckerboardLaserPointInput:
    dot_x, dot_y = _dot(image, dot)
    return DetectCheckerboardLaserPointInput(
        capture_id=uuid.UUID(int=11),
        raw=_RAW,
        laser_x=dot_x,
        laser_y=dot_y,
        camera_matrix=_K,
        distortion_coefficients=[0.0] * 5,
        target=target or _target(),
    )


def test_a_board_with_the_dot_on_it_renders(rectified_is):
    board = _board()
    rectified_is(board)

    render, jpeg = sut._render(
        b"raw", _payload(board)
    )  # pylint: disable=protected-access

    assert render.skip_reason is None
    assert render.image == _RENDER
    assert jpeg is not None and jpeg[:2] == b"\xff\xd8"
    assert sorted((render.detected_rows, render.detected_cols)) == sorted(
        (_ROWS, _COLS)
    )


def test_a_dot_off_the_board_is_refused_and_uploads_nothing(rectified_is):
    """It keeps this study's population matched to the fit's: the calibration
    path refuses the same frames, so rendering one here would put a frame in
    front of a labeler that never contributed to the calibration under test.
    """
    board = _board()
    rectified_is(board)

    # Top-left corner, comfortably outside the detected grid's hull.
    render, jpeg = sut._render(  # pylint: disable=protected-access
        b"raw", _payload(board, dot=(2.0, 2.0))
    )

    assert render.skip_reason == "dot_off_board"
    assert jpeg is None
    assert render.corners is None
    assert render.image is None


def test_a_frame_with_no_board_is_refused_and_uploads_nothing(rectified_is):
    blank = _blank()
    rectified_is(blank)

    render, jpeg = sut._render(
        b"raw", _payload(blank)
    )  # pylint: disable=protected-access

    assert render.skip_reason == "no_usable_board"
    assert jpeg is None


def test_corners_are_rounded_to_hundredths_of_a_pixel(rectified_is):
    """A payload-size safeguard that nothing else would notice losing.

    Full float64 corners more than double the DTO — ~5.6 KB against ~2.6 KB for
    a 10x14 render — which puts a large dive's workflow result near Temporal's
    2 MB blob limit instead of comfortably under it. Safe to round because
    these corners never reach any geometry: the fit runs its own detection and
    never reads this DTO.
    """
    board = _board()
    rectified_is(board)

    render, _ = sut._render(b"raw", _payload(board))  # pylint: disable=protected-access

    corners = list(render.corners or [])
    assert corners
    for x, y in corners:
        assert x == round(x, 2)
        assert y == round(y, 2)


def test_the_render_reports_the_frame_it_actually_drew_on(rectified_is):
    """Dimensions must describe the rendered frame.

    Label Studio keypoints are percentages of the image, so a mismatch here
    scatters every mark — and a labeler would report that as a lattice fault,
    which is precisely the answer this study must not manufacture.
    """
    board = _board()
    rectified_is(board)

    render, jpeg = sut._render(
        b"raw", _payload(board)
    )  # pylint: disable=protected-access
    decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)

    assert (render.width, render.height) == (decoded.shape[1], decoded.shape[0])
    assert (render.width, render.height) == (board.shape[1], board.shape[0])


def test_spacing_is_reported_and_matches_the_drawn_square(rectified_is):
    """The machine-readable counterpart of the labeler's verdict.

    A lattice at twice the true pitch reports twice the spacing, so the two
    answers can be checked against each other afterwards.
    """
    board = _board()
    rectified_is(board)

    render, _ = sut._render(b"raw", _payload(board))  # pylint: disable=protected-access

    assert render.median_spacing_px == pytest.approx(_SQUARE_PX, rel=0.02)


# ---------- the detect activity's admission, the same filter ----------


def test_a_dot_on_a_board_becomes_a_point_in_space(rectified_is):
    board = _board()
    rectified_is(board)

    observation = sut._observe(
        b"raw", _detect_payload(board)
    )  # pylint: disable=protected-access

    assert observation.skip_reason is None
    assert observation.point is not None and len(observation.point) == 3
    assert observation.point[2] > 0
    assert sorted((observation.detected_rows, observation.detected_cols)) == sorted(
        (_ROWS, _COLS)
    )


def test_detect_drops_a_dot_off_the_board(rectified_is):
    """A dot that missed the board gets a confident, wrong depth from the
    board's infinite plane; the frame is dropped instead."""
    board = _board()
    rectified_is(board)

    observation = sut._observe(  # pylint: disable=protected-access
        b"raw", _detect_payload(board, dot=(2.0, 2.0))
    )

    assert observation.point is None
    assert observation.skip_reason == "dot_off_board"


def test_detect_drops_a_frame_with_no_board(rectified_is):
    blank = _blank()
    rectified_is(blank)

    observation = sut._observe(
        b"raw", _detect_payload(blank)
    )  # pylint: disable=protected-access

    assert observation.point is None
    assert observation.skip_reason == "no_usable_board"
    assert (observation.laser_x, observation.laser_y) == (500.0, 400.0)


@pytest.mark.parametrize(
    "point", [[np.nan, 0.0, 1.0], [0.0, 0.0, np.inf]], ids=["nan", "inf"]
)
def test_detect_drops_a_point_that_is_not_finite(rectified_is, monkeypatch, point):
    """`fishsense_core.plane.laser_point_on_plane` checks the ray for NaN but
    not its answer; v0.48.0's own copy dropped a NaN point. A non-finite
    point never reaches the observation or the fit (review of #350)."""
    board = _board()
    rectified_is(board)
    monkeypatch.setattr(sut, "laser_point_on_plane", lambda *_: np.array(point))

    observation = sut._observe(  # pylint: disable=protected-access
        b"raw", _detect_payload(board)
    )

    assert observation.point is None
    assert observation.skip_reason == "no_ray_plane_intersection"


class _FakeStore:
    def __init__(self) -> None:
        self.uploaded: list[tuple[ObjectRef, bytes]] = []
        self.downloaded: list[ObjectRef] = []

    async def download_raw(self, ref, directory):
        self.downloaded.append(ref)
        path = directory / "frame.ORF"
        path.write_bytes(b"raw")
        return path

    async def upload_processed_jpeg(self, ref, data):
        self.uploaded.append((ref, data))


async def test_the_render_activity_reads_the_raw_and_writes_where_it_was_told(
    rectified_is, monkeypatch
):
    """v2: the processor reads and writes exactly the refs it was handed."""
    from temporalio.testing import ActivityEnvironment

    board = _board()
    rectified_is(board)
    store = _FakeStore()
    monkeypatch.setattr(sut, "open_store", lambda: store)

    render = await ActivityEnvironment().run(
        sut.render_checkerboard_lattice, _payload(board)
    )

    assert store.downloaded == [_RAW]
    assert [ref for ref, _ in store.uploaded] == [_RENDER]
    assert render.image == _RENDER


async def test_a_skipped_render_writes_nothing(rectified_is, monkeypatch):
    from temporalio.testing import ActivityEnvironment

    rectified_is(_blank())
    store = _FakeStore()
    monkeypatch.setattr(sut, "open_store", lambda: store)

    render = await ActivityEnvironment().run(
        sut.render_checkerboard_lattice, _payload(_blank())
    )

    assert render.skip_reason == "no_usable_board"
    assert store.uploaded == []


# ---------- the every-other-row lattice: a 2x scale error, gone ----------
#
# fishsense-core#98: on a board seen at an angle, a saturated laser dot of
# 16 px radius or more made `findChessboardCornersSB` fall back to a 7 x 10
# grid of the 10 x 14 board that is EVERY OTHER ROW. Labeled one pitch apart,
# that halved the board's distance and so every depth the frame gave, and its
# homography is perfect. Services' own detector accepted it (through
# v0.56.0); core 4.3.x refused the frame. The board fit draws the declared
# board, so it has no coarser lattice to fall into: the same frame now gives
# its point, at the depth a small dot gives.


def _warped_core_board(radius: int) -> np.ndarray:
    """Core's `test_checkerboard.py` frame: the E4E board, warped, dotted."""
    img = _board_gray(square=40, border=80)
    height, width = img.shape
    source = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    destination = np.float32(
        [
            [width * 0.10, height * 0.05],
            [width * 0.92, height * 0.16],
            [width * 0.88, height * 0.95],
            [width * 0.06, height * 0.86],
        ]
    )
    matrix = cv2.getPerspectiveTransform(source, destination)
    img = cv2.warpPerspective(img, matrix, (width, height), borderValue=255)
    cv2.circle(img, (width // 2, height // 2), radius, 255, -1)
    return cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)


@pytest.mark.parametrize("radius", [16, 20])
def test_the_frame_really_is_latticed_every_other_row(radius):
    """The precondition: OpenCV still falls for this frame.

    Raw OpenCV, called as core calls it (its requested pattern and flags,
    read from core so they cannot drift apart), on every seed core tries:
    since 4.3.1 a frame is refused only if no seed gives a passing grid, so
    on each one the grid must come back short, its row step twice its
    column step, or not at all.
    """
    from fishsense_core import (  # pylint: disable=import-outside-toplevel
        checkerboard as core,
    )

    gray = cv2.cvtColor(_warped_core_board(radius), cv2.COLOR_BGR2GRAY)
    latticed = 0
    for seed in core.DEFAULT_SEEDS:
        cv2.setRNGSeed(int(seed))
        found, corners, meta = cv2.findChessboardCornersSBWithMeta(
            gray,
            core._REQUESTED_PATTERN,  # pylint: disable=protected-access
            core._DETECTION_FLAGS,  # pylint: disable=protected-access
        )
        if not found:
            continue
        rows, cols = int(meta.shape[0]), int(meta.shape[1])
        grid = np.asarray(corners, np.float64).reshape(rows, cols, 2)
        step_rows = np.median(np.linalg.norm(np.diff(grid, axis=0), axis=2))
        step_cols = np.median(np.linalg.norm(np.diff(grid, axis=1), axis=2))
        assert step_rows / step_cols == pytest.approx(2.0, rel=0.1), seed
        latticed += 1
    assert latticed, "no seed found the every-other-row grid at all"


@pytest.mark.parametrize("radius", [16, 20])
def test_a_large_dot_no_longer_costs_the_frame_or_halves_its_depth(
    rectified_is, radius
):
    depths, spacings = [], []
    target = _target(border=80, square=40)
    for size in (4, radius):
        board = _photo(cv2.cvtColor(_warped_core_board(size), cv2.COLOR_BGR2GRAY))
        rectified_is(board)
        observation = sut._observe(  # pylint: disable=protected-access
            b"raw", _detect_payload(board, target=target)
        )
        render, _ = sut._render(  # pylint: disable=protected-access
            b"raw", _payload(board, target=target)
        )
        assert observation.skip_reason is None and render.skip_reason is None
        depths.append(observation.point[2])
        spacings.append(render.median_spacing_px)

    assert depths[1] == pytest.approx(depths[0], rel=0.005)
    assert spacings[1] == pytest.approx(spacings[0], rel=0.01)


def test_an_occluded_board_reads_the_same_every_time(rectified_is):
    """OpenCV's detection of an occluded board changed from call to call
    (fishsense-core#98). The board fit runs in parallel and breaks ties in a
    fixed order. And the outcomes themselves, so failing alike cannot pass: a
    dot on the occluder is refused, one on the board beside it is a point."""
    board = _board()
    height, width = board.shape[:2]
    size = 4 * _SQUARE_PX
    board[
        height // 2 - size // 2 : height // 2 + size // 2,
        width // 2 - size // 2 : width // 2 + size // 2,
    ] = 128
    rectified_is(board)

    def observe(dot):
        return sut._observe(  # pylint: disable=protected-access
            b"raw", _detect_payload(board, dot=dot)
        )

    beside = (width / 2 - 5 * _SQUARE_PX, height / 2)
    first = observe(beside)
    assert first.point is not None
    assert [observe(beside) for _ in range(2)] == [first, first]
    assert observe((width / 2, height / 2)).skip_reason == "dot_off_board"


def test_a_frame_that_is_not_8_bit_is_an_error_not_a_skip(rectified_is):
    """A 16-bit or float frame is a decode-path bug, not an unlucky frame, so
    the detector raises instead of the frame being quietly dropped as
    `no_usable_board` and the dive fitted from fewer frames."""
    board = _board().astype(np.uint16) * 257
    rectified_is(board)

    with pytest.raises(TypeError):
        sut._observe(b"raw", _detect_payload(board))  # pylint: disable=protected-access
