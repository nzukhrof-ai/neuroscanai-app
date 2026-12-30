"""GET /scans/{id}/image and /mask: the owner's cleaned files only, checked, limited, audited."""

import gzip
import io
import uuid
from contextlib import nullcontext
from pathlib import Path

import nibabel as nib
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.scans import (
    FILE_UNREADABLE,
    NO_CANONICAL,
    NO_IMAGE,
    NO_MASK,
    NO_MESH,
    NO_T2,
    SCAN_NOT_FOUND,
)
from app.cli import run as run_cli
from app.core import permissions
from app.core.crypto import DecryptionError
from app.core.file_crypto import CHUNK_BYTES
from app.core.permissions import Action
from app.core.rate_limit import Limit, RateLimiter, RedisContext
from app.core.time import utcnow
from app.inference import registry
from app.inference.contract import Finding, TumorLabel, build_facts_card
from app.inference.mock import MockAnalyzer
from app.models import (
    DEFAULT_SEQUENCE,
    Analysis,
    FileKind,
    InputType,
    MriSequence,
    Scan,
    ScanStatus,
    StoredFile,
    UploadFormat,
    User,
)
from app.services import scans as scan_service
from app.services.storage import FileStore
from app.worker.parsing.volume import nifti_gz
from app.worker.process import process_scan
from tests import synthetic
from tests.conftest import ApiFactory, Outbox
from tests.fake_two_d import FakeTwoD
from tests.helpers import NO_3D, PASSWORD, add_user, audit_events, upload_study

MASTER = bytes(range(32))
OCTET = {"Content-Type": "application/octet-stream"}
IMAGE = b"synthetic image bytes"
MASK = b"synthetic mask bytes"


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "storage", MASTER)


@pytest.fixture
def client(make_api: ApiFactory, store: FileStore) -> TestClient:
    return make_api(storage_dir=store.root)


def sign_in(api: TestClient, db: Session, email: str = "clinician@example.com") -> User:
    user = add_user(db, email)
    assert api.post("/auth/login", json={"email": email, "password": PASSWORD}).status_code == 200
    return user


def add_file(
    db: Session,
    store: FileStore,
    scan: Scan,
    kind: FileKind,
    data: bytes,
    sequence: MriSequence | None = None,
) -> StoredFile:
    with store.create(
        db, owner_id=scan.owner_id, scan_id=scan.id, kind=kind, sequence=sequence
    ) as writer:
        writer.write(data)
    assert writer.stored is not None
    return writer.stored


def add_result(db: Session, scan: Scan, mask: StoredFile) -> None:
    facts = {"mask_file": f"masks/{mask.id}.nii.gz"}
    db.add(Analysis(scan_id=scan.id, facts=facts, model_name="mock-1"))
    db.commit()


def finished_scan(
    db: Session,
    store: FileStore,
    user: User,
    *,
    image: bytes = IMAGE,
    upload_format: UploadFormat = UploadFormat.NIFTI_GZ,
) -> Scan:
    """A finished scan with an image, a mask and a result that names the mask."""
    scan = Scan(
        owner_id=user.id,
        upload_format=upload_format,
        upload_bytes=1,
        status=ScanStatus.DONE,
        finished_at=utcnow(),
    )
    db.add(scan)
    db.flush()
    add_file(db, store, scan, FileKind.IMAGE, image)
    add_result(db, scan, add_file(db, store, scan, FileKind.MASK, MASK))
    return scan


def damage_image(db: Session, store: FileStore) -> Path:
    """Change the last byte of the only stored image on disk."""
    stored = db.scalars(select(StoredFile).where(StoredFile.kind == FileKind.IMAGE)).one()
    path = store.path_for(stored.id)
    content = bytearray(path.read_bytes())
    content[-1] ^= 1
    path.write_bytes(bytes(content))
    return path


def views(db: Session) -> list[dict[str, object]]:
    return [dict(e.details) for e in audit_events(db) if e.event_type == "scan.file_viewed"]


# ---------------------------------------------------------------- what is served


def test_image_and_mask_are_served_decrypted(
    client: TestClient, db: Session, store: FileStore
) -> None:
    data = bytes(range(256)) * 10_000  # several encrypted chunks
    assert len(data) > 2 * CHUNK_BYTES
    scan = finished_scan(db, store, sign_in(client, db), image=data)

    response = client.get(f"/scans/{scan.id}/image")
    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-length"] == str(len(data))
    assert response.headers["content-disposition"] == "attachment"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "content-encoding" not in response.headers

    assert client.get(f"/scans/{scan.id}/mask").content == MASK
    assert views(db) == [
        {"scan_id": str(scan.id), "file": "image"},
        {"scan_id": str(scan.id), "file": "mask"},
    ]


def test_a_png_or_jpeg_upload_is_served_as_png(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = finished_scan(db, store, sign_in(client, db), upload_format=UploadFormat.JPEG)
    assert client.get(f"/scans/{scan.id}/image").headers["content-type"] == "image/png"
    mask = client.get(f"/scans/{scan.id}/mask")
    assert mask.headers["content-type"] == "application/octet-stream"


def test_files_from_the_real_worker_share_one_grid(
    client: TestClient, db: Session, store: FileStore
) -> None:
    """3D volumes (still the mock): image and mask on one grid."""
    sign_in(client, db)
    for size in range(16, 32):  # until the mock, which goes by the pixels, reports a tumor
        scan_id = upload_study(client, *synthetic.study_niftis(shape=(size, 14, 12)))
        process_scan(db, store, uuid.UUID(scan_id))
        body = client.get(f"/scans/{scan_id}").json()
        assert body["analyzer"] == {
            "name": "mock-1",
            "mock": True,
            "files": [],
            "gate": None,
            **NO_3D,
        }
        image_bytes = client.get(f"/scans/{scan_id}/image").content
        mask_response = client.get(f"/scans/{scan_id}/mask")
        if body["facts"]["tumor_present"]:
            break
        assert mask_response.status_code == 404
        assert mask_response.json() == {"detail": NO_MASK}
    else:
        pytest.fail("the mock never reported a tumor")

    mask = nib.Nifti1Image.from_bytes(gzip.decompress(mask_response.content))
    assert set(np.unique(np.asarray(mask.dataobj))) == {0, 1}
    image = nib.Nifti1Image.from_bytes(gzip.decompress(image_bytes))
    assert image.shape == mask.shape == (size, 14, 12)
    assert np.allclose(image.affine, mask.affine)
    assert nib.aff2axcodes(image.affine) == ("R", "A", "S")
    # GET /image serves the T1C, GET /image/t2 the T2 on the same grid.
    t2_response = client.get(f"/scans/{scan_id}/image/t2")
    assert t2_response.status_code == 200
    assert t2_response.headers["content-type"] == "application/octet-stream"
    assert views(db)[-1] == {"scan_id": scan_id, "file": "image_t2"}
    t2_image = nib.Nifti1Image.from_bytes(gzip.decompress(t2_response.content))
    assert t2_image.shape == image.shape
    assert np.array_equal(t2_image.affine, image.affine)
    assert not np.array_equal(t2_image.get_fdata(), image.get_fdata())


def test_a_scan_with_one_sequence_has_no_t2(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = finished_scan(db, store, sign_in(client, db))
    response = client.get(f"/scans/{scan.id}/image/t2")
    assert response.status_code == 404
    assert response.json() == {"detail": NO_T2}
    assert views(db) == []


def test_a_2d_tumor_from_the_real_worker_has_an_image_and_its_outline(
    client: TestClient, db: Session, store: FileStore
) -> None:
    sign_in(client, db)
    uploaded = client.post("/scans", content=synthetic.png((20, 12)), headers=OCTET)
    scan_id = uploaded.json()["scan_id"]
    process_scan(db, store, uuid.UUID(scan_id), two_d=FakeTwoD())
    body = client.get(f"/scans/{scan_id}").json()
    assert body["facts"]["tumor_present"] is True
    image = client.get(f"/scans/{scan_id}/image").content
    assert image.startswith(b"\x89PNG")
    response = client.get(f"/scans/{scan_id}/mask")
    assert response.status_code == 200
    mask = nib.Nifti1Image.from_bytes(gzip.decompress(response.content))
    with Image.open(io.BytesIO(image)) as picture:
        assert mask.shape == (picture.height, picture.width, 1)
    assert set(np.unique(np.asarray(mask.dataobj))) == {0, 1}


# ---------------------------------------------------------------- who may fetch


@pytest.mark.parametrize("name", ["image", "image/t2", "mask", "mesh"])
def test_another_users_file_looks_exactly_like_a_missing_one(
    client: TestClient, db: Session, store: FileStore, name: str
) -> None:
    scan = finished_scan(db, store, add_user(db, "owner@example.com"))
    sign_in(client, db, "other@example.com")
    theirs = client.get(f"/scans/{scan.id}/{name}")
    missing = client.get(f"/scans/{uuid.uuid4()}/{name}")
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json() == {"detail": SCAN_NOT_FOUND}
    assert views(db) == []


@pytest.mark.parametrize("name", ["image", "image/t2", "mask", "mesh"])
def test_files_need_a_signed_in_user(
    client: TestClient, db: Session, store: FileStore, name: str
) -> None:
    scan = finished_scan(db, store, add_user(db))
    assert client.get(f"/scans/{scan.id}/{name}").status_code == 401


def test_files_follow_the_permission_table(
    client: TestClient, db: Session, store: FileStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    scan = finished_scan(db, store, sign_in(client, db))
    monkeypatch.setitem(permissions._RULES, Action.DOWNLOAD_SCAN_FILE, frozenset())
    assert client.get(f"/scans/{scan.id}/image").status_code == 403


def test_downloads_are_rate_limited(
    client: TestClient, db: Session, store: FileStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scan_service, "DOWNLOADS_PER_USER", Limit("scan-file-user", 1, 3600))
    scan = finished_scan(db, store, sign_in(client, db))
    assert client.get(f"/scans/{scan.id}/image").status_code == 200
    refused = client.get(f"/scans/{scan.id}/mask")
    assert refused.status_code == 429
    assert "Retry-After" in refused.headers


# ---------------------------------------------------------------- nothing to serve


def test_an_unfinished_scan_serves_nothing_and_never_the_raw_upload(
    client: TestClient, db: Session, store: FileStore, redis: RedisContext
) -> None:
    user = sign_in(client, db)
    uploaded = client.post("/scans", content=synthetic.png(), headers=OCTET)
    scan_id = uuid.UUID(uploaded.json()["scan_id"])
    assert client.get(f"/scans/{scan_id}").json()["analyzer"] is None
    for name, text in (("image", NO_IMAGE), ("image/t2", NO_T2), ("mask", NO_MASK)):
        response = client.get(f"/scans/{scan_id}/{name}")
        assert response.status_code == 404
        assert response.json() == {"detail": text}
    limiter = RateLimiter(redis)
    with pytest.raises(ValueError, match="only files made from the cleaned image"):
        scan_service.open_own_file(
            db, store, limiter, user=user, scan_id=scan_id, kind=FileKind.QUARANTINE
        )


def test_the_mask_is_the_one_named_by_the_latest_result(
    client: TestClient, db: Session, store: FileStore
) -> None:
    """A scan analysed again (Phase 3) keeps its old mask; the page must get the new one."""
    scan = finished_scan(db, store, sign_in(client, db))
    add_result(db, scan, add_file(db, store, scan, FileKind.MASK, b"newer mask"))
    assert client.get(f"/scans/{scan.id}/mask").content == b"newer mask"


def test_a_changed_or_missing_file_is_an_error_not_an_image(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = finished_scan(db, store, sign_in(client, db))
    path = damage_image(db, store)
    response = client.get(f"/scans/{scan.id}/image")
    assert response.status_code == 500
    assert response.json() == {"detail": FILE_UNREADABLE}
    path.unlink()
    assert client.get(f"/scans/{scan.id}/image").status_code == 500
    assert views(db) == []


def test_damage_after_the_first_chunk_breaks_the_stream_off(
    db: Session, store: FileStore, redis: RedisContext
) -> None:
    user = add_user(db)
    scan = finished_scan(db, store, user, image=bytes(2 * CHUNK_BYTES))
    damage_image(db, store)
    opened = scan_service.open_own_file(
        db, store, RateLimiter(redis), user=user, scan_id=scan.id, kind=FileKind.IMAGE
    )
    sent: list[bytes] = []
    with pytest.raises(DecryptionError):
        sent.extend(opened.chunks)
    assert sum(len(chunk) for chunk in sent) < opened.size


# ---------------------------------------------------------------- which model made the result


def test_the_result_names_its_own_model_not_the_current_one(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    class RealModel(MockAnalyzer):  # stands in for a Phase 3 model
        name = "real-1"
        is_mock = False

    monkeypatch.setitem(registry.ANALYZERS, RealModel.name, RealModel)
    monkeypatch.setattr(registry, "DEFAULT_ANALYZER", RealModel.name)
    user = sign_in(client, db)
    card = build_facts_card(
        InputType.VOLUME_3D,
        Finding(is_brain_mri=True, label=TumorLabel.NO_TUMOR, confidence=0.9),
        mask_id=None,
        uncertain_threshold=0.7,
        orientation_missing=False,
    ).model_dump(mode="json")
    for name, mock in (("mock-1", True), ("real-1", False), ("no-longer-listed", True)):
        scan = Scan(
            owner_id=user.id,
            upload_format=UploadFormat.NIFTI,
            upload_bytes=1,
            status=ScanStatus.DONE,
            finished_at=utcnow(),
        )
        db.add(scan)
        db.flush()
        db.add(Analysis(scan_id=scan.id, facts=card, model_name=name))
        db.commit()
        got = client.get(f"/scans/{scan.id}").json()["analyzer"]
        assert got == {"name": name, "mock": mock, "files": [], "gate": None, **NO_3D}


# ---------------------------------------------------------------- sequences (D94)


def test_one_scan_can_hold_several_labelled_sequences(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = finished_scan(db, store, sign_in(client, db))
    images = select(StoredFile.sequence).where(StoredFile.kind == FileKind.IMAGE)
    assert db.scalars(images).all() == [DEFAULT_SEQUENCE]
    for sequence in (MriSequence.T2, MriSequence.FLAIR):
        add_file(db, store, scan, FileKind.IMAGE, sequence.value.encode(), sequence)
    db.commit()
    assert set(db.scalars(images)) == {MriSequence.T1C, MriSequence.T2, MriSequence.FLAIR}
    assert client.get(f"/scans/{scan.id}/image").content == IMAGE  # still the default one


@pytest.mark.parametrize(
    ("kind", "sequence"),
    [
        (FileKind.IMAGE, MriSequence.T1C),  # a second image of the same sequence
        (FileKind.IMAGE, None),  # an image without a label
        (FileKind.MASK, MriSequence.T1C),  # a mask covers all sequences
    ],
)
def test_the_database_enforces_the_sequence_rules(
    db: Session, store: FileStore, kind: FileKind, sequence: MriSequence | None
) -> None:
    scan = finished_scan(db, store, add_user(db))
    db.add(
        StoredFile(
            owner_id=scan.owner_id,
            scan_id=scan.id,
            kind=kind,
            sequence=sequence,
            wrapped_key=b"k",
            plaintext_bytes=1,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


# ---------------------------------------------------------------- the 3D view's model (D217)


def scan_3d(db: Session, store: FileStore, user: User) -> Scan:
    """A finished 3D scan with a tumor, stored as the worker stores it, but without a model."""
    labels = np.zeros((20, 20, 20), dtype=np.uint8)
    labels[5:14, 5:14, 5:14] = 2
    labels[7:12, 7:12, 7:12] = 1
    head = np.zeros((20, 20, 20), dtype=np.float32)
    head[2:18, 2:18, 2:18] = 300
    scan = Scan(
        owner_id=user.id,
        upload_format=UploadFormat.NIFTI_GZ,
        upload_bytes=1,
        status=ScanStatus.DONE,
        input_type=InputType.VOLUME_3D,
        finished_at=utcnow(),
    )
    db.add(scan)
    db.flush()
    image, mask = (nifti_gz(data, np.eye(4), orientation_known=True) for data in (head, labels))
    add_file(db, store, scan, FileKind.IMAGE, image)
    add_result(db, scan, add_file(db, store, scan, FileKind.MASK, mask))
    return scan


def build_meshes(db: Session, store: FileStore) -> tuple[int, list[str]]:
    printed: list[str] = []
    code = run_cli(
        ["build-meshes"],
        session_factory=lambda: nullcontext(db),
        mailer=Outbox(),
        origin="http://localhost:3000",
        store=store,
        out=printed.append,
    )
    return code, printed


def test_the_model_is_built_once_encrypted_served_and_deleted_with_its_scan(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = scan_3d(db, store, sign_in(client, db))
    missing = client.get(f"/scans/{scan.id}/mesh")
    assert (missing.status_code, missing.json()) == (404, {"detail": NO_MESH})

    code, printed = build_meshes(db, store)
    assert (code, printed[-1]) == (0, "3D models built: 1. Not built: 0.")
    assert build_meshes(db, store) == (0, ["3D models built: 0. Not built: 0."])

    response = client.get(f"/scans/{scan.id}/mesh")
    assert response.status_code == 200
    assert gzip.decompress(response.content)[:4] == b"NSM1"
    assert views(db) == [{"scan_id": str(scan.id), "file": "mesh"}]

    [stored] = db.scalars(select(StoredFile).where(StoredFile.kind == FileKind.MESH))
    path = store.path_for(stored.id)
    on_disk = path.read_bytes()
    assert response.content not in on_disk
    assert b"NSM1" not in on_disk
    assert gzip.compress(b"")[:3] not in on_disk[:64]  # not even recognisable as gzip

    assert client.delete(f"/scans/{scan.id}").status_code == 204
    assert not path.exists()
    assert db.scalars(select(StoredFile)).all() == []


def test_build_meshes_goes_on_after_a_damaged_scan(
    client: TestClient, db: Session, store: FileStore
) -> None:
    user = sign_in(client, db)
    scan_3d(db, store, user)
    damage_image(db, store)
    good = scan_3d(db, store, user)
    code, printed = build_meshes(db, store)
    assert (code, printed[-1]) == (1, "3D models built: 1. Not built: 1.")
    made = [e for e in audit_events(db) if e.event_type.startswith("scan.model_3d")]
    assert [e.event_type for e in made] == ["scan.model_3d_failed", "scan.model_3d_built"]
    assert all(e.actor_user_id is None and e.details["via"] == "command_line" for e in made)
    assert made[0].details["reason"] == "file_unreadable"
    assert client.get(f"/scans/{good.id}/mesh").status_code == 200


def test_the_image_as_the_models_saw_it_is_served_when_there_is_one(
    client: TestClient, db: Session, store: FileStore
) -> None:
    scan = finished_scan(db, store, sign_in(client, db), upload_format=UploadFormat.PNG)
    missing = client.get(f"/scans/{scan.id}/canonical")
    assert (missing.status_code, missing.json()) == (404, {"detail": NO_CANONICAL})
    add_file(db, store, scan, FileKind.CANONICAL, b"made-up png")
    response = client.get(f"/scans/{scan.id}/canonical")
    assert (response.status_code, response.content) == (200, b"made-up png")
    assert response.headers["content-type"] == "image/png"
    assert views(db) == [{"scan_id": str(scan.id), "file": "canonical"}]
