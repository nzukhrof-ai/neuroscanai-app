"""The 2D image as the models saw it

A new kind of stored file, "canonical" (D258): at most one per scan. Nothing existing is changed.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-30 15:30:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = "'quarantine', 'image', 'mask', 'report', 'mesh', 'series_list'"
_OLD_WITHOUT_SEQUENCE = "'mask', 'report', 'mesh', 'series_list'"


def _replace_checks(kinds: str, without_sequence: str) -> None:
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
    _replace_checks(f"{_OLD_KINDS}, 'canonical'", f"{_OLD_WITHOUT_SEQUENCE}, 'canonical'")
    op.create_index(
        "uq_stored_files_scan_canonical",
        "stored_files",
        ["scan_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'canonical'"),
    )


def downgrade() -> None:
    # The old version does not know these files. Without its row (the key) a file cannot be read
    # any more, and the sweep removes it from the disk.
    op.execute("DELETE FROM stored_files WHERE kind = 'canonical'")
    op.drop_index("uq_stored_files_scan_canonical", table_name="stored_files")
    _replace_checks(_OLD_KINDS, _OLD_WITHOUT_SEQUENCE)
