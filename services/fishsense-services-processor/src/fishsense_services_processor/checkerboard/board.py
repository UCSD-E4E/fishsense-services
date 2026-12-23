"""Finding a declared checkerboard in a rectified frame.

`fishsense_core.board_fit.fit_board` (fishsense-core 4.4.0) replaces OpenCV's
corner detection (`fishsense_core.checkerboard`, through v0.92.0) for every
board (the owner, 2026-12-22). It renders the printed sheet and fits that to
the photo, where OpenCV looks for corners and assembles them. This module is
what services adds: the board from the contract's target, body points at each
axis's own pitch, and the rule for whether a dot is on the board.

**It is given the rectified frame.** Core's docstring asks for the frame in
the geometry being calibrated, which for camera intrinsics is the unrectified
one. Here it is the laser that is calibrated, in rectified pixels: the dots
are labeled there and the pose assumes zero distortion. Checked on mission
544: fitting the unrectified frame and undistorting its corners moved them
0.01-0.12 px (median per frame) and the laser's baseline not at all.

**Two guards, both from mission 499's P8140003** (a board 0.57 m away, filling
the frame): core's full-size search settled ten columns over and accepted 48
corners, one false column among them, which put the dot 1% too near.

* A fit that is missing or unanchored is searched for again from the
  half-size frame, and the better of the two (by core's checker specificity)
  is kept. That frame then gives all 140 corners.
* A fit is refused if it measured under half the board's corners
  (`MIN_CORNER_FRACTION`), or if they are no flat grid (`MAX_RMS_FRACTION`),
  as core's OpenCV detector refused one by its worst corner.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from fishsense_core.board_fit import Board, BoardFit, fit_board

from fishsense_services_contracts.slate_calibration import CheckerboardTarget

#: The corners' rms distance from one homography, as a fraction of a square,
#: above which the fit is not this board. 2026-12-22, over missions 544 and
#: the 2023 pool missions: fits that were right read at most 1.7% (the
#: closest calib.io frame), the wrong one 2.2%, and the two faintest calib.io
#: frames 3.0% and 3.3%, single corners up to a quarter square out. It cannot
#: see a scale error: a wrong pitch is a perfect grid.
MAX_RMS_FRACTION = 0.02

#: The least of the board's corners a fit must have measured. A wrong pose
#: matches a strip of the board and can read as flat as a right one (mission
#: 521's P8180175: 49 of 140 corners, 1.45%). It costs the frames that really
#: show less than half a board, which are few and not needed.
MIN_CORNER_FRACTION = 0.5

__all__ = ["DetectedBoard", "detect_board", "dot_on_board", "median_spacing"]


@dataclass(frozen=True)
class DetectedBoard:
    """The corners that were measured, index-aligned. Not a full grid: a
    corner that is hidden, off the frame or in glare is absent."""

    #: Rectified pixels, (N, 2).
    image_points: np.ndarray
    #: Meters in the board's plane, (N, 2).
    body_points: np.ndarray
    #: Each corner's (row, col) on the board, (N, 2).
    rows_cols: np.ndarray

    @property
    def rows(self) -> int:
        """Rows the measured corners span."""
        return int(np.ptp(self.rows_cols[:, 0])) + 1

    @property
    def cols(self) -> int:
        """Columns the measured corners span."""
        return int(np.ptp(self.rows_cols[:, 1])) + 1


def _board(target: CheckerboardTarget) -> Board:
    margins = target.margins
    if margins is None:
        raise ValueError(
            f"the {target.rows}x{target.cols} board came without its sheet's "
            "margins, which the board fit renders"
        )
    # Core draws one square size. The axes of a real board differ by a
    # fraction of a percent, which the fit's own homography takes up; the pose
    # gets each axis's measured pitch below.
    square = (target.pitch_x_m + target.pitch_y_m) / 2
    return Board(
        cols=target.cols,
        rows=target.rows,
        square_m=square,
        sheet_m=(
            -square - margins.left_m,
            -square - margins.top_m,
            target.cols * square + margins.right_m,
            target.rows * square + margins.bottom_m,
        ),
    )


def _search(image: np.ndarray, board: Board) -> BoardFit | None:
    """Core's fit, started again from the half-size frame when in doubt.

    Unanchored is only a doubt: a board whose edge is hidden by the surface
    is unanchored and right. So the second fit has to be the better one."""
    first = fit_board(image, board)
    if first is not None and first.anchored:
        return first
    half = cv2.resize(image, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    rough = fit_board(half, board)
    if rough is None:
        return first
    pose = np.diag([2.0, 2.0, 1.0]) @ rough.homography
    second = fit_board(image, board, inits=[("half-size", pose)])
    found = [fit for fit in (first, second) if fit is not None]
    return max(found, key=lambda fit: fit.specificity, default=None)


def _rms_fraction(detected: DetectedBoard) -> float:
    """The corners' rms distance from one homography, in squares. Infinite
    when there are too few to say: four points fit any homography."""
    if len(detected.image_points) <= 4:
        return float("inf")
    grid = detected.rows_cols[:, ::-1].astype(np.float64)
    to_image, _ = cv2.findHomography(grid, detected.image_points)
    spacing = median_spacing(detected)
    if to_image is None or not spacing > 0:
        return float("inf")
    off = cv2.perspectiveTransform(grid[None], to_image)[0] - detected.image_points
    return float(np.sqrt((off**2).sum(axis=1).mean()) / spacing)


def detect_board(image: np.ndarray, target: CheckerboardTarget) -> DetectedBoard | None:
    """`target`'s corners in a **rectified** uint8 frame, or None.

    Raises `ValueError` for a target without margins and `TypeError` for a
    frame that is not uint8: a caller's bug, the same on every attempt."""
    fit = _search(image, _board(target))
    if fit is None:
        return None
    if len(fit.image_points) < MIN_CORNER_FRACTION * target.rows * target.cols:
        return None
    pitch = np.array([target.pitch_x_m, target.pitch_y_m])
    detected = DetectedBoard(
        image_points=fit.image_points,
        body_points=fit.rows_cols[:, ::-1] * pitch,
        rows_cols=fit.rows_cols,
    )
    return detected if _rms_fraction(detected) <= MAX_RMS_FRACTION else None


def dot_on_board(detected: DetectedBoard, x: float, y: float) -> bool:
    """Whether a dot sits on the board's face, as far as the corners show.

    True only when all four corners of the square it is in were measured. An
    outline is not enough: this fit keeps the corners all around something in
    front of the board, so a dot on a fish model hung there is inside the
    outline, and would be given the board's depth. (OpenCV's grid shrank away
    from an occluder instead.) A dot does not cost its own square a corner:
    of the production dots inside the grid, all had their four.

    The outer ring of squares is refused, as it was with OpenCV's grid: its
    outer corners are the pattern's edge, which nothing measured.
    """
    if len(detected.image_points) < 4:
        return False
    to_board, _ = cv2.findHomography(
        detected.image_points, detected.rows_cols[:, ::-1].astype(np.float64)
    )
    if to_board is None:
        return False
    col, row = cv2.perspectiveTransform(
        np.array([[[float(x), float(y)]]], dtype=np.float64), to_board
    )[0, 0]
    if not (np.isfinite(row) and np.isfinite(col)):
        return False
    measured = {(int(r), int(c)) for r, c in detected.rows_cols}
    r, c = int(np.floor(row)), int(np.floor(col))
    return all((r + i, c + j) in measured for i in (0, 1) for j in (0, 1))


def median_spacing(detected: DetectedBoard) -> float:
    """The median distance between neighboring measured corners, in pixels.
    NaN when no two are neighbors."""
    at = {
        (int(r), int(c)): point
        for (r, c), point in zip(detected.rows_cols, detected.image_points, strict=True)
    }
    steps = [
        float(np.linalg.norm(at[neighbor] - point))
        for (r, c), point in at.items()
        for neighbor in ((r, c + 1), (r + 1, c))
        if neighbor in at
    ]
    return float(np.median(steps)) if steps else float("nan")
