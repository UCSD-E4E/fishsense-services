"""A laser or head/tail label may say why it was superseded in any words
(the owner, 2026-12-22).

``retire-label-project`` (0092, 0095) supersedes a project's placeholders with
the operator's reason. ``laser_labels`` (0017, 0063) and ``head_tail_labels``
(0063) took theirs from a fixed list, so the first laser project with
placeholders to retire, mission 553's, failed on the check after its plan had
been reviewed. Slate (0077) and species labels (0095) never had a list.

* the lists go; a reason is still never blank;
* unlike slate and species labels, a reason is not tied to ``superseded``:
  ``revive_laser_labels`` leaves ``remediation`` on the label it revives.

The downgrade puts the lists back, and fails while a label holds a reason
that is on neither, rather than drop it.

Revision ID: 0097
Revises: 0096
"""

from alembic import op

revision = "0097"
down_revision = "0096"

LISTED = {
    "laser_labels": "'validator_3sigma', 'validator_coarse_calibration', "
    "'manual', 'remediation', 'review'",
    "head_tail_labels": "'review'",
}


def _check(table: str, rule: str) -> None:
    name = f"{table}_superseded_reason_check"
    op.execute(f"""
        ALTER TABLE {table}
            DROP CONSTRAINT {name},
            ADD CONSTRAINT {name} CHECK ({rule})
        """)


def upgrade() -> None:
    for table in LISTED:
        _check(table, "btrim(superseded_reason) <> ''")


def downgrade() -> None:
    for table, listed in LISTED.items():
        _check(table, f"superseded_reason IN ({listed})")
