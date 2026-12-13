"""Response bodies for /scans. Texts follow DESIGN.md: plain, short, say what to do."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from app.models import InputType, ScanStatus, UploadFormat

# CLAUDE.md: on every result and report.
DISCLAIMER = "Decision support only. Not a diagnosis. Review by a qualified specialist is required."
UNCERTAIN_NOTICE = "Uncertain — specialist review recommended"
BURNED_IN_NOTICE = (
    "Images of this type often have names or dates burned into the pixels. "
    "Check the image before sharing it."
)

# Fixed error codes set by the worker (M3 commit 3) and what the user is told. Nothing from the
# file itself is ever shown.
ERROR_MESSAGES: dict[str, str] = {
    "not_brain_mri": "This does not look like a brain MRI. Upload a brain MRI scan.",
}
GENERIC_ERROR = "The scan could not be processed. Check the file and upload it again."


class ScanUploadedOut(BaseModel):
    scan_id: uuid.UUID
    status: ScanStatus


class ScanOut(BaseModel):
    id: uuid.UUID
    status: ScanStatus
    upload_format: UploadFormat
    input_type: InputType | None
    burned_in_text_warning: str | None
    error: str | None
    facts: dict[str, Any] | None
    uncertain: str | None
    disclaimer: str = DISCLAIMER
    created_at: datetime
    finished_at: datetime | None


def error_message(code: str | None) -> str | None:
    if code is None:
        return None
    return ERROR_MESSAGES.get(code, GENERIC_ERROR)


def is_uncertain(facts: dict[str, Any] | None) -> bool:
    if not facts:
        return False
    tumor_type = facts.get("tumor_type")
    return isinstance(tumor_type, dict) and tumor_type.get("uncertain") is True
