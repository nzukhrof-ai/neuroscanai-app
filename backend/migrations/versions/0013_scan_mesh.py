"""3D model of a scan

Allows the stored file kind "mesh" (the surfaces of the 3D view, D217), at most one per scan and
without a sequence. Nothing existing is changed.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-26 09:00:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_checks(kinds: str, without_sequence: str) -> None:
    kind, sequence = (
        op.f("ck_stored_files_file_kind"),
        op.f("ck_stored_files_sequence_matches_kind"),
    )
    op.drop_constraint(kind, "stored_files")
    op.create_check_constraint(kind, "stored_files", f"kind IN ({kinds})")
    op.drop_constraint(sequence, "stored_files")
    op.create_check_constraint(
        sequence,
        "stored_files",
        "(kind <> 'image' OR sequence IS NOT NULL) "
        f"AND (kind NOT IN ({without_sequence}) OR sequence IS NULL)",
    )


def upgrade() -> None:
    _replace_checks("'quarantine', 'image', 'mask', 'report', 'mesh'", "'mask', 'report', 'mesh'")
    op.create_index(
        "uq_stored_files_scan_mesh",
        "stored_files",
        ["scan_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'mesh'"),
    )


def downgrade() -> None:
    op.drop_index("uq_stored_files_scan_mesh", table_name="stored_files")
    # The old rule does not know this kind. Deleting the rows also destroys the files' keys; the
    # models can be built again (python -m app.cli build-meshes).
    op.execute("DELETE FROM stored_files WHERE kind = 'mesh'")
    _replace_checks("'quarantine', 'image', 'mask', 'report'", "'mask', 'report'")
