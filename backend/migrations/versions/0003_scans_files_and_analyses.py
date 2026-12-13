"""scans, stored files and analyses

Adds the tables of the upload pipeline (M3): `scans` (one upload and its processing state),
`stored_files` (encrypted files on disk with their wrapped data keys) and `analyses` (the facts
card). All rows go away with their owner (ON DELETE CASCADE); nothing existing is changed.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13 20:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(name: str, *values: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _created_at() -> sa.Column[object]:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "scans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            _enum("scan_status", "queued", "processing", "done", "failed", "rejected"),
            nullable=False,
        ),
        sa.Column(
            "upload_format",
            _enum("upload_format", "dicom", "dicom_zip", "nifti", "nifti_gz", "png", "jpeg"),
            nullable=False,
        ),
        sa.Column("input_type", _enum("input_type", "3d_volume", "2d_image"), nullable=True),
        sa.Column("upload_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "burned_in_text_warning", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("upload_bytes >= 0", name=op.f("ck_scans_upload_bytes_non_negative")),
        sa.CheckConstraint(
            "(status IN ('failed', 'rejected')) = (error_code IS NOT NULL)",
            name=op.f("ck_scans_error_code_only_when_failed"),
        ),
        sa.CheckConstraint(
            "(status IN ('done', 'failed', 'rejected')) = (finished_at IS NOT NULL)",
            name=op.f("ck_scans_finished_at_only_when_finished"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"], ["users.id"], name=op.f("fk_scans_owner_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_scans")),
    )
    op.create_index(op.f("ix_scans_owner_id"), "scans", ["owner_id"], unique=False)

    op.create_table(
        "stored_files",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=False),
        sa.Column("kind", _enum("file_kind", "quarantine", "image", "mask"), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("plaintext_bytes", sa.BigInteger(), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "plaintext_bytes >= 0", name=op.f("ck_stored_files_plaintext_bytes_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_stored_files_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"],
            ["scans.id"],
            name=op.f("fk_stored_files_scan_id_scans"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stored_files")),
    )
    op.create_index(op.f("ix_stored_files_owner_id"), "stored_files", ["owner_id"], unique=False)
    op.create_index(op.f("ix_stored_files_scan_id"), "stored_files", ["scan_id"], unique=False)

    op.create_table(
        "analyses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=False),
        sa.Column("facts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["scan_id"], ["scans.id"], name=op.f("fk_analyses_scan_id_scans"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyses")),
    )
    op.create_index(op.f("ix_analyses_scan_id"), "analyses", ["scan_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_analyses_scan_id"), table_name="analyses")
    op.drop_table("analyses")
    op.drop_index(op.f("ix_stored_files_scan_id"), table_name="stored_files")
    op.drop_index(op.f("ix_stored_files_owner_id"), table_name="stored_files")
    op.drop_table("stored_files")
    op.drop_index(op.f("ix_scans_owner_id"), table_name="scans")
    op.drop_table("scans")
