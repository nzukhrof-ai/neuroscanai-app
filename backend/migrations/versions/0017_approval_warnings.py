"""Warnings before approving a report

Adds `report_approval_warnings`: an edit contradicted the analysis when the report was to be
approved, and what the clinician chose (D247). Nothing existing is changed.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-29 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "report_approval_warnings"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("report_version", sa.String(64), nullable=False),
        sa.Column("kinds", sa.String(64), nullable=False),
        sa.Column("choice", sa.String(16), nullable=True),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.Column(
            "shown_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reports.id"],
            name=op.f(f"fk_{_TABLE}_report_id_reports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f(f"fk_{_TABLE}_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{_TABLE}")),
        sa.CheckConstraint("choice IN ('approved', 'went_back')", name=op.f(f"ck_{_TABLE}_choice")),
        sa.CheckConstraint(
            "(choice IS NULL) = (answered_at IS NULL)",
            name=op.f(f"ck_{_TABLE}_answered_with_time"),
        ),
    )
    op.create_index(op.f(f"ix_{_TABLE}_report_id"), _TABLE, ["report_id"])
    op.create_index(op.f(f"ix_{_TABLE}_owner_id"), _TABLE, ["owner_id"])


def downgrade() -> None:
    # The warnings in it are lost: only the kind and the choice are also in the audit log.
    op.drop_table(_TABLE)
