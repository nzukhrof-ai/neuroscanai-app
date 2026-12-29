"""Deleting one's own account with everything in it (SECURITY.md section 11, D124).

One transaction removes the user row; the database removes everything that points to it: scans,
results, reports, patient details, the profile photo, stored files with their keys, sessions,
recovery codes, email links and the linked Google account. The encrypted files are removed from disk
after that. One that cannot be removed now is unreadable without its key, and the worker's cleanup
removes it later.

The audit log stays, as the privacy notice says. It names the user only by a random id, which then
leads to nothing.
"""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.mailer import OutgoingEmail
from app.core.permissions import Action
from app.models import (
    Analysis,
    PatientDetailsRecord,
    RefreshToken,
    ReportRecord,
    Scan,
    StoredFile,
    User,
)
from app.services.account_emails import account_deleted_email
from app.services.audit import AuditEvent, record_event
from app.services.storage import FileStore


def delete_own_account(db: Session, store: FileStore, *, user: User, ip: str) -> OutgoingEmail:
    """There is no undo. The caller confirmed the owner and holds the user row with
    `rows_may_be_added`: uploads wait for that lock, so no scan can be added from here on, while a
    worker that is storing a result can finish.

    Rows are then locked in the order everyone else takes them (result, report, scan, audit log),
    so that this never deadlocks with the worker or with a report being asked for.
    """
    permissions.require(user, Action.DELETE_ACCOUNT)
    own_scans = select(Scan.id).where(Scan.owner_id == user.id)
    analyses = db.scalars(
        select(Analysis.id)
        .where(Analysis.scan_id.in_(own_scans))
        .order_by(Analysis.id)
        .with_for_update()
    ).all()
    db.execute(
        select(ReportRecord.id)
        .where(ReportRecord.analysis_id.in_(analyses))
        .order_by(ReportRecord.id)
        .with_for_update()
    )
    scans = db.scalars(own_scans.order_by(Scan.id).with_for_update()).all()
    files = db.scalars(select(StoredFile.id).where(StoredFile.owner_id == user.id)).all()
    patients = db.scalar(select(func.count()).where(PatientDetailsRecord.owner_id == user.id))
    # First, because a session being renewed in another tab holds its token and needs the user.
    db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))

    email = account_deleted_email(to=user.email)
    user_id = user.id
    # Not db.delete(user): one statement, and the database does the rest (ON DELETE CASCADE).
    db.execute(delete(User).where(User.id == user_id))
    if patients:
        record_event(
            db,
            AuditEvent.PATIENT_DETAILS_DELETED,
            actor_user_id=user_id,
            details={"scans": patients},
        )
    record_event(
        db,
        AuditEvent.ACCOUNT_DELETED,
        actor_user_id=user_id,
        details={"ip": ip, "scans": len(scans), "files": len(files)},
    )
    db.commit()
    store.remove_from_disk(files)
    return email
