"""Who the patient of a scan is (D207): one encrypted value per scan, in a table of its own.

Nothing here is readable in the database. `sealed` holds all fields together, encrypted with a data
key of this row only; `wrapped_key` is that key, encrypted with a key derived from MASTER_KEY.
Deleting the row deletes the only copy of the key. Rows go away with their scan and their owner.
The worker, which runs every AI step, never reads this table (tests/test_patient_privacy.py).
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class PatientDetailsRecord(Base):
    __tablename__ = "patient_details"

    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), primary_key=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    sealed: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        default=utcnow, server_default=func.now(), onupdate=utcnow
    )
