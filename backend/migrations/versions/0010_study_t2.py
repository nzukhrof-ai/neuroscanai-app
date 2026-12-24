"""3D studies with an empty or missing T2

- `scans.study_t2`: "present", "empty" (every voxel the same) or "missing" (the user started the
  analysis without one). Null for single uploads, for studies not analysed yet, and for studies
  from before this migration, which all had a T2 (D181).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-24 18:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("scans", sa.Column("study_t2", sa.String(length=32), nullable=True))
    op.create_check_constraint(
        op.f("ck_scans_study_t2"), "scans", "study_t2 IN ('present', 'empty', 'missing')"
    )


def downgrade() -> None:
    # The old worker expects two files: an unfinished study without a T2 would fail as expired.
    op.execute(
        "DELETE FROM scans WHERE study_t2 = 'missing' AND status IN ('queued', 'processing')"
    )
    op.drop_constraint(op.f("ck_scans_study_t2"), "scans")
    op.drop_column("scans", "study_t2")
