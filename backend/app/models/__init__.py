"""All ORM models. Importing this package registers every table on Base.metadata."""

from app.models.audit import AuditLog
from app.models.email_token import EmailToken, EmailTokenPurpose
from app.models.external_identity import ExternalIdentity, IdentityProvider
from app.models.recovery_code import RecoveryCode
from app.models.refresh_token import RefreshToken
from app.models.user import User, UserRole

__all__ = [
    "AuditLog",
    "EmailToken",
    "EmailTokenPurpose",
    "ExternalIdentity",
    "IdentityProvider",
    "RecoveryCode",
    "RefreshToken",
    "User",
    "UserRole",
]
