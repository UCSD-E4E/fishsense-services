"""A species label may say why it was superseded (the owner, 2026-12-21).

After the Scripps Pier label import, species populate made hosted projects
(315961-315966) for frames the import answered. Retiring such a project
supersedes its placeholders, never deletes them, with the reason recorded:
as laser labels have since 0017, head/tail labels since 0063 and slate labels
since 0077. Species labels were the one kind that could not say why.

* ``species_labels.superseded_reason``: why it was retired; only on a
  superseded label.

The downgrade drops the column, and with it the reasons.

Revision ID: 0095
Revises: 0094
"""

from alembic import op

revision = "0095"
down_revision = "0094"


def upgrade() -> None:
    op.execute("""
        ALTER TABLE species_labels
            ADD COLUMN superseded_reason text,
            ADD CONSTRAINT species_labels_superseded_reason_check
                CHECK (superseded_reason IS NULL OR superseded)
        """)


def downgrade() -> None:
    op.execute("ALTER TABLE species_labels DROP COLUMN superseded_reason")
