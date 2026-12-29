"""Two-factor tip

Adds `users.two_factor_tip_dismissed_at`: when the dashboard's "Turn on two-factor" banner was
closed (D250). Nothing existing is changed.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-29 18:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("two_factor_tip_dismissed_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "two_factor_tip_dismissed_at")
