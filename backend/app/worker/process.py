"""Processing one queued scan.

1. Claim it: queued -> processing, in one UPDATE, so two workers never take the same scan.
2. Decrypt the quarantine file into memory (never to disk) and hand it to the sandboxed child,
   which cleans it and runs the analyzer on the clean pixels. A 3D study (D177) has two quarantine
   files, T1C and T2, which go to the child together; it checks they belong together (one file,
   the T1C, when the user started the study without a T2, D181). A 2D image
   comes back as an 8-bit picture instead, which the worker's inference process analyses with the
   real 2D models (D152). A study for the real 3D models comes back as clean voxels, which the
   worker's 3D inference process analyses (D178): segmentation, classifier, side and regions. The
   page follows the steps (`scans.progress_step`: checking_files, segmenting, classifying,
   measuring).
   Before that, an upload of a study that is a zip is looked through for its series (D227). With
   several, the scan stops here and waits for the user's choice (status choosing_series); the choice
   queues it again.
3. Build the facts card from the analyzer's finding (app/inference/contract.py: the uncertain
   threshold, 2D, missing orientation, "no tumor" and "not a brain MRI" rules). A finding that
   breaks the contract fails the scan before anything is stored.
4. Store the clean image encrypted (kind "image"; a study: the T1C and the T2, each labelled) and
   the facts card, with the models' details.
   Not a brain MRI: the scan is rejected, the image is kept so the user can look at it (D156).
   A skull-stripped 2D image: rejected too, with its image but without any card (D188).
   With ROBUST_2D_PREPROCESS=on also a 2D image as the models saw it (kind "canonical", D258).
   Otherwise the mask too (kind "mask"), when there is one, and for a 3D study the surfaces of the
   3D view made from it (kind "mesh", D217). Those can be missing: they never fail a scan.
5. Delete the quarantine files and their keys, and record the result, in the same transaction.

The scan row is locked when the result is written, and the result is dropped if the scan is no
longer "processing" (for example the sweep gave up on it meanwhile).
"""

import io
import logging
import secrets
import time
import uuid
from collections.abc import Callable

import numpy as np
from PIL import Image
from pydantic import JsonValue
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.crypto import DecryptionError
from app.core.memory import FreeMemory, free_memory
from app.core.processing import Stopwatch, combined_sha256, times_text
from app.core.time import utcnow
from app.inference.contract import (
    DEFAULT_UNCERTAIN_THRESHOLD,
    InvalidFindingError,
    TumorLabel,
    build_facts_card,
)
from app.inference.real2d.slices import mask_on_image
from app.inference.registry import DEFAULT_ANALYZER, REAL_3D_ANALYZER
from app.models import (
    Analysis,
    FileKind,
    InputType,
    MriSequence,
    Scan,
    ScanStatus,
    StoredFile,
    T2State,
    UploadFormat,
)
from app.services.audit import AuditEvent, DetailValue, record_event
from app.services.mesh import store_mesh
from app.services.series import OfferedSeries, SeriesList, SettledFile, is_preview
from app.services.storage import FileStore, FileTooLargeError
from app.services.uploads import MAX_3D_BYTES, limit_for
from app.worker import limits
from app.worker.errors import ErrorCode
from app.worker.inference_client import (
    InferenceError,
    StudyVolumes,
    ThreeDAnalysis,
    ThreeDResult,
    TwoDAnalysis,
    TwoDResult,
)
from app.worker.parsing.clean import ImageFormat, image_format_for
from app.worker.parsing.volume import nifti_gz
from app.worker.protocol import ChildReport, ProtocolError, SeriesInfo, decode, pack_inputs
from app.worker.sandbox import Outcome, SandboxResult, run_sandboxed

logger = logging.getLogger(__name__)

CHILD_MODULE = "app.worker.child"
NO_T2 = "none"  # app.worker.child NO_T2: the study has no T2
LOCATION_NO_T2 = "no_t2"  # app.schemas.scans LOCATION_NOTES: why there is no side or region
STUDY_SEQUENCES = (MriSequence.T1C, MriSequence.T2)  # the files of a 3D study, in this order
CHECKING_FILES = "checking_files"  # the first step the page shows (then the 3D process's steps)
MASK_LABELS = frozenset({0, 1, 2})  # the real 3D mask: 1 tumor core, 2 edema (D145, D178)

Sandbox = Callable[..., SandboxResult]


def quarantine_files(db: Session, scan_id: uuid.UUID) -> list[StoredFile]:
    """A single upload has one; a 3D study one per sequence (D177)."""
    return list(
        db.scalars(
            select(StoredFile).where(
                StoredFile.scan_id == scan_id, StoredFile.kind == FileKind.QUARANTINE
            )
        )
    )


def quarantine_of(db: Session, scan_id: uuid.UUID) -> StoredFile | None:
    """The quarantine file of a single upload."""
    files = quarantine_files(db, scan_id)
    return files[0] if len(files) == 1 else None


def raw_files(db: Session, scan_id: uuid.UUID) -> list[StoredFile]:
    """Everything that goes when a scan is finished: the uploads, and the list of their series."""
    raw = (FileKind.QUARANTINE, FileKind.SERIES_LIST)
    return list(
        db.scalars(
            select(StoredFile).where(StoredFile.scan_id == scan_id, StoredFile.kind.in_(raw))
        )
    )


def finish(
    db: Session,
    store: FileStore,
    scan: Scan,
    status: ScanStatus,
    error: ErrorCode | None = None,
    technical: dict[str, DetailValue] | None = None,
) -> None:
    """Final state for a scan: delete its quarantine files and keys, record, commit."""
    for raw in raw_files(db, scan.id):
        store.delete(db, raw)
    scan.status = status
    scan.error_code = error.value if error else None
    scan.progress_step = None
    scan.finished_at = utcnow()
    record_event(
        db,
        AuditEvent.SCAN_FINISHED,
        actor_user_id=scan.owner_id,
        details={
            "scan_id": str(scan.id),
            "status": status.value,
            "error_code": error.value if error else None,
            **(technical or {}),
        },
    )
    db.commit()
    logger.info("scan %s finished: %s %s", scan.id, status.value, error.value if error else "")


def _fail(
    db: Session,
    store: FileStore,
    scan: Scan,
    error: ErrorCode,
    technical: dict[str, DetailValue] | None = None,
) -> None:
    status = ScanStatus.REJECTED if error.is_rejection else ScanStatus.FAILED
    finish(db, store, scan, status, error, technical)


def _technical(model_name: str, details: dict[str, JsonValue] | None) -> dict[str, DetailValue]:
    """Which models made a result and how they ran, for the audit log: the page does not show it
    (owner's rule, D179). Everything else is in analyses.model_details."""
    out: dict[str, DetailValue] = {"analyzer": model_name}
    files = (details or {}).get("files")
    if isinstance(files, list):
        names = [f"{f.get('model')} v{f.get('version')}" for f in files if isinstance(f, dict)]
        out["models"] = ", ".join(dict.fromkeys(names))
    processing = (details or {}).get("processing")
    if isinstance(processing, dict) and isinstance(processing.get("device"), str):
        out["device"] = str(processing["device"])
    segmentation = (details or {}).get("segmentation")
    if isinstance(segmentation, dict):
        for name in ("setting", "device", "note"):
            value = segmentation.get(name)
            if isinstance(value, str):
                out[name] = value
    out |= _scores_2d(details or {})
    if (checksum := combined_sha256(files)) is not None:
        out["models_sha256"] = checksum
    if isinstance(processing, dict) and (times := times_text(processing.get("steps"))):
        out["times"] = times
    return out


def _with_times(
    details: dict[str, JsonValue] | None, before: Stopwatch, after: Stopwatch
) -> dict[str, JsonValue] | None:
    """The models' details with the worker's own steps round theirs (D221). A result without
    details, from a stand-in, stays without."""
    if details is None:
        return None
    found = details.get("processing")
    processing = found if isinstance(found, dict) else {}
    steps = processing.get("steps")
    middle = steps if isinstance(steps, list) else []
    return {
        **details,
        "processing": {**processing, "steps": [*before.steps, *middle, *after.steps]},
    }


def _scores_2d(details: dict[str, JsonValue]) -> dict[str, DetailValue]:
    """The 2D models' scores, for the audit log only (owner's rule: never on the page). As text,
    because the log's hashes allow no floating-point numbers."""

    def number(part: str, name: str) -> str | None:
        section = details.get(part)
        value = section.get(name) if isinstance(section, dict) else None
        return f"{value:.5f}" if isinstance(value, float) else None

    def top_type(part: str) -> str | None:
        section = details.get(part)
        found = section.get("probabilities") if isinstance(section, dict) else None
        if not isinstance(found, dict):
            return None
        types = {k: v for k, v in found.items() if k != "no_tumor" and isinstance(v, float)}
        if not types:
            return None
        best = max(types, key=types.__getitem__)
        return f"{best} {types[best]:.5f}"

    if "skull_check" not in details:
        return {}
    scores = {
        "gate_score": number("gate", "probability"),
        "black_background": number("skull_check", "black_background"),
        "edge_ratio": number("skull_check", "edge_ratio"),
        "dark_ring": number("skull_check", "dark_ring"),
        "cls4_tumor_probability": number("presence", "tumor_probability"),
        "cls4_type_guess": top_type("presence"),
        "outline_percent": number("outline", "area_percent"),
        "type": top_type("classifier"),
    }
    return {name: value for name, value in scores.items() if value is not None}


def claim(db: Session, scan_id: uuid.UUID) -> bool:
    claimed = db.execute(
        update(Scan)
        .where(Scan.id == scan_id, Scan.status == ScanStatus.QUEUED)
        .values(status=ScanStatus.PROCESSING, progress_step=CHECKING_FILES, updated_at=utcnow())
        .returning(Scan.id)
    ).first()
    db.commit()
    return claimed is not None


def _locked_if_processing(db: Session, scan_id: uuid.UUID) -> Scan | None:
    db.expire_all()
    scan = db.scalar(select(Scan).where(Scan.id == scan_id).with_for_update())
    return scan if scan is not None and scan.status is ScanStatus.PROCESSING else None


def _set_step(db: Session, scan_id: uuid.UUID, step: str) -> None:
    """The step the page shows. Also marks the scan as alive for the stale-scan sweep."""
    db.execute(
        update(Scan)
        .where(Scan.id == scan_id, Scan.status == ScanStatus.PROCESSING)
        .values(progress_step=step, updated_at=utcnow())
    )
    db.commit()


def _still_processing(db: Session, scan_id: uuid.UUID) -> bool:
    """A quick look without a lock; the result is written under the lock later."""
    status = db.scalar(select(Scan.status).where(Scan.id == scan_id))
    db.rollback()
    return status is ScanStatus.PROCESSING


def _fail_if_processing(
    db: Session, store: FileStore, scan_id: uuid.UUID, error: ErrorCode
) -> None:
    """The raw file is missing, perhaps because the user has just deleted the scan. Then nothing
    is left to mark as failed."""
    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is gone or no longer processing", scan_id)
        return
    _fail(db, store, scan, error)


def _crash_code(scan_id: uuid.UUID, result: SandboxResult, free: FreeMemory) -> ErrorCode:
    """The reading process ended without a usable answer, and it cannot say why. With little memory
    left on the computer, that is the reason (D255): it may not even have been able to start."""
    logger.error(
        "scan %s: reading ended without an answer (%s, exit code %s); free memory %s MB",
        scan_id,
        result.outcome.value,
        result.exit_code,
        free.allocatable_mb,
    )
    crashed = result.outcome is Outcome.CRASHED
    if crashed and not free.allows(limits.READ_NEEDS_MB):
        return ErrorCode.NOT_ENOUGH_MEMORY
    return ErrorCode.WORKER_FAILED


def _log_child_error(scan_id: uuid.UUID, report: ChildReport) -> None:
    if report.error is not None:
        logger.error("scan %s: reading the file failed: %s", scan_id, report.error)


def process_scan(
    db: Session,
    store: FileStore,
    scan_id: uuid.UUID,
    *,
    uncertain_threshold: float = DEFAULT_UNCERTAIN_THRESHOLD,
    analyzer: str = DEFAULT_ANALYZER,
    two_d: TwoDAnalysis | None = None,
    three_d: ThreeDAnalysis | None = None,
    sandbox: Sandbox = run_sandboxed,
    make_room: Callable[[], None] | None = None,
    memory: Callable[[], FreeMemory] = free_memory,
) -> None:
    """`analyzer` is the one for 3D studies: REAL_3D_ANALYZER (the worker) has them analysed by
    `three_d`, the 3D inference process (D178); a stand-in such as the mock runs in the parsing
    child (tests). `two_d` analyses 2D images (D152). Without `two_d` every 2D scan, and
    without `three_d` every real 3D study, fails with `model_unavailable`: there is no fallback
    to a mock. `make_room` frees memory before a file is read (D255)."""
    if not claim(db, scan_id):
        return  # already taken by another worker, finished, or gone
    scan = db.get(Scan, scan_id)
    if scan is None:
        return
    if make_room is not None:
        make_room()
    if scan.study_3d:
        waiting = _look_for_series(db, store, scan, sandbox, memory)
        if isinstance(waiting, ErrorCode):
            _fail_if_processing(db, store, scan_id, waiting)
            return
        if waiting:
            return
    inputs = _child_inputs(db, store, scan)
    if isinstance(inputs, ErrorCode):
        _fail_if_processing(db, store, scan_id, inputs)
        return
    args, plaintext = inputs

    two_d_format = not scan.study_3d and image_format_for(scan.upload_format) is ImageFormat.PNG
    before, after = Stopwatch(), Stopwatch()
    started = time.perf_counter()
    result = sandbox(
        CHILD_MODULE,
        [*args, analyzer],
        plaintext,
        timeout_seconds=limits.TIMEOUT_2D_SECONDS if two_d_format else limits.TIMEOUT_3D_SECONDS,
        memory_bytes=limits.MEMORY_LIMIT_BYTES,
    )
    before.add("reading_files", time.perf_counter() - started)
    del plaintext
    db.rollback()  # end the read transaction; nothing is held while the child ran

    if not _still_processing(db, scan_id):  # deleted meanwhile, for example: no need for models
        logger.info("scan %s is no longer processing; result dropped", scan_id)
        return

    # Read the child's answer and, for a 2D image, have the picture analysed, before the scan row
    # is locked: no lock is held while the models run.
    decoded: tuple[ChildReport, dict[str, bytes]] | None = None
    two_d_result: TwoDResult | None = None
    two_d_error: ErrorCode | None = None
    three_d_result: ThreeDResult | None = None
    three_d_error: ErrorCode | None = None
    real_3d = analyzer == REAL_3D_ANALYZER
    if result.outcome is Outcome.FINISHED:
        try:
            decoded = decode(result.stdout)
        except ProtocolError:
            decoded = None
        # A picture without its image's shape is malformed: refused below, before any model runs.
        if (
            decoded is not None
            and decoded[0].ok
            and decoded[0].picture_shape
            and decoded[0].image_shape
        ):
            two_d_result, two_d_error = _analyze_2d(decoded[0], decoded[1], two_d)
        elif decoded is not None and decoded[0].ok and real_3d and scan.study_3d:
            three_d_result, three_d_error = _analyze_3d(
                decoded[0], decoded[1], three_d, lambda step: _set_step(db, scan_id, step)
            )

    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is no longer processing; result dropped", scan_id)
        return

    if result.outcome is Outcome.TIMEOUT:
        _fail(db, store, scan, ErrorCode.TIMEOUT)
        return
    if result.outcome is Outcome.CRASHED or decoded is None:
        _fail(db, store, scan, _crash_code(scan_id, result, memory()))
        return
    report, files = decoded
    started = time.perf_counter()

    if not report.ok:
        _log_child_error(scan_id, report)
        _fail(db, store, scan, report.error_code or ErrorCode.UNREADABLE)
        return
    image = files.get("image")
    image_t2 = files.get("image_t2")
    has_t2 = scan.study_3d and scan.study_t2 is not T2State.MISSING
    if (
        image is None
        or report.input_type is None
        or report.image_format is not image_format_for(scan.upload_format)
        # A 2D image always comes back as a picture for the real models, never analysed.
        or (report.input_type is InputType.IMAGE_2D) != (report.picture_shape is not None)
        or (report.picture_shape is None) != (report.image_shape is None)
        # A study comes back as a 3D volume, with its T2 and the match check unless it was started
        # without a T2 (D181); nothing else does,
        # and a single upload is never analysed as 3D (the child refuses it: needs_t2).
        or scan.study_3d != (report.input_type is InputType.VOLUME_3D)
        or has_t2 != (image_t2 is not None)
        or has_t2 != (report.study_match_checked is not None)
        or (report.t2_empty and not has_t2)
        # Voxels come exactly for a study with the real 3D models (checked in _analyze_3d).
        or (real_3d and scan.study_3d) != (report.volume_shape is not None)
    ):
        _fail(db, store, scan, ErrorCode.WORKER_FAILED)
        return

    mask = files.get("mask")
    details: dict[str, JsonValue] | None = None
    if report.volume_shape is not None:  # a study, analysed by the real 3D models
        if three_d_error is not None or three_d_result is None:
            _fail(db, store, scan, three_d_error or ErrorCode.ANALYSIS_FAILED)
            return
        finding, model_name, details = (
            three_d_result.finding,
            three_d_result.model_name,
            three_d_result.details,
        )
        fits, mask = _mask_3d(report, three_d_result)
        if not fits:
            logger.warning("scan %s: the 3D models' mask does not fit their finding", scan_id)
            _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
            return
    elif report.picture_shape is not None:  # a 2D image, analysed by the real 2D models
        if two_d_error is not None or two_d_result is None:
            _fail(db, store, scan, two_d_error or ErrorCode.ANALYSIS_FAILED)
            return
        if two_d_result.refusal is not None:
            _refuse_2d(db, store, scan, report, image, two_d_result, before)
            return
        if two_d_result.finding is None:
            _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
            return
        finding, model_name, details = (
            two_d_result.finding,
            two_d_result.model_name,
            two_d_result.details,
        )
        fits, mask = _mask_2d(report, two_d_result)
        if not fits:
            logger.warning("scan %s: the 2D outline does not fit the image or finding", scan_id)
            _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
            return
    else:
        if report.finding is None or report.model_name != analyzer:
            _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
            return
        finding, model_name = report.finding, analyzer
    mask_id = uuid.uuid4() if mask is not None else None
    t2_unusable = scan.study_3d and (not has_t2 or report.t2_empty)
    try:
        card = build_facts_card(
            report.input_type,
            finding,
            mask_id=mask_id,
            uncertain_threshold=uncertain_threshold,
            orientation_missing=report.orientation_missing,
            t2_unusable=t2_unusable,
        )
    except InvalidFindingError:
        logger.warning("scan %s: the analyzer's finding broke the facts card contract", scan_id)
        _fail(db, store, scan, ErrorCode.ANALYSIS_FAILED)
        return

    if details is not None and t2_unusable and card.tumor_present:
        # Not what the models measured: page, export and card must say the same (D184).
        details = {**details, "location": {"verified": False, "reason": LOCATION_NO_T2}}
    scan.input_type = report.input_type
    scan.burned_in_text_warning = report.burned_in_text
    scan.orientation_missing = report.orientation_missing
    scan.study_match_checked = report.study_match_checked
    if has_t2:
        scan.study_t2 = T2State.EMPTY if report.t2_empty else T2State.PRESENT
    analysis = Analysis(
        scan_id=scan.id,
        facts=card.model_dump(mode="json"),
        model_name=model_name,
        model_details=details,
    )
    db.add(analysis)

    def recorded() -> dict[str, DetailValue]:
        """Adds the times to the stored result; returns the line for the audit log."""
        analysis.model_details = _with_times(details, before, after)
        technical = _technical(model_name, analysis.model_details)
        if scan.study_t2 in (T2State.EMPTY, T2State.MISSING):
            technical["t2"] = scan.study_t2.value
        return technical

    # The clean image is kept also when the scan is not accepted, so the user can look at what
    # the gatekeeper could not confirm (owner's decision, D156). The card says nothing more.
    # A study's images carry the sequence the user declared; a single upload's the default (D94).
    sequence = MriSequence.T1C if scan.study_3d else None
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE, sequence=sequence
    ) as writer:
        writer.write(image)
    if image_t2 is not None:
        with store.create(
            db,
            owner_id=scan.owner_id,
            scan_id=scan.id,
            kind=FileKind.IMAGE,
            sequence=MriSequence.T2,
        ) as writer:
            writer.write(image_t2)
    if two_d_result is not None:
        _store_seen(db, store, scan, two_d_result)
    if not card.is_brain_mri:
        after.add("facts", time.perf_counter() - started)
        _fail(db, store, scan, ErrorCode.NOT_BRAIN_MRI, recorded())
        return
    if mask is not None:
        with store.create(
            db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.MASK, file_id=mask_id
        ) as writer:
            writer.write(mask)
    after.add("facts", time.perf_counter() - started)  # the card and the encrypted files
    if mask is not None and report.input_type is InputType.VOLUME_3D:
        with after.step("model_3d"):
            store_mesh(db, store, scan, mask, image)
    finish(db, store, scan, ScanStatus.DONE, technical=recorded())


def _refuse_2d(
    db: Session,
    store: FileStore,
    scan: Scan,
    report: ChildReport,
    image: bytes,
    result: TwoDResult,
    before: Stopwatch,
) -> None:
    """A 2D image the models must not judge (skull-stripped, D188): no card and no result, but the
    image is kept so the user can look at it; the scores go to the audit log."""
    scan.input_type = report.input_type
    scan.burned_in_text_warning = report.burned_in_text
    scan.orientation_missing = report.orientation_missing
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.IMAGE, sequence=None
    ) as writer:
        writer.write(image)
    _store_seen(db, store, scan, result)
    details = _with_times(result.details, before, Stopwatch())
    technical = _technical(result.model_name, details)
    _fail(db, store, scan, result.refusal or ErrorCode.ANALYSIS_FAILED, technical)


def _store_seen(db: Session, store: FileStore, scan: Scan, result: TwoDResult) -> None:
    """The picture as the models saw it, encrypted like the rest (ROBUST_2D_PREPROCESS=on, D258)."""
    if result.seen is None:
        return
    out = io.BytesIO()
    Image.fromarray(result.seen).save(out, "PNG")
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.CANONICAL
    ) as writer:
        writer.write(out.getvalue())


def _series_in(
    store: FileStore,
    stored: StoredFile,
    sandbox: Sandbox,
    key: str,
    memory: Callable[[], FreeMemory],
) -> tuple[tuple[SeriesInfo, ...], dict[str, bytes]] | ErrorCode:
    """What the sandboxed child found in one upload."""
    content = _read(store, stored, MAX_3D_BYTES)
    if content is None or stored.upload_format is None:
        return ErrorCode.WORKER_FAILED
    result = sandbox(
        CHILD_MODULE,
        ["series", stored.upload_format.value, key],
        content,
        timeout_seconds=limits.TIMEOUT_3D_SECONDS,
        memory_bytes=limits.MEMORY_LIMIT_BYTES,
    )
    if result.outcome is Outcome.TIMEOUT:
        return ErrorCode.TIMEOUT
    if result.outcome is Outcome.CRASHED:
        return _crash_code(stored.scan_id, result, memory())
    try:
        report, files = decode(result.stdout)
    except ProtocolError:
        return _crash_code(stored.scan_id, result, memory())
    if not report.ok:
        _log_child_error(stored.scan_id, report)
        return report.error_code or ErrorCode.UNREADABLE
    series = report.series or ()
    usable = {s.number for s in series if s.problem is None}
    wanted = {f"series_{n}" for n in usable} if len(series) > 1 else set()
    pictures = {name for name in files if name.startswith("preview_")}
    if (
        not series
        or [s.number for s in series] != list(range(1, len(series) + 1))
        or files.keys() - pictures != wanted
        or not pictures <= {f"preview_{n}" for n in usable}
        or not all(is_preview(files[name]) for name in pictures)
    ):
        return ErrorCode.WORKER_FAILED
    return series, files


def _look_for_series(
    db: Session,
    store: FileStore,
    scan: Scan,
    sandbox: Sandbox,
    memory: Callable[[], FreeMemory],
) -> bool | ErrorCode:
    """True when the user must choose: the scan then waits, with one raw file per usable series.
    False when each upload is one series, as after the choice."""
    scan_id = scan.id
    key = secrets.token_hex(32)  # one for the study: its files are compared (SeriesInfo)
    files = quarantine_files(db, scan_id)
    whole = len(files) == 1 and files[0].sequence is None
    if not whole and any(f.sequence is None for f in files):
        return ErrorCode.WORKER_FAILED
    found: dict[StoredFile, tuple[tuple[SeriesInfo, ...], dict[str, bytes]]] = {}
    for stored in files:
        if stored.upload_format is not UploadFormat.DICOM_ZIP:
            continue
        answer = _series_in(store, stored, sandbox, key, memory)
        if not _still_processing(db, scan_id):  # deleted meanwhile, for example
            return True
        _set_step(db, scan_id, CHECKING_FILES)
        if isinstance(answer, ErrorCode):
            return answer
        found[stored] = answer
    several = [f for f, (series, _) in found.items() if len(series) > 1]
    if not several:
        return ErrorCode.NO_USABLE_SERIES if whole else False

    offered: list[OfferedSeries] = []
    contents: dict[int, bytes] = {}
    settled: SettledFile | None = None
    for stored in files:
        if stored not in several:
            answer = found.get(stored) or _series_in(store, stored, sandbox, key, memory)
            if isinstance(answer, ErrorCode):
                return answer
            settled = SettledFile(series=answer[0][0])
            continue
        roles = STUDY_SEQUENCES if stored.sequence is None else (stored.sequence,)
        series, parts = found[stored]
        if sum(s.problem is None for s in series) < len(roles):
            return ErrorCode.NO_USABLE_SERIES
        for info in series:
            number = len(offered) + 1
            if info.problem is None:
                contents[number] = parts[f"series_{info.number}"]
            offered.append(
                OfferedSeries(
                    info=info.model_copy(update={"number": number}),
                    roles=roles,
                    preview=parts.get(f"preview_{info.number}"),
                )
            )
    return _offer(db, store, scan_id, several, contents, SeriesList(offered, settled))


def _offer(
    db: Session,
    store: FileStore,
    scan_id: uuid.UUID,
    uploads: list[StoredFile],
    contents: dict[int, bytes],
    listed: SeriesList,
) -> bool:
    """Swaps the uploads with several series for one raw file per series and the list."""
    scan = _locked_if_processing(db, scan_id)
    if scan is None:
        db.rollback()
        logger.info("scan %s is no longer processing; its series are dropped", scan_id)
        return True
    for number, content in contents.items():
        with store.create(
            db,
            owner_id=scan.owner_id,
            scan_id=scan.id,
            kind=FileKind.QUARANTINE,
            upload_format=UploadFormat.DICOM_ZIP,
            series_number=number,
        ) as writer:
            writer.write(content)
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=FileKind.SERIES_LIST
    ) as writer:
        writer.write(listed.to_json())
    replaced = [stored.id for stored in uploads]
    for stored in uploads:
        db.delete(stored)
    scan.status = ScanStatus.CHOOSING_SERIES
    scan.progress_step = None
    db.commit()
    store.remove_from_disk(replaced)
    logger.info("scan %s holds %d series; waiting for a choice", scan_id, len(listed.series))
    return True


def _child_inputs(db: Session, store: FileStore, scan: Scan) -> tuple[list[str], bytes] | ErrorCode:
    """The child's arguments (without the analyzer) and its stdin, or why there are none."""
    files = quarantine_files(db, scan.id)
    if not scan.study_3d:
        if len(files) != 1:
            return ErrorCode.EXPIRED
        upload_format = files[0].upload_format or scan.upload_format
        max_bytes, _ = limit_for(upload_format)
        plaintext = _read(store, files[0], max_bytes)
        if plaintext is None:
            return ErrorCode.WORKER_FAILED
        return [upload_format.value], plaintext

    by_sequence = {f.sequence: f for f in files}
    without_t2 = scan.study_t2 is T2State.MISSING
    wanted = STUDY_SEQUENCES[:1] if without_t2 else STUDY_SEQUENCES
    if len(files) != len(wanted) or set(by_sequence) != set(wanted):
        return ErrorCode.EXPIRED
    formats: list[UploadFormat] = []
    contents: list[bytes] = []
    for sequence in wanted:
        stored = by_sequence[sequence]
        if stored.upload_format is None:
            return ErrorCode.WORKER_FAILED  # every study file records its format
        content = _read(store, stored, MAX_3D_BYTES)
        if content is None:
            return ErrorCode.WORKER_FAILED
        formats.append(stored.upload_format)
        contents.append(content)
    plaintext = pack_inputs(contents)
    del contents
    names = [f.value for f in formats]
    if without_t2:
        names.append(NO_T2)
    return ["study", *names], plaintext


def _read(store: FileStore, stored: StoredFile, max_bytes: int) -> bytes | None:
    try:
        return store.read_all(stored, max_bytes=max_bytes)
    except (DecryptionError, FileTooLargeError, OSError):
        logger.warning(
            "scan %s: quarantine file missing or failed its integrity check", stored.scan_id
        )
        return None


def _analyze_2d(
    report: ChildReport, files: dict[str, bytes], two_d: TwoDAnalysis | None
) -> tuple[TwoDResult | None, ErrorCode | None]:
    """The 2D picture through the real models. A malformed picture fails like a broken child."""
    picture_bytes = files.get("picture")
    if report.picture_shape is None:  # checked by the caller already
        return None, ErrorCode.WORKER_FAILED
    rows, columns = report.picture_shape
    if (
        picture_bytes is None
        or len(picture_bytes) != rows * columns
        or report.input_type is not InputType.IMAGE_2D
        or report.finding is not None
        or "mask" in files
    ):
        return None, ErrorCode.WORKER_FAILED
    if two_d is None:
        logger.error("a 2D scan arrived but this worker has no 2D models")
        return None, ErrorCode.MODEL_UNAVAILABLE
    picture = np.frombuffer(picture_bytes, dtype=np.uint8).reshape(rows, columns)
    try:
        return two_d.analyze(picture), None
    except InferenceError as exc:
        return None, exc.code


def _analyze_3d(
    report: ChildReport,
    files: dict[str, bytes],
    three_d: ThreeDAnalysis | None,
    on_step: Callable[[str], None],
) -> tuple[ThreeDResult | None, ErrorCode | None]:
    """The clean study through the real 3D models (D178). A malformed answer from the child fails
    like a broken child."""
    shape, affine = report.volume_shape, report.affine
    t1c, t2 = files.get("t1c_voxels"), files.get("t2_voxels")
    if shape is None or affine is None or t1c is None or t2 is None:
        return None, ErrorCode.WORKER_FAILED
    voxels = shape[0] * shape[1] * shape[2]
    if (
        len(t1c) != voxels * 4
        or len(t2) != voxels * 4
        or voxels > limits.MAX_VOLUME_VOXELS
        or report.finding is not None
        or report.model_name is not None
        or "mask" in files
    ):
        return None, ErrorCode.WORKER_FAILED
    if three_d is None:
        logger.error("a 3D study arrived but this worker has no 3D models")
        return None, ErrorCode.MODEL_UNAVAILABLE
    volumes = StudyVolumes(t1c, t2, shape, affine, not report.orientation_missing)
    try:
        return three_d.analyze_study(volumes, on_step), None
    except InferenceError as exc:
        return None, exc.code


def _mask_2d(report: ChildReport, result: TwoDResult) -> tuple[bool, bytes | None]:
    """(fits, mask): the outline as the stored mask, NIfTI on the stored image's own axes (None
    without one). fits is False when a typed tumor has no outline, or an outline has no tumor."""
    finding = result.finding
    typed = (
        finding is not None
        and finding.is_brain_mri
        and finding.label not in (None, TumorLabel.NO_TUMOR, TumorLabel.CANNOT_DETERMINE)
    )
    if result.mask is None:
        return not typed, None
    if not typed or not result.mask.any() or report.image_shape is None or report.affine is None:
        return False, None
    from_volume = report.image_format is ImageFormat.NIFTI_GZ
    try:
        placed = mask_on_image(result.mask, report.image_shape, from_volume=from_volume)
    except ValueError:
        return False, None
    affine = np.array(report.affine, dtype=np.float64).reshape(4, 4)
    # A PNG or JPEG never records an orientation.
    known = from_volume and not report.orientation_missing
    return True, nifti_gz(placed, affine, orientation_known=known)


def _mask_3d(report: ChildReport, result: ThreeDResult) -> tuple[bool, bytes | None]:
    """(fits, mask): the label map as the stored mask (NIfTI on the T1C's grid; None without a
    tumor). fits is False when it does not fit the finding: labels other than 0, 1, 2, or a tumor
    without voxels, or voxels without a tumor."""
    if report.volume_shape is None or report.affine is None:
        return False, None
    finding = result.finding
    tumor = finding.is_brain_mri and finding.label not in (None, TumorLabel.NO_TUMOR)
    if not result.labels:
        return not tumor, None
    if not tumor:
        return False, None
    labels = np.frombuffer(result.labels, dtype=np.uint8).reshape(report.volume_shape)
    if not labels.any() or not {int(v) for v in np.unique(labels)} <= MASK_LABELS:
        return False, None
    affine = np.array(report.affine, dtype=np.float64).reshape(4, 4)
    return True, nifti_gz(labels, affine, orientation_known=not report.orientation_missing)
