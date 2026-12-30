"""The worker: claiming, the sandboxed child, storing the clean image, deleting the quarantine,
and the sweep. Real database, Redis and child processes; synthetic data only."""

import dataclasses
import gzip
import io
import json
import os
import re
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.failures import FailureReport
from app.core.memory import FreeMemory
from app.core.rate_limit import RedisContext
from app.core.time import utcnow
from app.inference.contract import FactsCard, Finding, Hemisphere, Region, TumorLabel
from app.inference.registry import REAL_3D_ANALYZER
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
    User,
)
from app.schemas.scans import ERROR_MESSAGES, STUDY_WAIT_MINUTES
from app.services import job_queue, uploads
from app.services.storage import FileStore
from app.worker import process, sweep
from app.worker.errors import ErrorCode
from app.worker.inference_client import InferenceError, StudyVolumes, ThreeDResult, TwoDResult
from app.worker.parsing.clean import ImageFormat
from app.worker.protocol import ChildReport, encode, pack_inputs
from app.worker.sandbox import Outcome, SandboxResult
from tests import synthetic
from tests.fake_two_d import GLIOMA, FakeTwoD
from tests.helpers import add_user, audit_events, store_queued_scan
from tests.synthetic import IDENTIFYING

MASTER = bytes(range(32))
PLENTY = FreeMemory(20_000, 30_000)


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def user(db: Session) -> User:
    return add_user(db)


def _upload(db: Session, store: FileStore, redis: RedisContext, user: User, data: bytes) -> Scan:
    accepted = uploads.receive(
        db, store, redis, user=user, chunks=iter([data]), declared_bytes=len(data)
    )
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    return scan


def _study(
    db: Session, store: FileStore, redis: RedisContext, user: User, t1c: bytes, t2: bytes
) -> Scan:
    """A 3D study through the upload service: the T1C, then the T2 (D177)."""
    accepted = uploads.start_study(
        db, store, user=user, chunks=iter([t1c]), declared_bytes=len(t1c)
    )
    uploads.add_sequence(
        db,
        store,
        redis,
        user=user,
        scan_id=accepted.scan_id,
        sequence=MriSequence.T2,
        chunks=iter([t2]),
        declared_bytes=len(t2),
    )
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    return scan


def _image(db: Session, store: FileStore, scan: Scan, sequence: MriSequence) -> nib.Nifti1Image:
    [stored] = [f for f in _files(db, scan, FileKind.IMAGE) if f.sequence is sequence]
    raw = gzip.decompress(store.read_all(stored, max_bytes=10**7))
    assert [v for v in IDENTIFYING if v in raw] == []
    return nib.Nifti1Image.from_bytes(raw)


def _files(db: Session, scan: Scan, kind: FileKind) -> list[StoredFile]:
    return list(
        db.scalars(select(StoredFile).where(StoredFile.scan_id == scan.id, StoredFile.kind == kind))
    )


def _on_disk(store: FileStore) -> list[Path]:
    return [p for p in store.root.rglob("*") if p.is_file()] if store.root.exists() else []


def _fake(outcome: Outcome, stdout: bytes = b"") -> process.Sandbox:
    def sandbox(*_: object, **__: object) -> SandboxResult:
        return SandboxResult(outcome, stdout)

    return sandbox


# ---------------------------------------------------------------- end to end (real child)


def test_png_is_cleaned_stored_and_its_quarantine_deleted(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    quarantine = _files(db, scan, FileKind.QUARANTINE)[0]
    quarantine_path = store.path_for(quarantine.id)

    two_d = FakeTwoD()
    process.process_scan(db, store, scan.id, two_d=two_d)

    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.error_code is None
    assert scan.finished_at is not None
    assert scan.input_type is InputType.IMAGE_2D
    assert scan.burned_in_text_warning is True
    assert _files(db, scan, FileKind.QUARANTINE) == []
    assert not quarantine_path.exists()
    [image] = _files(db, scan, FileKind.IMAGE)
    clean = store.read_all(image, max_bytes=10**6)
    assert clean.startswith(b"\x89PNG")
    assert b"SYNTHETIC" not in clean

    # The 2D models got the clean pixels.
    [picture] = two_d.pictures
    with Image.open(io.BytesIO(clean)) as decoded:
        assert np.array_equal(picture, np.asarray(decoded.convert("L")))
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.model_name == "gate2-cls4-seg2d-crop-v1"
    assert analysis.model_details is not None
    assert analysis.model_details["gate"]["probability"] == 0.9991
    card = FactsCard.model_validate_json(json.dumps(analysis.facts))
    assert card.input_type is InputType.IMAGE_2D
    assert card.tumor_type is not None
    assert (card.tumor_type.label, card.tumor_type.confidence) == (TumorLabel.GLIOMA, 0.91)
    # The outline (D185): on the image's own rows and columns, orientation not recorded.
    [mask] = _files(db, scan, FileKind.MASK)
    assert (card.hemisphere, card.regions, card.volume_ml, card.mask_file) == (
        Hemisphere.CANNOT_VERIFY,
        [],
        None,
        f"masks/{mask.id}.nii.gz",
    )
    outline = nib.Nifti1Image.from_bytes(gzip.decompress(store.read_all(mask, max_bytes=10**6)))
    drawn = np.asarray(outline.dataobj)
    assert drawn.shape == (*picture.shape, 1)
    assert np.argwhere(drawn).tolist() == [[0, picture.shape[1] - 1, 0]]
    assert (int(outline.header["qform_code"]), int(outline.header["sform_code"])) == (0, 0)
    expected = sorted(f"{stored.id.hex}.enc" for stored in (image, mask))
    assert sorted(p.name for p in _on_disk(store)) == expected
    event = audit_events(db)[-1]
    assert event.event_type == "scan.finished"
    # The processing record (D221): the worker's own steps round the models' (here a stand-in).
    recorded = [s["step"] for s in analysis.model_details["processing"]["steps"]]
    assert recorded == ["reading_files", "facts"]
    details = dict(event.details)
    assert re.fullmatch(r"reading files [\d.]+ s, facts [\d.]+ s", str(details.pop("times")))
    assert re.fullmatch(r"[0-9a-f]{16}", str(details.pop("models_sha256")))
    assert details == {
        "scan_id": str(scan.id),
        "status": "done",
        "error_code": None,
        # Which models made it: in the audit log, not on the page (D179).
        "analyzer": "gate2-cls4-seg2d-crop-v1",
        "models": "gate2-resnet18 v1, cls4-convnext-tiny v1",
        # The 2D models' scores: here, never on the page (owner's rule).
        "gate_score": "0.99910",
        "black_background": "0.99000",
        "edge_ratio": "1.12000",
        "dark_ring": "0.05000",
        "cls4_tumor_probability": "0.99310",
        "cls4_type_guess": "meningioma 0.97310",
        "outline_percent": "2.50000",
        "type": "glioma 0.91000",
    }


def test_a_dicom_study_is_stored_as_two_clean_volumes_on_one_grid(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    t1c = synthetic.series_zip(synthetic.dicom_series(5))
    t2 = synthetic.series_zip(synthetic.t2_series(5))
    scan = _study(db, store, redis, user, t1c, t2)
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.input_type is InputType.VOLUME_3D
    assert scan.burned_in_text_warning is False
    assert scan.study_match_checked is True  # same patient and study, recorded in both
    first, second = (
        _image(db, store, scan, MriSequence.T1C),
        _image(db, store, scan, MriSequence.T2),
    )
    assert first.shape == second.shape == (5, 6, 5)
    assert (first.affine == second.affine).all()
    assert not np.array_equal(first.get_fdata(), second.get_fdata())
    assert _files(db, scan, FileKind.QUARANTINE) == []


def test_a_nifti_study_cannot_show_it_is_one_examination(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _study(db, store, redis, user, *synthetic.study_niftis())
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.study_match_checked is False  # NIfTI records no patient or study
    assert len(_files(db, scan, FileKind.IMAGE)) == 2


@pytest.mark.parametrize(
    ("t2", "code"),
    [
        # another patient, or another examination of the same patient
        (synthetic.series_zip(synthetic.t2_series(5, patient_id="OTHER-1")), "study_mismatch"),
        (synthetic.series_zip(synthetic.t2_series(5, study_uid="1.2.3.4")), "study_mismatch"),
        # the T1C series again
        (synthetic.series_zip(synthetic.dicom_series(5)), "study_same_image"),
        # another grid: one slice fewer, or other slice positions
        (synthetic.series_zip(synthetic.t2_series(4)), "study_different_grid"),
        (
            synthetic.series_zip(
                [
                    synthetic.dicom_slice(
                        index=i, z=i * 2.0 + 1, series_uid=synthetic.T2_SERIES_UID
                    )
                    for i in range(5)
                ]
            ),
            "study_different_grid",
        ),
        # a single slice is not a 3D volume
        (
            synthetic.series_zip([synthetic.dicom_slice(series_uid=synthetic.T2_SERIES_UID)]),
            "study_not_3d",
        ),
    ],
)
def test_a_study_whose_files_do_not_belong_together_is_refused(
    db: Session, store: FileStore, redis: RedisContext, user: User, t2: bytes, code: str
) -> None:
    t1c = synthetic.series_zip(synthetic.dicom_series(5))
    scan = _study(db, store, redis, user, t1c, t2)
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, code)
    assert db.scalars(select(StoredFile)).all() == []
    assert db.scalars(select(Analysis)).all() == []
    assert _on_disk(store) == []


@pytest.mark.parametrize(
    "t2",
    [
        synthetic.gz(synthetic.nifti(offset=1000.0, affine=np.diag([1.0, 1.0, 2.5, 1.0]))),
        synthetic.gz(synthetic.nifti((6, 7, 6), offset=1000.0)),
        synthetic.gz(synthetic.nifti(offset=1000.0, codes=(0, 0))),  # one records no orientation
    ],
)
def test_nifti_files_on_different_grids_are_refused_never_resampled(
    db: Session, store: FileStore, redis: RedisContext, user: User, t2: bytes
) -> None:
    t1c = synthetic.gz(synthetic.nifti(codes=(1, 1)))
    scan = _study(db, store, redis, user, t1c, t2)
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, "study_different_grid")


def test_the_same_nifti_twice_is_refused(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    t1c, _ = synthetic.study_niftis()
    scan = _study(db, store, redis, user, t1c, t1c)
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, "study_same_image")


@pytest.mark.parametrize(
    "upload",
    [
        synthetic.gz(synthetic.nifti()),
        synthetic.nifti(),
        synthetic.series_zip(synthetic.dicom_series(5)),
    ],
)
def test_a_single_3d_upload_is_refused_and_never_analysed(
    db: Session, store: FileStore, redis: RedisContext, user: User, upload: bytes
) -> None:
    """3D analysis needs the T1C and the T2 (D171); one volume alone is never analysed."""
    scan = store_queued_scan(db, store, user, upload)
    two_d = FakeTwoD()
    process.process_scan(db, store, scan.id, two_d=two_d)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.NEEDS_T2)
    assert db.scalars(select(StoredFile)).all() == []
    assert db.scalars(select(Analysis)).all() == []
    assert two_d.pictures == []


def test_a_3d_answer_for_a_single_upload_is_not_trusted(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = store_queued_scan(db, store, user, synthetic.gz(synthetic.nifti()))
    process.process_scan(db, store, scan.id, sandbox=_answer(TUMOR, mask=True, study=False))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)
    assert db.scalars(select(Analysis)).all() == []


def test_a_ct_scan_is_rejected_and_nothing_is_kept(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = store_queued_scan(db, store, user, synthetic.dicom_slice(modality="CT"))
    process.process_scan(db, store, scan.id)
    db.refresh(scan)
    assert scan.status is ScanStatus.REJECTED
    assert scan.error_code == ErrorCode.NOT_MRI
    assert db.scalars(select(StoredFile)).all() == []
    assert _on_disk(store) == []


# ---------------------------------------------------------------- outcomes (fake child)


@pytest.mark.parametrize(
    ("sandbox", "status", "code"),
    [
        (_fake(Outcome.TIMEOUT), ScanStatus.FAILED, ErrorCode.TIMEOUT),
        (_fake(Outcome.CRASHED), ScanStatus.FAILED, ErrorCode.WORKER_FAILED),
        (_fake(Outcome.FINISHED, b"garbage"), ScanStatus.FAILED, ErrorCode.WORKER_FAILED),
        (
            _fake(Outcome.FINISHED, encode(ChildReport(ok=True), {})),  # ok but no image
            ScanStatus.FAILED,
            ErrorCode.WORKER_FAILED,
        ),
        (
            _fake(
                Outcome.FINISHED,
                encode(ChildReport(ok=False, error_code=ErrorCode.ARCHIVE_UNSAFE), {}),
            ),
            ScanStatus.REJECTED,
            ErrorCode.ARCHIVE_UNSAFE,
        ),
    ],
)
def test_every_outcome_ends_in_a_final_state_without_the_quarantine(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    sandbox: process.Sandbox,
    status: ScanStatus,
    code: ErrorCode,
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, sandbox=sandbox, memory=lambda: PLENTY)
    db.refresh(scan)
    assert scan.status is status
    assert scan.error_code == code
    assert db.scalars(select(StoredFile)).all() == []
    assert _on_disk(store) == []


def _zip_study(db: Session, store: FileStore, redis: RedisContext, user: User) -> Scan:
    t1c, t2 = (synthetic.series_zip(f()) for f in (synthetic.dicom_series, synthetic.t2_series))
    return _study(db, store, redis, user, t1c, t2)


@pytest.mark.parametrize("zipped", [False, True])  # True: it ends while looking for the series
def test_a_reader_that_dies_without_memory_is_not_blamed_on_the_file(  # D255
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    caplog: pytest.LogCaptureFixture,
    zipped: bool,
) -> None:
    scan = (
        _zip_study(db, store, redis, user)
        if zipped
        else _study(db, store, redis, user, *synthetic.study_niftis())
    )
    process.process_scan(
        db, store, scan.id, sandbox=_fake(Outcome.CRASHED), memory=lambda: FreeMemory(600, 50)
    )
    db.refresh(scan)
    assert scan.status is ScanStatus.FAILED
    assert scan.error_code == ErrorCode.NOT_ENOUGH_MEMORY
    assert "reading ended without an answer" in caplog.text
    assert "free memory 50 MB" in caplog.text


def test_why_a_file_could_not_be_read_is_logged(  # D255
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    caplog: pytest.LogCaptureFixture,
) -> None:
    error = FailureReport(type="MemoryError", where="app/x.py:1 f", message="", free_mb=50)
    answer = encode(ChildReport(ok=False, error_code=ErrorCode.NOT_ENOUGH_MEMORY, error=error), {})
    scan = _study(db, store, redis, user, *synthetic.study_niftis())
    process.process_scan(db, store, scan.id, sandbox=_fake(Outcome.FINISHED, answer))
    db.refresh(scan)
    assert scan.error_code == ErrorCode.NOT_ENOUGH_MEMORY
    assert "MemoryError at app/x.py:1 f" in caplog.text and "free memory 50 MB" in caplog.text


def test_room_is_made_before_the_file_is_read(  # D255
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    order: list[str] = []

    def sandbox(*_: object, **__: object) -> SandboxResult:
        order.append("read")
        return SandboxResult(Outcome.TIMEOUT)

    scan = _study(db, store, redis, user, *synthetic.study_niftis())
    process.process_scan(
        db, store, scan.id, sandbox=sandbox, make_room=lambda: order.append("room")
    )
    assert order == ["room", "read"]


# ---------------------------------------------------------------- analysis (fake child)

TUMOR = Finding(
    is_brain_mri=True,
    label=TumorLabel.GLIOMA,
    confidence=0.93,
    hemisphere=Hemisphere.LEFT,
    regions=(Region.FRONTAL_LOBE,),
    volume_ml=24.1,
)
IMAGE_BYTES = b"clean image bytes"
MASK_BYTES = b"mask bytes"
T2_BYTES = b"clean t2 bytes"


def _answer(
    finding: Finding | None,
    *,
    mask: bool,
    input_type: InputType = InputType.VOLUME_3D,
    model: str = "mock-1",
    study: bool = True,
) -> process.Sandbox:
    """The child's answer for a 3D study (`study`), or one without the study's parts."""
    report = ChildReport(
        ok=True,
        input_type=input_type,
        image_format=ImageFormat.NIFTI_GZ,
        model_name=model,
        finding=finding,
        study_match_checked=False if study else None,
    )
    files = {"image": IMAGE_BYTES}
    if study:
        files["image_t2"] = T2_BYTES
    if mask:
        files["mask"] = MASK_BYTES
    return _fake(Outcome.FINISHED, encode(report, files))


def _nifti_scan(db: Session, store: FileStore, redis: RedisContext, user: User) -> Scan:
    """A 3D study of two NIfTI files (the fake child does not read them)."""
    return _study(db, store, redis, user, *synthetic.study_niftis())


def _card(db: Session, scan: Scan) -> dict[str, object]:
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    return analysis.facts


def test_a_tumor_stores_image_mask_and_facts_card(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    process.process_scan(db, store, scan.id, sandbox=_answer(TUMOR, mask=True))
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    images = {f.sequence: f for f in _files(db, scan, FileKind.IMAGE)}
    [mask] = _files(db, scan, FileKind.MASK)
    assert store.read_all(images[MriSequence.T1C], max_bytes=1000) == IMAGE_BYTES
    assert store.read_all(images[MriSequence.T2], max_bytes=1000) == T2_BYTES
    assert scan.study_match_checked is False
    assert store.read_all(mask, max_bytes=1000) == MASK_BYTES  # encrypted at rest, own key
    assert store.path_for(mask.id).read_bytes().find(MASK_BYTES) == -1
    # These bytes are no NIfTI, so there is no 3D model; the scan is done all the same (D217).
    assert _files(db, scan, FileKind.MESH) == []
    [failed] = [e for e in audit_events(db) if e.event_type == "scan.model_3d_failed"]
    assert failed.actor_user_id == user.id
    assert failed.details == {"scan_id": str(scan.id), "reason": "unexpected_error"}
    assert _card(db, scan) == {
        "input_type": "3d_volume",
        "is_brain_mri": True,
        "tumor_present": True,
        "tumor_type": {"label": "glioma", "confidence": 0.93, "uncertain": False},
        "hemisphere": "left",
        "regions": ["frontal lobe"],
        "volume_ml": 24.1,
        "mask_file": f"masks/{mask.id}.nii.gz",
    }
    assert _files(db, scan, FileKind.QUARANTINE) == []


@pytest.mark.parametrize(
    ("threshold", "uncertain"), [(0.70, False), (0.93, False), (0.94, True), (0.99, True)]
)
def test_the_uncertain_threshold_comes_from_the_caller(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    threshold: float,
    uncertain: bool,
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    process.process_scan(
        db, store, scan.id, uncertain_threshold=threshold, sandbox=_answer(TUMOR, mask=True)
    )
    assert _card(db, scan)["tumor_type"] == {
        "label": "glioma",
        "confidence": 0.93,
        "uncertain": uncertain,
    }


def test_no_tumor_stores_no_mask(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    finding = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.6)
    process.process_scan(db, store, scan.id, sandbox=_answer(finding, mask=False))
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert _files(db, scan, FileKind.MASK) == []
    assert len(_files(db, scan, FileKind.IMAGE)) == 2
    assert _card(db, scan) == {
        "input_type": "3d_volume",
        "is_brain_mri": True,
        "tumor_present": False,
        "tumor_type": {"label": "no_tumor", "confidence": 0.6, "uncertain": True},
        "hemisphere": None,
        "regions": [],
        "volume_ml": None,
        "mask_file": None,
    }


def test_not_a_brain_mri_is_rejected_and_keeps_the_card_and_the_image(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    process.process_scan(
        db, store, scan.id, sandbox=_answer(Finding(is_brain_mri=False), mask=False)
    )
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.NOT_BRAIN_MRI)
    # The images stay, so the user can look at what could not be confirmed (D156); no mask.
    stored = {f.sequence: f for f in db.scalars(select(StoredFile))}
    assert set(stored) == {MriSequence.T1C, MriSequence.T2}
    assert {f.kind for f in stored.values()} == {FileKind.IMAGE}
    assert store.read_all(stored[MriSequence.T1C], max_bytes=1000) == IMAGE_BYTES
    assert _card(db, scan) == {
        "input_type": "3d_volume",
        "is_brain_mri": False,
        "tumor_present": None,
        "tumor_type": None,
        "hemisphere": None,
        "regions": None,
        "volume_ml": None,
        "mask_file": None,
    }


def test_a_single_dicom_slice_claims_no_location_whatever_the_model_says(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    # A single DICOM slice has an orientation, but is still 2D: no side, no regions (D70).
    scan = store_queued_scan(db, store, user, synthetic.dicom_slice())  # 2D, stored as NIfTI
    two_d = FakeTwoD(finding=TUMOR)  # a side and a region the card must not repeat
    process.process_scan(db, store, scan.id, two_d=two_d)
    card = _card(db, scan)
    assert (card["hemisphere"], card["regions"], card["volume_ml"]) == ("cannot_verify", [], None)
    assert card["tumor_present"] is True

    # The models saw the slice as the training images were made (D154): the RAS+ slice turned
    # by np.rot90 and clipped to the 0.5 and 99.5 percentiles.
    [image] = _files(db, scan, FileKind.IMAGE)
    stored = nib.Nifti1Image.from_bytes(gzip.decompress(store.read_all(image, max_bytes=10**7)))
    voxels = np.asarray(stored.get_fdata(), dtype=np.float32)
    thin = [axis for axis, size in enumerate(voxels.shape) if size == 1]
    plane = np.rot90(np.take(voxels, 0, axis=thin[0]))
    low, high = np.percentile(plane, [0.5, 99.5])
    expected = (np.clip((plane - low) / max(high - low, 1e-6), 0, 1) * 255).astype(np.uint8)
    [picture] = two_d.pictures
    assert np.array_equal(picture, expected)

    # The outline goes back onto the slice's own voxels: the picture's top right corner (D185).
    [mask] = _files(db, scan, FileKind.MASK)
    outline = nib.Nifti1Image.from_bytes(gzip.decompress(store.read_all(mask, max_bytes=10**7)))
    assert outline.shape == stored.shape
    assert np.allclose(outline.affine, stored.affine)
    turned = np.rot90(np.take(np.asarray(outline.dataobj), 0, axis=thin[0]))
    assert np.argwhere(turned).tolist() == [[0, picture.shape[1] - 1]]


def test_a_skull_stripped_image_is_refused_with_its_image_and_no_card(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=FakeTwoD(finding=None))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.SKULL_STRIPPED)
    assert scan.input_type is InputType.IMAGE_2D
    assert [f.kind for f in db.scalars(select(StoredFile))] == [FileKind.IMAGE]
    assert db.scalars(select(Analysis)).all() == []
    details = audit_events(db)[-1].details
    assert (details["status"], details["error_code"]) == ("rejected", "skull_stripped")
    assert (details["gate_score"], details["edge_ratio"]) == ("0.99910", "1.12000")
    assert "type" not in details and "cls4_type_guess" not in details


def test_a_suspected_tumor_without_an_outline_is_stored_without_a_type(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    finding = Finding(is_brain_mri=True, label=TumorLabel.CANNOT_DETERMINE, always_uncertain=True)
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=FakeTwoD(finding=finding))
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    card = _card(db, scan)
    assert (card["tumor_present"], card["mask_file"]) == (True, None)
    assert card["tumor_type"] == {
        "label": "cannot_determine",
        "confidence": None,
        "uncertain": True,
    }
    assert _files(db, scan, FileKind.MASK) == []


@pytest.mark.parametrize("change", ["no mask", "empty mask", "wrong size", "mask without tumor"])
def test_an_outline_that_does_not_fit_fails_the_scan(
    db: Session, store: FileStore, redis: RedisContext, user: User, change: str
) -> None:
    class Wrong(FakeTwoD):
        def analyze(self, picture: npt.NDArray[np.uint8]) -> TwoDResult:
            good = super().analyze(picture)
            if change == "mask without tumor":
                none = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9)
                return dataclasses.replace(good, finding=none)
            masks = {
                "no mask": None,
                "empty mask": np.zeros(picture.shape, np.uint8),
                "wrong size": np.ones((3, 3), np.uint8),
            }
            return dataclasses.replace(good, mask=masks[change])

    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=Wrong())
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.ANALYSIS_FAILED)
    assert _on_disk(store) == []


@pytest.mark.parametrize(
    "code", [ErrorCode.MODEL_UNAVAILABLE, ErrorCode.TIMEOUT, ErrorCode.ANALYSIS_FAILED]
)
def test_a_2d_scan_fails_with_the_inference_error_and_keeps_nothing(
    db: Session, store: FileStore, redis: RedisContext, user: User, code: ErrorCode
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=FakeTwoD(error=code))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, code)
    assert db.scalars(select(StoredFile)).all() == []
    assert db.scalars(select(Analysis)).all() == []
    assert _on_disk(store) == []


def test_a_2d_scan_without_models_fails_and_never_uses_the_mock(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id)  # no 2D analysis given
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.MODEL_UNAVAILABLE)
    assert db.scalars(select(Analysis)).all() == []


def test_a_2d_image_the_gatekeeper_refuses_keeps_its_image_and_the_score(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    two_d = FakeTwoD(finding=Finding(is_brain_mri=False), gate_probability=0.42)
    process.process_scan(db, store, scan.id, two_d=two_d)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.NOT_BRAIN_MRI)
    assert [f.kind for f in db.scalars(select(StoredFile))] == [FileKind.IMAGE]
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.facts["is_brain_mri"] is False
    assert analysis.facts["tumor_type"] is None
    assert analysis.model_details is not None
    assert analysis.model_details["gate"]["probability"] == 0.42


def test_a_3d_study_still_uses_the_mock_and_not_the_2d_models(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    two_d = FakeTwoD()
    process.process_scan(db, store, scan.id, two_d=two_d)
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.model_name == "mock-1"
    assert analysis.model_details is None
    assert two_d.pictures == []


@pytest.mark.parametrize(
    "report",
    [
        # 2D without a picture: the child must not analyse a 2D image itself
        ChildReport(
            ok=True,
            input_type=InputType.IMAGE_2D,
            image_format=ImageFormat.PNG,
            model_name="mock-1",
            finding=GLIOMA,
        ),
        # a picture of the wrong size
        ChildReport(
            ok=True,
            input_type=InputType.IMAGE_2D,
            image_format=ImageFormat.PNG,
            picture_shape=(3, 3),
            image_shape=(3, 3, 1),
        ),
        # a picture without the shape of the image its outline is stored on
        ChildReport(
            ok=True,
            input_type=InputType.IMAGE_2D,
            image_format=ImageFormat.PNG,
            picture_shape=(1, 5),
        ),
    ],
)
def test_a_malformed_2d_answer_from_the_child_fails(
    db: Session, store: FileStore, redis: RedisContext, user: User, report: ChildReport
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    sandbox = _fake(Outcome.FINISHED, encode(report, {"image": IMAGE_BYTES, "picture": b"12345"}))
    two_d = FakeTwoD()
    process.process_scan(db, store, scan.id, sandbox=sandbox, two_d=two_d)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)
    assert two_d.pictures == []


@pytest.mark.parametrize(
    "sandbox",
    [
        _answer(TUMOR, mask=False),  # a tumor without a mask
        _answer(  # a mask without a tumor
            Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9), mask=True
        ),
        _answer(Finding(is_brain_mri=False), mask=True),  # a mask for a non-brain scan
        _answer(Finding(is_brain_mri=True), mask=False),  # brain MRI without a label
        _answer(TUMOR.model_copy(update={"volume_ml": None}), mask=True),  # 3D needs a volume
        _answer(TUMOR.model_copy(update={"hemisphere": None}), mask=True),
        _answer(TUMOR, mask=True, model="another-model"),  # not the analyzer that was asked
        _answer(None, mask=False),  # no finding at all
    ],
)
def test_a_finding_that_breaks_the_contract_fails_and_keeps_nothing(
    db: Session, store: FileStore, redis: RedisContext, user: User, sandbox: process.Sandbox
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    process.process_scan(db, store, scan.id, sandbox=sandbox)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.ANALYSIS_FAILED)
    assert db.scalars(select(StoredFile)).all() == []
    assert db.scalars(select(Analysis)).all() == []
    assert _on_disk(store) == []


def test_a_real_3d_scan_gets_a_mask_on_its_own_grid(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    """The real child and the real mock. Different volumes until the mock finds a tumor, so
    the test does not depend on which input the mock happens to call a tumor."""
    for size in range(6, 40):
        scan = _study(db, store, redis, user, *synthetic.study_niftis(shape=(size, 7, 5)))
        process.process_scan(db, store, scan.id)
        db.refresh(scan)
        assert scan.status is ScanStatus.DONE
        card = FactsCard.model_validate_json(json.dumps(_card(db, scan)))
        if card.tumor_present:
            break
    else:
        pytest.fail("the mock found no tumor in 34 volumes")
    stored = _image(db, store, scan, MriSequence.T1C)
    t2 = _image(db, store, scan, MriSequence.T2)
    assert t2.shape == stored.shape
    assert (t2.affine == stored.affine).all()
    [mask] = _files(db, scan, FileKind.MASK)
    segmentation = nib.Nifti1Image.from_bytes(
        gzip.decompress(store.read_all(mask, max_bytes=10**7))
    )
    assert segmentation.shape == stored.shape
    assert (segmentation.affine == stored.affine).all()
    voxels = int((segmentation.get_fdata() > 0).sum())
    assert card.volume_ml == round(voxels * 2.0 / 1000, 2)  # synthetic voxels are 1 x 1 x 2 mm
    assert card.hemisphere in (Hemisphere.LEFT, Hemisphere.RIGHT, Hemisphere.MIDLINE)


def test_location_needs_a_recorded_orientation(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    """The real child and the real mock, on the same voxels with and without orientation codes
    (D104): the qform alone is enough for a side; without codes there is no side and no region."""

    def analysed(size: int, codes: tuple[int, int]) -> tuple[Scan, FactsCard]:
        voxel = np.diag([10.0, 10.0, 10.0, 1.0])  # 1 ml, so no tumor rounds to 0.0 ml
        files = synthetic.study_niftis(shape=(size, 7, 5), affine=voxel, codes=codes)
        scan = _study(db, store, redis, user, *files)
        process.process_scan(db, store, scan.id)
        db.refresh(scan)
        assert scan.status is ScanStatus.DONE
        return scan, FactsCard.model_validate_json(json.dumps(_card(db, scan)))

    def tumor_in(codes: tuple[int, int]) -> tuple[Scan, FactsCard]:
        for size in range(6, 40):
            scan, card = analysed(size, codes)
            if card.tumor_present:
                return scan, card
        pytest.fail("the mock found no tumor in 34 volumes")

    scan, card = tumor_in((1, 0))
    assert scan.orientation_missing is False
    assert card.hemisphere in (Hemisphere.LEFT, Hemisphere.RIGHT, Hemisphere.MIDLINE)
    assert len(card.regions or []) == 1

    scan, card = tumor_in((0, 0))
    assert scan.orientation_missing is True
    assert (card.hemisphere, card.regions) == (Hemisphere.CANNOT_VERIFY, [])
    assert card.volume_ml is not None
    assert card.volume_ml > 0
    assert len(_files(db, scan, FileKind.MASK)) == 1


def test_the_child_gets_the_plaintext_and_the_agreed_limits(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    seen: dict[str, object] = {}

    def sandbox(module: str, args: list[str], stdin: bytes, **limits: object) -> SandboxResult:
        seen.update(module=module, args=args, stdin=stdin, **limits)
        return SandboxResult(Outcome.TIMEOUT)

    data = synthetic.png()
    scan = _upload(db, store, redis, user, data)
    process.process_scan(db, store, scan.id, sandbox=sandbox)
    assert seen == {
        "module": "app.worker.child",
        "args": ["png", "mock-1"],
        "stdin": data,
        "timeout_seconds": 30,
        "memory_bytes": 3 * 1024**3,
    }

    t1c, t2 = synthetic.study_niftis()
    scan3d = _study(db, store, redis, user, t1c, t2)
    process.process_scan(db, store, scan3d.id, sandbox=sandbox)
    assert seen["args"] == ["study", "nifti_gz", "nifti_gz", "mock-1"]
    assert seen["stdin"] == pack_inputs([t1c, t2])  # T1C first, whatever order they arrived in
    assert seen["timeout_seconds"] == 180


def test_a_study_with_a_missing_file_fails_without_running_the_child(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    calls: list[int] = []

    def counting(*_: object, **__: object) -> SandboxResult:
        calls.append(1)
        return SandboxResult(Outcome.TIMEOUT)

    scan = _study(db, store, redis, user, *synthetic.study_niftis())
    [t2] = [f for f in _files(db, scan, FileKind.QUARANTINE) if f.sequence is MriSequence.T2]
    store.delete(db, t2)
    db.commit()
    process.process_scan(db, store, scan.id, sandbox=counting)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.EXPIRED)
    assert calls == []
    assert db.scalars(select(StoredFile)).all() == []


def test_a_tampered_quarantine_file_fails_safely(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    path = store.path_for(_files(db, scan, FileKind.QUARANTINE)[0].id)
    damaged = bytearray(path.read_bytes())
    damaged[-1] ^= 1
    path.write_bytes(bytes(damaged))
    process.process_scan(db, store, scan.id, sandbox=_fake(Outcome.CRASHED))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)


def test_a_scan_is_processed_only_once(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    calls: list[int] = []

    def counting(*_: object, **__: object) -> SandboxResult:
        calls.append(1)
        return SandboxResult(Outcome.TIMEOUT)

    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, sandbox=counting)
    process.process_scan(db, store, scan.id, sandbox=counting)  # a duplicate job
    process.process_scan(db, store, uuid.uuid4(), sandbox=counting)  # an unknown scan
    assert calls == [1]


def test_result_is_dropped_if_the_scan_stopped_processing_meanwhile(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())

    def slow_child(*_: object, **__: object) -> SandboxResult:
        # Meanwhile the sweep gave up on this scan.
        db.execute(
            update(Scan)
            .where(Scan.id == scan.id)
            .values(status="failed", error_code="interrupted", finished_at=utcnow())
        )
        db.commit()
        return SandboxResult(Outcome.TIMEOUT)

    process.process_scan(db, store, scan.id, sandbox=slow_child)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, "interrupted")


# ---------------------------------------------------------------- sweep


def _age(db: Session, scan: Scan, *, minutes: float) -> None:
    then = utcnow() - timedelta(minutes=minutes)
    scan.created_at = then
    scan.updated_at = then
    db.commit()


def test_sweep_requeues_lost_jobs_once(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    redis.client.delete(job_queue.queue_key(redis))  # the job was lost
    assert sweep.sweep(db, store, redis).requeued == 0  # too recent to count as lost
    _age(db, scan, minutes=3)
    assert sweep.sweep(db, store, redis).requeued == 1
    assert sweep.sweep(db, store, redis).requeued == 0  # already in the queue
    assert redis.client.lrange(job_queue.queue_key(redis), 0, -1) == [job_queue.encode_job(scan.id)]


def test_sweep_gives_up_on_stale_and_expired_scans(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    stale = _upload(db, store, redis, user, synthetic.png())
    assert process.claim(db, stale.id)
    expired = _upload(db, store, redis, user, synthetic.png())
    _age(db, stale, minutes=11)
    _age(db, expired, minutes=61)

    report = sweep.sweep(db, store, redis)
    assert (report.interrupted, report.expired) == (1, 1)
    db.refresh(stale)
    db.refresh(expired)
    assert (stale.status, stale.error_code) == (ScanStatus.FAILED, ErrorCode.INTERRUPTED)
    assert (expired.status, expired.error_code) == (ScanStatus.FAILED, ErrorCode.EXPIRED)
    assert db.scalars(select(StoredFile)).all() == []  # both quarantine files and keys gone
    assert _on_disk(store) == []


def test_sweep_gives_up_on_a_study_whose_t2_did_not_arrive(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    t1c, _ = synthetic.study_niftis()
    accepted = uploads.start_study(db, store, user=user, chunks=iter([t1c]), declared_bytes=None)
    waiting = db.get(Scan, accepted.scan_id)
    assert waiting is not None
    _age(db, waiting, minutes=29)
    assert sweep.sweep(db, store, redis).studies_incomplete == 0
    _age(db, waiting, minutes=31)
    assert sweep.sweep(db, store, redis).studies_incomplete == 1
    db.refresh(waiting)
    assert (waiting.status, waiting.error_code) == (ScanStatus.FAILED, ErrorCode.STUDY_INCOMPLETE)
    assert db.scalars(select(StoredFile)).all() == []  # the T1C and its key are gone
    assert _on_disk(store) == []


def test_the_study_wait_shown_to_users_is_the_sweeps() -> None:
    assert timedelta(minutes=STUDY_WAIT_MINUTES) == sweep.STUDY_WAIT


def test_sweep_removes_old_orphan_files_only(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    kept_scan = _upload(db, store, redis, user, synthetic.png())
    kept = store.path_for(_files(db, kept_scan, FileKind.QUARANTINE)[0].id)
    old_orphan = store.path_for(uuid.uuid4())
    new_orphan = store.path_for(uuid.uuid4())
    old_partial = store.path_for(uuid.uuid4()).with_suffix(".part")
    stranger = store.root / "ab" / "notes.txt"
    for path in (old_orphan, new_orphan, old_partial, stranger):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    two_hours_ago = time.time() - 7200
    for path in (kept, old_orphan, old_partial, stranger):
        os.utime(path, (two_hours_ago, two_hours_ago))

    assert sweep.sweep(db, store, redis).orphans_removed == 2
    assert kept.exists()  # has a row
    assert new_orphan.exists()  # may still be in a transaction that has not committed yet
    assert not old_orphan.exists()
    assert not old_partial.exists()
    assert stranger.exists()  # not one of ours


# ---------------------------------------------------------------- user-facing texts


def test_every_error_code_has_a_message() -> None:
    assert set(ErrorCode) <= set(ERROR_MESSAGES)


def test_rejections_and_failures() -> None:
    assert ErrorCode.NOT_MRI.is_rejection
    assert ErrorCode.ARCHIVE_UNSAFE.is_rejection
    assert not ErrorCode.TIMEOUT.is_rejection
    assert not ErrorCode.UNREADABLE.is_rejection


def test_upload_format_values_are_valid_child_arguments() -> None:
    assert {f.value for f in UploadFormat} == {
        "dicom",
        "dicom_zip",
        "nifti",
        "nifti_gz",
        "png",
        "jpeg",
    }


# ---------------------------------------------------------------- real 3D models (D178)


class FakeThreeD:
    """The 3D inference process: records what it got and reports the three steps."""

    def __init__(
        self,
        finding: Finding | None = None,
        *,
        core_voxels: int = 4,
        error: ErrorCode | None = None,
        labels: bytes | None = None,
    ) -> None:
        self.finding = TUMOR if finding is None else finding
        self.core_voxels = core_voxels
        self.error = error
        self.labels = labels
        self.volumes: list[StudyVolumes] = []
        self.steps_seen: list[str | None] = []

    def analyze_study(self, volumes: StudyVolumes, on_step: Callable[[str], None]) -> ThreeDResult:
        self.volumes.append(volumes)
        for step in ("segmenting", "classifying", "measuring"):
            on_step(step)
        if self.error is not None:
            raise InferenceError(self.error)
        labels = self.labels
        if labels is None:
            tumor = self.finding.label not in (None, TumorLabel.NO_TUMOR)
            grid = np.zeros(volumes.shape, dtype=np.uint8)
            if tumor:
                grid.reshape(-1)[: self.core_voxels] = 1
                grid.reshape(-1)[self.core_voxels : self.core_voxels + 3] = 2
            labels = grid.tobytes() if tumor else b""
        return ThreeDResult(
            REAL_3D_ANALYZER,
            self.finding,
            {
                "analyzer": REAL_3D_ANALYZER,
                "segmentation": {"setting": "B", "device": "cpu", "note": "gpu_out_of_memory"},
            },
            labels,
        )


def _real_3d(
    db: Session, scan: Scan, store: FileStore, three_d: FakeThreeD | None, **kwargs: object
) -> None:
    process.process_scan(
        db,
        store,
        scan.id,
        analyzer=REAL_3D_ANALYZER,
        three_d=three_d,
        **kwargs,  # type: ignore[arg-type]
    )


def test_a_3d_study_that_does_not_look_like_a_brain_is_refused_and_can_be_looked_at(  # D249
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    _real_3d(db, scan, store, FakeThreeD(Finding(is_brain_mri=False), labels=b""))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.REJECTED, ErrorCode.NOT_BRAIN_MRI)
    kinds = {f.kind for f in db.scalars(select(StoredFile).where(StoredFile.scan_id == scan.id))}
    assert kinds == {FileKind.IMAGE}  # no outline, no 3D model, and no raw upload
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.facts["is_brain_mri"] is False
    assert all(
        v is None for k, v in analysis.facts.items() if k not in ("input_type", "is_brain_mri")
    )


def test_a_real_3d_study_is_analysed_by_the_3d_models(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    steps: list[str | None] = []
    three_d = FakeThreeD()
    original = process._set_step

    def watch(db_: Session, scan_id: uuid.UUID, step: str) -> None:
        original(db_, scan_id, step)
        steps.append(db_.scalar(select(Scan.progress_step).where(Scan.id == scan_id)))

    monkeypatch.setattr(process, "_set_step", watch)
    _real_3d(db, scan, store, three_d)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert steps == ["segmenting", "classifying", "measuring"]
    assert scan.progress_step is None  # cleared when finished
    [volumes] = three_d.volumes
    assert volumes.shape == (6, 7, 5)
    assert len(volumes.t1c) == len(volumes.t2) == 6 * 7 * 5 * 4
    assert volumes.t1c != volumes.t2  # the T2 is its own file (offset 1000)
    assert volumes.orientation_known is True
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.model_name == REAL_3D_ANALYZER
    assert analysis.model_details is not None
    recorded = analysis.model_details.pop("processing")["steps"]  # D221
    assert [s["step"] for s in recorded] == ["reading_files", "facts", "model_3d"]
    assert all(s["seconds"] >= 0 for s in recorded)
    assert analysis.model_details == {
        "analyzer": REAL_3D_ANALYZER,
        "segmentation": {"setting": "B", "device": "cpu", "note": "gpu_out_of_memory"},
    }
    db.refresh(analysis)
    built, event = audit_events(db)[-2:]
    assert built.event_type == "scan.model_3d_built"
    assert (built.actor_user_id, list(built.details)) == (user.id, ["bytes", "scan_id"])
    assert event.event_type == "scan.finished"
    details = dict(event.details)
    times = r"reading files [\d.]+ s, facts [\d.]+ s, 3D model [\d.]+ s"
    assert re.fullmatch(times, str(details.pop("times")))
    assert details == {
        "scan_id": str(scan.id),
        "status": "done",
        "error_code": None,
        "analyzer": REAL_3D_ANALYZER,
        "setting": "B",
        "device": "cpu",
        "note": "gpu_out_of_memory",
    }
    card = _card(db, scan)
    assert card["volume_ml"] == 24.1  # the tumor core volume, as the models measured it
    [mask] = _files(db, scan, FileKind.MASK)
    stored = nib.Nifti1Image.from_bytes(gzip.decompress(store.read_all(mask, max_bytes=10**7)))
    labels = np.asarray(stored.dataobj)
    assert labels.shape == (6, 7, 5)
    assert {int(v): int((labels == v).sum()) for v in np.unique(labels)} == {
        0: 6 * 7 * 5 - 7,
        1: 4,
        2: 3,
    }
    [mesh] = _files(db, scan, FileKind.MESH)  # made with the result (D217)
    assert gzip.decompress(store.read_all(mesh, max_bytes=10**7))[:4] == b"NSM1"


def _study_without_t2(db: Session, store: FileStore, redis: RedisContext, user: User) -> Scan:
    t1c, _ = synthetic.study_niftis()
    accepted = uploads.start_study(db, store, user=user, chunks=iter([t1c]), declared_bytes=None)
    uploads.start_without_t2(db, redis, user=user, scan_id=accepted.scan_id)
    scan = db.get(Scan, accepted.scan_id)
    assert scan is not None
    return scan


def test_a_study_without_a_t2_is_analysed_with_zeros_and_marked(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _study_without_t2(db, store, redis, user)
    three_d = FakeThreeD()
    _real_3d(db, scan, store, three_d)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.study_t2 is T2State.MISSING
    assert scan.study_match_checked is None
    [volumes] = three_d.volumes
    assert volumes.t2 == bytes(6 * 7 * 5 * 4)
    assert any(volumes.t1c)
    assert [f.sequence for f in _files(db, scan, FileKind.IMAGE)] == [MriSequence.T1C]
    assert len(_files(db, scan, FileKind.MASK)) == 1
    assert _files(db, scan, FileKind.QUARANTINE) == []
    details = audit_events(db)[-1].details
    assert details is not None
    assert details["t2"] == "missing"
    card = _card(db, scan)
    assert (card["hemisphere"], card["regions"], card["volume_ml"]) == ("cannot_verify", [], 24.1)
    assert card["tumor_type"] == {"label": "glioma", "confidence": 0.93, "uncertain": True}
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.model_details is not None
    assert analysis.model_details["location"] == {"verified": False, "reason": "no_t2"}


def test_an_empty_t2_is_analysed_with_zeros_and_marked(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    t1c, _ = synthetic.study_niftis()
    scan = _study(db, store, redis, user, t1c, synthetic.empty_t2())
    three_d = FakeThreeD()
    _real_3d(db, scan, store, three_d)
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert scan.study_t2 is T2State.EMPTY
    assert three_d.volumes[0].t2 == bytes(6 * 7 * 5 * 4)
    assert len(_files(db, scan, FileKind.IMAGE)) == 2  # the empty file is kept as uploaded
    details = audit_events(db)[-1].details
    assert details is not None
    assert details["t2"] == "empty"
    card = _card(db, scan)
    assert (card["hemisphere"], card["regions"], card["volume_ml"]) == ("cannot_verify", [], 24.1)
    assert card["tumor_type"] == {"label": "glioma", "confidence": 0.93, "uncertain": True}
    [analysis] = db.scalars(select(Analysis).where(Analysis.scan_id == scan.id))
    assert analysis.model_details is not None
    assert analysis.model_details["location"] == {"verified": False, "reason": "no_t2"}


def test_a_full_t2_is_marked_present_and_not_in_the_audit_details(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    _real_3d(db, scan, store, FakeThreeD())
    db.refresh(scan)
    assert scan.study_t2 is T2State.PRESENT
    assert "t2" not in (audit_events(db)[-1].details or {})
    card = _card(db, scan)
    assert (card["hemisphere"], card["regions"]) == ("left", ["frontal lobe"])
    assert card["tumor_type"] == {"label": "glioma", "confidence": 0.93, "uncertain": False}


@pytest.mark.parametrize("t2_empty", [False, True])
def test_a_child_that_sends_a_t2_for_a_study_without_one_is_a_worker_failure(
    db: Session, store: FileStore, redis: RedisContext, user: User, t2_empty: bool
) -> None:
    scan = _study_without_t2(db, store, redis, user)
    _real_3d(
        db,
        scan,
        store,
        FakeThreeD(),
        sandbox=_voxel_answer(voxels=True, shape=True, t2_empty=t2_empty),
    )
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)


def test_a_real_3d_study_without_a_tumor_stores_no_mask(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    no_tumor = Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.97)
    _real_3d(db, scan, store, FakeThreeD(no_tumor))
    db.refresh(scan)
    assert scan.status is ScanStatus.DONE
    assert _files(db, scan, FileKind.MASK) == []
    assert _card(db, scan)["tumor_type"] == {
        "label": "no_tumor",
        "confidence": 0.97,
        "uncertain": False,
    }


def test_a_real_3d_study_without_the_3d_models_is_model_unavailable(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    _real_3d(db, scan, store, None)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.MODEL_UNAVAILABLE)
    assert scan.progress_step is None


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (ErrorCode.TOO_LARGE_TO_PROCESS, ScanStatus.REJECTED),  # GPU and CPU out of memory
        (ErrorCode.ANALYSIS_FAILED, ScanStatus.FAILED),
        (ErrorCode.TIMEOUT, ScanStatus.FAILED),
    ],
)
def test_the_3d_models_error_code_is_the_scans(
    db: Session,
    store: FileStore,
    redis: RedisContext,
    user: User,
    code: ErrorCode,
    status: ScanStatus,
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    _real_3d(db, scan, store, FakeThreeD(error=code))
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (status, code)
    assert _files(db, scan, FileKind.MASK) == []


@pytest.mark.parametrize(
    "three_d",
    [
        FakeThreeD(labels=b""),  # a tumor without voxels
        FakeThreeD(labels=bytes([3]) * (6 * 7 * 5)),  # a label other than 0, 1, 2
        FakeThreeD(labels=bytes(6 * 7 * 5)),  # a tumor whose label map is empty
        FakeThreeD(  # voxels without a tumor
            Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9),
            labels=bytes([1]) * (6 * 7 * 5),
        ),
    ],
)
def test_a_3d_mask_that_does_not_fit_the_finding_fails(
    db: Session, store: FileStore, redis: RedisContext, user: User, three_d: FakeThreeD
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    _real_3d(db, scan, store, three_d)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.ANALYSIS_FAILED)


def _voxel_answer(*, voxels: bool, shape: bool, **changes: object) -> process.Sandbox:
    n = 6 * 7 * 5
    report = ChildReport(
        ok=True,
        input_type=InputType.VOLUME_3D,
        image_format=ImageFormat.NIFTI_GZ,
        study_match_checked=False,
        volume_shape=(6, 7, 5) if shape else None,
        affine=tuple(float(v) for v in np.eye(4).reshape(-1)) if shape else None,
        **changes,
    )
    files = {"image": IMAGE_BYTES, "image_t2": T2_BYTES}
    if voxels:
        files |= {"t1c_voxels": bytes(n * 4), "t2_voxels": bytes(n * 4)}
    return _fake(Outcome.FINISHED, encode(report, files))


@pytest.mark.parametrize(
    "sandbox",
    [
        _voxel_answer(voxels=False, shape=True),  # a shape without voxels
        _voxel_answer(voxels=False, shape=False),  # no voxels for the real models
        _voxel_answer(voxels=True, shape=True, finding=TUMOR, model_name="mock-1"),  # analysed
    ],
)
def test_a_malformed_3d_answer_for_the_real_models_fails(
    db: Session, store: FileStore, redis: RedisContext, user: User, sandbox: process.Sandbox
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    three_d = FakeThreeD()
    _real_3d(db, scan, store, three_d, sandbox=sandbox)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)
    assert three_d.volumes == []


def test_voxels_for_the_mock_analyzer_fail(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _nifti_scan(db, store, redis, user)
    sandbox = _voxel_answer(voxels=True, shape=True, finding=TUMOR, model_name="mock-1")
    process.process_scan(db, store, scan.id, sandbox=sandbox)
    db.refresh(scan)
    assert (scan.status, scan.error_code) == (ScanStatus.FAILED, ErrorCode.WORKER_FAILED)


SEEN = np.arange(12, dtype=np.uint8).reshape(3, 4)


@pytest.mark.parametrize(
    "finding", [TUMOR, Finding(is_brain_mri=False), None], ids=["done", "no brain", "stripped"]
)
def test_the_image_as_the_models_saw_it_is_stored_encrypted(
    db: Session, store: FileStore, redis: RedisContext, user: User, finding: Finding | None
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=FakeTwoD(finding=finding, seen=SEEN))
    [stored] = _files(db, scan, FileKind.CANONICAL)
    content = store.read_all(stored, max_bytes=10**6)
    assert np.array_equal(np.asarray(Image.open(io.BytesIO(content))), SEEN)
    assert content not in store.path_for(stored.id).read_bytes()
    assert len(_files(db, scan, FileKind.IMAGE)) == 1  # the upload is kept as before


def test_without_the_setting_no_converted_image_is_stored(
    db: Session, store: FileStore, redis: RedisContext, user: User
) -> None:
    scan = _upload(db, store, redis, user, synthetic.png())
    process.process_scan(db, store, scan.id, two_d=FakeTwoD())
    assert _files(db, scan, FileKind.CANONICAL) == []
