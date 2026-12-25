"""Report review

Adds `report_edits` and `report_approvals`: what a clinician changed in a report, and who approved
it (D212, D213). Nothing existing is changed.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25 20:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _references(table: str) -> list[sa.ForeignKeyConstraint]:
    return [
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reports.id"],
            name=op.f(f"fk_{table}_report_id_reports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f(f"fk_{table}_owner_id_users"), ondelete="CASCADE"
        ),
    ]


def upgrade() -> None:
    now = sa.text("now()")
    op.create_table(
        "report_edits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("section", sa.String(16), nullable=False),
        sa.Column("sentence_index", sa.Integer(), nullable=False),
        sa.Column("status_before", sa.String(32), nullable=True),
        sa.Column("status_after", sa.String(32), nullable=True),
        sa.Column(
            "warned_contradiction", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("warned_type", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        *_references("report_edits"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_edits")),
        sa.UniqueConstraint("report_id", "number", name=op.f("uq_report_edits_report_id_number")),
        sa.CheckConstraint(
            "section IN ('findings', 'impression')", name=op.f("ck_report_edits_section")
        ),
        sa.CheckConstraint(
            "number > 0 AND sentence_index >= 0", name=op.f("ck_report_edits_numbers")
        ),
    )
    op.create_index(op.f("ix_report_edits_owner_id"), "report_edits", ["owner_id"])
    op.create_table(
        "report_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("report_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("edits", sa.Integer(), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("sealed", sa.LargeBinary(), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), server_default=now, nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("removed_because", sa.String(32), nullable=True),
        *_references("report_approvals"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_approvals")),
        sa.CheckConstraint(
            "(removed_at IS NULL) = (removed_because IS NULL)",
            name=op.f("ck_report_approvals_removed_with_reason"),
        ),
    )
    op.create_index(op.f("ix_report_approvals_owner_id"), "report_approvals", ["owner_id"])
    op.create_index(
        "uq_report_approvals_active",
        "report_approvals",
        ["report_id"],
        unique=True,
        postgresql_where=sa.text("removed_at IS NULL"),
    )


def downgrade() -> None:
    # The edits and approvals in them are lost: no other table holds them.
    op.drop_table("report_approvals")
    op.drop_table("report_edits")
