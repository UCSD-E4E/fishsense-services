"""A checkerboard's sheet margins, for the board fit (the owner, 2026-12-22).

fishsense-core 4.4.0's `board_fit` replaces OpenCV's corner detection for
checkerboard calibration. It renders the whole printed sheet and fits that to
the frame, so it needs what the corner grid does not say: the white margin
from the outer squares to each edge of the sheet. Left, top, right and bottom
are the printed sheet's, seen the right way up.

* **calib.io 18x25 30 mm**: core's own `CALIB_IO_18X25_30MM`, measured by
  2026-12-20_checkerboard_calibration off mission 544's frames.
* **E4E Checkerboard**: measured 2026-12-22 off rectified frames of the 2023
  pool missions, reading the white-to-water edge along each side in the frame
  of OpenCV's corners. Every frame agreed to about 1 mm on the left, right
  and bottom and 5 mm on the top, whose edge is often in glare.

A margin only helps find the board and number its corners. It sets no scale:
that is the pitch, which this does not touch.

**The rows are filled in place, not versioned.** A new version of a board
expires every refusal recorded against it, which would re-offer those
missions; and the geometry they were fitted with has not changed.

Nullable, since the v1 copy writes boards without them; the calibration
resolver refuses a board that has none.

Revision ID: 0096
Revises: 0095
"""

from alembic import op
from sqlalchemy import text

revision = "0096"
down_revision = "0095"

#: name -> (left, top, right, bottom), meters.
MARGINS = {
    "E4E Checkerboard": (0.045, 0.121, 0.032, 0.117),
    "calib.io 18x25 30 mm": (0.027, 0.028, 0.027, 0.034),
}

NOTE = (
    "\n\nSheet margins (0096, 2026-12-22) were measured off frames, about "
    "+-2 mm. They locate the board and number its corners; they set no scale."
)


def upgrade() -> None:
    op.execute("""
        ALTER TABLE calibration_targets
            ADD COLUMN margin_left_m double precision CHECK (margin_left_m >= 0),
            ADD COLUMN margin_top_m double precision CHECK (margin_top_m >= 0),
            ADD COLUMN margin_right_m double precision CHECK (margin_right_m >= 0),
            ADD COLUMN margin_bottom_m double precision CHECK (margin_bottom_m >= 0),
            ADD CONSTRAINT calibration_targets_margins_together_check CHECK (
                num_nulls(margin_left_m, margin_top_m, margin_right_m,
                          margin_bottom_m) IN (0, 4)
            )
        """)
    for name, (left, top, right, bottom) in MARGINS.items():
        op.get_bind().execute(
            text("""
                UPDATE calibration_targets
                SET margin_left_m = :left, margin_top_m = :top,
                    margin_right_m = :right, margin_bottom_m = :bottom,
                    notes = coalesce(notes, '') || :note
                WHERE name = :name
                """),
            {
                "name": name,
                "left": left,
                "top": top,
                "right": right,
                "bottom": bottom,
                "note": NOTE,
            },
        )


def downgrade() -> None:
    op.get_bind().execute(
        text("UPDATE calibration_targets SET notes = replace(notes, :note, '')"),
        {"note": NOTE},
    )
    op.execute("""
        ALTER TABLE calibration_targets
            DROP COLUMN margin_left_m, DROP COLUMN margin_top_m,
            DROP COLUMN margin_right_m, DROP COLUMN margin_bottom_m
        """)
