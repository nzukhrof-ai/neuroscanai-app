"""The result of analysing a scan: the facts card (CLAUDE.md) and which model produced it.

One per scan for now. A separate table, so a scan can be analysed again later (for example by the
real models in Phase 3) without losing the earlier result.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.time import utcnow
from app.db.base import Base


class Analysis(Base):
    __tablename__ = "analyses"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scan_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("scans.id", ondelete="CASCADE"), index=True
    )
    # Validated against app.inference.contract.FactsCard before it is written.
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    model_name: Mapped[str] = mapped_column(String(64))
    # The real models' record (D157): every file used with its version and SHA-256, the gatekeeper's
    # probability and threshold, the classifier's temperature and class probabilities. Null for
    # the mock and for results made before migration 0008.
    model_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(default=utcnow, server_default=func.now())
