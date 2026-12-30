"""A user's account, scans, results, reports and own security log as one zip (SECURITY.md
section 11, D122, D123).

    README.txt                 what is inside and what must not be read into it
    account.json               the account, linked Google account, sessions
    security-log.json          the user's own entries of the security log
    scans/<date>_<scan id>/    result.json, image.png or image.nii.gz, image_t2.nii.gz (a 3D
                               study), outline.nii.gz, patient_details.json, report.json,
                               report.pdf

The zip is made while it is sent and never stored, so there is no second copy to encrypt or delete.
Files are decrypted piece by piece, so the size of the account does not matter for memory. Each file
is checked to its end before it goes into the zip: one damaged file is named in result.json and left
out, instead of breaking off the whole export.

Not inside: the raw upload (deleted after processing), and secrets that are of no use to the user
(password hash, authenticator secret, recovery codes, keys).
"""

import json
import logging
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.crypto import DecryptionError
from app.core.file_types import is_2d_format
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.core.time import utcnow
from app.models import (
    Analysis,
    ExternalIdentity,
    FileKind,
    MriSequence,
    RefreshToken,
    ReportRecord,
    ReportStatus,
    Scan,
    ScanStatus,
    StoredFile,
    User,
)
from app.reports.contract import StoredReport
from app.reports.pdf import render_pdf
from app.reports.picture import draw
from app.reports.review import NO_REVIEW, Review
from app.schemas.auth import UserOut
from app.schemas.patient_details import PatientDetails
from app.schemas.reports import report_out
from app.schemas.scans import DISCLAIMER, ScanOut, scan_out
from app.services import reports as report_service
from app.services import scans as scan_service
from app.services.audit import AuditEvent, own_security_log, record_event
from app.services.patient_details import PatientVault, details_to_show
from app.services.profile_photo import PhotoVault, read_photo
from app.services.review_store import ReviewVault, read_review, review_for_export
from app.services.storage import FileStore, FileTooLargeError

logger = logging.getLogger(__name__)

EXPORTS_PER_USER = Limit("export-user", 5, 60 * 60)

SEQUENCE_NOTE = (
    "The MRI sequence is not known. The label t1c is only the app's default, "
    "not something read from the scan."
)
STUDY_SEQUENCE_NOTE = (
    "A 3D study: image.nii.gz is the T1C and image_t2.nii.gz the T2, as labelled at upload. "
    "Both are on the same grid as the outline."
)
ORIENTATION_RECORDED = "The orientation comes from the uploaded file."
ORIENTATION_ASSUMED = (
    "The uploaded file does not record its orientation, so the one in the image is assumed: "
    "do not read left, right, front, back, up or down from the image or the outline, also if a "
    "program shows them."
)
ORIENTATION_PICTURE = (
    "A PNG or JPEG does not record an orientation. The outline lies on the pixels of image.png "
    "(row, column) and says nothing about sides."
)

README = f"""NeuroScanAI: your data

{DISCLAIMER}

What is inside
- account.json: your account, a linked Google account, and your sessions.
- photo.jpg: your profile photo, if you added one.
- security-log.json: your sign-ins, failed sign-ins, password and two-factor changes and earlier
  downloads of your data, with the network (IP) address where it was recorded. Failed sign-ins and
  locks have no address: it may belong to somebody else.
- scans/<date>_<scan id>/: one folder for each scan. Times are in UTC.
    result.json       the result, with all notices that belong to it, and under
                      "technical_details" which models made it, with their checksums, how
                      long each step took and on which processor; under
                      "report_technical_details" the same for the report
    image.png or image.nii.gz   the stored image, without patient details
    image_t2.nii.gz   a 3D study only: its T2 (image.nii.gz is then its T1C)
    outline.nii.gz    the tumor outline, if a tumor was found
    patient_details.json   who the patient is, if you entered it. It identifies a person. The
                      same details are in the header of report.json and report.pdf.
    report.json, report.pdf     the report, if one was written
    report_draft.json what the language model wrote before the app's rules, with what was removed
                      and why. Not a report: it can contain wrong statements. Do not use it.
    report_review.json   your edits of the report, with the sentence before and after, and your
                      approvals with the name you entered. "report" in report.json is the text as
                      it was drafted; "document" in it and report.pdf have your edits. Warnings
                      before approving and what you chose are in it too.

Before you use the files
- Results and reports made with a test model say so in result.json and report.json. They have no
  medical meaning.
- Orientation: some scans do not record which side is left or right. "orientation" in result.json
  says whether it is known. If "known" is false, do not read any side from the files.
- MRI sequence: for a 3D study, the T1C and T2 as labelled at upload. For any other scan it is not
  known (T1, T1 with contrast, T2 or FLAIR); the label "t1c" is only the app's default.
- Images can have names or dates printed into the picture. Check them before sharing.
- patient_details.json, report.json and report.pdf can name the patient. Remove them before you
  share a scan.
- These files are not encrypted. Keep them in a safe place.

What is not inside
- The surfaces of the 3D view. They hold nothing of their own: they are made from outline.nii.gz
  and image.nii.gz, and any program that turns an outline into a 3D model can make them again.
- The original uploads. They are deleted after processing; only the cleaned image is kept.
- Scans that are still waiting or being analysed have a result.json without a result.
- Your password, authenticator key and recovery codes.
- The entries of the security log about your scans and reports, such as views and downloads.
- The network address of failed sign-ins, locks and reused sign-in tokens.
"""


@dataclass(frozen=True)
class _ScanParts:
    scan: Scan
    analysis: Analysis | None
    image: StoredFile | None
    image_t2: StoredFile | None  # a 3D study only
    mask: StoredFile | None
    canonical: StoredFile | None  # a 2D image as the models saw it (D258)
    report: ReportRecord | None
    report_file: StoredFile | None
    patient: PatientDetails | None
    patient_unreadable: bool = False
    review: Review = NO_REVIEW
    review_rows: dict[str, object] | None = None
    review_unreadable: bool = False


class _Outbox:
    """Where the zip is written: holds only what has not been sent yet. It cannot seek, so zipfile
    puts sizes and checksums after each file."""

    def __init__(self) -> None:
        self._waiting = bytearray()

    def write(self, data: bytes) -> int:
        self._waiting += data
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        pass

    def take(self) -> bytes:
        data = bytes(self._waiting)
        self._waiting.clear()
        return data


def _json(value: object) -> bytes:
    return json.dumps(value, indent=2, ensure_ascii=False).encode("utf-8")


PATIENT_NOTE = (
    "Patient details as typed at upload or changed later. They identify a person: keep this file "
    "private. No AI step ever received them."
)
DRAFT_NOTE = (
    "This is what the language model wrote before the app's rules, not a report. It can contain "
    "wrong statements. It is kept to show what was removed and why. Do not use it."
)


def _draft(content: StoredReport) -> bytes:
    """The raw draft with the checker's results (D200). The page never shows it."""
    if content.raw_draft is None:
        raise ValueError("this report has no draft")
    details = content.writer_details
    return _json(
        {
            "note": DRAFT_NOTE,
            "disclaimer": DISCLAIMER,
            "writer": details.model_dump(mode="json") if details else None,
            "checker": content.checker,
            **content.raw_draft.model_dump(mode="json"),
        }
    )


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


def _account(db: Session, user: User) -> dict[str, Any]:
    identities = db.scalars(select(ExternalIdentity).where(ExternalIdentity.user_id == user.id))
    sessions = db.execute(
        select(
            func.min(RefreshToken.created_at),
            func.max(RefreshToken.created_at),
            func.max(RefreshToken.user_agent),
        )
        .where(RefreshToken.user_id == user.id)
        .group_by(RefreshToken.family_id)
        .order_by(func.min(RefreshToken.created_at))
    )
    return {
        **UserOut.model_validate(user).model_dump(mode="json"),
        "created_at": _iso(user.created_at),
        "email_confirmed_at": _iso(user.email_verified_at),
        "privacy_notice_accepted_at": _iso(user.consented_at),
        "password_changed_at": _iso(user.password_changed_at) if user.has_password else None,
        "two_factor_enabled_at": _iso(user.totp_enabled_at),
        "linked_accounts": [
            {
                "provider": identity.provider.value,
                "account_id": identity.subject,
                "email": identity.email,
                "linked_at": _iso(identity.created_at),
                "last_used_at": _iso(identity.last_used_at),
            }
            for identity in identities
        ],
        "sessions": [
            {"started_at": _iso(start), "last_renewed_at": _iso(renewed), "browser": browser}
            for start, renewed, browser in sessions
        ],
    }


def _parts(
    db: Session, vault: PatientVault, reviews: ReviewVault, user: User, scan: Scan
) -> _ScanParts:
    analysis = scan_service.latest_analysis(db, scan)
    done = scan.status is ScanStatus.DONE
    report = report_service.report_of(db, analysis)
    images = scan_service.has_file(scan, FileKind.IMAGE)
    patient, unreadable = None, False
    try:
        patient = details_to_show(db, vault, user, scan.id, "export")
    except DecryptionError:
        logger.error("export: the patient details of scan %s failed their check", scan.id)
        unreadable = True
    review, edits, review_unreadable = NO_REVIEW, None, False
    if report is not None:
        try:
            review = read_review(db, reviews, user, report_id=report.id, scan_id=scan.id)
            edits = review_for_export(db, reviews, user, report.id)
        except DecryptionError:
            logger.error("export: the edits of the report about scan %s failed", scan.id)
            review_unreadable = True
    return _ScanParts(
        scan=scan,
        analysis=analysis,
        image=scan_service.find_file(db, scan, FileKind.IMAGE) if images else None,
        image_t2=scan_service.find_file(db, scan, FileKind.IMAGE, MriSequence.T2)
        if images and scan.study_3d
        else None,
        mask=scan_service.mask_of(db, scan, analysis) if done else None,
        canonical=scan_service.find_file(db, scan, FileKind.CANONICAL) if images else None,
        report=report,
        report_file=report_service.file_of(db, report) if report else None,
        patient=patient,
        patient_unreadable=unreadable,
        review=review,
        review_rows=edits,
        review_unreadable=review_unreadable,
    )


def orientation_of(scan: Scan) -> dict[str, object] | None:
    """What the exported image and outline may be trusted to say about sides. The stored files say
    "not known" themselves (codes 0), except those stored before D122; this covers them too."""
    if scan.status is not ScanStatus.DONE:
        return None
    if is_2d_format(scan.upload_format):
        return {"known": False, "note": ORIENTATION_PICTURE}
    if scan.orientation_missing:
        return {"known": False, "note": ORIENTATION_ASSUMED}
    return {"known": True, "note": ORIENTATION_RECORDED}


def _result(shown: ScanOut, parts: _ScanParts, files: list[str], left_out: list[str]) -> bytes:
    image = parts.image
    return _json(
        {
            **shown.model_dump(mode="json"),
            "orientation": orientation_of(parts.scan),
            "mri_sequence": {
                "label": image.sequence.value,
                "known": parts.scan.study_3d,  # labelled by the user at upload (D177)
                "note": STUDY_SEQUENCE_NOTE if parts.scan.study_3d else SEQUENCE_NOTE,
            }
            if image and image.sequence
            else None,
            # Everything the models stored with the result: settings, device, times, raw numbers.
            # The page leaves these out (owner's rule, D179).
            "technical_details": parts.analysis.model_details if parts.analysis else None,
            # The same for the report: step times, checksums, processor (D221).
            "report_technical_details": parts.report.processing if parts.report else None,
            "files": files,
            "files_that_could_not_be_read": left_out,
        }
    )


class _Zip:
    def __init__(self, store: FileStore, now: datetime) -> None:
        self._store = store
        self._time = (now.year, now.month, now.day, now.hour, now.minute, now.second)
        self._outbox = _Outbox()
        self._zip = zipfile.ZipFile(self._outbox, "w")

    def _entry(self, name: str, *, size: int, compress: bool) -> zipfile.ZipInfo:
        info = zipfile.ZipInfo(name, self._time)
        info.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
        info.external_attr = 0o600 << 16  # readable by the user only, where unpacking honours it
        info.file_size = size  # lets zipfile choose the large-file format where it is needed
        return info

    def add(self, name: str, content: bytes) -> bytes:
        self._zip.writestr(self._entry(name, size=len(content), compress=True), content)
        return self._outbox.take()

    def add_stored(self, name: str, stored: StoredFile) -> Iterator[bytes]:
        """An image or outline. They are compressed already."""
        entry = self._entry(name, size=stored.plaintext_bytes, compress=False)
        with self._zip.open(entry, "w") as out:
            for chunk in self._store.read_chunks(stored):
                out.write(chunk)
                yield self._outbox.take()
        yield self._outbox.take()

    def finish(self) -> bytes:
        self._zip.close()
        return self._outbox.take()


def _is_intact(store: FileStore, stored: StoredFile) -> bool:
    try:
        for _ in store.read_chunks(stored):
            pass
    except (DecryptionError, OSError):
        logger.error("export: stored file %s is missing or failed its check", stored.id)
        return False
    return True


def _scan_folder(out: _Zip, store: FileStore, parts: _ScanParts) -> Iterator[bytes]:
    scan = parts.scan
    folder = f"scans/{scan.created_at:%Y-%m-%d}_{scan.id}/"
    files: list[str] = []
    left_out: list[str] = []
    image_name = "image.png" if is_2d_format(scan.upload_format) else "image.nii.gz"
    for name, stored in (
        (image_name, parts.image),
        ("image_t2.nii.gz", parts.image_t2),
        ("outline.nii.gz", parts.mask),
        ("image_as_analysed.png", parts.canonical),
    ):
        if stored is None:
            continue
        if _is_intact(store, stored):
            yield from out.add_stored(folder + name, stored)
            files.append(name)
        else:
            left_out.append(name)

    if parts.patient is not None:
        content_of_form = {"note": PATIENT_NOTE, **parts.patient.model_dump(mode="json")}
        yield out.add(folder + "patient_details.json", _json(content_of_form))
        files.append("patient_details.json")
    elif parts.patient_unreadable:
        left_out.append("patient_details.json")

    report = parts.report
    if parts.analysis and report and report.status is ReportStatus.DONE:
        try:
            content = report_service.read_content(store, parts.report_file)
            if parts.review_unreadable:  # never the AI's text as if nobody had changed it
                raise ValueError("the edits of this report could not be read")
            opened = report_service.OpenedReport(
                scan,
                parts.analysis,
                report,
                content,
                parts.patient,
                parts.patient_unreadable,
                parts.review,
            )
            shown = report_out(opened)
            picture = draw(
                store,
                scan,
                parts.analysis,
                image=parts.image,
                mask=parts.mask,
                seen=parts.canonical,
            )
            pdf = render_pdf(shown, scan_id=scan.id, picture=picture)
        except (DecryptionError, FileTooLargeError, OSError, ValueError):
            logger.error("export: the report about scan %s could not be read", scan.id)
            left_out += ["report.json", "report.pdf"]
        else:
            yield out.add(folder + "report.json", _json(shown.model_dump(mode="json")))
            yield out.add(folder + "report.pdf", pdf)
            files += ["report.json", "report.pdf"]
            if content.raw_draft is not None:
                yield out.add(folder + "report_draft.json", _draft(content))
                files.append("report_draft.json")
            if parts.review_rows is not None:
                yield out.add(folder + "report_review.json", _json(parts.review_rows))
                files.append("report_review.json")

    result = _result(scan_out(scan, parts.analysis, report), parts, files, left_out)
    yield out.add(folder + "result.json", result)


def export_own_data(
    db: Session,
    store: FileStore,
    vault: PatientVault,
    reviews: ReviewVault,
    photos: PhotoVault,
    limiter: RateLimiter,
    *,
    user: User,
) -> Iterator[bytes]:
    """The caller confirmed the owner. Checks, reads the database and writes the audit entry now;
    the returned iterator then only needs the stored files, so a long download holds no database
    connection or lock."""
    permissions.require(user, Action.EXPORT_DATA)
    limiter.hit(EXPORTS_PER_USER, str(user.id))
    account = _account(db, user)
    security_log = own_security_log(db, user.id)
    photo = None
    try:
        photo = read_photo(db, photos, user)
    except DecryptionError:
        logger.error("export: a profile photo failed its check")
        account["photo_could_not_be_read"] = True
    scans = db.scalars(
        select(Scan).where(Scan.owner_id == user.id).order_by(Scan.created_at, Scan.id)
    ).all()
    everything = [_parts(db, vault, reviews, user, scan) for scan in scans]
    record_event(
        db,
        AuditEvent.DATA_EXPORTED,
        actor_user_id=user.id,
        details={"scans": len(everything)},
    )
    db.commit()

    def content() -> Iterator[bytes]:
        now = utcnow()
        out = _Zip(store, now)
        yield out.add("README.txt", README.encode("utf-8"))
        yield out.add("account.json", _json({"exported_at": _iso(now), **account}))
        yield out.add("security-log.json", _json(security_log))
        if photo is not None:
            yield out.add("photo.jpg", photo)
        for parts in everything:
            yield from _scan_folder(out, store, parts)
        yield out.finish()

    return content()
