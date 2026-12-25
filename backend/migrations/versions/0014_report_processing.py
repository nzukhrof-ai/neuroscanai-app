"""How a report was made: its current step and a technical record

Adds two empty-by-default columns to `reports`: `progress_step` (what the Report trail page shows
while a report is written) and `processing` (step times, model checksums, processor; D221).
Nothing existing is changed.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-26 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("reports", sa.Column("progress_step", sa.String(length=32), nullable=True))
    op.add_column(
        "reports",
        sa.Column("processing", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("reports", "processing")
    op.drop_column("reports", "progress_step")
