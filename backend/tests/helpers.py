"""Small helpers shared by the API tests. Synthetic data only."""

import re

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import totp
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.file_types import SNIFF_BYTES, detect_format
from app.core.mailer import OutgoingEmail
from app.core.passwords import hash_password
from app.core.time import utcnow
from app.models import AuditLog, FileKind, Scan, User, UserRole
from app.services.storage import FileStore
from app.services.two_factor import secret_context

PASSWORD = "quiet lantern orbit shelf"
OCTET = {"Content-Type": "application/octet-stream"}


def upload_study(client: TestClient, t1c: bytes, t2: bytes) -> str:
    """A 3D study through the API (D177): the T1C starts it, the T2 completes it."""
    started = client.post("/scans/studies", content=t1c, headers=OCTET)
    assert started.status_code == 202, started.text
    scan_id = str(started.json()["scan_id"])
    added = client.put(f"/scans/{scan_id}/sequences/t2", content=t2, headers=OCTET)
    assert added.status_code == 202, added.text
    return scan_id


def store_queued_scan(db: Session, store: FileStore, owner: User, data: bytes) -> Scan:
    """A single upload of any format, waiting for the worker. The API takes only PNG and JPEG for
    these since D192; the worker must still refuse, or safely read, what is already waiting."""
    upload_format = detect_format(data[:SNIFF_BYTES])
    assert upload_format is not None
    scan = Scan(owner_id=owner.id, upload_format=upload_format, upload_bytes=len(data))
    db.add(scan)
    db.flush()
    with store.create(
        db,
        owner_id=owner.id,
        scan_id=scan.id,
        kind=FileKind.QUARANTINE,
        upload_format=upload_format,
    ) as writer:
        writer.write(data)
    db.commit()
    return scan


def add_user(
    db: Session,
    email: str = "clinician@example.com",
    *,
    password: str = PASSWORD,
    verified: bool = True,
    role: UserRole = UserRole.CLINICIAN,
) -> User:
    user = User(
        email=email,
        password_hash=hash_password(password),
        role=role,
        consented_at=utcnow(),
        email_verified_at=utcnow() if verified else None,
    )
    db.add(user)
    db.commit()
    return user


def turn_on_2fa(db: Session, settings: Settings, user: User) -> str:
    """The authenticator app is on; returns its secret, for making codes."""
    secret = totp.new_secret()
    cipher = FieldCipher(settings.master_key_bytes)
    user.totp_secret_enc = cipher.encrypt(secret.encode("ascii"), context=secret_context(user.id))
    user.totp_enabled_at = utcnow()
    db.commit()
    return secret


def token_from(email: OutgoingEmail) -> str:
    match = re.search(r"/verify-email#token=([A-Za-z0-9_-]+)", email.body)
    assert match, "no verification link in the email"
    return match.group(1)


def audit_events(db: Session) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))


def register_body(email: str = "new.clinician@example.com", **changes: object) -> dict[str, object]:
    body: dict[str, object] = {
        "email": email,
        "password": PASSWORD,
        "role": "clinician",
        "consent": True,
    }
    body.update(changes)
    return body


# The analyzer fields only the real 3D models fill (D178): null on every other result.
NO_3D: dict[str, object] = {
    "segmentation": None,
    "volumes": None,
    "classes": [],
    "calibrated": None,
    "location_note": None,
    "outline_area_percent": None,
}
