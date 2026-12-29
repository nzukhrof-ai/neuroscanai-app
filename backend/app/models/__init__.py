"""All ORM models. Importing this package registers every table on Base.metadata."""

from app.models.analysis import Analysis
from app.models.audit import AuditLog
from app.models.email_token import EmailToken, EmailTokenPurpose
from app.models.external_identity import ExternalIdentity, IdentityProvider
from app.models.patient_details import PatientDetailsRecord
from app.models.profile_photo import ProfilePhotoRecord
from app.models.recovery_code import RecoveryCode
from app.models.refresh_token import RefreshToken
from app.models.report import ReportRecord, ReportStatus
from app.models.report_review import (
    ReportApprovalRecord,
    ReportApprovalWarningRecord,
    ReportEditRecord,
)
from app.models.scan import InputType, Scan, ScanStatus, T2State, UploadFormat
from app.models.stored_file import DEFAULT_SEQUENCE, FileKind, MriSequence, StoredFile
from app.models.trusted_device import TrustedDevice
from app.models.user import User, UserRole

__all__ = [
    "DEFAULT_SEQUENCE",
    "Analysis",
    "AuditLog",
    "EmailToken",
    "EmailTokenPurpose",
    "ExternalIdentity",
    "FileKind",
    "IdentityProvider",
    "InputType",
    "MriSequence",
    "PatientDetailsRecord",
    "ProfilePhotoRecord",
    "RecoveryCode",
    "RefreshToken",
    "ReportApprovalRecord",
    "ReportApprovalWarningRecord",
    "ReportEditRecord",
    "ReportRecord",
    "ReportStatus",
    "Scan",
    "ScanStatus",
    "StoredFile",
    "T2State",
    "TrustedDevice",
    "UploadFormat",
    "User",
    "UserRole",
]
