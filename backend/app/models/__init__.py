"""All ORM models. Importing this package registers every table on Base.metadata."""

from app.models.analysis import Analysis
from app.models.audit import AuditLog
from app.models.email_token import EmailToken, EmailTokenPurpose
from app.models.external_identity import ExternalIdentity, IdentityProvider
from app.models.recovery_code import RecoveryCode
from app.models.refresh_token import RefreshToken
from app.models.scan import InputType, Scan, ScanStatus, UploadFormat
from app.models.stored_file import FileKind, StoredFile
from app.models.user import User, UserRole

__all__ = [
    "Analysis",
    "AuditLog",
    "EmailToken",
    "EmailTokenPurpose",
    "ExternalIdentity",
    "FileKind",
    "IdentityProvider",
    "InputType",
    "RecoveryCode",
    "RefreshToken",
    "Scan",
    "ScanStatus",
    "StoredFile",
    "UploadFormat",
    "User",
    "UserRole",
]
