"""Editing and approving one's own report (D212 to D215).

An edited sentence is checked at once with the same checker and settings as a new report, in the
web process: the worker may be busy with another report for minutes. What it reads there is the
outline this app stored itself, never an upload. A sentence that contradicts the outline, or names
another tumor type than the result, is saved only after the clinician confirmed the warning; the
warning is stored with the edit.
"""

import threading
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import permissions
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter
from app.core.time import utcnow
from app.inference.contract import FactsCard, TumorLabel
from app.models import (
    Analysis,
    ReportApprovalRecord,
    ReportApprovalWarningRecord,
    ReportEditRecord,
    ReportRecord,
    Scan,
    User,
)
from app.reports.contract import SentenceCheck, SentenceStatus
from app.reports.interfaces import MaskFile
from app.reports.layout import CLOSING_SENTENCES
from app.reports.mask_source import mask_file
from app.reports.registry import CHECKERS, DEFAULT_CHECKER
from app.reports.review import (
    CURRENT_WORDING,
    CurrentSentence,
    EditText,
    Review,
    Section,
    WarningChoice,
    current_sentences,
)
from app.reports.type_words import NAMES, edit_says, type_warning
from app.reports.wording import shown_check
from app.schemas.scans import checks_disagree, runner_up, stored_card, whole_percent
from app.services.audit import AuditEvent, record_event
from app.services.patient_details import PatientVault, identifies_patient
from app.services.reports import (
    ReportNotFoundError,
    ReportNotReadyError,
    file_of,
    read_content,
    report_of,
)
from app.services.review_store import (
    ApprovalText,
    ApprovalWarningText,
    ReviewVault,
    active_approval,
    end_approval,
    read_review,
)
from app.services.scans import ScanNotFoundError, get_own_scan, latest_analysis
from app.services.storage import FileStore

EDITS_PER_USER = Limit("report-edit-user", 300, 60 * 60)
APPROVALS_PER_USER = Limit("report-approve-user", 60, 60 * 60)

_CHECKER = CHECKERS[DEFAULT_CHECKER]()
# One outline at a time is unpacked and measured in the web process: a 3D one needs much memory.
_MEASURING = threading.Lock()


class SentenceNotFoundError(Exception):
    """No such sentence in the report, or one of the app's own closing lines."""


class ReportChangedError(Exception):
    """The report is no longer what the page showed: edited, or its patient details changed."""


class PatientNotIdentifiedError(Exception):
    """The patient's name or ID is missing, so the report cannot be approved (D224)."""


class NothingChangedError(Exception):
    """The new sentence is the old one."""


class LastSentenceError(Exception):
    """Findings and impression each keep at least one sentence."""


class NotASentenceError(Exception):
    """The text cannot be read for claims (an impossible number)."""


@dataclass(frozen=True)
class EditOutcome:
    saved: bool
    warnings: list[str]
    check: SentenceCheck | None  # None: removed


@dataclass(frozen=True)
class _Opened:
    scan: Scan
    analysis: Analysis
    record: ReportRecord
    review: Review
    sentences: list[CurrentSentence]


def _open(
    db: Session, store: FileStore, vault: ReviewVault, user: User, scan_id: uuid.UUID
) -> _Opened:
    scan = get_own_scan(db, user, scan_id, Action.REVIEW_REPORT)
    analysis = latest_analysis(db, scan)
    record = report_of(db, analysis)
    if analysis is None or record is None:
        raise ReportNotFoundError
    if record.file_id is None:
        raise ReportNotReadyError
    content = read_content(store, file_of(db, record))
    review = read_review(db, vault, user, report_id=record.id, scan_id=scan.id)
    return _Opened(scan, analysis, record, review, current_sentences(content, review.edits))


def _check(text: str, facts: FactsCard, mask: MaskFile | None) -> SentenceCheck:
    with _MEASURING:
        try:
            return _CHECKER.check_sentences([text], facts, mask)[0]
        except ValueError as exc:
            raise NotASentenceError from exc


def _accepted_types(facts: FactsCard, analysis: Analysis) -> frozenset[TumorLabel]:
    """The type of the result; for an uncertain one also the runner-up (D214)."""
    if facts.tumor_type is None:
        return frozenset()
    label = facts.tumor_type.label
    accepted = {label} - {TumorLabel.CANNOT_DETERMINE}
    second = runner_up(analysis) if facts.tumor_type.uncertain and accepted else None
    if second is not None:
        accepted.add(second.label)
    return frozenset(accepted)


def _type_warning(text: str, facts: FactsCard, analysis: Analysis) -> str | None:
    if facts.tumor_type is None:
        return None
    # When the checks disagree no type is stated as the result (D191).
    result = "that the checks disagree" if checks_disagree(analysis) else ""
    return type_warning(
        text,
        accepted=_accepted_types(facts, analysis),
        result=facts.tumor_type.label,
        result_text=result,
    )


def _found(facts: FactsCard, analysis: Analysis) -> str:
    """What the analysis found, for the question before approving. No percentage when the two checks
    disagree (D191) or when there is none."""
    kind = facts.tumor_type
    if checks_disagree(analysis):
        return "the two checks of the analysis disagree"
    if kind is None or kind.label is TumorLabel.CANNOT_DETERMINE:
        return "the analysis could not determine a type"
    details = [f"{whole_percent(kind.confidence)}%"] if kind.confidence is not None else []
    details += ["uncertain"] if kind.uncertain else []
    return f"the analysis found {NAMES[kind.label]}" + (
        f" ({', '.join(details)})" if details else ""
    )


def _approval_warnings(opened: _Opened) -> tuple[list[str], list[str]]:
    """(kinds, warnings) of the clinician's own sentences that contradict the analysis on whether
    there is a tumor or on its type (D247). The AI's sentences are checked when they are written."""
    facts = stored_card(opened.analysis.facts)
    if facts is None:
        raise ReportNotReadyError
    if facts.tumor_type is None:
        return [], []
    accepted, found = _accepted_types(facts, opened.analysis), _found(facts, opened.analysis)
    said = [
        edit_says(s.text, accepted=accepted, result=facts.tumor_type.label)
        for s in opened.sentences
        if s.changed and s.text is not None
    ]
    kinds: list[str] = sorted({one[0] for one in said if one})
    return kinds, list(dict.fromkeys(f"{one[1]}; {found}." for one in said if one))


def _lock(db: Session, user: User, opened: _Opened, vault: ReviewVault, version: str) -> None:
    """Two changes at once wait for each other here, in the lock order of the whole app (report,
    then scan). The second one then finds that the report changed."""
    report_id, scan_id = opened.record.id, opened.scan.id
    found = db.scalar(select(ReportRecord.id).where(ReportRecord.id == report_id).with_for_update())
    scan = db.scalar(
        select(Scan.id).where(Scan.id == scan_id, Scan.owner_id == user.id).with_for_update()
    )
    if found is None or scan is None:  # deleted meanwhile
        raise ScanNotFoundError
    db.expire_all()
    if read_review(db, vault, user, report_id=report_id, scan_id=scan_id).version != version:
        raise ReportChangedError


def save_edit(
    db: Session,
    store: FileStore,
    vault: ReviewVault,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    section: Section,
    index: int,
    text: str | None,
    version: str,
    confirmed: bool,
) -> EditOutcome:
    """`text` None removes the sentence. With a warning and not `confirmed`, nothing is saved."""
    permissions.require(user, Action.REVIEW_REPORT)
    limiter.hit(EDITS_PER_USER, str(user.id))
    opened = _open(db, store, vault, user, scan_id)
    if opened.review.version != version:
        raise ReportChangedError
    shown = [s for s in opened.sentences if s.original not in CLOSING_SENTENCES]
    sentence = next((s for s in shown if (s.section, s.index) == (section, index)), None)
    if sentence is None:
        raise SentenceNotFoundError
    if sentence.text == text:
        raise NothingChangedError

    check: SentenceCheck | None = None
    contradiction: str | None = None
    other_type: str | None = None
    if text is None:
        if not any(s.text for s in shown if s.section == section and s is not sentence):
            raise LastSentenceError
    else:
        facts = stored_card(opened.analysis.facts)
        if facts is None:
            raise ReportNotReadyError
        check = _check(text, facts, mask_file(db, store, opened.scan, opened.analysis))
        if check.status is SentenceStatus.CONTRADICTED:
            contradiction = (
                "This sentence does not match the measured tumor: "
                f"{shown_check(text, check).reason}"
            )
        other_type = _type_warning(text, facts, opened.analysis)
    warnings = [w for w in (contradiction, other_type) if w]
    if warnings and not confirmed:
        db.rollback()
        return EditOutcome(False, warnings, check)

    _lock(db, user, opened, vault, version)
    edit_id, number = uuid.uuid4(), len(opened.review.edits) + 1
    wrapped, sealed = vault.seal(
        edit_id, EditText(old=sentence.text, new=text, check=check, warnings=warnings)
    )
    db.add(
        ReportEditRecord(
            id=edit_id,
            report_id=opened.record.id,
            owner_id=user.id,
            number=number,
            section=section,
            sentence_index=index,
            status_before=sentence.check.status.value if sentence.check else None,
            status_after=check.status.value if check else None,
            warned_contradiction=contradiction is not None,
            warned_type=other_type is not None,
            wrapped_key=wrapped,
            sealed=sealed,
        )
    )
    db.flush()
    ids = {"scan_id": str(scan_id), "report_id": str(opened.record.id)}
    record_event(
        db,
        AuditEvent.REPORT_EDITED,
        actor_user_id=user.id,
        details={**ids, "edits": number, "warnings": len(warnings)},
    )
    end_approval(db, user, scan_id=scan_id, report_id=opened.record.id, because="edit")
    db.commit()
    return EditOutcome(True, warnings, check)


def _pending_warning(
    db: Session, user: User, report_id: uuid.UUID, version: str
) -> ReportApprovalWarningRecord | None:
    """The warning about this very text that has no answer yet."""
    return db.scalar(
        select(ReportApprovalWarningRecord)
        .where(
            ReportApprovalWarningRecord.report_id == report_id,
            ReportApprovalWarningRecord.owner_id == user.id,
            ReportApprovalWarningRecord.report_version == version,
            ReportApprovalWarningRecord.choice.is_(None),
        )
        .order_by(ReportApprovalWarningRecord.shown_at.desc())
        .limit(1)
    )


def _show_warning(
    db: Session,
    vault: ReviewVault,
    user: User,
    opened: _Opened,
    version: str,
    kinds: list[str],
    texts: list[str],
) -> ReportApprovalWarningRecord:
    row_id = uuid.uuid4()
    wrapped, sealed = vault.seal(row_id, ApprovalWarningText(texts=texts))
    record = ReportApprovalWarningRecord(
        id=row_id,
        report_id=opened.record.id,
        owner_id=user.id,
        report_version=version,
        kinds=",".join(kinds),
        wrapped_key=wrapped,
        sealed=sealed,
    )
    db.add(record)
    db.flush()
    return record


def _audit_warning(
    db: Session, user: User, scan_id: uuid.UUID, record: ReportApprovalWarningRecord
) -> None:
    record_event(
        db,
        AuditEvent.REPORT_APPROVAL_WARNING,
        actor_user_id=user.id,
        details={
            "scan_id": str(scan_id),
            "report_id": str(record.report_id),
            "kinds": record.kinds,
            "choice": record.choice or "shown",
        },
    )


def _answer_warning(
    db: Session,
    user: User,
    scan_id: uuid.UUID,
    record: ReportApprovalWarningRecord,
    choice: WarningChoice,
) -> None:
    record.choice, record.answered_at = choice, utcnow()
    db.flush()
    _audit_warning(db, user, scan_id, record)


def go_back(
    db: Session,
    store: FileStore,
    vault: ReviewVault,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    version: str,
) -> None:
    """The clinician read the warning and did not approve. Without an open one nothing happens."""
    permissions.require(user, Action.REVIEW_REPORT)
    limiter.hit(APPROVALS_PER_USER, str(user.id))
    opened = _open(db, store, vault, user, scan_id)
    _lock(db, user, opened, vault, version)
    record = _pending_warning(db, user, opened.record.id, version)
    if record is not None:
        _answer_warning(db, user, scan_id, record, "went_back")
    db.commit()


def approve(
    db: Session,
    store: FileStore,
    vault: ReviewVault,
    patients: PatientVault,
    limiter: RateLimiter,
    *,
    user: User,
    scan_id: uuid.UUID,
    name: str,
    version: str,
    confirmed: bool = False,
) -> list[str]:
    """Approves exactly what the page showed (`version`). Approving again changes nothing. The
    patient's name and ID must be there; the lock on the scan keeps them from being removed
    meanwhile (D224). When an edit contradicts the analysis on the tumor and that is not
    `confirmed`, nothing is approved and the warnings come back (D247); empty: it is approved."""
    permissions.require(user, Action.REVIEW_REPORT)
    limiter.hit(APPROVALS_PER_USER, str(user.id))
    opened = _open(db, store, vault, user, scan_id)
    _lock(db, user, opened, vault, version)
    if active_approval(db, user, opened.record.id) is not None:
        db.rollback()
        return []
    if not identifies_patient(db, patients, user, scan_id):
        db.rollback()
        raise PatientNotIdentifiedError
    kinds, warnings = _approval_warnings(opened)
    if warnings:
        shown = _pending_warning(db, user, opened.record.id, version)
        if shown is None:
            shown = _show_warning(db, vault, user, opened, version, kinds, warnings)
            _audit_warning(db, user, scan_id, shown)
        if not confirmed:
            db.commit()
            return warnings
        _answer_warning(db, user, scan_id, shown, "approved")
    approval_id, edits = uuid.uuid4(), len(opened.review.edits)
    wrapped, sealed = vault.seal(approval_id, ApprovalText(name=name, wording=CURRENT_WORDING))
    db.add(
        ReportApprovalRecord(
            id=approval_id,
            report_id=opened.record.id,
            owner_id=user.id,
            edits=edits,
            wrapped_key=wrapped,
            sealed=sealed,
        )
    )
    db.flush()
    ids = {"scan_id": str(scan_id), "report_id": str(opened.record.id)}
    record_event(
        db,
        AuditEvent.REPORT_APPROVED,
        actor_user_id=user.id,
        details={**ids, "edits": edits},
    )
    db.commit()
    return []


def review_counts(db: Session) -> dict[str, int]:
    """For the thesis: numbers over all accounts, without opening any text. Reports with the
    deliberate mistake of the test writer are left out (D109)."""
    real = ReportRecord.test_fault.is_(False)
    edits = select(ReportEditRecord).join(ReportRecord).where(real).subquery()
    places = select(edits.c.report_id, edits.c.section, edits.c.sentence_index).distinct()
    approved = (
        select(func.count(ReportApprovalRecord.report_id.distinct())).join(ReportRecord).where(real)
    )

    def count(*conditions: object) -> int:
        query = select(func.count()).select_from(edits)
        for condition in conditions:
            query = query.where(condition)  # type: ignore[arg-type]
        return db.scalar(query) or 0

    warned = select(ReportApprovalWarningRecord).join(ReportRecord).where(real).subquery()

    def answers(choice: str) -> int:
        query = select(func.count()).select_from(warned).where(warned.c.choice == choice)
        return db.scalar(query) or 0

    contradiction, other_type = edits.c.warned_contradiction, edits.c.warned_type
    return {
        "reports edited": db.scalar(select(func.count(edits.c.report_id.distinct()))) or 0,
        "sentences changed": db.scalar(select(func.count()).select_from(places.subquery())) or 0,
        "edits": count(),
        "edits that removed a sentence": count(edits.c.status_after.is_(None)),
        "edits saved after a warning": count(contradiction | other_type),
        "  does not match the measured tumor": count(contradiction),
        "  names another tumor type": count(other_type),
        "warnings before approving, then approved": answers("approved"),
        "warnings before approving, then went back": answers("went_back"),
        "reports approved now": db.scalar(approved.where(ReportApprovalRecord.removed_at.is_(None)))
        or 0,
    }
