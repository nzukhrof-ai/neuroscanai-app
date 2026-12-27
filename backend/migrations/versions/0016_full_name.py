"""an optional full name on the account

Adds `users.full_name`, empty for every account until its owner enters one in Settings (D231).
Nothing existing is changed. Undoing it removes the names.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-27 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("full_name", sa.String(length=120), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "full_name")
