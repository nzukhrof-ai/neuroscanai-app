"""MRI sequence label on stored files

Adds `stored_files.sequence` (t1, t1c, t2, flair), so one scan can hold several labelled images
later (Phase 3: the BraTS-trained model needs T1c, T2 and FLAIR). Existing images get the default
"t1c". Every stored image has a label, a mask never has one, and a scan has at most one image per
sequence. No file on disk changes.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("stored_files", sa.Column("sequence", sa.String(length=32), nullable=True))
    op.execute("UPDATE stored_files SET sequence = 't1c' WHERE kind = 'image'")
    op.create_check_constraint(
        op.f("ck_stored_files_mri_sequence"),
        "stored_files",
        "sequence IN ('t1', 't1c', 't2', 'flair')",
    )
    op.create_check_constraint(
        op.f("ck_stored_files_sequence_matches_kind"),
        "stored_files",
        "(kind <> 'image' OR sequence IS NOT NULL) AND (kind <> 'mask' OR sequence IS NULL)",
    )
    op.create_index(
        "uq_stored_files_scan_image_sequence",
        "stored_files",
        ["scan_id", "sequence"],
        unique=True,
        postgresql_where=sa.text("kind = 'image'"),
    )


def downgrade() -> None:
    op.drop_index("uq_stored_files_scan_image_sequence", table_name="stored_files")
    op.drop_constraint(op.f("ck_stored_files_sequence_matches_kind"), "stored_files")
    op.drop_constraint(op.f("ck_stored_files_mri_sequence"), "stored_files")
    op.drop_column("stored_files", "sequence")
