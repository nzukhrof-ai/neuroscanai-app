"""Requests and replies of the admin page (app/api/admin.py)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import UserRole
from app.schemas.auth import OwnerProofIn


class AdminUserOut(BaseModel):
    """One account. No scans, no counts of them, nothing secret."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: UserRole
    email_confirmed: bool = Field(validation_alias="is_email_verified")
    two_factor_enabled: bool = Field(validation_alias="has_totp")
    created_at: datetime


class AdminUserListOut(BaseModel):
    users: list[AdminUserOut]
    total: int
    next: str | None


class ChangeRoleIn(OwnerProofIn):
    role: Literal["clinician", "researcher"]


class AuditPersonOut(BaseModel):
    id: uuid.UUID
    email: str | None  # null: the account was deleted


class AuditEntryOut(BaseModel):
    id: int
    time: datetime
    event: str
    actor: AuditPersonOut | None
    user: AuditPersonOut | None  # whom an administrator's action was about
    details: dict[str, Any]


class AuditListOut(BaseModel):
    entries: list[AuditEntryOut]
    next: int | None


class ChainCheckOut(BaseModel):
    ok: bool
    entries_checked: int
    first_broken_id: int | None
    checked_at: datetime
