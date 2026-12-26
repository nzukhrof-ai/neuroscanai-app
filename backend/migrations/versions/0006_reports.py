"""Reports

Adds `reports` (one per analysis: its state and the encrypted file with its text) and allows the
stored file kind "report". Nothing existing is changed.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15 23:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_checks(kinds: str, sequence_rule: str) -> None:
    # op.f() works only while a migration runs, not when this file is imported (D225).
    kind, sequence = (
        op.f("ck_stored_files_file_kind"),
        op.f("ck_stored_files_sequence_matches_kind"),
    )
    op.drop_constraint(kind, "stored_files")
    op.create_check_constraint(kind, "stored_files", f"kind IN ({kinds})")
    op.drop_constraint(sequence, "stored_files")
    op.create_check_constraint(sequence, "stored_files", sequence_rule)


def upgrade() -> None:
    _replace_checks(
        "'quarantine', 'image', 'mask', 'report'",
        "(kind <> 'image' OR sequence IS NOT NULL) "
        "AND (kind NOT IN ('mask', 'report') OR sequence IS NULL)",
    )
    op.create_table(
        "reports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("analysis_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "queued",
                "processing",
                "done",
                "failed",
                name="report_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("test_fault", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'failed') = (error_code IS NOT NULL)",
            name=op.f("ck_reports_error_code_only_when_failed"),
        ),
        sa.CheckConstraint(
            "(status = 'done') = (file_id IS NOT NULL)",
            name=op.f("ck_reports_file_only_when_done"),
        ),
        sa.CheckConstraint(
            "(status IN ('done', 'failed')) = (finished_at IS NOT NULL)",
            name=op.f("ck_reports_finished_at_only_when_finished"),
        ),
        sa.CheckConstraint(
            "status = 'done' OR NOT test_fault", name=op.f("ck_reports_test_fault_only_when_done")
        ),
        sa.ForeignKeyConstraint(
            ["analysis_id"],
            ["analyses.id"],
            name=op.f("fk_reports_analysis_id_analyses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["stored_files.id"],
            name=op.f("fk_reports_file_id_stored_files"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_reports_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reports")),
        sa.UniqueConstraint("analysis_id", name=op.f("uq_reports_analysis_id")),
    )
    op.create_index(op.f("ix_reports_owner_id"), "reports", ["owner_id"])


def downgrade() -> None:
    op.drop_table("reports")
    # The old rule does not know this kind. Deleting the rows also destroys the files' keys.
    op.execute("DELETE FROM stored_files WHERE kind = 'report'")
    _replace_checks(
        "'quarantine', 'image', 'mask'",
        "(kind <> 'image' OR sequence IS NOT NULL) AND (kind <> 'mask' OR sequence IS NULL)",
    )
