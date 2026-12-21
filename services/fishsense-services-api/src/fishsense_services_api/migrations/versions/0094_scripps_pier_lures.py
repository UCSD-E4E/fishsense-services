"""The Scripps Pier lures as fish models (the owner, 2026-12-21).

The 2025-01-29 shallow-lure experiment at Scripps Pier (NIWC, FSL-07; lab
missions 545-557, ingested 2026-12-20) photographed fishing lures of known
length on a pole at three depths. Nine lures were planned; heavy swell meant
only four were used, and only those four are added (the owner: "focus on
those"). Each is named in words, not by its photo number (the owner).

The lengths are the experiment's own (UCSD-E4E/fishsense-2025-01-29-shallow-
lure-experiements@2c665e08, `scripts/10_analyze.ipynb`: `{1: 154, 3: 107,
6: 92, 9: 36}` mm). What each length SPANS was read off that repo's
`figures/Lure N Size.jpg`, which show each lure on graph paper beside a steel
rule; the photo readings agree to about 1 mm (155, 106, 92, 36-37 mm). A
labeler's head and tail have to land on those same two points, so the notes
say which they are.

Each is a single ruler read, about +-1 mm: +-0.6 % on the stickbait, +-3 % on
the shrimp. A better reading is a new version (a later `valid_from`), never
an edit. Do not back-solve a length from FishSense frames: these lures are
the validation set for the mission's calibration.

Revision ID: 0094
Revises: 0093
"""

from alembic import op
from sqlalchemy import text

revision = "0094"
down_revision = "0093"

VALID_FROM = "2026-12-21T00:00:00Z"
SOURCE = (
    "Source: UCSD-E4E/fishsense-2025-01-29-shallow-lure-experiements@2c665e08 "
    "(scripts/10_analyze.ipynb lure_lengths_mm; figures/Lure {n} Size.jpg). "
    "A single ruler read, about +-1 mm. Used at Scripps Pier 2025-01-29 as "
    "lure {n} (missions 'Lure {n} Depth ...')."
)

#: (name, the experiment's lure number, length in m, what the length spans).
LURES = [
    (
        "Green Stickbait",
        1,
        0.154,
        "Hard green-and-blue stickbait. The length spans the tail end of the "
        "body to the nose tip; the rear eyelet and the front split ring are "
        "not included (about 163 mm with the eyelet).",
    ),
    (
        "Gold Minnow",
        3,
        0.107,
        "Hard gold minnow (jerkbait) with a clear diving lip. The length spans "
        "the tail end of the body to the nose; the rear eyelet, split ring and "
        "diving lip are not included.",
    ),
    (
        "Blue Swimbait",
        6,
        0.092,
        "Soft-plastic paddle-tail swimbait. The length spans the nose to the "
        "far edge of the paddle tail. Soft plastic: it can bend.",
    ),
    (
        "Clear Shrimp",
        9,
        0.036,
        "Clear soft-plastic shrimp. The length spans the tip of the head spike "
        "to the end of the tail fan; legs not included. Soft plastic: it can "
        "bend, and at 36 mm a 1 mm read is about 3 %.",
    ),
]


def upgrade() -> None:
    bind = op.get_bind()
    for name, number, length_m, spans in LURES:
        notes = f"{spans} {SOURCE.format(n=number)}"
        bind.execute(
            text("INSERT INTO fish_models (name, notes) VALUES (:name, :notes)"),
            {"name": name, "notes": notes},
        )
        bind.execute(
            text("""
                INSERT INTO fish_model_references
                    (name, known_length_m, is_provisional, notes, valid_from)
                VALUES (:name, :length_m, false, :notes, :valid_from)
                """),
            {
                "name": name,
                "length_m": length_m,
                "notes": notes,
                "valid_from": VALID_FROM,
            },
        )


def downgrade() -> None:
    names = [name for name, *_ in LURES]
    bind = op.get_bind()
    bind.execute(
        text("""
            DELETE FROM fish_model_references
            WHERE name = ANY(:names) AND valid_from = :valid_from
            """),
        {"names": names, "valid_from": VALID_FROM},
    )
    bind.execute(
        text("DELETE FROM fish_models WHERE name = ANY(:names)"), {"names": names}
    )
