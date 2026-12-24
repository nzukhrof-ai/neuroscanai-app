"""3D studies: T1C + T2 uploaded one file at a time, and the worker's progress step

- `scans.status` may be `awaiting_files`: a 3D study whose T1C is in quarantine and whose T2 has not
  arrived (D177).
- `scans.study_3d`: the scan is a 3D study. `scans.study_match_checked`: whether the files could show
  that they are of the same patient and study. `scans.progress_step`: what the worker is doing now.
- `stored_files.upload_format`: each quarantine file's own format; one quarantine file per sequence.

Existing scans are single uploads (study_3d false); existing quarantine files keep the scan's format.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24 12:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = "'queued', 'processing', 'done', 'failed', 'rejected'"
_NEW_STATUSES = "'awaiting_files', " + _OLD_STATUSES
_FORMATS = "'dicom', 'dicom_zip', 'nifti', 'nifti_gz', 'png', 'jpeg'"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_scans_scan_status"), "scans")
    op.create_check_constraint(
        op.f("ck_scans_scan_status"), "scans", f"status IN ({_NEW_STATUSES})"
    )
    op.add_column(
        "scans",
        sa.Column("study_3d", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column("scans", sa.Column("study_match_checked", sa.Boolean(), nullable=True))
    op.add_column("scans", sa.Column("progress_step", sa.String(length=32), nullable=True))

    op.add_column("stored_files", sa.Column("upload_format", sa.String(length=32), nullable=True))
    op.create_check_constraint(
        op.f("ck_stored_files_upload_format"), "stored_files", f"upload_format IN ({_FORMATS})"
    )
    op.create_check_constraint(
        op.f("ck_stored_files_upload_format_only_in_quarantine"),
        "stored_files",
        "kind = 'quarantine' OR upload_format IS NULL",
    )
    op.create_index(
        "uq_stored_files_scan_quarantine_sequence",
        "stored_files",
        ["scan_id", "sequence"],
        unique=True,
        postgresql_where=sa.text("kind = 'quarantine' AND sequence IS NOT NULL"),
    )


def downgrade() -> None:
    # Unfinished studies hold two raw files, which the old worker cannot process: they go, with
    # their files (the encrypted files left on disk have no key and are swept as orphans).
    op.execute(
        "DELETE FROM scans WHERE study_3d AND status IN ('awaiting_files', 'queued', 'processing')"
    )
    op.drop_index("uq_stored_files_scan_quarantine_sequence", table_name="stored_files")
    op.drop_constraint(op.f("ck_stored_files_upload_format_only_in_quarantine"), "stored_files")
    op.drop_constraint(op.f("ck_stored_files_upload_format"), "stored_files")
    op.drop_column("stored_files", "upload_format")
    op.drop_column("scans", "progress_step")
    op.drop_column("scans", "study_match_checked")
    op.drop_column("scans", "study_3d")
    op.drop_constraint(op.f("ck_scans_scan_status"), "scans")
    op.create_check_constraint(
        op.f("ck_scans_scan_status"), "scans", f"status IN ({_OLD_STATUSES})"
    )
