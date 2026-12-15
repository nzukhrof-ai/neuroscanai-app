"""Scans whose file does not record its orientation

Adds `scans.orientation_missing`: true for a NIfTI file with both orientation codes 0, whose sides
would only be a guess (D104). Existing scans get false: their uploads are deleted, so it can no
longer be checked.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15 21:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scans",
        sa.Column(
            "orientation_missing", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("scans", "orientation_missing")
