"""The calib.io checkerboard as a calibration target (the owner, 2026-12-20).

The 2025-01-29 Scripps Pier dataset (NIWC, FSL-07) has a laser calibration
shot against a calib.io board, not the E4E Checkerboard. Its printed label
reads "www.calib.io | 18x25 | Checker Size: 30 mm" (the owner's photo,
2026-12-20). The owner has no easy access to the board, so the geometry here
is the label's:

* 18 x 25 squares, which is 17 x 24 interior corners, what OpenCV returns.
  Rows are the shorter side, as on the E4E board (10 x 14);
* 30 mm squares on both axes.

This is the "2025 pool-test board (24 x 17)" that the E4E Checkerboard's
notes say was deliberately not seeded, because OpenCV returned five different
grids over six frames of it. That warning stands: prove detection on the
Scripps Pier frames before a calibration fitted on this board is trusted.

Reference data is versioned, never edited: a measured pitch is a new row
under the same name with a later `valid_from`, and the current view picks it.

Revision ID: 0093
Revises: 0092
"""

from alembic import op
from sqlalchemy import text

revision = "0093"
down_revision = "0092"

NAME = "calib.io 18x25 30 mm"
VALID_FROM = "2026-12-20T00:00:00Z"

NOTES = (
    "calib.io checkerboard, label 'www.calib.io | 18x25 | Checker Size: 30 mm' "
    "(photo, 2026-12-20). 18 x 25 squares = 17 x 24 INTERIOR corners. Pitch "
    "30 mm is the PRINTED size, not measured: the board was not at hand. A "
    "planar target cannot separate size from distance, so a pitch error goes "
    "into the board poses and from there 1:1 into every length calibrated on "
    "this board, and no residual will show it. TO CHECK IT: read a ruler "
    "across the full span between outermost interior corners, 23 pitches "
    "(690 mm) by 16 (480 mm), and divide; a +-0.5 mm read is then about "
    "+-0.1 %. Record the result as a new version (a later valid_from), never "
    "by editing this row. Do not back-solve the pitch from known-length "
    "objects: they are the validation set. This is the 2025 pool-test board "
    "(24 x 17 corners) on which OpenCV returned five different grids over six "
    "frames: prove detection before trusting a fit. First used: 2025-01-29 "
    "Scripps Pier (NIWC), FSL-07, Laser Calibration."
)


def upgrade() -> None:
    op.get_bind().execute(
        text("""
            INSERT INTO calibration_targets
                (name, interior_rows, interior_cols, pitch_x_m, pitch_y_m,
                 notes, valid_from)
            VALUES (:name, 17, 24, 0.030, 0.030, :notes, :valid_from)
            """),
        {"name": NAME, "notes": NOTES, "valid_from": VALID_FROM},
    )


def downgrade() -> None:
    op.get_bind().execute(
        text("""
            DELETE FROM calibration_targets
            WHERE name = :name AND valid_from = :valid_from
            """),
        {"name": NAME, "valid_from": VALID_FROM},
    )
