"""Model details with every analysis

The real 2D models record which files made a result (name, version, SHA-256) and their raw numbers
(gatekeeper probability, class probabilities). Null for the mock and for older results.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-22 20:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analyses",
        sa.Column("model_details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("analyses", "model_details")
