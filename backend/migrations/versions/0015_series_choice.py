"""choosing a series

A 3D study whose upload holds several series waits for the user's choice (D227): the scan status
"choosing_series", the stored file kind "series_list", and the number of a series on its raw file.
Nothing existing is changed.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-26 18:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_STATUSES = "'awaiting_files', 'queued', 'processing', 'done', 'failed', 'rejected'"
_NEW_STATUSES = f"{_OLD_STATUSES}, 'choosing_series'"
_OLD_KINDS = "'quarantine', 'image', 'mask', 'report', 'mesh'"
_NEW_KINDS = f"{_OLD_KINDS}, 'series_list'"
_OLD_WITHOUT_SEQUENCE = "'mask', 'report', 'mesh'"
_NEW_WITHOUT_SEQUENCE = f"{_OLD_WITHOUT_SEQUENCE}, 'series_list'"


def _replace_checks(statuses: str, kinds: str, without_sequence: str) -> None:
    status = op.f("ck_scans_scan_status")
    op.drop_constraint(status, "scans")
    op.create_check_constraint(status, "scans", f"status IN ({statuses})")
    kind = op.f("ck_stored_files_file_kind")
    op.drop_constraint(kind, "stored_files")
    op.create_check_constraint(kind, "stored_files", f"kind IN ({kinds})")
    sequence = op.f("ck_stored_files_sequence_matches_kind")
    op.drop_constraint(sequence, "stored_files")
    op.create_check_constraint(
        sequence,
        "stored_files",
        "(kind <> 'image' OR sequence IS NOT NULL) "
        f"AND (kind NOT IN ({without_sequence}) OR sequence IS NULL)",
    )


def upgrade() -> None:
    _replace_checks(_NEW_STATUSES, _NEW_KINDS, _NEW_WITHOUT_SEQUENCE)
    op.add_column("stored_files", sa.Column("series_number", sa.Integer(), nullable=True))
    op.create_check_constraint(
        op.f("ck_stored_files_series_number_only_before_the_choice"),
        "stored_files",
        "series_number IS NULL OR (kind = 'quarantine' AND sequence IS NULL)",
    )
    op.create_index(
        "uq_stored_files_scan_series",
        "stored_files",
        ["scan_id", "series_number"],
        unique=True,
        postgresql_where=sa.text("series_number IS NOT NULL"),
    )
    op.create_index(
        "uq_stored_files_scan_series_list",
        "stored_files",
        ["scan_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'series_list'"),
    )


def downgrade() -> None:
    # The old version cannot ask for a choice: a study that waits for one ends as interrupted, and
    # its raw files go with their keys, as with every scan that stops.
    op.execute(
        "DELETE FROM stored_files WHERE kind = 'series_list' OR (kind = 'quarantine' AND scan_id "
        "IN (SELECT id FROM scans WHERE status = 'choosing_series'))"
    )
    op.execute(
        "UPDATE scans SET status = 'failed', error_code = 'interrupted', finished_at = now() "
        "WHERE status = 'choosing_series'"
    )
    op.drop_index("uq_stored_files_scan_series_list", table_name="stored_files")
    op.drop_index("uq_stored_files_scan_series", table_name="stored_files")
    op.drop_constraint(op.f("ck_stored_files_series_number_only_before_the_choice"), "stored_files")
    op.drop_column("stored_files", "series_number")
    _replace_checks(_OLD_STATUSES, _OLD_KINDS, _OLD_WITHOUT_SEQUENCE)
