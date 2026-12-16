"""Index for a user's list of scans, newest first

The history page asks for one owner's scans ordered by upload time. The old index on owner_id alone
is covered by the new one. No data changes.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-16 18:00:00+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_scans_owner_id_created_at_id", "scans", ["owner_id", "created_at", "id"])
    op.drop_index("ix_scans_owner_id", table_name="scans")


def downgrade() -> None:
    op.create_index("ix_scans_owner_id", "scans", ["owner_id"])
    op.drop_index("ix_scans_owner_id_created_at_id", table_name="scans")
